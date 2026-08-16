"""Router coverage for the anonymous explore API."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlmodel import select

from src.core.events.database import get_db_session
from src.db.organizations import Organization
from src.routers.explore import router as explore_router


@pytest.fixture
def explore_app(db):
    application = FastAPI()
    application.include_router(explore_router, prefix="/api/v1/explore")
    application.dependency_overrides[get_db_session] = lambda: db
    yield application
    application.dependency_overrides.clear()


@pytest.fixture
async def explore_client(explore_app):
    async with AsyncClient(
        transport=ASGITransport(app=explore_app), base_url="http://test"
    ) as client:
        yield client


async def _opt_in(db, org):
    row = (
        await db.execute(select(Organization).where(Organization.id == org.id))
    ).scalars().one()
    row.explore = True
    db.add(row)
    await db.commit()


class TestExploreRouter:
    async def test_anonymous_course_list_uses_page_envelope(
        self, explore_client, db, org, course
    ):
        await _opt_in(db, org)

        response = await explore_client.get("/api/v1/explore/courses")

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"items", "total", "page", "limit"}
        assert body["total"] == 1
        assert body["page"] == 1
        assert body["limit"] == 20
        course_uuid = body["items"][0]["course_uuid"]
        assert course_uuid == course.course_uuid

        detail = await explore_client.get(
            f"/api/v1/explore/courses/{course_uuid}"
        )
        assert detail.status_code == 200
        assert detail.json()["course_uuid"] == course_uuid

    async def test_organization_endpoints_use_page_and_profile_dtos(
        self, explore_client, db, org
    ):
        await _opt_in(db, org)

        listing = await explore_client.get("/api/v1/explore/organizations")
        profile = await explore_client.get(
            f"/api/v1/explore/organizations/{org.slug}"
        )

        assert listing.status_code == 200
        assert listing.json()["total"] == 1
        assert profile.status_code == 200
        expected_keys = {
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
        assert set(listing.json()["items"][0]) == expected_keys
        profile_body = profile.json()
        assert set(profile_body) == expected_keys
        assert profile_body["slug"] == org.slug
        org_uuid = profile_body["org_uuid"]
        assert org_uuid == org.org_uuid

        courses = await explore_client.get(
            f"/api/v1/explore/organizations/{org_uuid}/courses"
        )
        assert courses.status_code == 200
        assert courses.json()["items"] == []

    async def test_compatibility_organization_search_precedes_dynamic_routes(
        self, explore_client, db, org
    ):
        await _opt_in(db, org)

        query_response = await explore_client.get(
            "/api/v1/explore/organizations/search",
            params={"query": "Test Org"},
        )
        search_response = await explore_client.get(
            "/api/v1/explore/organizations/search",
            params={"search": "Test Org"},
        )

        assert query_response.status_code == 200
        assert search_response.status_code == 200
        assert query_response.json()["items"][0]["org_uuid"] == org.org_uuid
        assert search_response.json()["items"][0]["org_uuid"] == org.org_uuid

    @pytest.mark.parametrize(
        ("path", "params"),
        [
            ("/api/v1/explore/courses", {"page": 0}),
            ("/api/v1/explore/courses", {"limit": 51}),
            ("/api/v1/explore/courses", {"search": ""}),
            ("/api/v1/explore/organizations", {"page": 10_001}),
            ("/api/v1/explore/organizations", {"label": "x" * 101}),
            ("/api/v1/explore/organizations/search", {}),
        ],
    )
    async def test_query_parameters_are_bounded(self, explore_client, path, params):
        response = await explore_client.get(path, params=params)
        assert response.status_code == 422

    def test_routes_are_registered_on_real_application_openapi(self):
        from app import app as application

        paths = application.openapi()["paths"]
        expected = {
            "/api/v1/explore/courses",
            "/api/v1/explore/courses/{course_uuid}",
            "/api/v1/explore/organizations",
            "/api/v1/explore/organizations/search",
            "/api/v1/explore/organizations/{org_uuid}/courses",
            "/api/v1/explore/organizations/{org_slug}",
        }
        assert expected <= paths.keys()
