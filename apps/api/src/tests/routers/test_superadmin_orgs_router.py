"""Tests for src/routers/superadmin_orgs.py.

These routes are deliberately CROSS-TENANT: listing every organization is the
point, so unlike the rest of the API they carry no org_id filter. That makes
`require_superadmin` the entire authorization boundary, and the first test class
below is therefore the load-bearing one — if it regresses, any authenticated
user can enumerate and modify every tenant on the platform.

The remaining classes check the response contract, because these endpoints exist
to back an EXISTING frontend (apps/web/app/admin/(dashboard)/organizations/*)
that was already reading specific field names. A shape mismatch would leave the
console rendering blanks rather than failing loudly.
"""

from datetime import datetime
import json

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlmodel import select

from src.core.events.database import get_db_session
from src.db.courses.courses import Course
from src.db.organization_config import OrganizationConfig
from src.db.organizations import Organization
from src.db.user_organizations import UserOrganization
from src.db.users import APITokenUser, AnonymousUser, SuperadminAPITokenUser, User
from src.routers.superadmin_orgs import router as superadmin_router
from src.security.superadmin import _get_current_user_lazy, require_superadmin


def _now() -> str:
    return str(datetime(2026, 8, 15, 12, 0, 0))


@pytest.fixture
async def app(db, admin_user):
    """App with the superadmin dependency SATISFIED.

    Overriding require_superadmin here is what lets the contract tests run. The
    authorization tests below deliberately do NOT use this fixture — they build
    their own app so the real dependency is exercised.
    """
    application = FastAPI()
    application.include_router(superadmin_router, prefix="/api/v1/superadmin")
    application.dependency_overrides[get_db_session] = lambda: db
    application.dependency_overrides[require_superadmin] = lambda: admin_user
    yield application
    application.dependency_overrides.clear()


@pytest.fixture
async def client(app):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


class TestSuperadminAuthorizationIsEnforced:
    """The only thing standing between an ordinary account and every tenant."""

    async def test_every_route_carries_the_superadmin_dependency(self):
        """
        Asserted structurally, over the whole router, rather than by calling each
        endpoint. A route added to this file later inherits the router-level
        dependency; this test fails if someone mounts one that does not, which is
        how an open cross-tenant endpoint would otherwise ship unnoticed.
        """
        # FastAPI's Depends exposes the callable as `.dependency`, not `.call`.
        names = {
            getattr(d.dependency, "__name__", "")
            for d in superadmin_router.dependencies
        }
        assert "require_superadmin" in names, (
            "the router-level superadmin dependency is missing — every route in "
            "this file is cross-tenant and would be open"
        )

    async def test_request_is_refused_when_the_dependency_rejects(self, db):
        """
        End-to-end proof that the dependency actually gates the request rather
        than merely being declared. Simulates a non-superadmin by letting the
        real dependency raise.
        """
        application = FastAPI()
        application.include_router(superadmin_router, prefix="/api/v1/superadmin")
        application.dependency_overrides[get_db_session] = lambda: db

        def _deny():
            raise HTTPException(status_code=403, detail="Superadmin access required")

        application.dependency_overrides[require_superadmin] = _deny

        async with AsyncClient(
            transport=ASGITransport(app=application), base_url="http://test"
        ) as c:
            for path in (
                "/api/v1/superadmin/organizations",
                "/api/v1/superadmin/organizations/1",
                "/api/v1/superadmin/organizations/1/users",
                "/api/v1/superadmin/organizations/1/courses",
                "/api/v1/superadmin/organizations/1/usage",
                "/api/v1/superadmin/organizations/1/settings",
                "/api/v1/superadmin/organizations/1/admin_toggles",
            ):
                response = await c.get(path)
                assert response.status_code == 403, path

        application.dependency_overrides.clear()


class TestListOrganizations:
    async def test_lists_every_tenant_with_counts(
        self, client, db, org, other_org, course
    ):
        response = await client.get("/api/v1/superadmin/organizations")
        assert response.status_code == 200
        body = response.json()

        # Cross-tenant by design: both organizations must appear.
        slugs = {item["slug"] for item in body["items"]}
        assert org.slug in slugs
        assert other_org.slug in slugs
        assert body["total"] >= 2

        # The console renders a course count per row.
        row = next(i for i in body["items"] if i["slug"] == org.slug)
        assert row["course_count"] >= 1

    async def test_response_carries_the_fields_the_console_reads(
        self, client, org
    ):
        response = await client.get("/api/v1/superadmin/organizations")
        row = next(
            i for i in response.json()["items"] if i["slug"] == org.slug
        )
        # These names are read directly by the existing frontend; a rename here
        # renders blanks rather than an error.
        for field in (
            "id",
            "org_uuid",
            "name",
            "slug",
            "email",
            "creation_date",
            "user_count",
            "course_count",
            "explore",
        ):
            assert field in row, field

    async def test_search_filters_by_name(self, client, org, other_org):
        response = await client.get(
            f"/api/v1/superadmin/organizations?search={org.name[:4]}"
        )
        assert response.status_code == 200
        assert all(
            org.name[:4].lower() in i["name"].lower()
            for i in response.json()["items"]
        )

    async def test_oversized_search_term_does_not_error(self, client):
        # Bounded server-side; a long term must not 500 or hang.
        response = await client.get(
            "/api/v1/superadmin/organizations?search=" + "x" * 5000
        )
        assert response.status_code == 200

    async def test_pagination_bounds_are_enforced(self, client):
        assert (
            await client.get("/api/v1/superadmin/organizations?limit=500")
        ).status_code == 422
        assert (
            await client.get("/api/v1/superadmin/organizations?page=0")
        ).status_code == 422


class TestCreateOrganization:
    async def test_creates_a_tenant(self, client, db):
        response = await client.post(
            "/api/v1/superadmin/organizations",
            json={
                "name": "Acme Careers",
                "slug": "acme-careers",
                "email": "ops@acme.test",
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["slug"] == "acme-careers"
        assert body["org_uuid"].startswith("org_")

        persisted = (
            await db.execute(
                select(Organization).where(Organization.slug == "acme-careers")
            )
        ).scalars().first()
        assert persisted is not None

    async def test_duplicate_slug_is_409_not_500(self, client, org):
        """A taken slug is a conflict, not a malformed request or a crash."""
        response = await client.post(
            "/api/v1/superadmin/organizations",
            json={"name": "Dup", "slug": org.slug, "email": "dup@test.test"},
        )
        assert response.status_code == 409

    async def test_slug_is_normalised_to_lowercase(self, client):
        response = await client.post(
            "/api/v1/superadmin/organizations",
            json={"name": "Mixed", "slug": "MiXeD-Case", "email": "m@test.test"},
        )
        assert response.status_code == 200
        # Slugs appear in URLs and are matched exactly elsewhere, so casing must
        # not create two organizations that look identical to a human.
        assert response.json()["slug"] == "mixed-case"

    async def test_blank_name_is_rejected(self, client):
        response = await client.post(
            "/api/v1/superadmin/organizations",
            json={"name": "", "slug": "blank", "email": "b@test.test"},
        )
        assert response.status_code == 422


class TestOrganizationDetail:
    async def test_reads_one_organization(self, client, org):
        response = await client.get(f"/api/v1/superadmin/organizations/{org.id}")
        assert response.status_code == 200
        assert response.json()["slug"] == org.slug
        assert response.json()["explore"] is bool(org.explore)

    async def test_unknown_org_is_404_not_500(self, client):
        response = await client.get("/api/v1/superadmin/organizations/999999")
        assert response.status_code == 404

    async def test_usage_counts_are_live(self, client, db, org, course):
        response = await client.get(
            f"/api/v1/superadmin/organizations/{org.id}/usage"
        )
        assert response.status_code == 200
        body = response.json()
        # Counted from the tables, so adding a course changes the figure.
        assert body["courses"] >= 1
        assert set(body) == {"users", "courses", "admins"}


class TestOrganizationUsers:
    async def test_lists_members_with_their_role(
        self, client, db, org, regular_user
    ):
        # The conftest fixtures already place regular_user in `org` with the
        # "User" role (id 4). No extra membership is added here: inserting a
        # second row for the same (user, org) would test a state the application
        # never produces.
        response = await client.get(
            f"/api/v1/superadmin/organizations/{org.id}/users"
        )
        assert response.status_code == 200
        row = next(
            i for i in response.json()["items"] if i["id"] == regular_user.id
        )
        # Role is what scopes an instructor's rights, so the console must see it,
        # and it must be resolved to a name rather than a bare id.
        assert row["role_id"] == 4
        assert row["role_name"] == "User"

    async def test_only_returns_members_of_the_requested_org(
        self, client, db, org, other_org, regular_user, admin_user
    ):
        """
        Cross-tenant reads are allowed here, but they must still be SCOPED to the
        organization asked for — a superadmin viewing org A should not be shown
        org B's members mixed in.

        Uses a user that belongs ONLY to other_org. The conftest admin_user and
        regular_user are both members of `org` already, so neither can prove
        scoping: an earlier version of this test asserted admin_user was absent
        from org's member list and failed for that reason, not because of a leak.
        """
        outsider = User(
            id=970,
            username="outsider",
            first_name="Out",
            last_name="Sider",
            email="outsider970@test.com",
            user_uuid="user_outsider970",
            password="x",
            creation_date=_now(),
            update_date=_now(),
        )
        db.add(outsider)
        await db.commit()
        db.add(
            UserOrganization(
                user_id=970,
                org_id=other_org.id,
                role_id=1,
                creation_date=_now(),
                update_date=_now(),
            )
        )
        await db.commit()

        response = await client.get(
            f"/api/v1/superadmin/organizations/{org.id}/users"
        )
        ids = {i["id"] for i in response.json()["items"]}
        assert regular_user.id in ids
        assert 970 not in ids, "org B's member leaked into org A's member list"

        # And the converse: asking for org B returns the outsider.
        other = await client.get(
            f"/api/v1/superadmin/organizations/{other_org.id}/users"
        )
        assert 970 in {i["id"] for i in other.json()["items"]}

    async def test_unknown_org_is_404(self, client):
        response = await client.get(
            "/api/v1/superadmin/organizations/999999/users"
        )
        assert response.status_code == 404


class TestOrganizationCourses:
    async def test_lists_only_that_orgs_courses(
        self, client, db, org, other_org, course
    ):
        db.add(
            Course(
                name="Other org course",
                description="",
                # open_to_contributors is NOT NULL; the conftest course fixture
                # sets it too. Omitting it fails on insert rather than at import.
                open_to_contributors=False,
                org_id=other_org.id,
                course_uuid="course_other_1",
                public=True,
                published=False,
                creation_date=_now(),
                update_date=_now(),
            )
        )
        await db.commit()

        response = await client.get(
            f"/api/v1/superadmin/organizations/{org.id}/courses"
        )
        assert response.status_code == 200
        uuids = {i["course_uuid"] for i in response.json()["items"]}
        assert course.course_uuid in uuids
        assert "course_other_1" not in uuids


class TestEmergencyMarketplaceControls:
    async def test_non_superadmin_principals_cannot_invoke_actions(
        self, db, org, course, anonymous_user, regular_user, admin_user
    ):
        org.explore = True
        course.public = True
        course.published = True
        db.add(org)
        db.add(course)
        await db.commit()

        application = FastAPI()
        application.include_router(superadmin_router, prefix="/api/v1/superadmin")
        application.dependency_overrides[get_db_session] = lambda: db
        principals = [
            (anonymous_user, 401),
            (regular_user, 403),
            (admin_user, 403),
            (APITokenUser(org_id=org.id, created_by_user_id=admin_user.id), 403),
        ]
        paths_and_payloads = [
            (
                f"/api/v1/superadmin/organizations/{org.id}/marketplace/emergency-delist",
                {"explore": False, "reason": "Safety incident"},
            ),
            (
                f"/api/v1/superadmin/organizations/{org.id}/courses/{course.id}/emergency-delist",
                {"public": False, "reason": "Safety incident"},
            ),
        ]

        async with AsyncClient(
            transport=ASGITransport(app=application), base_url="http://test"
        ) as denied_client:
            for principal, expected_status in principals:
                application.dependency_overrides[_get_current_user_lazy] = (
                    lambda principal=principal: principal
                )
                for path, payload in paths_and_payloads:
                    response = await denied_client.post(path, json=payload)
                    assert response.status_code == expected_status, (
                        type(principal).__name__,
                        path,
                        response.text,
                    )

        await db.refresh(org)
        await db.refresh(course)
        assert org.explore is True
        assert course.public is True
        assert course.published is True
        application.dependency_overrides.clear()

    async def test_superadmin_delists_org_and_cannot_forge_opt_in(
        self, client, db, org, caplog
    ):
        org.explore = True
        db.add(org)
        await db.commit()

        with caplog.at_level("WARNING", logger="src.routers.superadmin_orgs"):
            response = await client.post(
                f"/api/v1/superadmin/organizations/{org.id}/marketplace/emergency-delist",
                json={"explore": False, "reason": "  Legal takedown request  "},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["explore"] is False
        assert body["reason"] == "Legal takedown request"
        assert body["audit_channel"] == "structured_application_log"
        assert body["operation_id"].startswith("marketplace_")
        assert "organization_emergency_delisted" in caplog.text
        assert "Legal takedown request" in caplog.text

        await db.refresh(org)
        assert org.explore is False

        forged = await client.post(
            f"/api/v1/superadmin/organizations/{org.id}/marketplace/emergency-delist",
            json={"explore": True, "reason": "Forge consent"},
        )
        assert forged.status_code == 422
        await db.refresh(org)
        assert org.explore is False

    async def test_superadmin_delists_course_from_public_visibility_only(
        self, client, db, org, course, caplog
    ):
        course.public = True
        course.published = True
        db.add(course)
        await db.commit()

        with caplog.at_level("WARNING", logger="src.routers.superadmin_orgs"):
            response = await client.post(
                f"/api/v1/superadmin/organizations/{org.id}/courses/{course.id}/emergency-delist",
                json={"public": False, "reason": "Marketplace safety review"},
            )
        assert response.status_code == 200
        body = response.json()
        assert body["public"] is False
        assert body["published"] is True
        assert body["audit_channel"] == "structured_application_log"

        log_record = next(
            record
            for record in caplog.records
            if "course_emergency_delisted" in record.getMessage()
        )
        event = json.loads(
            log_record.getMessage().removeprefix("marketplace_emergency_action ")
        )
        assert event["action"] == "course_emergency_delisted"
        assert event["reason"] == "Marketplace safety review"
        assert event["target_id"] == course.id
        assert event["target_uuid"] == course.course_uuid
        assert event["previous_state"] == {"public": True, "published": True}
        assert event["resulting_state"] == {"public": False, "published": True}

        await db.refresh(course)
        assert course.public is False
        assert course.published is True, "publication is tenant-managed and preserved"
        publicly_visible = (
            await db.execute(
                select(Course).where(
                    Course.id == course.id,
                    Course.public.is_(True),
                    Course.published.is_(True),
                )
            )
        ).scalars().first()
        assert publicly_visible is None

        forged = await client.post(
            f"/api/v1/superadmin/organizations/{org.id}/courses/{course.id}/emergency-delist",
            json={"public": True, "reason": "Forge publication"},
        )
        assert forged.status_code == 422
        await db.refresh(course)
        assert course.public is False
        assert course.published is True

    async def test_structured_log_identifies_superadmin_api_token(
        self, app, client, db, org, caplog
    ):
        org.explore = True
        db.add(org)
        await db.commit()
        token = SuperadminAPITokenUser(
            id=81,
            user_uuid="satoken_emergency_81",
            token_name="Incident response token",
            created_by_user_id=1,
        )
        app.dependency_overrides[require_superadmin] = lambda: token

        with caplog.at_level("WARNING", logger="src.routers.superadmin_orgs"):
            response = await client.post(
                f"/api/v1/superadmin/organizations/{org.id}/marketplace/emergency-delist",
                json={"explore": False, "reason": "Token-attributed incident"},
            )
        assert response.status_code == 200
        record = next(
            record
            for record in caplog.records
            if "organization_emergency_delisted" in record.getMessage()
        )
        event = json.loads(
            record.getMessage().removeprefix("marketplace_emergency_action ")
        )
        assert event["actor_type"] == "SuperadminAPITokenUser"
        assert event["actor_user_id"] == 1
        assert event["actor_credential"] == {
            "id": 81,
            "uuid": "satoken_emergency_81",
            "name": "Incident response token",
        }

    @pytest.mark.parametrize(
        ("path_suffix", "payload"),
        [
            ("marketplace/emergency-delist", {"explore": False, "reason": "   "}),
            (
                "courses/1/emergency-delist",
                {"public": False, "reason": "\n\t"},
            ),
        ],
    )
    async def test_blank_reasons_are_rejected(
        self, client, org, path_suffix, payload
    ):
        response = await client.post(
            f"/api/v1/superadmin/organizations/{org.id}/{path_suffix}",
            json=payload,
        )
        assert response.status_code == 422

    async def test_reason_length_is_bounded(self, client, org):
        response = await client.post(
            f"/api/v1/superadmin/organizations/{org.id}/marketplace/emergency-delist",
            json={"explore": False, "reason": "x" * 501},
        )
        assert response.status_code == 422

    async def test_unknown_resources_are_404(self, client, org):
        missing_org = await client.post(
            "/api/v1/superadmin/organizations/999999/marketplace/emergency-delist",
            json={"explore": False, "reason": "Missing organization"},
        )
        assert missing_org.status_code == 404

        missing_course = await client.post(
            f"/api/v1/superadmin/organizations/{org.id}/courses/999999/emergency-delist",
            json={"public": False, "reason": "Missing course"},
        )
        assert missing_course.status_code == 404

    async def test_foreign_org_scope_cannot_alter_course(
        self, client, db, other_org, course
    ):
        course.public = True
        db.add(course)
        await db.commit()

        response = await client.post(
            f"/api/v1/superadmin/organizations/{other_org.id}/courses/{course.id}/emergency-delist",
            json={"public": False, "reason": "Wrong tenant target"},
        )
        assert response.status_code == 404
        await db.refresh(course)
        assert course.public is True


class TestOrganizationSettingsAndToggles:
    async def test_missing_config_returns_empty_not_404(self, client, org):
        """
        An org that has never been configured is normal, not an error: defaults
        apply until an admin changes something.
        """
        response = await client.get(
            f"/api/v1/superadmin/organizations/{org.id}/settings"
        )
        assert response.status_code == 200
        assert response.json() == {"config": {}}

    async def test_toggles_default_to_enabled_when_unconfigured(
        self, client, org
    ):
        """
        The console reads `disabled`, the inverse of the stored `enabled`. An
        unconfigured org must NOT appear to have every feature switched off —
        that would misrepresent a fresh tenant as fully disabled.
        """
        response = await client.get(
            f"/api/v1/superadmin/organizations/{org.id}/admin_toggles"
        )
        assert response.status_code == 200
        body = response.json()
        assert body["analytics"]["disabled"] is False
        assert body["members"]["signup_mode"] == "open"
        assert body["ai"]["copilot_enabled"] is True

    async def test_toggles_reflect_a_disabled_feature(self, client, db, org):
        db.add(
            OrganizationConfig(
                org_id=org.id,
                config={"features": {"podcasts": {"enabled": False}}},
                creation_date=_now(),
                update_date=_now(),
            )
        )
        await db.commit()

        response = await client.get(
            f"/api/v1/superadmin/organizations/{org.id}/admin_toggles"
        )
        body = response.json()
        assert body["podcasts"]["disabled"] is True
        # Unrelated features stay enabled.
        assert body["boards"]["disabled"] is False

    async def test_toggles_returns_every_key_the_console_renders(
        self, client, org
    ):
        response = await client.get(
            f"/api/v1/superadmin/organizations/{org.id}/admin_toggles"
        )
        body = response.json()
        for key in (
            "ai",
            "analytics",
            "api",
            "boards",
            "collaboration",
            "folders",
            "communities",
            "members",
            "payments",
            "playgrounds",
            "podcasts",
        ):
            assert key in body, key


class TestAssignOrgAdmin:
    async def test_promotes_an_existing_member_to_admin(
        self, client, db, org, regular_user
    ):
        db.add(
            UserOrganization(
                user_id=regular_user.id,
                org_id=org.id,
                role_id=3,
                creation_date=_now(),
                update_date=_now(),
            )
        )
        await db.commit()

        response = await client.put(
            f"/api/v1/superadmin/organizations/{org.id}/admin",
            json={"user_id": regular_user.id},
        )
        assert response.status_code == 200
        assert response.json()["role_id"] == 1

        membership = (
            await db.execute(
                select(UserOrganization).where(
                    UserOrganization.org_id == org.id,
                    UserOrganization.user_id == regular_user.id,
                )
            )
        ).scalars().first()
        assert membership is not None
        assert membership.role_id == 1

    async def test_adds_a_non_member_as_admin(
        self, client, db, org, regular_user
    ):
        """
        Handing a new tenant to its first administrator: the user is not yet a
        member, so promotion has to create the membership rather than 404.
        """
        response = await client.put(
            f"/api/v1/superadmin/organizations/{org.id}/admin",
            json={"user_id": regular_user.id},
        )
        assert response.status_code == 200

        membership = (
            await db.execute(
                select(UserOrganization).where(
                    UserOrganization.org_id == org.id,
                    UserOrganization.user_id == regular_user.id,
                )
            )
        ).scalars().first()
        assert membership is not None
        assert membership.role_id == 1

    async def test_does_not_duplicate_the_membership_row(
        self, client, db, org, regular_user
    ):
        """Repeating the call must update, not insert a second membership."""
        for _ in range(2):
            response = await client.put(
                f"/api/v1/superadmin/organizations/{org.id}/admin",
                json={"user_id": regular_user.id},
            )
            assert response.status_code == 200

        rows = (
            await db.execute(
                select(UserOrganization).where(
                    UserOrganization.org_id == org.id,
                    UserOrganization.user_id == regular_user.id,
                )
            )
        ).scalars().all()
        assert len(rows) == 1

    async def test_unknown_user_is_404(self, client, org):
        response = await client.put(
            f"/api/v1/superadmin/organizations/{org.id}/admin",
            json={"user_id": 999999},
        )
        assert response.status_code == 404

    async def test_unknown_org_is_404(self, client, regular_user):
        response = await client.put(
            "/api/v1/superadmin/organizations/999999/admin",
            json={"user_id": regular_user.id},
        )
        assert response.status_code == 404
