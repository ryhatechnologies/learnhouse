"""Cross-tenant and serialization tests for the public course catalog."""

from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.core.events.database import get_db_session
from src.db.courses.courses import Course
from src.db.organizations import Organization
from src.db.resource_authors import (
    ResourceAuthor,
    ResourceAuthorshipEnum,
    ResourceAuthorshipStatusEnum,
)
from src.db.users import AnonymousUser, User
from src.routers.explore import router as explore_router
from src.services.courses.courses import get_course


NOW = str(datetime.now())


@pytest.fixture
def catalog_app(db):
    application = FastAPI()
    application.include_router(explore_router, prefix="/api/v1/explore")
    application.dependency_overrides[get_db_session] = lambda: db
    yield application
    application.dependency_overrides.clear()


@pytest.fixture
async def catalog_client(catalog_app):
    async with AsyncClient(
        transport=ASGITransport(app=catalog_app), base_url="http://test"
    ) as client:
        yield client


async def _organization(db, identifier: int, slug: str, explore: bool):
    org = Organization(
        id=identifier,
        name=f"Catalog {slug}",
        description=f"Description {slug}",
        about=f"About {slug}",
        socials={"website": "https://example.test"},
        links={"docs": "https://example.test/docs"},
        scripts={"tracking": "secret-script"},
        previews={"private_config": "must-not-leak"},
        email=f"{slug}@secret.test",
        slug=slug,
        org_uuid=f"org_{slug}",
        explore=explore,
        creation_date=NOW,
        update_date=NOW,
    )
    db.add(org)
    await db.commit()
    return org


async def _course(
    db,
    identifier: int,
    org: Organization,
    slug: str,
    *,
    public: bool,
    published: bool,
):
    course = Course(
        id=identifier,
        name=f"batch-{slug}",
        description=f"Description {slug}",
        about=f"About {slug}",
        learnings=f"Learn {slug}",
        tags=f"tag-{slug}",
        public=public,
        published=published,
        open_to_contributors=True,
        org_id=org.id,
        course_uuid=f"course_{slug}",
        seo={"internal": "seo-config"},
        extra_metadata={"private": "course-secret"},
        creation_date=NOW,
        update_date=NOW,
    )
    db.add(course)
    await db.commit()
    return course


@pytest.fixture
async def visibility_matrix(db):
    visible_org = await _organization(db, 10, "visible", True)
    hidden_org = await _organization(db, 11, "hidden", False)
    visible = await _course(
        db, 10, visible_org, "visible", public=True, published=True
    )
    draft = await _course(
        db, 11, visible_org, "draft", public=True, published=False
    )
    private = await _course(
        db, 12, visible_org, "private", public=False, published=True
    )
    opted_out = await _course(
        db, 13, hidden_org, "opted-out", public=True, published=True
    )
    return {
        "visible_org": visible_org,
        "hidden_org": hidden_org,
        "visible": visible,
        "draft": draft,
        "private": private,
        "opted_out": opted_out,
    }


async def _author(
    db,
    identifier: int,
    course: Course,
    status: ResourceAuthorshipStatusEnum,
):
    user = User(
        id=100 + identifier,
        username=f"author-{status.value.lower()}",
        first_name=status.value.title(),
        last_name="Author",
        email=f"{status.value.lower()}@secret.test",
        avatar_image=f"/{status.value.lower()}.png",
        bio=f"{status.value.title()} biography",
        details={"internal_role": "owner"},
        profile={"private_profile": True},
        extra_metadata={"signup_answer": "secret"},
        password="secret-hash",
        user_uuid=f"user_{status.value.lower()}",
        signup_method="password",
        is_superadmin=True,
        creation_date=NOW,
        update_date=NOW,
    )
    db.add(user)
    await db.commit()
    authorship = ResourceAuthor(
        id=100 + identifier,
        resource_uuid=course.course_uuid,
        user_id=user.id,
        authorship=ResourceAuthorshipEnum.CREATOR,
        authorship_status=status,
        creation_date=NOW,
        update_date=NOW,
    )
    db.add(authorship)
    await db.commit()


class TestPublicCatalogVisibility:
    async def test_list_and_search_apply_all_three_visibility_gates(
        self, catalog_client, visibility_matrix
    ):
        listing = await catalog_client.get("/api/v1/explore/courses")
        search = await catalog_client.get(
            "/api/v1/explore/courses",
            params={"search": "batch-"},
        )

        assert listing.status_code == 200
        assert search.status_code == 200
        assert [item["course_uuid"] for item in listing.json()["items"]] == [
            visibility_matrix["visible"].course_uuid
        ]
        assert [item["course_uuid"] for item in search.json()["items"]] == [
            visibility_matrix["visible"].course_uuid
        ]

    async def test_hidden_direct_resources_are_indistinguishable_from_missing(
        self, catalog_client, visibility_matrix
    ):
        for key in ("draft", "private", "opted_out"):
            response = await catalog_client.get(
                f"/api/v1/explore/courses/{visibility_matrix[key].course_uuid}"
            )
            assert response.status_code == 404

        hidden_org = visibility_matrix["hidden_org"]
        profile = await catalog_client.get(
            f"/api/v1/explore/organizations/{hidden_org.slug}"
        )
        org_courses = await catalog_client.get(
            f"/api/v1/explore/organizations/{hidden_org.org_uuid}/courses"
        )
        assert profile.status_code == 404
        assert org_courses.status_code == 404

    async def test_opt_out_does_not_disable_existing_direct_public_course_access(
        self, mock_request, db, visibility_matrix
    ):
        course = visibility_matrix["opted_out"]
        with patch(
            "src.services.courses.courses.check_resource_access",
            new_callable=AsyncMock,
        ):
            direct = await get_course(mock_request, course.course_uuid, AnonymousUser(), db)

        assert direct.course_uuid == course.course_uuid

    async def test_per_org_courses_reapply_course_gates(
        self, catalog_client, visibility_matrix
    ):
        org = visibility_matrix["visible_org"]
        response = await catalog_client.get(
            f"/api/v1/explore/organizations/{org.org_uuid}/courses"
        )

        assert response.status_code == 200
        assert [item["course_uuid"] for item in response.json()["items"]] == [
            visibility_matrix["visible"].course_uuid
        ]

    async def test_search_treats_like_metacharacters_as_literals(
        self, catalog_client, db, visibility_matrix
    ):
        special = await _course(
            db,
            14,
            visibility_matrix["visible_org"],
            r"literal%_\\course",
            public=True,
            published=True,
        )

        for query in ("%", "_", "\\"):
            response = await catalog_client.get(
                "/api/v1/explore/courses",
                params={"search": query},
            )
            assert response.status_code == 200
            assert [item["course_uuid"] for item in response.json()["items"]] == [
                special.course_uuid
            ]


class TestPublicCatalogSerialization:
    async def test_detail_returns_only_active_authors_and_allowlisted_fields(
        self, catalog_client, db, visibility_matrix
    ):
        course = visibility_matrix["visible"]
        await _author(db, 1, course, ResourceAuthorshipStatusEnum.ACTIVE)
        await _author(db, 2, course, ResourceAuthorshipStatusEnum.PENDING)
        await _author(db, 3, course, ResourceAuthorshipStatusEnum.INACTIVE)

        response = await catalog_client.get(
            f"/api/v1/explore/courses/{course.course_uuid}"
        )

        assert response.status_code == 200
        body = response.json()
        assert [author["username"] for author in body["authors"]] == [
            "author-active"
        ]
        assert set(body) == {
            "course_uuid",
            "name",
            "description",
            "about",
            "learnings",
            "tags",
            "thumbnail_type",
            "thumbnail_image",
            "thumbnail_video",
            "organization",
            "authors",
        }
        assert set(body["organization"]) == {
            "name",
            "slug",
            "org_uuid",
            "description",
            "about",
            "socials",
            "links",
            "logo_image",
            "thumbnail_image",
            "label",
        }
        assert not set(body["authors"][0]) & {
            "id",
            "user_uuid",
            "email",
            "details",
            "profile",
            "extra_metadata",
            "email_verified",
            "signup_method",
            "is_superadmin",
            "authorship",
            "authorship_status",
            "role",
        }
        serialized = response.text
        for secret in (
            "secret-script",
            "must-not-leak",
            "course-secret",
            "signup_answer",
            "@secret.test",
            "internal_role",
        ):
            assert secret not in serialized
