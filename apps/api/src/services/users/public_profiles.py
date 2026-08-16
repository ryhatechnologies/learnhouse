"""Anonymous-safe creator profile queries.

Every selected and returned field is explicit. Eligibility is enforced in SQL so
private tenant courses and inactive authorships never enter application memory.
"""

import unicodedata

from fastapi import HTTPException
from sqlalchemy import case
from sqlmodel import func, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.db.courses.courses import Course
from src.db.organizations import Organization
from src.db.public_profiles import (
    PublicCreatorCourse,
    PublicCreatorCoursePage,
    PublicCreatorProfile,
)
from src.db.resource_authors import ResourceAuthor, ResourceAuthorshipStatusEnum
from src.db.users import User


_NOT_FOUND = HTTPException(status_code=404, detail="Creator not found")


def normalize_public_creator_identifier(identifier: str) -> str:
    """Normalize a username/UUID path value without broadening its identity match."""

    normalized = unicodedata.normalize("NFKC", identifier).strip()
    if (
        not normalized
        or len(normalized) > 255
        or any(unicodedata.category(character) == "Cc" for character in normalized)
    ):
        raise _NOT_FOUND
    return normalized


async def get_public_creator_profile(
    db_session: AsyncSession,
    identifier: str,
    *,
    page: int = 1,
    limit: int = 12,
) -> PublicCreatorProfile:
    """Return one eligible creator and only their globally visible courses.

    A UUID match wins over a username match if legacy data ever creates an
    ambiguous value. Username matching otherwise remains exact, preserving the
    existing case-sensitive username contract.
    """

    normalized = normalize_public_creator_identifier(identifier)

    profile_statement = (
        select(
            User.id,
            User.user_uuid,
            User.username,
            User.first_name,
            User.last_name,
            User.bio,
            User.avatar_image,
        )
        .join(ResourceAuthor, ResourceAuthor.user_id == User.id)
        .join(Course, Course.course_uuid == ResourceAuthor.resource_uuid)
        .join(Organization, Organization.id == Course.org_id)
        .where(
            or_(User.username == normalized, User.user_uuid == normalized),
            ResourceAuthor.authorship_status
            == ResourceAuthorshipStatusEnum.ACTIVE,
            Course.public.is_(True),
            Course.published.is_(True),
            Organization.explore.is_(True),
        )
        .order_by(
            case((User.user_uuid == normalized, 0), else_=1),
            User.id.asc(),
        )
        .limit(1)
    )
    profile_row = (await db_session.execute(profile_statement)).first()
    if profile_row is None:
        raise _NOT_FOUND

    (
        user_id,
        user_uuid,
        username,
        first_name,
        last_name,
        biography,
        profile_image,
    ) = profile_row

    eligible_course_ids = (
        select(Course.id.label("course_id"))
        .join(ResourceAuthor, ResourceAuthor.resource_uuid == Course.course_uuid)
        .join(Organization, Organization.id == Course.org_id)
        .where(
            ResourceAuthor.user_id == user_id,
            ResourceAuthor.authorship_status
            == ResourceAuthorshipStatusEnum.ACTIVE,
            Course.public.is_(True),
            Course.published.is_(True),
            Organization.explore.is_(True),
        )
        .group_by(Course.id)
        .subquery()
    )

    total_statement = select(func.count()).select_from(eligible_course_ids)
    total = int((await db_session.execute(total_statement)).scalar_one())

    courses_statement = (
        select(
            Course.course_uuid,
            Course.name,
            Course.description,
            Course.thumbnail_image,
            Organization.slug,
            Organization.org_uuid,
        )
        .join(eligible_course_ids, eligible_course_ids.c.course_id == Course.id)
        .join(Organization, Organization.id == Course.org_id)
        .order_by(Course.creation_date.desc(), Course.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    course_rows = (await db_session.execute(courses_statement)).all()
    courses = [
        PublicCreatorCourse(
            course_uuid=course_uuid,
            name=name,
            description=description,
            thumbnail_image=thumbnail_image,
            organization_slug=organization_slug,
            organization_uuid=organization_uuid,
        )
        for (
            course_uuid,
            name,
            description,
            thumbnail_image,
            organization_slug,
            organization_uuid,
        ) in course_rows
    ]

    display_name = " ".join(
        part.strip() for part in (first_name, last_name) if part and part.strip()
    ) or username

    return PublicCreatorProfile(
        public_id=user_uuid,
        username=username,
        display_name=display_name,
        biography=biography or None,
        profile_image=profile_image or None,
        courses=PublicCreatorCoursePage(
            items=courses,
            page=page,
            limit=limit,
            total=total,
            total_pages=(total + limit - 1) // limit,
        ),
    )
