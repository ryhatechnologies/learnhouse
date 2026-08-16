"""Eligibility and PII-regression tests for anonymous creator profiles."""

import json
from datetime import datetime

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from src.core.events.database import get_db_session
from src.db.courses.courses import Course
from src.db.organizations import Organization
from src.db.resource_authors import (
    ResourceAuthor,
    ResourceAuthorshipEnum,
    ResourceAuthorshipStatusEnum,
)
from src.db.roles import Role, RoleTypeEnum
from src.db.user_organizations import UserOrganization
from src.db.users import User
from src.routers.users import router as users_router
from src.services.users.public_profiles import get_public_creator_profile


NOW = str(datetime.now())


async def _make_org(db, *, org_id: int, slug: str, explore: bool) -> Organization:
    org = Organization(
        id=org_id,
        name=slug.title(),
        slug=slug,
        email=f"{slug}@private.test",
        org_uuid=f"org_{slug}",
        explore=explore,
        creation_date=NOW,
        update_date=NOW,
    )
    db.add(org)
    await db.commit()
    return org


async def _make_user(db, *, user_id: int, username: str) -> User:
    user = User(
        id=user_id,
        user_uuid=f"user_{username}",
        username=username,
        first_name=username.title(),
        last_name="Author",
        email=f"{username}@secret.test",
        password="private-password-hash",
        avatar_image="avatar.png",
        bio=f"Biography for {username}",
        details={"private_detail": "never expose"},
        profile={"private_profile": "never expose"},
        extra_metadata={"signup_answer": "classified"},
        email_verified=True,
        signup_method="saml-secret",
        last_login_at="2026-01-01T00:00:00Z",
        is_superadmin=True,
        creation_date=NOW,
        update_date=NOW,
    )
    db.add(user)
    await db.commit()
    return user


async def _make_course(
    db,
    *,
    course_id: int,
    org: Organization,
    name: str,
    public: bool = True,
    published: bool = True,
) -> Course:
    course = Course(
        id=course_id,
        course_uuid=f"course_{course_id}",
        name=name,
        description=f"Description for {name}",
        thumbnail_image=f"thumbnail-{course_id}.png",
        public=public,
        published=published,
        open_to_contributors=False,
        org_id=org.id,
        creation_date=f"2026-01-{course_id:02d}",
        update_date=NOW,
        extra_metadata={"internal_course_data": "secret"},
    )
    db.add(course)
    await db.commit()
    return course


async def _author(
    db,
    *,
    user: User,
    course: Course,
    status: ResourceAuthorshipStatusEnum,
    authorship: ResourceAuthorshipEnum = ResourceAuthorshipEnum.CREATOR,
) -> None:
    db.add(
        ResourceAuthor(
            resource_uuid=course.course_uuid,
            user_id=user.id,
            authorship=authorship,
            authorship_status=status,
            creation_date=NOW,
            update_date=NOW,
        )
    )
    await db.commit()


async def _seed_profile_matrix(db):
    public_org = await _make_org(db, org_id=101, slug="public-academy", explore=True)
    hidden_org = await _make_org(db, org_id=102, slug="hidden-tenant", explore=False)

    eligible = await _make_user(db, user_id=101, username="eligible")
    inactive = await _make_user(db, user_id=102, username="inactive")
    pending = await _make_user(db, user_id=103, username="pending")
    hidden_only = await _make_user(db, user_id=104, username="hidden")

    # Give the eligible author a real tenant role so an exact response-key check
    # proves memberships and roles cannot enter the public projection.
    role = Role(
        id=101,
        name="Secret tenant admin",
        org_id=public_org.id,
        role_type=RoleTypeEnum.TYPE_ORGANIZATION,
        role_uuid="role_secret_admin",
        rights={},
        creation_date=NOW,
        update_date=NOW,
    )
    db.add(role)
    await db.commit()
    db.add(
        UserOrganization(
            user_id=eligible.id,
            org_id=public_org.id,
            role_id=role.id,
            creation_date=NOW,
            update_date=NOW,
        )
    )
    await db.commit()

    visible = await _make_course(
        db, course_id=101, org=public_org, name="Visible course"
    )
    private = await _make_course(
        db,
        course_id=102,
        org=public_org,
        name="Private course",
        public=False,
    )
    draft = await _make_course(
        db,
        course_id=103,
        org=public_org,
        name="Draft course",
        published=False,
    )
    hidden_tenant_course = await _make_course(
        db, course_id=104, org=hidden_org, name="Hidden tenant course"
    )

    await _author(
        db,
        user=eligible,
        course=visible,
        status=ResourceAuthorshipStatusEnum.ACTIVE,
    )
    # Duplicate active authorship for the same resource must not duplicate cards.
    await _author(
        db,
        user=eligible,
        course=visible,
        status=ResourceAuthorshipStatusEnum.ACTIVE,
        authorship=ResourceAuthorshipEnum.MAINTAINER,
    )
    await _author(
        db,
        user=eligible,
        course=private,
        status=ResourceAuthorshipStatusEnum.ACTIVE,
    )
    await _author(
        db,
        user=eligible,
        course=draft,
        status=ResourceAuthorshipStatusEnum.ACTIVE,
    )
    await _author(
        db,
        user=eligible,
        course=hidden_tenant_course,
        status=ResourceAuthorshipStatusEnum.ACTIVE,
    )
    await _author(
        db,
        user=inactive,
        course=visible,
        status=ResourceAuthorshipStatusEnum.INACTIVE,
    )
    await _author(
        db,
        user=pending,
        course=visible,
        status=ResourceAuthorshipStatusEnum.PENDING,
    )
    await _author(
        db,
        user=hidden_only,
        course=hidden_tenant_course,
        status=ResourceAuthorshipStatusEnum.ACTIVE,
    )
    return eligible


@pytest.mark.asyncio
async def test_profile_is_allowlisted_deduplicated_and_excludes_hidden_courses(db):
    eligible = await _seed_profile_matrix(db)

    profile = await get_public_creator_profile(db, "eligible")
    payload = profile.model_dump()

    assert set(payload) == {
        "public_id",
        "username",
        "display_name",
        "biography",
        "profile_image",
        "courses",
    }
    assert payload["public_id"] == eligible.user_uuid
    assert payload["display_name"] == "Eligible Author"
    assert set(payload["courses"]) == {
        "items",
        "page",
        "limit",
        "total",
        "total_pages",
    }
    assert payload["courses"]["total"] == 1
    assert len(payload["courses"]["items"]) == 1
    course = payload["courses"]["items"][0]
    assert set(course) == {
        "course_uuid",
        "name",
        "description",
        "thumbnail_image",
        "organization_slug",
        "organization_uuid",
    }
    assert course["name"] == "Visible course"

    serialized = json.dumps(payload)
    for prohibited in (
        "eligible@secret.test",
        "private-password-hash",
        "saml-secret",
        "2026-01-01T00:00:00Z",
        "Secret tenant admin",
        "role_secret_admin",
        "never expose",
        "classified",
        "internal_course_data",
        "Private course",
        "Draft course",
        "Hidden tenant course",
    ):
        assert prohibited not in serialized


@pytest.mark.asyncio
async def test_uuid_lookup_and_pagination_are_stable(db):
    eligible = await _seed_profile_matrix(db)

    profile = await get_public_creator_profile(
        db, f"  {eligible.user_uuid}  ", page=2, limit=1
    )

    assert profile.public_id == eligible.user_uuid
    assert profile.courses.page == 2
    assert profile.courses.limit == 1
    assert profile.courses.total == 1
    assert profile.courses.total_pages == 1
    assert profile.courses.items == []


@pytest.mark.asyncio
@pytest.mark.parametrize("identifier", ["inactive", "pending", "hidden", "missing"])
async def test_ineligible_and_unknown_creators_return_404(db, identifier):
    await _seed_profile_matrix(db)

    with pytest.raises(HTTPException) as exc_info:
        await get_public_creator_profile(db, identifier)

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Creator not found"


@pytest.mark.asyncio
async def test_anonymous_router_response_has_only_public_fields(db):
    await _seed_profile_matrix(db)
    app = FastAPI()
    app.include_router(users_router, prefix="/api/v1/users")
    app.dependency_overrides[get_db_session] = lambda: db

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/api/v1/users/public/creators/eligible")
        hidden_response = await client.get("/api/v1/users/public/creators/hidden")

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "public_id",
        "username",
        "display_name",
        "biography",
        "profile_image",
        "courses",
    }
    assert "eligible@secret.test" not in response.text
    assert "is_superadmin" not in response.text
    assert "signup_method" not in response.text
    assert "roles" not in response.text
    assert hidden_response.status_code == 404
