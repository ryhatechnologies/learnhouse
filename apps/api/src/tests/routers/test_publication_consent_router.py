"""Router contracts for explicit organization/course publication commands."""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from src.core.events.database import get_db_session
from src.db.courses.courses import CourseRead
from src.db.organizations import OrganizationRead
from src.db.users import APITokenUser
from src.routers.courses.courses import router as courses_router
from src.routers.orgs.orgs import router as orgs_router
from src.security.auth import get_authenticated_user, get_current_user
from src.security.features_utils.dependencies import require_courses_feature, require_org_admin


def _course_read(**overrides) -> CourseRead:
    data = {
        "id": 1,
        "name": "Course",
        "description": "Description",
        "public": False,
        "published": False,
        "open_to_contributors": False,
        "org_id": 1,
        "course_uuid": "course_test",
        "creation_date": "2026-01-01",
        "update_date": "2026-01-01",
        "authors": [],
    }
    data.update(overrides)
    return CourseRead(**data)


def _org_read(**overrides) -> OrganizationRead:
    data = {
        "id": 1,
        "name": "Organization",
        "slug": "test-org",
        "email": "admin@test.org",
        "org_uuid": "org_test",
        "explore": False,
        "creation_date": "2026-01-01",
        "update_date": "2026-01-01",
    }
    data.update(overrides)
    return OrganizationRead(**data)


@pytest.fixture
def app(db, admin_user):
    application = FastAPI()
    application.include_router(orgs_router, prefix="/api/v1/orgs")
    application.include_router(courses_router, prefix="/api/v1/courses")
    application.dependency_overrides[get_db_session] = lambda: db
    application.dependency_overrides[get_current_user] = lambda: admin_user
    application.dependency_overrides[get_authenticated_user] = lambda: admin_user
    application.dependency_overrides[require_courses_feature] = lambda: True
    application.dependency_overrides[require_org_admin] = lambda: True
    yield application
    application.dependency_overrides.clear()


@pytest.fixture
async def client(app):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http_client:
        yield http_client


class TestOrganizationPublicationRoute:
    async def test_updates_explicit_discovery_consent(self, client):
        with patch(
            "src.routers.orgs.orgs.update_org_publication",
            new_callable=AsyncMock,
            return_value=_org_read(explore=True),
        ) as service:
            response = await client.put(
                "/api/v1/orgs/1/publication", json={"explore": True}
            )

        assert response.status_code == 200
        assert response.json()["explore"] is True
        assert service.await_args.args[0].explore is True

    async def test_requires_authentication(self, app):
        async def unauthenticated():
            raise HTTPException(status_code=401, detail="Authentication required")

        app.dependency_overrides[get_authenticated_user] = unauthenticated
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as http_client:
            response = await http_client.put(
                "/api/v1/orgs/1/publication", json={"explore": True}
            )

        assert response.status_code == 401

    async def test_rejects_extra_fields(self, client):
        response = await client.put(
            "/api/v1/orgs/1/publication",
            json={"explore": True, "name": "bypass"},
        )
        assert response.status_code == 422

    async def test_generic_update_rejects_explore(self, client):
        response = await client.put(
            "/api/v1/orgs/1", json={"explore": True}
        )
        assert response.status_code == 422


class TestCoursePublicationRoutes:
    async def test_updates_anonymous_access(self, client):
        with patch(
            "src.routers.courses.courses.update_course_access",
            new_callable=AsyncMock,
            return_value=_course_read(public=True),
        ) as service:
            response = await client.put(
                "/api/v1/courses/course_test/access", json={"public": True}
            )

        assert response.status_code == 200
        assert response.json()["public"] is True
        assert service.await_args.args[1].public is True

    async def test_updates_release_state(self, client):
        with patch(
            "src.routers.courses.courses.update_course_publication",
            new_callable=AsyncMock,
            return_value=_course_read(published=True),
        ) as service:
            response = await client.put(
                "/api/v1/courses/course_test/publication",
                json={"published": True},
            )

        assert response.status_code == 200
        assert response.json()["published"] is True
        assert service.await_args.args[1].published is True

    async def test_api_token_principal_is_forwarded(self, app):
        token = APITokenUser(
            org_id=1,
            created_by_user_id=1,
            rights={"courses": {"action_update": True}},
        )
        app.dependency_overrides[get_authenticated_user] = lambda: token
        with patch(
            "src.routers.courses.courses.update_course_access",
            new_callable=AsyncMock,
            return_value=_course_read(public=True),
        ) as service:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as http_client:
                response = await http_client.put(
                    "/api/v1/courses/course_test/access", json={"public": True}
                )

        assert response.status_code == 200
        assert service.await_args.args[3] is token

    async def test_requires_authentication(self, app):
        async def unauthenticated():
            raise HTTPException(status_code=401, detail="Authentication required")

        app.dependency_overrides[get_authenticated_user] = unauthenticated
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as http_client:
            response = await http_client.put(
                "/api/v1/courses/course_test/publication",
                json={"published": True},
            )

        assert response.status_code == 401

    @pytest.mark.parametrize("endpoint", ["access", "publication"])
    async def test_dedicated_commands_reject_mixed_payloads(
        self, endpoint, client
    ):
        response = await client.put(
            f"/api/v1/courses/course_test/{endpoint}",
            json={"public": True, "published": True},
        )
        assert response.status_code == 422

    @pytest.mark.parametrize("field", ["public", "published"])
    async def test_generic_update_rejects_publication_fields(
        self, field, client
    ):
        response = await client.put(
            "/api/v1/courses/course_test", json={field: True}
        )
        assert response.status_code == 422

    async def test_create_course_defaults_private_when_omitted(self, client):
        captured = {}

        async def fake_create(request, org_id, course, *args, **kwargs):
            captured["public"] = course.public
            return _course_read(public=course.public)

        with patch("src.routers.courses.courses.create_course", new=fake_create):
            response = await client.post(
                "/api/v1/courses/?org_id=1",
                data={
                    "name": "Secure default",
                    "description": "Description",
                    "about": "About",
                },
            )

        assert response.status_code == 200
        assert captured["public"] is False
