"""
Cross-tenant isolation tests across the nine org-scoped surfaces.

This suite asks one question of every surface: can a principal whose only
membership is in org A reach, mutate or influence data owned by org B?

Two shapes of org scoping exist in this codebase and they fail differently, so
the tests are written to tell them apart:

1. **Resource-derived** — the service loads the row, reads ``row.org_id`` and
   authorizes the caller against *that*. Cross-tenant callers get 403 (or 404
   where the lookup is itself org-filtered). Reviews moderation, usergroups and
   the commerce loaders work this way.
2. **Caller-supplied** — ``org_id`` arrives as an argument. These are only safe
   because a membership check runs against the supplied value. Where that check
   is missing the function is not an isolation boundary at all, and a test that
   calls it directly and passes proves nothing about isolation. Those are marked
   and asserted at the layer that actually enforces (router guard / RBAC helper).

Tests named ``..._is_currently_permitted`` pin **present** behaviour that is not
isolation-enforcing. They are documentation with a tripwire: if someone later
adds a check, the test fails and the reader is pointed at the decision rather
than left guessing. They are not endorsements.

Superadmins bypass every check in here (``is_org_member``, ``is_org_admin``,
``require_org_role_permission``, ``authorization_verify_based_on_org_admin_status``,
``check_resource_access``), so every negative fixture below is deliberately a
non-superadmin.
"""

import fnmatch
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from src.db.courses.courses import Course, CourseUpdate
from src.db.organization_config import OrganizationConfig
from src.db.organizations import Organization, OrganizationUpdate
from src.db.reviews.reviews import (
    CourseReview,
    CourseReviewCreate,
    CourseReviewStatusEnum,
    CourseReviewUpdate,
    ReviewVote,
)
from src.db.trail_runs import TrailRun
from src.db.trails import Trail
from src.db.usergroup_user import UserGroupUser
from src.db.usergroups import UserGroup
from src.db.user_organizations import UserOrganization
from src.db.users import APITokenUser, AnonymousUser, PublicUser, User


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

_NOW = str(datetime.now())


async def _mk_user(
    db, *, uid: int, username: str, is_superadmin: bool = False
) -> User:
    u = User(
        id=uid,
        username=username,
        first_name="First",
        last_name="Last",
        email=f"{username}@test.com",
        password="x",
        user_uuid=f"user_{username}",
        is_superadmin=is_superadmin,
        creation_date=_NOW,
        update_date=_NOW,
    )
    db.add(u)
    await db.commit()
    await db.refresh(u)
    return u


def _public(u: User) -> PublicUser:
    return PublicUser(
        id=u.id,
        username=u.username,
        first_name=u.first_name,
        last_name=u.last_name,
        email=u.email,
        user_uuid=u.user_uuid,
        is_superadmin=u.is_superadmin,
    )


async def _attach(db, *, user_id: int, org_id: int, role_id: int) -> None:
    db.add(
        UserOrganization(
            user_id=user_id,
            org_id=org_id,
            role_id=role_id,
            creation_date=_NOW,
            update_date=_NOW,
        )
    )
    await db.commit()


async def _mk_course(
    db,
    *,
    cid: int,
    org_id: int,
    uuid: str,
    public: bool = False,
    published: bool = True,
) -> Course:
    c = Course(
        id=cid,
        name=f"Course {cid}",
        description="x",
        public=public,
        published=published,
        open_to_contributors=False,
        org_id=org_id,
        course_uuid=uuid,
        creation_date=_NOW,
        update_date=_NOW,
    )
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return c


async def _mk_review(
    db,
    *,
    rid: int,
    org_id: int,
    course_id: int,
    user_id: int,
    uuid: str,
    status: CourseReviewStatusEnum = CourseReviewStatusEnum.VISIBLE,
) -> CourseReview:
    r = CourseReview(
        id=rid,
        rating=5,
        body="Solid course",
        org_id=org_id,
        course_id=course_id,
        user_id=user_id,
        review_uuid=uuid,
        status=status,
        creation_date=_NOW,
        update_date=_NOW,
    )
    db.add(r)
    await db.commit()
    await db.refresh(r)
    return r


async def _mk_usergroup(db, *, gid: int, org_id: int, uuid: str) -> UserGroup:
    g = UserGroup(
        id=gid,
        name=f"Group {gid}",
        description="x",
        org_id=org_id,
        usergroup_uuid=uuid,
        creation_date=_NOW,
        update_date=_NOW,
    )
    db.add(g)
    await db.commit()
    await db.refresh(g)
    return g


async def _mk_org_config(db, *, cid: int, org_id: int, plan: str = "free") -> OrganizationConfig:
    """A v1-shaped config, which is the shape the feature-toggle path mutates."""
    cfg = OrganizationConfig(
        id=cid,
        org_id=org_id,
        config={
            "config_version": "1.4",
            "general": {"color": "#000", "watermark": False},
            "features": {"payments": {"enabled": False}},
            "cloud": {"plan": plan},
            "landing": {},
        },
        creation_date=_NOW,
        update_date=_NOW,
    )
    db.add(cfg)
    await db.commit()
    await db.refresh(cfg)
    return cfg


def _request_with(*, path_params: dict | None = None, query: str = "") -> Request:
    """A real Starlette Request carrying path/query params.

    The API-token boundary net reads both, so a Mock would not exercise it.
    """
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "query_string": query.encode(),
            "path_params": path_params or {},
        }
    )


# Two orgs, each with its own admin and its own plain member. The A-side admin
# is the attacker in most tests below: privileged, but only in A.
@pytest.fixture
async def tenants(db, org, other_org, admin_role, user_role):
    a_admin = await _mk_user(db, uid=101, username="a_admin")
    a_member = await _mk_user(db, uid=102, username="a_member")
    b_admin = await _mk_user(db, uid=103, username="b_admin")
    b_member = await _mk_user(db, uid=104, username="b_member")
    superadmin = await _mk_user(db, uid=105, username="root", is_superadmin=True)

    await _attach(db, user_id=a_admin.id, org_id=org.id, role_id=admin_role.id)
    await _attach(db, user_id=a_member.id, org_id=org.id, role_id=user_role.id)
    await _attach(db, user_id=b_admin.id, org_id=other_org.id, role_id=admin_role.id)
    await _attach(db, user_id=b_member.id, org_id=other_org.id, role_id=user_role.id)

    return SimpleNamespace(
        org_a=org,
        org_b=other_org,
        a_admin=_public(a_admin),
        a_member=_public(a_member),
        b_admin=_public(b_admin),
        b_member=_public(b_member),
        superadmin=_public(superadmin),
    )


# ---------------------------------------------------------------------------
# 1. Reviews
# ---------------------------------------------------------------------------

class TestReviewsCrossTenant:
    """Reviews derive org from the loaded row, so the boundary is per-function.

    ``_get_review_or_404`` looks a review up by uuid with no org predicate. That
    is safe wherever the caller is then checked against ``review.org_id``, and it
    is the whole exposure wherever they are not.
    """

    @pytest.fixture
    async def review_in_b(self, db, tenants):
        course = await _mk_course(
            db,
            cid=310,
            org_id=tenants.org_b.id,
            uuid="course_b_reviews",
            public=True,
            published=True,
        )
        review = await _mk_review(
            db,
            rid=310,
            org_id=tenants.org_b.id,
            course_id=course.id,
            user_id=tenants.b_member.id,
            uuid="review_b",
        )
        return review

    async def test_foreign_admin_cannot_moderate(self, db, mock_request, tenants, review_in_b):
        from src.services.reviews.reviews import moderate_review

        with pytest.raises(HTTPException) as exc:
            await moderate_review(
                mock_request,
                review_in_b.review_uuid,
                CourseReviewStatusEnum.REMOVED,
                tenants.a_admin,
                db,
            )
        assert exc.value.status_code == 403
        assert "moderate" in str(exc.value.detail)

        await db.refresh(review_in_b)
        assert review_in_b.status == CourseReviewStatusEnum.VISIBLE, (
            "a foreign admin's rejected moderation must not have taken effect"
        )

    async def test_own_org_admin_can_moderate(self, db, mock_request, tenants, review_in_b):
        """Positive control: the 403 above is about tenancy, not a broken path."""
        from src.services.reviews.reviews import moderate_review

        result = await moderate_review(
            mock_request,
            review_in_b.review_uuid,
            CourseReviewStatusEnum.REMOVED,
            tenants.b_admin,
            db,
        )
        assert result.status == CourseReviewStatusEnum.REMOVED

    async def test_foreign_admin_cannot_delete(self, db, mock_request, tenants, review_in_b):
        from src.services.reviews.reviews import delete_review

        with pytest.raises(HTTPException) as exc:
            await delete_review(mock_request, review_in_b.review_uuid, tenants.a_admin, db)
        assert exc.value.status_code == 403

    async def test_foreign_member_cannot_report(self, db, mock_request, tenants, review_in_b):
        from src.services.reviews.reviews import report_review

        with pytest.raises(HTTPException) as exc:
            await report_review(mock_request, review_in_b.review_uuid, tenants.a_member, db)
        assert exc.value.status_code == 403

    async def test_foreign_admin_gets_no_staff_visibility(self, db, mock_request, tenants):
        """Moderated rows are staff-only, and staff is org-scoped.

        A foreign admin is treated as an ordinary reader, so a hidden review
        stays hidden rather than being disclosed by their elevated role in A.
        """
        from src.services.reviews.reviews import list_reviews_for_course

        course = await _mk_course(
            db, cid=311, org_id=tenants.org_b.id, uuid="course_b_hidden"
        )
        await _mk_review(
            db,
            rid=311,
            org_id=tenants.org_b.id,
            course_id=course.id,
            user_id=tenants.b_member.id,
            uuid="review_b_removed",
            status=CourseReviewStatusEnum.REMOVED,
        )

        with pytest.raises(HTTPException) as exc:
            await list_reviews_for_course(
                mock_request, course.course_uuid, tenants.a_admin, db
            )
        assert exc.value.status_code == 404

        native = await list_reviews_for_course(
            mock_request, course.course_uuid, tenants.b_admin, db
        )
        assert native.total == 1, "the owning org's admin must still see it"

    async def test_org_token_cannot_use_creator_admin_rights_outside_token_org(
        self, db, mock_request, tenants
    ):
        """A token stays bound to its org even if its creator admins another org."""
        from src.services.reviews.reviews import list_reviews_for_course

        course = await _mk_course(
            db,
            cid=313,
            org_id=tenants.org_b.id,
            uuid="course_b_hidden_from_a_token",
            public=False,
            published=False,
        )
        await _mk_review(
            db,
            rid=313,
            org_id=tenants.org_b.id,
            course_id=course.id,
            user_id=tenants.b_member.id,
            uuid="review_b_hidden_from_a_token",
        )
        token_bound_to_a = APITokenUser(
            id=313,
            org_id=tenants.org_a.id,
            created_by_user_id=tenants.b_admin.id,
        )

        with pytest.raises(HTTPException) as exc:
            await list_reviews_for_course(
                mock_request, course.course_uuid, token_bound_to_a, db
            )
        assert exc.value.status_code == 404
        assert exc.value.detail == "Course not found"

    async def test_org_token_cannot_mutate_reviews_outside_token_org(
        self, db, mock_request, tenants, review_in_b
    ):
        """UUID-only review routes enforce the token's org before user rights."""
        from src.db.resource_authors import (
            ResourceAuthor,
            ResourceAuthorshipEnum,
            ResourceAuthorshipStatusEnum,
        )
        from src.services.reviews.reviews import (
            delete_review,
            moderate_review,
            report_review,
            respond_to_review,
            update_review,
        )

        # Both users legitimately belong to A and B, so their A-bound tokens are
        # plausible and their underlying B user rights would otherwise authorize.
        await _attach(db, user_id=tenants.b_member.id, org_id=tenants.org_a.id, role_id=4)
        await _attach(db, user_id=tenants.b_admin.id, org_id=tenants.org_a.id, role_id=1)
        course_uuid = (
            await db.execute(
                Course.__table__.select().where(Course.id == review_in_b.course_id)
            )
        ).first().course_uuid
        db.add(
            ResourceAuthor(
                resource_uuid=course_uuid,
                user_id=tenants.b_admin.id,
                authorship=ResourceAuthorshipEnum.CREATOR,
                authorship_status=ResourceAuthorshipStatusEnum.ACTIVE,
                creation_date=_NOW,
                update_date=_NOW,
            )
        )
        await db.commit()

        author_token = APITokenUser(
            id=314,
            org_id=tenants.org_a.id,
            created_by_user_id=tenants.b_member.id,
        )
        admin_token = APITokenUser(
            id=315,
            org_id=tenants.org_a.id,
            created_by_user_id=tenants.b_admin.id,
        )
        operations = (
            lambda: update_review(
                mock_request,
                review_in_b.review_uuid,
                CourseReviewUpdate(rating=1),
                author_token,
                db,
            ),
            lambda: delete_review(
                mock_request, review_in_b.review_uuid, author_token, db
            ),
            lambda: report_review(
                mock_request, review_in_b.review_uuid, author_token, db
            ),
            lambda: respond_to_review(
                mock_request,
                review_in_b.review_uuid,
                "Cross-org token response",
                admin_token,
                db,
            ),
            lambda: moderate_review(
                mock_request,
                review_in_b.review_uuid,
                CourseReviewStatusEnum.REMOVED,
                admin_token,
                db,
            ),
        )

        for operation in operations:
            with pytest.raises(HTTPException) as exc:
                await operation()
            assert exc.value.status_code == 404
            assert exc.value.detail == "Review not found"

        await db.refresh(review_in_b)
        assert review_in_b.rating == 5
        assert review_in_b.status == CourseReviewStatusEnum.VISIBLE
        assert review_in_b.creator_response is None

    async def test_org_token_cannot_create_review_outside_token_org(
        self, db, mock_request, tenants, review_in_b
    ):
        """Enrollment in B does not let an A-bound token write into B."""
        from src.services.reviews.reviews import create_review

        await _attach(db, user_id=tenants.b_member.id, org_id=tenants.org_a.id, role_id=4)
        trail = Trail(
            id=314,
            org_id=tenants.org_b.id,
            user_id=tenants.b_member.id,
            trail_uuid="trail_b_member_review_scope",
            creation_date=_NOW,
            update_date=_NOW,
        )
        db.add(trail)
        await db.commit()
        db.add(
            TrailRun(
                id=314,
                trail_id=trail.id,
                course_id=review_in_b.course_id,
                org_id=tenants.org_b.id,
                user_id=tenants.b_member.id,
                creation_date=_NOW,
                update_date=_NOW,
            )
        )
        await db.commit()
        token_bound_to_a = APITokenUser(
            id=316,
            org_id=tenants.org_a.id,
            created_by_user_id=tenants.b_member.id,
        )

        with pytest.raises(HTTPException) as exc:
            await create_review(
                mock_request,
                (
                    await db.execute(
                        Course.__table__.select().where(
                            Course.id == review_in_b.course_id
                        )
                    )
                ).first().course_uuid,
                CourseReviewCreate(rating=4, body="Token crossed orgs"),
                token_bound_to_a,
                db,
            )
        assert exc.value.status_code == 404
        assert exc.value.detail == "Course not found"

        reviews = (
            await db.execute(
                CourseReview.__table__.select().where(
                    CourseReview.course_id == review_in_b.course_id
                )
            )
        ).all()
        assert len(reviews) == 1

    async def test_helpful_vote_across_tenants_is_currently_permitted(
        self, db, mock_request, tenants, review_in_b
    ):
        """Helpful voting is intentionally platform-global on public reviews.

        ``ReviewVote`` has no ``org_id`` because authenticated marketplace users
        may vote across organizations. Visibility, not membership, is the gate:
        hidden courses and moderated reviews return 404 (covered below).
        """
        from src.services.reviews.reviews import toggle_helpful_vote

        result = await toggle_helpful_vote(
            mock_request, review_in_b.review_uuid, tenants.a_member, db
        )

        assert result == {"voted_helpful": True, "helpful_count": 1}
        vote = (
            await db.execute(
                ReviewVote.__table__.select().where(
                    ReviewVote.review_id == review_in_b.id
                )
            )
        ).first()
        assert vote is not None, (
            "platform-global voting should persist a foreign-org user's vote"
        )

    async def test_global_helpful_vote_cannot_reveal_hidden_review(
        self, db, mock_request, tenants
    ):
        """A review UUID on hidden course content is indistinguishable from missing."""
        course = await _mk_course(
            db,
            cid=312,
            org_id=tenants.org_b.id,
            uuid="course_b_hidden_vote",
            public=False,
            published=True,
        )
        review = await _mk_review(
            db,
            rid=312,
            org_id=tenants.org_b.id,
            course_id=course.id,
            user_id=tenants.b_member.id,
            uuid="review_b_hidden_vote",
        )

        from src.services.reviews.reviews import toggle_helpful_vote

        with pytest.raises(HTTPException) as exc:
            await toggle_helpful_vote(
                mock_request, review.review_uuid, tenants.a_member, db
            )
        assert exc.value.status_code == 404
        assert exc.value.detail == "Review not found"

        vote = (
            await db.execute(
                ReviewVote.__table__.select().where(ReviewVote.review_id == review.id)
            )
        ).first()
        assert vote is None
        await db.refresh(review)
        assert review.helpful_count == 0

    async def test_rating_summary_is_public_across_tenants(
        self, db, mock_request, tenants, review_in_b
    ):
        """Public summaries are cross-tenant only for public, published courses.

        Aggregates for a public, published course are readable by anyone.
        Intentional (public course pages render it anonymously) and it exposes
        only counts. Hidden courses use a generic 404 instead.
        """
        from src.services.reviews.reviews import get_rating_summary

        course_uuid = (
            await db.execute(
                Course.__table__.select().where(Course.id == review_in_b.course_id)
            )
        ).first().course_uuid

        summary = await get_rating_summary(
            mock_request, course_uuid, AnonymousUser(), db
        )
        assert summary.total_reviews == 1


# ---------------------------------------------------------------------------
# 2. Audit
# ---------------------------------------------------------------------------

class TestAuditCrossTenant:
    """All audit authorization lives in the router; the dossier builders take
    ``org_id`` on trust and check nothing.

    So the tests target the router guards. Calling ``build_user_dossier``
    directly and getting data back is not a finding — it is the documented
    contract — but it does mean the guards are the only thing standing between a
    tenant and another tenant's full learning record, which is why each is
    covered separately.
    """

    async def test_membership_guard_rejects_foreign_org(self, db, tenants):
        from src.routers.analytics import _verify_org_membership

        with pytest.raises(HTTPException) as exc:
            await _verify_org_membership(tenants.a_admin.id, tenants.org_b.id, db)
        assert exc.value.status_code == 403
        assert "Not a member" in exc.value.detail

    async def test_admin_guard_rejects_member_of_target_org(self, db, tenants):
        """Membership alone is not enough — the audit surface is admin-only."""
        from src.routers.analytics import _verify_org_admin

        with pytest.raises(HTTPException) as exc:
            await _verify_org_admin(tenants.b_member.id, tenants.org_b.id, db)
        assert exc.value.status_code == 403

    async def test_require_admin_rejects_anonymous_with_401(self, db, tenants):
        from src.routers.audit import _require_admin

        with pytest.raises(HTTPException) as exc:
            await _require_admin(AnonymousUser(), tenants.org_b.id, db)
        assert exc.value.status_code == 401

    async def test_require_admin_allows_native_admin(self, db, tenants):
        from src.routers.audit import _require_admin

        assert await _require_admin(tenants.b_admin, tenants.org_b.id, db) == tenants.b_admin.id

    async def test_target_outside_org_is_404_not_a_dossier(self, db, tenants):
        """A legitimate admin still cannot pull a user who is not their member.

        404 rather than 403 here is deliberate: it does not confirm the id exists
        in some other tenant.
        """
        from src.routers.audit import _verify_target_in_org

        with pytest.raises(HTTPException) as exc:
            await _verify_target_in_org(tenants.a_member.id, tenants.org_b.id, db)
        assert exc.value.status_code == 404
        assert "not a member" in exc.value.detail.lower()

    async def test_superadmin_target_bypasses_membership_check(self, db, tenants):
        """PINS CURRENT BEHAVIOUR: the bypass is on the *target*, not the caller.

        ``_verify_target_in_org`` returns early when the target is a superadmin,
        so any org's admin may dossier a superadmin who has no membership in
        their org. Reads a platform operator's activity from an unrelated tenant.
        """
        from src.routers.audit import _verify_target_in_org

        await _verify_target_in_org(tenants.superadmin.id, tenants.org_b.id, db)

    async def test_dossier_builder_itself_enforces_nothing(self, db, tenants):
        """Guard-rail test: proves the builder is not a boundary.

        Documented so nobody moves these queries behind a new endpoint and
        assumes they self-scope.
        """
        from src.services.audit.dossier import build_users_summary

        rows = await build_users_summary(db, [tenants.b_member.id], tenants.org_b.id)
        assert isinstance(rows, list)


# ---------------------------------------------------------------------------
# 3. Courses
# ---------------------------------------------------------------------------

class TestCoursesCrossTenant:
    """Single-course paths resolve the course by uuid and delegate to
    ``check_resource_access``, which derives the org from the course itself."""

    @pytest.fixture
    async def course_in_b(self, db, tenants):
        return await _mk_course(
            db,
            cid=320,
            org_id=tenants.org_b.id,
            uuid="course_b_private",
            public=False,
            published=False,
        )

    async def test_foreign_admin_cannot_read_private_course(
        self, db, mock_request, tenants, course_in_b
    ):
        from src.services.courses.courses import get_course

        with pytest.raises(HTTPException) as exc:
            await get_course(mock_request, course_in_b.course_uuid, tenants.a_admin, db)
        assert exc.value.status_code == 403

    async def test_foreign_admin_cannot_update_course(
        self, db, mock_request, tenants, course_in_b
    ):
        from src.services.courses.courses import update_course

        with pytest.raises(HTTPException) as exc:
            await update_course(
                mock_request,
                CourseUpdate(name="Seized"),
                course_in_b.course_uuid,
                tenants.a_admin,
                db,
            )
        assert exc.value.status_code == 403

        await db.refresh(course_in_b)
        assert course_in_b.name != "Seized", "the rejected update must not have landed"

    async def test_foreign_admin_cannot_delete_course(
        self, db, mock_request, tenants, course_in_b
    ):
        from src.services.courses.courses import delete_course

        with pytest.raises(HTTPException) as exc:
            await delete_course(mock_request, course_in_b.course_uuid, tenants.a_admin, db)
        assert exc.value.status_code == 403

    async def test_listing_another_org_hides_unpublished(self, db, mock_request, tenants):
        """``get_courses_orgslug`` takes a caller-supplied slug and runs **no**
        membership check. Isolation is purely query-shaped, so what the shape
        does and does not admit is the actual contract worth pinning."""
        from src.services.courses.courses import get_courses_orgslug

        await _mk_course(
            db,
            cid=321,
            org_id=tenants.org_b.id,
            uuid="course_b_draft",
            public=False,
            published=False,
        )

        rows = await get_courses_orgslug(
            mock_request, tenants.a_member, tenants.org_b.slug, db
        )
        assert [c.course_uuid for c in rows] == [], (
            "an unpublished course must not leak to a non-member of the org"
        )

    async def test_listing_another_org_requires_local_admin_for_drafts(
        self, db, mock_request, tenants
    ):
        """``include_unpublished`` is gated on admin rights *in the target org*,
        so A's admin cannot flip the flag to read B's drafts."""
        from src.services.courses.courses import get_courses_orgslug

        await _mk_course(
            db,
            cid=322,
            org_id=tenants.org_b.id,
            uuid="course_b_draft2",
            public=False,
            published=False,
        )

        rows = await get_courses_orgslug(
            mock_request,
            tenants.a_admin,
            tenants.org_b.slug,
            db,
            include_unpublished=True,
        )
        assert [c.course_uuid for c in rows] == []

    async def test_published_non_public_course_is_currently_cross_org_listable(
        self, db, mock_request, tenants
    ):
        """PINS CURRENT BEHAVIOUR: "published but not public" is visible to any
        authenticated user of any org.

        The authenticated branch ORs in ``published AND not in any usergroup``,
        with no org predicate on that clause. So a signed-in member of A listing
        B's slug receives B's published courses even when ``public=False``.
        Restricting a course to an org therefore requires a usergroup link, not
        just ``public=False`` — worth knowing before treating the flag as a
        tenancy control.
        """
        from src.services.courses.courses import get_courses_orgslug

        await _mk_course(
            db,
            cid=323,
            org_id=tenants.org_b.id,
            uuid="course_b_members_only",
            public=False,
            published=True,
        )

        rows = await get_courses_orgslug(
            mock_request, tenants.a_member, tenants.org_b.slug, db
        )
        assert "course_b_members_only" in [c.course_uuid for c in rows]

    async def test_unknown_slug_returns_empty_not_an_error(self, db, mock_request, tenants):
        """No existence oracle: an unknown org is indistinguishable from empty."""
        from src.services.courses.courses import get_courses_orgslug

        assert await get_courses_orgslug(mock_request, tenants.a_member, "no-such-org", db) == []


# ---------------------------------------------------------------------------
# 4. Members / user profiles
# ---------------------------------------------------------------------------

class TestOrgUsersCrossTenant:
    async def test_foreign_admin_cannot_list_members(self, db, mock_request, tenants):
        from src.services.orgs.users import get_organization_users

        with pytest.raises(HTTPException) as exc:
            await get_organization_users(
                mock_request, tenants.org_b.id, db, tenants.a_admin
            )
        assert exc.value.status_code == 403
        assert "member of this organization" in exc.value.detail

    async def test_plain_member_cannot_list_members(self, db, mock_request, tenants):
        """Member lists are admin-only even inside your own org."""
        from src.services.orgs.users import get_organization_users

        with pytest.raises(HTTPException) as exc:
            await get_organization_users(
                mock_request, tenants.org_b.id, db, tenants.b_member
            )
        assert exc.value.status_code == 403
        assert "administrators and maintainers" in exc.value.detail

    async def test_anonymous_gets_401(self, db, mock_request, tenants):
        from src.services.orgs.users import get_organization_users

        with pytest.raises(HTTPException) as exc:
            await get_organization_users(
                mock_request, tenants.org_b.id, db, AnonymousUser()
            )
        assert exc.value.status_code == 401

    async def test_native_admin_can_list_members(self, db, mock_request, tenants):
        """Positive control, and it confirms the list is org-scoped: B's admin
        sees B's two members and neither of A's."""
        from src.services.orgs.users import get_organization_users

        result = await get_organization_users(
            mock_request, tenants.org_b.id, db, tenants.b_admin
        )
        usernames = {row.user.username for row in result["items"]}
        assert usernames == {"b_admin", "b_member"}

    async def test_profile_lookup_is_cross_org_but_pii_free(
        self, db, mock_request, tenants
    ):
        """PINS CURRENT BEHAVIOUR: ``read_user_by_uuid`` has no authz at all.

        It accepts ``current_user`` and never uses it, so any caller can resolve
        any user in any org. The containment is the projection, not a gate:
        ``UserReadPublic`` omits email, ``signup_method``, ``is_superadmin`` and
        ``extra_metadata``. This test guards that containment — if the return
        type is ever widened to ``UserRead``, cross-org PII disclosure follows
        and this fails.
        """
        from src.services.users.users import read_user_by_uuid

        result = await read_user_by_uuid(
            mock_request, db, tenants.a_member, "user_b_member"
        )

        assert result.username == "b_member"
        for leaky in ("email", "signup_method", "is_superadmin", "extra_metadata"):
            assert not hasattr(result, leaky), (
                f"{leaky} must not be exposed on a cross-org profile read"
            )

    async def test_missing_user_is_generic_404(self, db, mock_request, tenants):
        from src.services.users.users import read_user_by_uuid

        with pytest.raises(HTTPException) as exc:
            await read_user_by_uuid(mock_request, db, tenants.a_member, "user_ghost")
        assert exc.value.status_code == 404
        assert exc.value.detail == "Resource not found"


# ---------------------------------------------------------------------------
# 5. Usergroups
# ---------------------------------------------------------------------------

class TestUsergroupsCrossTenant:
    @pytest.fixture
    async def group_in_b(self, db, tenants):
        return await _mk_usergroup(
            db, gid=330, org_id=tenants.org_b.id, uuid="usergroup_b"
        )

    async def test_foreign_admin_cannot_read_group(self, db, mock_request, tenants, group_in_b):
        from src.services.users.usergroups import read_usergroup_by_id

        with pytest.raises(HTTPException) as exc:
            await read_usergroup_by_id(mock_request, db, tenants.a_admin, group_in_b.id)
        assert exc.value.status_code == 403

    async def test_native_admin_can_read_group(self, db, mock_request, tenants, group_in_b):
        from src.services.users.usergroups import read_usergroup_by_id

        result = await read_usergroup_by_id(mock_request, db, tenants.b_admin, group_in_b.id)
        assert result.id == group_in_b.id

    async def test_foreign_user_cannot_list_groups(self, db, mock_request, tenants, group_in_b):
        from src.services.users.usergroups import read_usergroups_by_org_id

        with pytest.raises(HTTPException) as exc:
            await read_usergroups_by_org_id(
                mock_request, db, tenants.a_admin, tenants.org_b.id
            )
        assert exc.value.status_code == 403
        assert "not a member" in exc.value.detail.lower()

    async def test_foreign_member_cannot_be_added_to_group(
        self, db, mock_request, tenants, group_in_b
    ):
        """Cross-org membership grafting is prevented, but **silently**.

        ``add_users_to_usergroup`` skips a user who is not a member of the
        group's org, logs, and still returns success. So the assertion that
        matters is the absence of the link row — a status-code assertion would
        pass even if the row were written.
        """
        from src.services.users.usergroups import add_users_to_usergroup

        result = await add_users_to_usergroup(
            mock_request, db, tenants.b_admin, group_in_b.id, str(tenants.a_member.id)
        )
        assert result == "Users added to UserGroup successfully"

        link = (
            await db.execute(
                UserGroupUser.__table__.select().where(
                    UserGroupUser.usergroup_id == group_in_b.id,
                    UserGroupUser.user_id == tenants.a_member.id,
                )
            )
        ).first()
        assert link is None, (
            "a user whose membership is in another org must not be linked"
        )

    async def test_native_member_is_added(self, db, mock_request, tenants, group_in_b):
        """Positive control: the skip above is about tenancy, not a broken path."""
        from src.services.users.usergroups import add_users_to_usergroup

        await add_users_to_usergroup(
            mock_request, db, tenants.b_admin, group_in_b.id, str(tenants.b_member.id)
        )

        link = (
            await db.execute(
                UserGroupUser.__table__.select().where(
                    UserGroupUser.usergroup_id == group_in_b.id,
                    UserGroupUser.user_id == tenants.b_member.id,
                )
            )
        ).first()
        assert link is not None
        assert link.org_id == tenants.org_b.id, (
            "the link row's org must come from the group, never from caller input"
        )

    async def test_link_row_org_is_group_derived(self, db, mock_request, tenants, group_in_b):
        from src.services.users.usergroups import get_users_linked_to_usergroup

        with pytest.raises(HTTPException) as exc:
            await get_users_linked_to_usergroup(
                mock_request, db, tenants.a_admin, group_in_b.id
            )
        assert exc.value.status_code == 403


# ---------------------------------------------------------------------------
# 6. Commerce
# ---------------------------------------------------------------------------

class TestCommerceCrossTenant:
    """Order and payout loaders are org-filtered, so cross-tenant reads surface
    as 404. The money-moving endpoints add an admin gate on top."""

    @pytest.fixture
    async def order_in_b(self, db, tenants):
        from src.db.commerce.orders import Order, OrderStatus, PaymentProvider

        course = await _mk_course(
            db, cid=340, org_id=tenants.org_b.id, uuid="course_b_paid", public=True
        )
        o = Order(
            id=340,
            order_uuid="order_b",
            org_id=tenants.org_b.id,
            user_id=tenants.b_member.id,
            course_id=course.id,
            status=OrderStatus.PAID,
            currency="INR",
            subtotal_minor=100_000,
            total_minor=100_000,
            provider=PaymentProvider.MANUAL,
            idempotency_key="idem-b",
        )
        db.add(o)
        await db.commit()
        await db.refresh(o)
        return o

    async def test_order_lookup_from_other_org_is_404(self, db, tenants, order_in_b):
        from src.routers.commerce import _load_order

        with pytest.raises(HTTPException) as exc:
            await _load_order(tenants.org_a.id, order_in_b.order_uuid, db)
        assert exc.value.status_code == 404, (
            "an org-filtered 404 avoids confirming the order exists elsewhere"
        )

    async def test_order_lookup_in_own_org_succeeds(self, db, tenants, order_in_b):
        from src.routers.commerce import _load_order

        found = await _load_order(tenants.org_b.id, order_in_b.order_uuid, db)
        assert found.id == order_in_b.id

    async def test_admin_gate_rejects_foreign_admin(self, db, mock_request, tenants):
        """The wrapper exists because the underlying RBAC helper *returns* a bool
        instead of raising; on the refund and payout endpoints a discarded return
        value would mean anyone can move money."""
        from src.routers.commerce import _require_org_admin

        with pytest.raises(HTTPException) as exc:
            await _require_org_admin(
                mock_request, tenants.a_admin.id, "update", tenants.org_b.id, db
            )
        assert exc.value.status_code == 403
        assert "admin rights are required" in exc.value.detail

    async def test_admin_gate_allows_native_admin(self, db, mock_request, tenants):
        from src.routers.commerce import _require_org_admin

        await _require_org_admin(
            mock_request, tenants.b_admin.id, "update", tenants.org_b.id, db
        )

    async def test_admin_gate_unknown_org_is_404(self, db, mock_request, tenants):
        from src.routers.commerce import _require_org_admin

        with pytest.raises(HTTPException) as exc:
            await _require_org_admin(mock_request, tenants.b_admin.id, "update", 9999, db)
        assert exc.value.status_code == 404

    @pytest.fixture
    async def creator_balance_in_b(self, db, tenants):
        """A creator with 5000.00 payable in org B and payouts enabled there."""
        from src.db.commerce.ledger import (
            CreatorPayoutAccount,
            LedgerAccount,
            LedgerEntry,
            LedgerTransaction,
            LedgerTransactionKind,
        )

        txn = LedgerTransaction(
            id=340,
            transaction_uuid="txn_b",
            org_id=tenants.org_b.id,
            kind=LedgerTransactionKind.SALE,
            dedupe_key="sale-b-1",
            currency="INR",
        )
        db.add(txn)
        await db.commit()
        await db.refresh(txn)

        # Creator payable is a liability, stored negative; available is its negation.
        db.add(
            LedgerEntry(
                id=340,
                org_id=tenants.org_b.id,
                transaction_id=txn.id,
                account=LedgerAccount.CREATOR_PAYABLE,
                amount_minor=-500_000,
                currency="INR",
                creator_user_id=tenants.b_member.id,
            )
        )
        db.add(
            CreatorPayoutAccount(
                id=340,
                org_id=tenants.org_b.id,
                user_id=tenants.b_member.id,
                payouts_enabled=True,
                minimum_payout_minor=100_000,
            )
        )
        await db.commit()

    async def test_balance_is_org_scoped(self, db, tenants, creator_balance_in_b):
        """The same creator id reads their real balance in B and zero in A."""
        from src.services.commerce.payouts_service import get_available_balance_minor

        in_b = await get_available_balance_minor(
            org_id=tenants.org_b.id, creator_user_id=tenants.b_member.id, db_session=db
        )
        assert in_b == 500_000

        in_a = await get_available_balance_minor(
            org_id=tenants.org_a.id, creator_user_id=tenants.b_member.id, db_session=db
        )
        assert in_a == 0, "earnings accrued in B must not be visible in A"

    async def test_payout_cannot_be_drawn_against_another_org(
        self, db, tenants, creator_balance_in_b
    ):
        """A creator with an enabled account in B cannot request from A.

        Note *why* it fails: the payout-account lookup is ``(org_id, user_id)``
        and finds nothing in A. It fails closed, but on account configuration
        rather than an authorization check — the router passes the path ``org_id``
        straight through with no membership verification.
        """
        from src.services.commerce.payouts_service import request_payout

        with pytest.raises(HTTPException) as exc:
            await request_payout(
                org_id=tenants.org_a.id,
                creator_user_id=tenants.b_member.id,
                amount_minor=200_000,
                currency="INR",
                requested_by_user_id=tenants.b_member.id,
                db_session=db,
            )
        assert exc.value.status_code == 400
        assert "not enabled" in exc.value.detail

    async def test_payout_in_own_org_succeeds(self, db, tenants, creator_balance_in_b):
        from src.db.commerce.ledger import PayoutStatus
        from src.services.commerce.payouts_service import request_payout

        payout = await request_payout(
            org_id=tenants.org_b.id,
            creator_user_id=tenants.b_member.id,
            amount_minor=200_000,
            currency="INR",
            requested_by_user_id=tenants.b_member.id,
            db_session=db,
        )
        assert payout.status == PayoutStatus.REQUESTED
        assert payout.org_id == tenants.org_b.id

    async def test_payout_cannot_exceed_available_balance(
        self, db, tenants, creator_balance_in_b
    ):
        from src.services.commerce.payouts_service import request_payout

        with pytest.raises(HTTPException) as exc:
            await request_payout(
                org_id=tenants.org_b.id,
                creator_user_id=tenants.b_member.id,
                amount_minor=900_000,
                currency="INR",
                requested_by_user_id=tenants.b_member.id,
                db_session=db,
            )
        assert exc.value.status_code == 400
        assert "exceeds available balance" in exc.value.detail

    async def test_approval_enforces_maker_checker(self, db, tenants, creator_balance_in_b):
        """Requester and approver must differ, so a single compromised admin
        cannot both raise and approve a payout."""
        from src.services.commerce.payouts_service import approve_payout, request_payout

        payout = await request_payout(
            org_id=tenants.org_b.id,
            creator_user_id=tenants.b_member.id,
            amount_minor=200_000,
            currency="INR",
            requested_by_user_id=tenants.b_admin.id,
            db_session=db,
        )

        with pytest.raises(HTTPException) as exc:
            await approve_payout(
                payout=payout, approver_user_id=tenants.b_admin.id, db_session=db
            )
        assert exc.value.status_code == 403


# ---------------------------------------------------------------------------
# 7. Invites
# ---------------------------------------------------------------------------

class _FakeRedis:
    """Redis stand-in covering the invite path: Lua eval, scan_iter, get, delete.

    Glob matching is real (``fnmatch``) because the org boundary for invites *is*
    the key pattern — a fake that ignored the pattern would make every isolation
    assertion below vacuous.
    """

    def __init__(self):
        self.store: dict[str, str] = {}

    def eval(self, script, numkeys, *args):
        pattern, new_key, value, _ttl, max_codes = args[:5]
        existing = [k for k in self.store if fnmatch.fnmatchcase(k, pattern)]
        if len(existing) >= int(max_codes):
            return 0
        self.store[new_key] = value
        return 1

    def scan_iter(self, match=None, count=None):
        for key in list(self.store):
            if match is None or fnmatch.fnmatchcase(key, match):
                yield key

    def get(self, key):
        value = self.store.get(key)
        return value.encode() if isinstance(value, str) else value

    def delete(self, *keys):
        for key in keys:
            self.store.pop(key, None)


@pytest.fixture
def fake_invite_redis(monkeypatch):
    from src.services.orgs import invites

    r = _FakeRedis()
    monkeypatch.setattr(invites, "_get_redis", lambda conn: r)
    monkeypatch.setattr(
        invites,
        "get_learnhouse_config",
        lambda: SimpleNamespace(
            redis_config=SimpleNamespace(redis_connection_string="redis://fake")
        ),
    )
    return r


class TestInvitesCrossTenant:
    """Invite codes are namespaced by org uuid inside the Redis key, so the
    lookup glob is the boundary. Codes are also not globally unique, making the
    scoping load-bearing rather than incidental."""

    async def test_code_minted_in_one_org_is_invisible_in_another(
        self, db, mock_request, tenants, fake_invite_redis
    ):
        from src.services.orgs.invites import create_invite_code, get_invite_code

        created = await create_invite_code(
            mock_request, tenants.org_b.id, tenants.b_admin, db
        )
        code = created["invite_code"]

        # Visible in its own org.
        found = await get_invite_code(
            mock_request, tenants.org_b.id, code, tenants.b_admin, db
        )
        assert found["invite_code"] == code

        # Same code string, other org: the glob targets A's uuid and misses.
        with pytest.raises(HTTPException) as exc:
            await get_invite_code(
                mock_request, tenants.org_a.id, code, tenants.a_admin, db
            )
        assert exc.value.status_code == 404

    async def test_foreign_admin_cannot_mint_a_code(
        self, db, mock_request, tenants, fake_invite_redis
    ):
        from src.services.orgs.invites import create_invite_code

        with pytest.raises(HTTPException) as exc:
            await create_invite_code(mock_request, tenants.org_b.id, tenants.a_admin, db)
        assert exc.value.status_code == 403
        assert fake_invite_redis.store == {}, "nothing should have been written"

    async def test_foreign_admin_cannot_list_codes(
        self, db, mock_request, tenants, fake_invite_redis
    ):
        from src.services.orgs.invites import create_invite_code, get_invite_codes

        await create_invite_code(mock_request, tenants.org_b.id, tenants.b_admin, db)

        with pytest.raises(HTTPException) as exc:
            await get_invite_codes(mock_request, tenants.org_b.id, tenants.a_admin, db)
        assert exc.value.status_code == 403

    async def test_listing_is_scoped_to_the_callers_org(
        self, db, mock_request, tenants, fake_invite_redis
    ):
        from src.services.orgs.invites import create_invite_code, get_invite_codes

        b_code = (
            await create_invite_code(mock_request, tenants.org_b.id, tenants.b_admin, db)
        )["invite_code"]
        a_code = (
            await create_invite_code(mock_request, tenants.org_a.id, tenants.a_admin, db)
        )["invite_code"]

        listed = await get_invite_codes(mock_request, tenants.org_b.id, tenants.b_admin, db)
        codes = {row["invite_code"] for row in listed}
        assert b_code in codes
        assert a_code not in codes, "org A's code must not appear in org B's listing"

    async def test_wildcard_in_code_cannot_harvest_another_org(
        self, db, mock_request, tenants, fake_invite_redis
    ):
        """A ``*`` would match every key under the org prefix, so the alnum
        guard is what stops the lookup from becoming a code-harvesting oracle."""
        from src.services.orgs.invites import create_invite_code, get_invite_code

        await create_invite_code(mock_request, tenants.org_b.id, tenants.b_admin, db)

        for probe in ("*", "?", "[a-z]*"):
            with pytest.raises(HTTPException) as exc:
                await get_invite_code(
                    mock_request, tenants.org_b.id, probe, tenants.b_admin, db
                )
            assert exc.value.status_code == 404

    async def test_unknown_org_is_404(self, db, mock_request, tenants, fake_invite_redis):
        from src.services.orgs.invites import get_invite_code

        with pytest.raises(HTTPException) as exc:
            await get_invite_code(mock_request, 9999, "abc123", tenants.a_admin, db)
        assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# 8. Organization settings / config
# ---------------------------------------------------------------------------

class TestOrgConfigCrossTenant:
    async def test_foreign_admin_cannot_rename_or_reslug_org(
        self, db, mock_request, tenants
    ):
        from src.services.orgs.orgs import update_org

        with pytest.raises(HTTPException) as exc:
            await update_org(
                mock_request,
                OrganizationUpdate(
                    name="Seized", slug="seized", email="x@y.com", logo_image="", thumbnail_image=""
                ),
                tenants.org_b.id,
                tenants.a_admin,
                db,
            )
        assert exc.value.status_code == 403

        await db.refresh(tenants.org_b)
        assert tenants.org_b.name == "Other Org"
        assert tenants.org_b.slug == "other-org"

    async def test_anonymous_update_is_rejected_with_403(self, db, mock_request, tenants):
        """Anonymous writes are refused — but with 403, not the 401 the code
        immediately below it appears to promise.

        ``rbac_check`` calls ``authorization_verify_if_user_is_anon`` first, and
        that helper *raises* 403 rather than returning a flag. The ``if
        isUserAnon: raise 401`` branch underneath it is therefore unreachable.
        Asserting the real code keeps this test honest; the dead branch is noted
        so the discrepancy is a known quirk rather than a surprise for whoever
        next writes a client against these status codes.
        """
        from src.services.orgs.orgs import update_org

        with pytest.raises(HTTPException) as exc:
            await update_org(
                mock_request,
                OrganizationUpdate(
                    name="X", slug="x", email="x@y.com", logo_image="", thumbnail_image=""
                ),
                tenants.org_b.id,
                AnonymousUser(),
                db,
            )
        assert exc.value.status_code == 403
        assert "logged in" in exc.value.detail

        await db.refresh(tenants.org_b)
        assert tenants.org_b.name == "Other Org"

    async def test_foreign_admin_cannot_toggle_payments(
        self, db, mock_request, tenants, monkeypatch
    ):
        """Feature toggles are the most consequential config writes, and every
        one funnels through the same ``_update_feature_toggle`` gate."""
        from src.services.orgs import orgs as orgs_service

        monkeypatch.setattr(orgs_service, "dispatch_webhooks", AsyncMock())
        await _mk_org_config(db, cid=350, org_id=tenants.org_b.id)

        with pytest.raises(HTTPException) as exc:
            await orgs_service.update_org_payments_config(
                mock_request, True, tenants.org_b.id, tenants.a_admin, db
            )
        assert exc.value.status_code == 403

        cfg = (
            await db.execute(
                OrganizationConfig.__table__.select().where(
                    OrganizationConfig.org_id == tenants.org_b.id
                )
            )
        ).first()
        assert cfg.config["features"]["payments"]["enabled"] is False, (
            "payments must still be off after the rejected cross-org toggle"
        )

    async def test_native_admin_can_toggle_payments(
        self, db, mock_request, tenants, monkeypatch
    ):
        """Positive control for the gate above."""
        from src.services.orgs import orgs as orgs_service

        monkeypatch.setattr(orgs_service, "dispatch_webhooks", AsyncMock())
        await _mk_org_config(db, cid=351, org_id=tenants.org_b.id)

        await orgs_service.update_org_payments_config(
            mock_request, True, tenants.org_b.id, tenants.b_admin, db
        )

        cfg = (
            await db.execute(
                OrganizationConfig.__table__.select().where(
                    OrganizationConfig.org_id == tenants.org_b.id
                )
            )
        ).first()
        assert cfg.config["features"]["payments"]["enabled"] is True

    async def test_org_read_is_a_no_op_gate_by_design(self, db, mock_request, tenants):
        """PINS CURRENT BEHAVIOUR: ``rbac_check(..., "read", ...)`` returns True
        before any check, so org records are readable cross-tenant (and
        anonymously). The org page, slug lookup and OAuth invite validation all
        depend on that.

        The hazard is using it as a gate for something that is *not* public.
        This test exists so that intent stays explicit and reviewers do not read
        the call as authorization.
        """
        from src.services.orgs.orgs import rbac_check

        assert await rbac_check(
            mock_request, tenants.org_b.org_uuid, tenants.a_admin, "read", db
        ) is True
        assert await rbac_check(
            mock_request, tenants.org_b.org_uuid, AnonymousUser(), "read", db
        ) is True


# ---------------------------------------------------------------------------
# 9. API tokens
# ---------------------------------------------------------------------------

class TestApiTokensCrossTenant:
    """Tokens carry ``org_id``. Two layers enforce it: a global request-time net
    over path/query params, and per-service checks."""

    @pytest.fixture
    async def token_in_b(self, db, tenants):
        from src.db.api_tokens import APIToken

        t = APIToken(
            id=360,
            token_uuid="apitoken_b",
            token_prefix="lh_bbbbbb",
            token_hash="x",
            name="B token",
            org_id=tenants.org_b.id,
            created_by_user_id=tenants.b_admin.id,
            rights={"organizations": {"action_update": True}},
            creation_date=_NOW,
            update_date=_NOW,
        )
        db.add(t)
        await db.commit()
        await db.refresh(t)
        return t

    async def test_token_uuid_is_not_readable_from_another_org(
        self, db, mock_request, tenants, token_in_b
    ):
        """Management reads are filtered on ``(org_id, token_uuid)``, so B's
        token is a 404 from A even for A's admin."""
        from src.services.api_tokens.api_tokens import get_api_token

        with pytest.raises(HTTPException) as exc:
            await get_api_token(
                mock_request, db, tenants.org_a.id, token_in_b.token_uuid, tenants.a_admin
            )
        assert exc.value.status_code == 404

    async def test_foreign_admin_cannot_list_tokens(self, db, mock_request, tenants, token_in_b):
        from src.services.api_tokens.api_tokens import list_api_tokens

        with pytest.raises(HTTPException) as exc:
            await list_api_tokens(mock_request, db, tenants.org_b.id, tenants.a_admin)
        assert exc.value.status_code == 403

    async def test_native_admin_lists_only_its_own_org_tokens(
        self, db, mock_request, tenants, token_in_b
    ):
        from src.services.api_tokens.api_tokens import list_api_tokens

        rows = await list_api_tokens(mock_request, db, tenants.org_b.id, tenants.b_admin)
        assert [t.token_uuid for t in rows] == ["apitoken_b"]
        assert all(t.org_id == tenants.org_b.id for t in rows)

    async def test_token_cannot_manage_tokens(self, db, mock_request, tenants, token_in_b):
        """Closes the escalation loop: a token may not mint or revoke tokens,
        even within its own org."""
        from src.services.api_tokens.api_tokens import list_api_tokens

        token_user = APITokenUser(
            id=token_in_b.id,
            org_id=tenants.org_b.id,
            rights={"organizations": {"action_update": True}},
            created_by_user_id=tenants.b_admin.id,
        )

        with pytest.raises(HTTPException) as exc:
            await list_api_tokens(mock_request, db, tenants.org_b.id, token_user)
        assert exc.value.status_code == 403

    async def test_boundary_net_rejects_mismatched_org_id_in_path(self, db, tenants):
        from src.security.auth import _verify_api_token_org_boundary

        token_user = APITokenUser(id=360, org_id=tenants.org_b.id)
        request = _request_with(path_params={"org_id": str(tenants.org_a.id)})

        with pytest.raises(HTTPException) as exc:
            await _verify_api_token_org_boundary(request, token_user, db)
        assert exc.value.status_code == 403
        assert "outside its organization" in exc.value.detail

    async def test_boundary_net_rejects_mismatched_org_id_in_query(self, db, tenants):
        """Query params matter as much as path params: many collection endpoints
        take ``?org_id=``, and checking only the path would leave that open."""
        from src.security.auth import _verify_api_token_org_boundary

        token_user = APITokenUser(id=360, org_id=tenants.org_b.id)
        request = _request_with(query=f"org_id={tenants.org_a.id}")

        with pytest.raises(HTTPException) as exc:
            await _verify_api_token_org_boundary(request, token_user, db)
        assert exc.value.status_code == 403

    async def test_boundary_net_rejects_mismatched_org_slug(self, db, tenants):
        from src.security.auth import _verify_api_token_org_boundary

        token_user = APITokenUser(id=360, org_id=tenants.org_b.id)
        request = _request_with(path_params={"org_slug": tenants.org_a.slug})

        with pytest.raises(HTTPException) as exc:
            await _verify_api_token_org_boundary(request, token_user, db)
        assert exc.value.status_code == 403

    async def test_boundary_net_allows_matching_org(self, db, tenants):
        from src.security.auth import _verify_api_token_org_boundary

        token_user = APITokenUser(id=360, org_id=tenants.org_b.id)
        await _verify_api_token_org_boundary(
            _request_with(
                path_params={"org_id": str(tenants.org_b.id)},
                query=f"org_slug={tenants.org_b.slug}",
            ),
            token_user,
            db,
        )

    async def test_boundary_net_does_not_inspect_org_uuid(self, db, tenants):
        """PINS A GAP: the net reads ``org_id`` and ``org_slug`` only.

        ``org_uuid``-keyed routes exist (``/orgs/uuid/{org_uuid}`` and the stream
        router), and for those the global net is not a boundary — they depend
        entirely on their own per-endpoint checks. Not a live leak on its own;
        it is a constraint on where new ``org_uuid`` routes may be added safely.
        """
        from src.security.auth import _verify_api_token_org_boundary

        token_user = APITokenUser(id=360, org_id=tenants.org_b.id)
        await _verify_api_token_org_boundary(
            _request_with(path_params={"org_uuid": tenants.org_a.org_uuid}),
            token_user,
            db,
        )

    async def test_non_numeric_org_id_is_not_rejected(self, db, tenants):
        """PINS A GAP: an unparseable ``org_id`` skips the comparison rather than
        failing closed, because ``int()`` errors are swallowed."""
        from src.security.auth import _verify_api_token_org_boundary

        token_user = APITokenUser(id=360, org_id=tenants.org_b.id)
        await _verify_api_token_org_boundary(
            _request_with(path_params={"org_id": "1abc"}), token_user, db
        )

    async def test_org_service_rejects_token_from_another_org(self, db, mock_request, tenants):
        """Second layer, independent of the request-shape net: the org service
        re-resolves the org from the uuid and compares it to the token binding."""
        from src.services.orgs.orgs import rbac_check

        token_user = APITokenUser(
            id=360,
            org_id=tenants.org_b.id,
            rights={"organizations": {"action_update": True}},
            created_by_user_id=tenants.b_admin.id,
        )

        with pytest.raises(HTTPException) as exc:
            await rbac_check(
                mock_request, tenants.org_a.org_uuid, token_user, "update", db
            )
        assert exc.value.status_code == 403
        assert "outside its organization" in exc.value.detail

    async def test_token_without_rights_is_rejected_in_own_org(
        self, db, mock_request, tenants
    ):
        from src.services.orgs.orgs import rbac_check

        token_user = APITokenUser(
            id=360, org_id=tenants.org_b.id, rights=None,
            created_by_user_id=tenants.b_admin.id,
        )

        with pytest.raises(HTTPException) as exc:
            await rbac_check(
                mock_request, tenants.org_b.org_uuid, token_user, "update", db
            )
        assert exc.value.status_code == 403
        assert "no permissions configured" in exc.value.detail

    async def test_token_may_not_delete_an_org_even_in_its_own(
        self, db, mock_request, tenants
    ):
        from src.services.orgs.orgs import rbac_check

        token_user = APITokenUser(
            id=360,
            org_id=tenants.org_b.id,
            rights={"organizations": {"action_delete": True}},
            created_by_user_id=tenants.b_admin.id,
        )

        with pytest.raises(HTTPException) as exc:
            await rbac_check(
                mock_request, tenants.org_b.org_uuid, token_user, "delete", db
            )
        assert exc.value.status_code == 403
        assert "not allowed to delete organizations" in exc.value.detail
