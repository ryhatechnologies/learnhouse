"""
Tests for the superadmin surface authorization contract.

The Enterprise-Edition mode gate was removed: the superadmin implementation
(routers/admin.py, services/admin/) ships in this tree, so refusing it on 'oss'
withheld working code rather than protecting anything.

What these tests now pin down is the boundary that actually matters. Deployment
mode no longer decides access; `User.is_superadmin` does, checked against the
database on every request. That flag is set deliberately by an operator and is
never granted by signup, so it is the real control.

The cases below exist because each one is a way the surface could be opened by
accident:
  - a non-superadmin must be refused even though the mode check is gone
  - an anonymous caller must get 401, not 403, so the surface is not an
    authentication oracle
  - an org-scoped API token must never pass, whoever minted it
  - a superadmin API token must stop working the moment its creator is demoted,
    with no separate revocation step
"""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from src.db.users import (
    AnonymousUser,
    APITokenUser,
    PublicUser,
    SuperadminAPITokenUser,
)
from src.security.superadmin import (
    ensure_ee_superadmin_surface,
    require_superadmin,
)


def _mode(value):
    return patch("src.core.deployment_mode.get_deployment_mode", return_value=value)


def _superadmin_user():
    return PublicUser(
        id=90,
        username="sadmin",
        first_name="Super",
        last_name="Admin",
        email="sadmin90@test.com",
        user_uuid="user_sadmin90",
    )


class TestEnsureEESuperadminSurface:
    @pytest.mark.parametrize("mode", ["oss", "saas", "ee"])
    def test_no_mode_is_refused(self, mode):
        """
        The mode check is gone in every mode, including 'oss'.

        Kept as a function rather than deleted so its ~dozen call sites have one
        place to reintroduce a policy check later.
        """
        with _mode(mode):
            assert ensure_ee_superadmin_surface() is None


class TestRequireSuperadmin:
    async def test_superadmin_is_allowed_in_oss(self, db):
        """The case that previously 403'd purely because of deployment mode."""
        user = _superadmin_user()
        with _mode("oss"), patch(
            "src.security.superadmin.is_user_superadmin",
            new=AsyncMock(return_value=True),
        ):
            result = await require_superadmin(current_user=user, db_session=db)
        assert result is user

    @pytest.mark.parametrize("mode", ["oss", "saas", "ee"])
    async def test_non_superadmin_is_refused_in_every_mode(self, db, mode):
        """
        The load-bearing assertion. With the mode gate removed, `is_superadmin`
        is the only thing standing between an ordinary account and the admin
        surface — so a regression that stopped consulting it would be severe and
        this is what catches it.
        """
        with _mode(mode), patch(
            "src.security.superadmin.is_user_superadmin",
            new=AsyncMock(return_value=False),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await require_superadmin(
                    current_user=_superadmin_user(), db_session=db
                )
        assert exc_info.value.status_code == 403

    async def test_flag_is_read_from_the_database(self, db):
        """
        Authorization must consult the database, not trust the request principal.
        A cached or client-supplied flag would be forgeable.
        """
        checker = AsyncMock(return_value=True)
        with _mode("oss"), patch(
            "src.security.superadmin.is_user_superadmin", new=checker
        ):
            await require_superadmin(current_user=_superadmin_user(), db_session=db)
        checker.assert_awaited()

    @pytest.mark.parametrize("mode", ["oss", "saas", "ee"])
    async def test_anonymous_gets_401_not_403(self, db, mode):
        """
        401 rather than 403 in every mode: a 403 to an unauthenticated caller
        would confirm the surface exists before they have identified themselves.
        """
        with _mode(mode):
            with pytest.raises(HTTPException) as exc_info:
                await require_superadmin(
                    current_user=AnonymousUser(), db_session=db
                )
        assert exc_info.value.status_code == 401

    async def test_org_scoped_api_token_is_never_superadmin(self, db):
        """
        An org API token is issued by an org admin, who must not be able to mint
        themselves platform-wide access.
        """
        token_user = APITokenUser(
            id=11,
            user_uuid="user_token11",
            username="org_token",
            org_id=1,
            rights={},
            token_name="org-token",
            created_by_user_id=90,
        )
        with _mode("oss"), patch(
            "src.security.superadmin.is_user_superadmin",
            new=AsyncMock(return_value=True),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await require_superadmin(current_user=token_user, db_session=db)
        assert exc_info.value.status_code == 403

    async def test_superadmin_token_dies_with_its_creator(self, db):
        """
        Demoting a user must invalidate their superadmin tokens immediately,
        without a separate revocation step — otherwise a removed administrator
        keeps access through a token nobody remembers.
        """
        token_user = SuperadminAPITokenUser(
            id=12,
            user_uuid="user_satoken12",
            username="sa_token",
            token_name="sa-token",
            created_by_user_id=90,
        )
        with _mode("oss"), patch(
            "src.security.superadmin.is_user_superadmin",
            new=AsyncMock(return_value=False),
        ):
            with pytest.raises(HTTPException) as exc_info:
                await require_superadmin(current_user=token_user, db_session=db)
        assert exc_info.value.status_code == 403
