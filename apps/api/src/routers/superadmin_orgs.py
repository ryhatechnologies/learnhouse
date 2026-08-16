"""Platform-wide organization administration for superadmins.

These endpoints back `apps/web/app/admin/(dashboard)/organizations/*`, which was
calling nine `superadmin/organizations/*` paths that did not exist anywhere in
this tree. They shipped only with the Enterprise `register_ee_routers()` hook,
which is absent, so the console rendered against 404s.

The paths and response shapes here are derived from what that existing frontend
already reads, so it works without frontend changes.

SECURITY. Every route depends on `require_superadmin`, which resolves
`User.is_superadmin` from the database per request, rejects anonymous callers with
401, refuses org-scoped API tokens outright, and invalidates a superadmin token
the moment its creator is demoted.

That dependency is the ONLY authorization here, and it is deliberately absolute:
these routes are cross-tenant by design — listing every organization is the whole
point — so unlike the rest of the API they are not org-scoped. There is no
`org_id` filter to add. That makes the superadmin check the entire boundary, which
is why it is applied at the router level rather than per-handler: a new route
added to this file inherits it instead of shipping open.
"""

import json
import logging
from datetime import datetime
from typing import Literal, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.core.events.database import get_db_session
from src.db.courses.courses import Course
from src.db.organization_config import OrganizationConfig
from src.db.organizations import Organization
from src.db.roles import Role
from src.db.user_organizations import UserOrganization
from src.db.users import User
from src.security.superadmin import require_superadmin

logger = logging.getLogger(__name__)

# Applied to every route in this file. See the module docstring: the superadmin
# check is the entire authorization boundary for cross-tenant reads.
router = APIRouter(dependencies=[Depends(require_superadmin)])


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class OrgSummary(BaseModel):
    """One organization in the platform-wide list.

    Counts are included because the console shows them per row; computing them
    with grouped aggregates avoids the N+1 that a per-org count would cause on a
    platform with many tenants.
    """

    id: int
    org_uuid: str
    name: str
    slug: str
    email: str
    logo_image: str = ""
    thumbnail_image: str = ""
    creation_date: str = ""
    update_date: str = ""
    user_count: int = 0
    course_count: int = 0
    explore: bool = False


class OrgListResult(BaseModel):
    items: list[OrgSummary] = []
    total: int = 0
    page: int = 1
    limit: int = 20


class OrgUserRow(BaseModel):
    """A member of one organization, with the role that scopes their rights.

    Email is included: this is the platform operator's own admin console, and
    they need it to identify and support an account. It is NOT the org-facing
    member directory, which restricts email to org admins.
    """

    id: int
    user_uuid: str
    username: str
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    role_id: Optional[int] = None
    role_name: str = ""
    avatar_image: str = ""


class OrgUserListResult(BaseModel):
    items: list[OrgUserRow] = []
    total: int = 0
    page: int = 1
    limit: int = 20


class OrgCourseRow(BaseModel):
    id: int
    course_uuid: str
    name: str
    slug: str = ""
    public: bool = False
    published: bool = False
    creation_date: str = ""


class OrgCourseListResult(BaseModel):
    items: list[OrgCourseRow] = []
    total: int = 0
    page: int = 1
    limit: int = 20


class OrgUsage(BaseModel):
    """Live counts, read from the tables rather than a cached counter.

    A stored usage figure drifts from reality and there is no way to tell which
    is right; counting rows is slower but always correct.
    """

    users: int = 0
    courses: int = 0
    admins: int = 0


class CreateOrgRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=200)
    description: str = ""


class AssignAdminRequest(BaseModel):
    user_id: int


class EmergencyDelistRequest(BaseModel):
    """Shared one-way emergency request contract."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def reason_must_not_be_blank(cls, value: str) -> str:
        reason = value.strip()
        if not reason:
            raise ValueError("reason must not be blank")
        return reason


class EmergencyOrganizationDelistRequest(EmergencyDelistRequest):
    # Literal[False] makes this API incapable of manufacturing tenant consent.
    explore: Literal[False]


class EmergencyCourseDelistRequest(EmergencyDelistRequest):
    # Removing public access is sufficient; preserve tenant publication state.
    public: Literal[False]


class EmergencyOrganizationDelistResult(BaseModel):
    operation: Literal["organization_emergency_delisted"] = (
        "organization_emergency_delisted"
    )
    operation_id: str
    audit_channel: Literal["structured_application_log"] = (
        "structured_application_log"
    )
    reason: str
    id: int
    org_uuid: str
    explore: bool


class EmergencyCourseDelistResult(BaseModel):
    operation: Literal["course_emergency_delisted"] = "course_emergency_delisted"
    operation_id: str
    audit_channel: Literal["structured_application_log"] = (
        "structured_application_log"
    )
    reason: str
    id: int
    org_id: int
    course_uuid: str
    public: bool
    published: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Role ids 1 and 2 are the built-in Admin and Maintainer. Members are 3+.
ADMIN_ROLE_ID = 1
ADMIN_OR_MAINTAINER = (1, 2)


async def _get_org_or_404(org_id: int, db_session: AsyncSession) -> Organization:
    org = (
        await db_session.execute(select(Organization).where(Organization.id == org_id))
    ).scalars().first()
    if org is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found"
        )
    return org


def _log_emergency_action(
    *,
    operation_id: str,
    action: str,
    current_user: object,
    org_id: int,
    target_id: int,
    target_uuid: str,
    reason: str,
    previous_state: dict,
    resulting_state: dict,
) -> None:
    """Emit a machine-readable audit record without claiming durable storage.

    The existing durable audit service explicitly supports learner actions only,
    so platform emergency actions use structured application logging until a
    dedicated platform audit store exists.
    """

    credential_owner_id = getattr(current_user, "created_by_user_id", 0)
    actor_user_id = credential_owner_id or getattr(current_user, "id", 0)
    actor_credential = (
        {
            "id": getattr(current_user, "id", None),
            "uuid": getattr(current_user, "user_uuid", None),
            "name": getattr(current_user, "token_name", None),
        }
        if credential_owner_id
        else None
    )
    logger.warning(
        "marketplace_emergency_action %s",
        json.dumps(
            {
                "operation_id": operation_id,
                "action": action,
                "actor_type": type(current_user).__name__,
                "actor_user_id": actor_user_id,
                "actor_credential": actor_credential,
                "org_id": org_id,
                "target_id": target_id,
                "target_uuid": target_uuid,
                "reason": reason,
                "previous_state": previous_state,
                "resulting_state": resulting_state,
            },
            sort_keys=True,
        ),
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get(
    "/organizations",
    response_model=OrgListResult,
    summary="List every organization on the platform",
)
async def api_list_organizations(
    db_session: AsyncSession = Depends(get_db_session),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    search: str = Query(default=""),
) -> OrgListResult:
    conditions = []
    if search.strip():
        # Bounded so an oversized term cannot be used to hammer the index.
        term = f"%{search.strip()[:100]}%"
        conditions.append(Organization.name.ilike(term))  # type: ignore[union-attr]

    total_stmt = select(func.count(Organization.id))
    list_stmt = select(Organization)
    for condition in conditions:
        total_stmt = total_stmt.where(condition)
        list_stmt = list_stmt.where(condition)

    total = int((await db_session.execute(total_stmt)).scalar() or 0)
    orgs = (
        await db_session.execute(
            list_stmt.order_by(Organization.id.desc())  # type: ignore[union-attr]
            .offset((page - 1) * limit)
            .limit(limit)
        )
    ).scalars().all()

    org_ids = [o.id for o in orgs if o.id is not None]
    user_counts: dict[int, int] = {}
    course_counts: dict[int, int] = {}
    if org_ids:
        # Two grouped queries rather than two per organization.
        for org_id, count in (
            await db_session.execute(
                select(UserOrganization.org_id, func.count(UserOrganization.id))
                .where(UserOrganization.org_id.in_(org_ids))  # type: ignore[union-attr]
                .group_by(UserOrganization.org_id)
            )
        ).all():
            user_counts[int(org_id)] = int(count)
        for org_id, count in (
            await db_session.execute(
                select(Course.org_id, func.count(Course.id))
                .where(Course.org_id.in_(org_ids))  # type: ignore[union-attr]
                .group_by(Course.org_id)
            )
        ).all():
            course_counts[int(org_id)] = int(count)

    return OrgListResult(
        items=[
            OrgSummary(
                id=o.id,  # type: ignore[arg-type]
                org_uuid=o.org_uuid,
                name=o.name,
                slug=o.slug,
                email=o.email,
                logo_image=o.logo_image or "",
                thumbnail_image=o.thumbnail_image or "",
                creation_date=str(o.creation_date or ""),
                update_date=str(o.update_date or ""),
                user_count=user_counts.get(o.id or 0, 0),
                course_count=course_counts.get(o.id or 0, 0),
                explore=bool(o.explore),
            )
            for o in orgs
        ],
        total=total,
        page=page,
        limit=limit,
    )


@router.post(
    "/organizations",
    response_model=OrgSummary,
    summary="Create an organization",
    responses={409: {"description": "The slug is already taken."}},
)
async def api_create_organization(
    payload: CreateOrgRequest,
    db_session: AsyncSession = Depends(get_db_session),
) -> OrgSummary:
    from datetime import datetime
    from uuid import uuid4

    slug = payload.slug.strip().lower()
    existing = (
        await db_session.execute(
            select(Organization).where(Organization.slug == slug)
        )
    ).scalars().first()
    if existing is not None:
        # 409 rather than 400: the request is well-formed, the slug is just taken.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"The slug '{slug}' is already taken.",
        )

    now = str(datetime.now())
    org = Organization(
        name=payload.name.strip(),
        slug=slug,
        email=payload.email.strip(),
        description=payload.description,
        logo_image="",
        thumbnail_image="",
        # No `previous_slugs`: that column exists on neither the Organization
        # model nor the live table. Passing it was silently accepted by SQLModel
        # (unknown kwargs are dropped) so the unit tests never noticed, but it is
        # removed here to keep the insert honest about the real schema.
        org_uuid=f"org_{uuid4()}",
        creation_date=now,
        update_date=now,
    )
    db_session.add(org)
    await db_session.commit()
    await db_session.refresh(org)

    return OrgSummary(
        id=org.id,  # type: ignore[arg-type]
        org_uuid=org.org_uuid,
        name=org.name,
        slug=org.slug,
        email=org.email,
        creation_date=str(org.creation_date or ""),
        update_date=str(org.update_date or ""),
        explore=bool(org.explore),
    )


@router.get(
    "/organizations/{org_id}",
    response_model=OrgSummary,
    summary="Read one organization",
    responses={404: {"description": "Organization not found."}},
)
async def api_get_organization(
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
) -> OrgSummary:
    org = await _get_org_or_404(org_id, db_session)
    users = int(
        (
            await db_session.execute(
                select(func.count(UserOrganization.id)).where(
                    UserOrganization.org_id == org_id
                )
            )
        ).scalar()
        or 0
    )
    courses = int(
        (
            await db_session.execute(
                select(func.count(Course.id)).where(Course.org_id == org_id)
            )
        ).scalar()
        or 0
    )
    return OrgSummary(
        id=org.id,  # type: ignore[arg-type]
        org_uuid=org.org_uuid,
        name=org.name,
        slug=org.slug,
        email=org.email,
        logo_image=org.logo_image or "",
        thumbnail_image=org.thumbnail_image or "",
        creation_date=str(org.creation_date or ""),
        update_date=str(org.update_date or ""),
        user_count=users,
        course_count=courses,
        explore=bool(org.explore),
    )


@router.post(
    "/organizations/{org_id}/marketplace/emergency-delist",
    response_model=EmergencyOrganizationDelistResult,
    summary="Emergency-delist an organization from marketplace discovery",
    description=(
        "One-way platform safety action. It may set explore=false only; tenant "
        "opt-in cannot be granted through this endpoint."
    ),
    responses={404: {"description": "Organization not found."}},
)
async def api_emergency_delist_organization(
    org_id: int,
    payload: EmergencyOrganizationDelistRequest,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: object = Depends(require_superadmin),
) -> EmergencyOrganizationDelistResult:
    org = await _get_org_or_404(org_id, db_session)
    previous_state = {"explore": bool(org.explore)}
    org.explore = False
    org.update_date = str(datetime.now())
    db_session.add(org)
    await db_session.commit()
    await db_session.refresh(org)

    operation_id = f"marketplace_{uuid4()}"
    _log_emergency_action(
        operation_id=operation_id,
        action="organization_emergency_delisted",
        current_user=current_user,
        org_id=org_id,
        target_id=org.id or org_id,
        target_uuid=org.org_uuid,
        reason=payload.reason,
        previous_state=previous_state,
        resulting_state={"explore": bool(org.explore)},
    )
    return EmergencyOrganizationDelistResult(
        operation_id=operation_id,
        reason=payload.reason,
        id=org.id or org_id,
        org_uuid=org.org_uuid,
        explore=bool(org.explore),
    )


@router.get(
    "/organizations/{org_id}/users",
    response_model=OrgUserListResult,
    summary="List an organization's members and their roles",
)
async def api_list_org_users(
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    search: str = Query(default=""),
) -> OrgUserListResult:
    await _get_org_or_404(org_id, db_session)

    base = (
        select(User, UserOrganization.role_id, Role.name)
        .join(UserOrganization, UserOrganization.user_id == User.id)  # type: ignore[arg-type]
        .join(Role, Role.id == UserOrganization.role_id, isouter=True)  # type: ignore[arg-type]
        .where(UserOrganization.org_id == org_id)
    )
    count_stmt = (
        select(func.count(UserOrganization.id))
        .where(UserOrganization.org_id == org_id)
    )

    if search.strip():
        term = f"%{search.strip()[:100]}%"
        base = base.where(User.username.ilike(term))  # type: ignore[union-attr]
        count_stmt = count_stmt.join(
            User, User.id == UserOrganization.user_id  # type: ignore[arg-type]
        ).where(User.username.ilike(term))  # type: ignore[union-attr]

    total = int((await db_session.execute(count_stmt)).scalar() or 0)
    rows = (
        await db_session.execute(
            base.order_by(User.id.asc())  # type: ignore[union-attr]
            .offset((page - 1) * limit)
            .limit(limit)
        )
    ).all()

    return OrgUserListResult(
        items=[
            OrgUserRow(
                id=user.id,
                user_uuid=user.user_uuid,
                username=user.username,
                first_name=user.first_name or "",
                last_name=user.last_name or "",
                email=user.email or "",
                role_id=role_id,
                role_name=role_name or "",
                avatar_image=getattr(user, "avatar_image", "") or "",
            )
            for user, role_id, role_name in rows
        ],
        total=total,
        page=page,
        limit=limit,
    )


@router.get(
    "/organizations/{org_id}/courses",
    response_model=OrgCourseListResult,
    summary="List an organization's courses",
)
async def api_list_org_courses(
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
) -> OrgCourseListResult:
    await _get_org_or_404(org_id, db_session)

    total = int(
        (
            await db_session.execute(
                select(func.count(Course.id)).where(Course.org_id == org_id)
            )
        ).scalar()
        or 0
    )
    courses = (
        await db_session.execute(
            select(Course)
            .where(Course.org_id == org_id)
            .order_by(Course.id.desc())  # type: ignore[union-attr]
            .offset((page - 1) * limit)
            .limit(limit)
        )
    ).scalars().all()

    return OrgCourseListResult(
        items=[
            OrgCourseRow(
                id=c.id,  # type: ignore[arg-type]
                course_uuid=c.course_uuid,
                name=c.name,
                slug=getattr(c, "slug", "") or "",
                public=bool(c.public),
                published=bool(getattr(c, "published", False)),
                creation_date=str(c.creation_date or ""),
            )
            for c in courses
        ],
        total=total,
        page=page,
        limit=limit,
    )


@router.post(
    "/organizations/{org_id}/courses/{course_id}/emergency-delist",
    response_model=EmergencyCourseDelistResult,
    summary="Emergency-delist a public course",
    description=(
        "One-way platform safety action. It sets public=false while preserving "
        "the tenant-managed publication state, and can never publish a course."
    ),
    responses={404: {"description": "Organization or course not found."}},
)
async def api_emergency_delist_course(
    org_id: int,
    course_id: int,
    payload: EmergencyCourseDelistRequest,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: object = Depends(require_superadmin),
) -> EmergencyCourseDelistResult:
    await _get_org_or_404(org_id, db_session)
    course = (
        await db_session.execute(
            select(Course).where(Course.id == course_id, Course.org_id == org_id)
        )
    ).scalars().first()
    if course is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Course not found"
        )

    previous_state = {
        "public": bool(course.public),
        "published": bool(course.published),
    }
    course.public = False
    course.update_date = str(datetime.now())
    db_session.add(course)
    await db_session.commit()
    await db_session.refresh(course)

    operation_id = f"marketplace_{uuid4()}"
    _log_emergency_action(
        operation_id=operation_id,
        action="course_emergency_delisted",
        current_user=current_user,
        org_id=org_id,
        target_id=course.id or course_id,
        target_uuid=course.course_uuid,
        reason=payload.reason,
        previous_state=previous_state,
        resulting_state={
            "public": bool(course.public),
            "published": bool(course.published),
        },
    )
    return EmergencyCourseDelistResult(
        operation_id=operation_id,
        reason=payload.reason,
        id=course.id or course_id,
        org_id=course.org_id,
        course_uuid=course.course_uuid,
        public=bool(course.public),
        published=bool(course.published),
    )


@router.get(
    "/organizations/{org_id}/usage",
    response_model=OrgUsage,
    summary="Live usage counts for one organization",
)
async def api_org_usage(
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
) -> OrgUsage:
    await _get_org_or_404(org_id, db_session)

    users = int(
        (
            await db_session.execute(
                select(func.count(UserOrganization.id)).where(
                    UserOrganization.org_id == org_id
                )
            )
        ).scalar()
        or 0
    )
    courses = int(
        (
            await db_session.execute(
                select(func.count(Course.id)).where(Course.org_id == org_id)
            )
        ).scalar()
        or 0
    )
    admins = int(
        (
            await db_session.execute(
                select(func.count(UserOrganization.id)).where(
                    UserOrganization.org_id == org_id,
                    UserOrganization.role_id.in_(ADMIN_OR_MAINTAINER),  # type: ignore[union-attr]
                )
            )
        ).scalar()
        or 0
    )
    return OrgUsage(users=users, courses=courses, admins=admins)


@router.get(
    "/organizations/{org_id}/settings",
    summary="Read an organization's stored config",
)
async def api_org_settings(
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
) -> dict:
    await _get_org_or_404(org_id, db_session)
    config = (
        await db_session.execute(
            select(OrganizationConfig).where(OrganizationConfig.org_id == org_id)
        )
    ).scalars().first()
    # An org with no config row is normal, not an error: defaults apply until an
    # admin changes something. Return an empty object rather than 404.
    return {"config": (config.config if config else {})}


@router.get(
    "/organizations/{org_id}/admin_toggles",
    summary="Read an organization's feature toggles",
)
async def api_org_admin_toggles(
    org_id: int,
    db_session: AsyncSession = Depends(get_db_session),
) -> dict:
    await _get_org_or_404(org_id, db_session)
    config = (
        await db_session.execute(
            select(OrganizationConfig).where(OrganizationConfig.org_id == org_id)
        )
    ).scalars().first()
    raw = (config.config if config else {}) or {}
    features = raw.get("features", {}) if isinstance(raw, dict) else {}

    # The console reads `disabled`, the inverse of the stored `enabled`. Absent
    # means enabled: an org that has never been configured should not appear to
    # have every feature switched off.
    def toggle(name: str) -> dict:
        entry = features.get(name, {}) if isinstance(features, dict) else {}
        enabled = entry.get("enabled", True) if isinstance(entry, dict) else True
        return {"disabled": not enabled}

    members = toggle("members")
    members_entry = features.get("members", {}) if isinstance(features, dict) else {}
    members["signup_mode"] = (
        members_entry.get("signup_mode", "open")
        if isinstance(members_entry, dict)
        else "open"
    )

    ai = toggle("ai")
    ai_entry = features.get("ai", {}) if isinstance(features, dict) else {}
    ai["copilot_enabled"] = (
        ai_entry.get("copilot_enabled", True) if isinstance(ai_entry, dict) else True
    )

    return {
        "ai": ai,
        "analytics": toggle("analytics"),
        "api": toggle("api"),
        "boards": toggle("boards"),
        "collaboration": toggle("collaboration"),
        "folders": toggle("folders"),
        "communities": toggle("communities"),
        "members": members,
        "payments": toggle("payments"),
        "playgrounds": toggle("playgrounds"),
        "podcasts": toggle("podcasts"),
    }


@router.put(
    "/organizations/{org_id}/admin",
    response_model=OrgUserRow,
    summary="Make a user an admin of an organization",
    description=(
        "Promotes an existing member to the Admin role, or adds the user to the "
        "organization as an Admin if they are not yet a member. This is how a "
        "superadmin hands a new tenant over to its own administrator."
    ),
    responses={
        404: {"description": "Organization or user not found."},
    },
)
async def api_assign_org_admin(
    org_id: int,
    payload: AssignAdminRequest,
    db_session: AsyncSession = Depends(get_db_session),
) -> OrgUserRow:
    from datetime import datetime

    await _get_org_or_404(org_id, db_session)

    user = (
        await db_session.execute(select(User).where(User.id == payload.user_id))
    ).scalars().first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="User not found"
        )

    membership = (
        await db_session.execute(
            select(UserOrganization).where(
                UserOrganization.org_id == org_id,
                UserOrganization.user_id == payload.user_id,
            )
        )
    ).scalars().first()

    now = str(datetime.now())
    if membership is None:
        membership = UserOrganization(
            user_id=payload.user_id,
            org_id=org_id,
            role_id=ADMIN_ROLE_ID,
            creation_date=now,
            update_date=now,
        )
    else:
        membership.role_id = ADMIN_ROLE_ID
        membership.update_date = now
    db_session.add(membership)
    await db_session.commit()
    await db_session.refresh(membership)

    return OrgUserRow(
        id=user.id,
        user_uuid=user.user_uuid,
        username=user.username,
        first_name=user.first_name or "",
        last_name=user.last_name or "",
        email=user.email or "",
        role_id=membership.role_id,
        role_name="Admin",
        avatar_image=getattr(user, "avatar_image", "") or "",
    )
