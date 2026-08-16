"""Focused authorization tests for organization and course publication commands."""

from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlmodel import select

from src.db.courses.courses import (
    Course,
    CourseAccessUpdate,
    CoursePublicationUpdate,
)
from src.db.organizations import Organization, OrganizationPublicationUpdate
from src.db.resource_authors import (
    ResourceAuthor,
    ResourceAuthorshipEnum,
    ResourceAuthorshipStatusEnum,
)
from src.db.roles import Role, RoleTypeEnum
from src.db.user_organizations import UserOrganization
from src.db.users import APITokenUser, PublicUser, SuperadminAPITokenUser, User
from src.services.courses.courses import (
    update_course_access,
    update_course_publication,
)
from src.services.orgs.orgs import update_org_publication


async def _add_author(db, course, user_id, authorship, *, active=True):
    author = ResourceAuthor(
        resource_uuid=course.course_uuid,
        user_id=user_id,
        authorship=authorship,
        authorship_status=(
            ResourceAuthorshipStatusEnum.ACTIVE
            if active
            else ResourceAuthorshipStatusEnum.INACTIVE
        ),
        creation_date=str(datetime.now()),
        update_date=str(datetime.now()),
    )
    db.add(author)
    await db.commit()
    return author


async def _foreign_member(db, other_org) -> PublicUser:
    role = Role(
        id=40,
        name="Foreign member",
        org_id=other_org.id,
        role_type=RoleTypeEnum.TYPE_ORGANIZATION,
        role_uuid="role_foreign_member",
        rights={},
        creation_date=str(datetime.now()),
        update_date=str(datetime.now()),
    )
    user = User(
        id=40,
        username="foreign",
        first_name="Foreign",
        last_name="Member",
        email="foreign@test.com",
        password="hashed",
        user_uuid="user_foreign",
        creation_date=str(datetime.now()),
        update_date=str(datetime.now()),
    )
    db.add(role)
    db.add(user)
    await db.commit()
    db.add(
        UserOrganization(
            user_id=user.id,
            org_id=other_org.id,
            role_id=role.id,
            creation_date=str(datetime.now()),
            update_date=str(datetime.now()),
        )
    )
    await db.commit()
    return PublicUser(**user.model_dump())


class TestOrganizationPublicationConsent:
    @pytest.mark.asyncio
    async def test_admin_can_opt_in_and_out_immediately(
        self, db, org, admin_user
    ):
        with patch(
            "src.security.superadmin.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "src.services.orgs.cache.invalidate_org_cache"
        ) as invalidate:
            enabled = await update_org_publication(
                OrganizationPublicationUpdate(explore=True), org.id, admin_user, db
            )
            disabled = await update_org_publication(
                OrganizationPublicationUpdate(explore=False), org.id, admin_user, db
            )

        persisted = await db.get(Organization, org.id)
        assert enabled.explore is True
        assert disabled.explore is False
        assert persisted.explore is False
        assert invalidate.call_count == 2
        invalidate.assert_called_with(org.slug)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("principal_kind", ["member", "anonymous", "token"])
    async def test_non_admin_principals_cannot_change_consent(
        self,
        principal_kind,
        db,
        org,
        regular_user,
        anonymous_user,
    ):
        if principal_kind == "member":
            principal = regular_user
        elif principal_kind == "anonymous":
            principal = anonymous_user
        else:
            principal = APITokenUser(
                org_id=org.id, created_by_user_id=regular_user.id
            )

        with patch(
            "src.security.superadmin.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=False,
        ):
            with pytest.raises(HTTPException) as exc:
                await update_org_publication(
                    OrganizationPublicationUpdate(explore=True),
                    org.id,
                    principal,
                    db,
                )

        assert exc.value.status_code in (401, 403)
        assert (await db.get(Organization, org.id)).explore is not True

    @pytest.mark.asyncio
    async def test_foreign_tenant_member_cannot_change_consent(
        self, db, org, other_org
    ):
        foreign = await _foreign_member(db, other_org)
        with patch(
            "src.security.superadmin.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=False,
        ):
            with pytest.raises(HTTPException) as exc:
                await update_org_publication(
                    OrganizationPublicationUpdate(explore=True), org.id, foreign, db
                )

        assert exc.value.status_code == 403
        assert (await db.get(Organization, org.id)).explore is not True

    @pytest.mark.asyncio
    async def test_superadmin_api_token_cannot_supply_tenant_consent(
        self, db, org
    ):
        token = SuperadminAPITokenUser(created_by_user_id=1)
        with pytest.raises(HTTPException) as exc:
            await update_org_publication(
                OrganizationPublicationUpdate(explore=True), org.id, token, db
            )

        assert exc.value.status_code == 403
        assert (await db.get(Organization, org.id)).explore is not True

    @pytest.mark.asyncio
    async def test_superadmin_cannot_supply_tenant_consent(
        self, db, org, admin_user
    ):
        with patch(
            "src.security.superadmin.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=True,
        ):
            with pytest.raises(HTTPException) as exc:
                await update_org_publication(
                    OrganizationPublicationUpdate(explore=True),
                    org.id,
                    admin_user,
                    db,
                )

        assert exc.value.status_code == 403
        assert (await db.get(Organization, org.id)).explore is not True


class TestCoursePublicationCommands:
    @pytest.mark.asyncio
    async def test_org_admin_can_change_access_and_release(
        self, db, course, admin_user, mock_request
    ):
        with patch(
            "src.services.courses.courses.check_resource_access",
            new_callable=AsyncMock,
        ), patch(
            "src.services.courses.courses.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "src.services.courses.courses.dispatch_webhooks",
            new_callable=AsyncMock,
        ) as webhooks:
            access = await update_course_access(
                mock_request,
                CourseAccessUpdate(public=False),
                course.course_uuid,
                admin_user,
                db,
            )
            release = await update_course_publication(
                mock_request,
                CoursePublicationUpdate(published=False),
                course.course_uuid,
                admin_user,
                db,
            )

        assert access.public is False
        assert release.published is False
        persisted = await db.get(Course, course.id)
        assert persisted.public is False
        assert persisted.published is False
        webhooks.assert_awaited_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "authorship",
        [ResourceAuthorshipEnum.CREATOR, ResourceAuthorshipEnum.MAINTAINER],
    )
    async def test_active_creator_and_maintainer_can_publish(
        self, authorship, db, course, regular_user, mock_request
    ):
        course.published = False
        db.add(course)
        await db.commit()
        await _add_author(db, course, regular_user.id, authorship)

        with patch(
            "src.services.courses.courses.check_resource_access",
            new_callable=AsyncMock,
        ), patch(
            "src.services.courses.courses.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "src.services.courses.courses.dispatch_webhooks",
            new_callable=AsyncMock,
        ):
            result = await update_course_publication(
                mock_request,
                CoursePublicationUpdate(published=True),
                course.course_uuid,
                regular_user,
                db,
            )

        assert result.published is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "authorship,active",
        [
            (ResourceAuthorshipEnum.CONTRIBUTOR, True),
            (ResourceAuthorshipEnum.CREATOR, False),
        ],
    )
    async def test_contributor_and_inactive_creator_are_denied_without_mutation(
        self, authorship, active, db, course, regular_user, mock_request
    ):
        await _add_author(db, course, regular_user.id, authorship, active=active)

        with patch(
            "src.services.courses.courses.check_resource_access",
            new_callable=AsyncMock,
        ), patch(
            "src.services.courses.courses.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=False,
        ):
            with pytest.raises(HTTPException) as exc:
                await update_course_access(
                    mock_request,
                    CourseAccessUpdate(public=False),
                    course.course_uuid,
                    regular_user,
                    db,
                )

        assert exc.value.status_code == 403
        assert (await db.get(Course, course.id)).public is True

    @pytest.mark.asyncio
    async def test_ordinary_member_is_denied_without_mutation(
        self, db, course, regular_user, mock_request
    ):
        with patch(
            "src.services.courses.courses.check_resource_access",
            new_callable=AsyncMock,
        ), patch(
            "src.services.courses.courses.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=False,
        ):
            with pytest.raises(HTTPException) as exc:
                await update_course_publication(
                    mock_request,
                    CoursePublicationUpdate(published=False),
                    course.course_uuid,
                    regular_user,
                    db,
                )

        assert exc.value.status_code == 403
        assert (await db.get(Course, course.id)).published is True

    @pytest.mark.asyncio
    async def test_foreign_tenant_member_is_denied_without_mutation(
        self, db, course, other_org, mock_request
    ):
        foreign = await _foreign_member(db, other_org)
        with patch(
            "src.services.courses.courses.check_resource_access",
            new_callable=AsyncMock,
            side_effect=HTTPException(status_code=403, detail="foreign tenant"),
        ), patch(
            "src.services.courses.courses.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=False,
        ):
            with pytest.raises(HTTPException) as exc:
                await update_course_access(
                    mock_request,
                    CourseAccessUpdate(public=False),
                    course.course_uuid,
                    foreign,
                    db,
                )

        assert exc.value.status_code == 403
        assert (await db.get(Course, course.id)).public is True

    @pytest.mark.asyncio
    async def test_anonymous_is_denied_without_mutation(
        self, db, course, anonymous_user, mock_request
    ):
        with pytest.raises(HTTPException) as exc:
            await update_course_access(
                mock_request,
                CourseAccessUpdate(public=False),
                course.course_uuid,
                anonymous_user,
                db,
            )

        assert exc.value.status_code == 401
        assert (await db.get(Course, course.id)).public is True

    @pytest.mark.asyncio
    async def test_api_token_uses_creator_authorship(
        self, db, course, regular_user, mock_request
    ):
        await _add_author(
            db, course, regular_user.id, ResourceAuthorshipEnum.MAINTAINER
        )
        token = APITokenUser(
            org_id=course.org_id,
            created_by_user_id=regular_user.id,
            rights={"courses": {"action_update": True}},
        )

        with patch(
            "src.services.courses.courses.check_resource_access",
            new_callable=AsyncMock,
        ), patch(
            "src.services.courses.courses.is_user_superadmin",
            new_callable=AsyncMock,
            return_value=False,
        ):
            result = await update_course_access(
                mock_request,
                CourseAccessUpdate(public=False),
                course.course_uuid,
                token,
                db,
            )

        assert result.public is False

    @pytest.mark.asyncio
    async def test_api_token_without_update_right_is_denied_without_mutation(
        self, db, course, regular_user, mock_request
    ):
        await _add_author(
            db, course, regular_user.id, ResourceAuthorshipEnum.CREATOR
        )
        token = APITokenUser(
            org_id=course.org_id,
            created_by_user_id=regular_user.id,
            rights={"courses": {"action_update": False}},
        )

        with patch(
            "src.services.courses.courses.check_resource_access",
            new_callable=AsyncMock,
            side_effect=HTTPException(status_code=403, detail="token rights"),
        ):
            with pytest.raises(HTTPException) as exc:
                await update_course_access(
                    mock_request,
                    CourseAccessUpdate(public=False),
                    course.course_uuid,
                    token,
                    db,
                )

        assert exc.value.status_code == 403
        assert (await db.get(Course, course.id)).public is True

    @pytest.mark.asyncio
    async def test_superadmin_api_token_is_denied_without_mutation(
        self, db, course, mock_request
    ):
        token = SuperadminAPITokenUser(created_by_user_id=1)
        with pytest.raises(HTTPException) as exc:
            await update_course_access(
                mock_request,
                CourseAccessUpdate(public=False),
                course.course_uuid,
                token,
                db,
            )

        assert exc.value.status_code == 403
        assert (await db.get(Course, course.id)).public is True

    @pytest.mark.asyncio
    async def test_missing_course_returns_404(
        self, db, admin_user, mock_request
    ):
        with pytest.raises(HTTPException) as exc:
            await update_course_access(
                mock_request,
                CourseAccessUpdate(public=False),
                "course_missing",
                admin_user,
                db,
            )
        assert exc.value.status_code == 404
