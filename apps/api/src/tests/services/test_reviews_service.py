"""
Tests for src/services/reviews/reviews.py

Covers: enrollment gating, one-review-per-user, author-only edits, staff-only
        moderation, creator-only responses, SQL-side rating aggregation,
        helpful-vote toggle + one-vote-per-user constraint, and the public
        projection's exclusion of PII.
"""

from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from src.db.commerce.orders import Order, OrderStatus, PaymentProvider
from src.db.courses.courses import Course
from src.db.resource_authors import (
    ResourceAuthor,
    ResourceAuthorshipEnum,
    ResourceAuthorshipStatusEnum,
)
from src.db.reviews.reviews import (
    CourseReview,
    CourseReviewCreate,
    CourseReviewStatusEnum,
    CourseReviewUpdate,
    ReviewVote,
)
from src.db.trail_runs import TrailRun
from src.db.trails import Trail
from src.services.reviews.reviews import (
    create_review,
    delete_review,
    get_rating_summary,
    is_enrolled_in_course,
    list_reviews_for_course,
    moderate_review,
    report_review,
    respond_to_review,
    toggle_helpful_vote,
    update_review,
)


async def _enroll(db, org, course, user_id, *, trail_id=None, run_id=None):
    """Create the Trail + TrailRun pair that marks a user as enrolled."""
    now = str(datetime.now())
    trail = Trail(
        id=trail_id,
        org_id=org.id,
        user_id=user_id,
        trail_uuid=f"trail_{user_id}",
        creation_date=now,
        update_date=now,
    )
    db.add(trail)
    await db.commit()
    await db.refresh(trail)
    run = TrailRun(
        id=run_id,
        trail_id=trail.id,
        course_id=course.id,
        org_id=org.id,
        user_id=user_id,
        creation_date=now,
        update_date=now,
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return run


async def _make_course(
    db, org, *, id, uuid, public=True, published=True
):
    now = str(datetime.now())
    course = Course(
        id=id,
        name=f"Course {id}",
        description="Visibility test course",
        public=public,
        published=published,
        open_to_contributors=False,
        org_id=org.id,
        course_uuid=uuid,
        creation_date=now,
        update_date=now,
    )
    db.add(course)
    await db.commit()
    await db.refresh(course)
    return course


async def _make_order(
    db, org, course, user_id, *, id, status=OrderStatus.PAID,
    total_minor=1000, paid_at=None,
):
    order = Order(
        id=id,
        order_uuid=f"order_{id}",
        org_id=org.id,
        user_id=user_id,
        course_id=course.id,
        status=status,
        currency="USD",
        subtotal_minor=total_minor,
        total_minor=total_minor,
        provider=PaymentProvider.MANUAL,
        idempotency_key=f"review-test-{id}",
        paid_at=paid_at,
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)
    return order


async def _make_review(
    db, org, course, user_id, *, rating=5, id=None,
    status=CourseReviewStatusEnum.VISIBLE, body="Solid course",
):
    now = str(datetime.now())
    r = CourseReview(
        id=id,
        rating=rating,
        body=body,
        org_id=org.id,
        course_id=course.id,
        user_id=user_id,
        review_uuid=f"review_{user_id}_{id or rating}",
        status=status,
        verified_purchase=True,
        helpful_count=0,
        creation_date=now,
        update_date=now,
    )
    db.add(r)
    await db.commit()
    await db.refresh(r)
    return r


async def _make_user(db, org, *, id, username):
    """Insert an extra org member (bypasses the shared fixtures' fixed ids)."""
    from src.db.user_organizations import UserOrganization
    from src.db.users import PublicUser, User

    now = str(datetime.now())
    u = User(
        id=id,
        username=username,
        first_name=username.title(),
        last_name="Tester",
        email=f"{username}@test.com",
        password="hashed_password",
        user_uuid=f"user_{username}",
        creation_date=now,
        update_date=now,
    )
    db.add(u)
    await db.commit()
    await db.refresh(u)
    db.add(
        UserOrganization(
            user_id=u.id, org_id=org.id, role_id=4,
            creation_date=now, update_date=now,
        )
    )
    await db.commit()
    return PublicUser(
        id=u.id,
        username=u.username,
        first_name=u.first_name,
        last_name=u.last_name,
        email=u.email,
        user_uuid=u.user_uuid,
    )


class TestEnrollmentGate:
    """A review requires server-verified enrollment."""

    @pytest.mark.asyncio
    async def test_is_enrolled_false_without_trail_run(self, db, org, course, regular_user):
        assert await is_enrolled_in_course(regular_user.id, course.id, db) is False

    @pytest.mark.asyncio
    async def test_is_enrolled_true_with_trail_run(self, db, org, course, regular_user):
        await _enroll(db, org, course, regular_user.id)
        assert await is_enrolled_in_course(regular_user.id, course.id, db) is True

    @pytest.mark.asyncio
    async def test_create_review_happy_path(
        self, db, org, course, regular_user, mock_request
    ):
        await _enroll(db, org, course, regular_user.id)

        result = await create_review(
            mock_request, course.course_uuid,
            CourseReviewCreate(rating=4, body="Learned a lot"),
            regular_user, db,
        )

        assert result.rating == 4
        assert result.body == "Learned a lot"
        assert result.status == CourseReviewStatusEnum.VISIBLE
        # Enrollment is derived server-side; it must not be mislabeled payment.
        assert result.verified_enrollment is True
        assert result.verified_purchase is False
        assert result.review_uuid.startswith("review_")
        # Persisted.
        stored = (await db.execute(
            select(CourseReview).where(CourseReview.user_id == regular_user.id)
        )).scalars().first()
        assert stored is not None
        assert stored.rating == 4

    @pytest.mark.asyncio
    async def test_settled_entitled_order_is_verified_purchase(
        self, db, org, course, regular_user, mock_request
    ):
        await _enroll(db, org, course, regular_user.id)
        await _make_order(
            db,
            org,
            course,
            regular_user.id,
            id=880,
            paid_at=datetime.now(),
        )

        result = await create_review(
            mock_request,
            course.course_uuid,
            CourseReviewCreate(rating=5),
            regular_user,
            db,
        )

        assert result.verified_enrollment is True
        assert result.verified_purchase is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "total_minor", "paid_at"),
        [
            (OrderStatus.PENDING, 1000, None),
            (OrderStatus.PAID, 0, datetime(2026, 1, 1)),
            (OrderStatus.PAID, 1000, None),
        ],
    )
    async def test_unsettled_or_free_order_is_not_verified_purchase(
        self, db, org, course, regular_user, mock_request,
        status, total_minor, paid_at,
    ):
        await _enroll(db, org, course, regular_user.id)
        await _make_order(
            db,
            org,
            course,
            regular_user.id,
            id=881,
            status=status,
            total_minor=total_minor,
            paid_at=paid_at,
        )

        result = await create_review(
            mock_request,
            course.course_uuid,
            CourseReviewCreate(rating=5),
            regular_user,
            db,
        )

        assert result.verified_enrollment is True
        assert result.verified_purchase is False

    @pytest.mark.asyncio
    async def test_create_review_not_enrolled_rejected(
        self, db, org, course, regular_user, mock_request
    ):
        with pytest.raises(HTTPException) as exc:
            await create_review(
                mock_request, course.course_uuid,
                CourseReviewCreate(rating=5, body="Never took it"),
                regular_user, db,
            )
        assert exc.value.status_code == 403
        assert "enrolled" in str(exc.value.detail).lower()
        # Nothing was written.
        assert (await db.execute(select(CourseReview))).scalars().first() is None

    @pytest.mark.asyncio
    async def test_create_review_anonymous_rejected(
        self, db, org, course, anonymous_user, mock_request
    ):
        with pytest.raises(HTTPException) as exc:
            await create_review(
                mock_request, course.course_uuid,
                CourseReviewCreate(rating=5), anonymous_user, db,
            )
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_hidden_course_is_404_for_non_enrolled_non_staff(
        self, db, org, regular_user, mock_request
    ):
        hidden_course = await _make_course(
            db,
            org,
            id=882,
            uuid="course_hidden_create_probe",
            public=False,
            published=False,
        )

        with pytest.raises(HTTPException) as exc:
            await create_review(
                mock_request,
                hidden_course.course_uuid,
                CourseReviewCreate(rating=5),
                regular_user,
                db,
            )

        assert exc.value.status_code == 404
        assert exc.value.detail == "Course not found"

    @pytest.mark.asyncio
    async def test_enrolled_user_can_review_hidden_course(
        self, db, org, regular_user, mock_request
    ):
        hidden_course = await _make_course(
            db,
            org,
            id=883,
            uuid="course_hidden_enrolled",
            public=False,
            published=False,
        )
        await _enroll(db, org, hidden_course, regular_user.id)

        result = await create_review(
            mock_request,
            hidden_course.course_uuid,
            CourseReviewCreate(rating=4),
            regular_user,
            db,
        )

        assert result.rating == 4
        assert result.verified_enrollment is True

    @pytest.mark.asyncio
    async def test_create_review_unknown_course_404(
        self, db, org, regular_user, mock_request
    ):
        with pytest.raises(HTTPException) as exc:
            await create_review(
                mock_request, "course_does_not_exist",
                CourseReviewCreate(rating=5), regular_user, db,
            )
        assert exc.value.status_code == 404


class TestDuplicateReview:
    @pytest.mark.asyncio
    async def test_second_review_rejected(
        self, db, org, course, regular_user, mock_request
    ):
        await _enroll(db, org, course, regular_user.id)
        await create_review(
            mock_request, course.course_uuid,
            CourseReviewCreate(rating=5, body="First"), regular_user, db,
        )

        with pytest.raises(HTTPException) as exc:
            await create_review(
                mock_request, course.course_uuid,
                CourseReviewCreate(rating=1, body="Second"), regular_user, db,
            )
        assert exc.value.status_code == 400
        assert "already reviewed" in str(exc.value.detail).lower()

    @pytest.mark.asyncio
    async def test_unique_constraint_enforced_at_db_level(
        self, db, org, course, regular_user
    ):
        """The DB constraint — not just the service check — blocks duplicates."""
        await _make_review(db, org, course, regular_user.id, id=901, rating=5)
        now = str(datetime.now())
        dupe = CourseReview(
            id=902, rating=1, body="dupe", org_id=org.id, course_id=course.id,
            user_id=regular_user.id, review_uuid="review_dupe",
            status=CourseReviewStatusEnum.VISIBLE, verified_purchase=True,
            helpful_count=0, creation_date=now, update_date=now,
        )
        db.add(dupe)
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()


class TestUpdateAndDelete:
    @pytest.mark.asyncio
    async def test_author_can_update_own_review(
        self, db, org, course, regular_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=910, rating=3)

        result = await update_review(
            mock_request, review.review_uuid,
            CourseReviewUpdate(rating=5, body="Got better"), regular_user, db,
        )
        assert result.rating == 5
        assert result.body == "Got better"

    @pytest.mark.asyncio
    async def test_non_author_cannot_update(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=911, rating=3)

        with pytest.raises(HTTPException) as exc:
            await update_review(
                mock_request, review.review_uuid,
                CourseReviewUpdate(rating=1, body="Sabotage"), admin_user, db,
            )
        assert exc.value.status_code == 403
        assert "own review" in str(exc.value.detail).lower()

        # Unchanged on disk.
        await db.refresh(review)
        assert review.rating == 3

    @pytest.mark.asyncio
    async def test_update_rejects_out_of_range_rating(
        self, db, org, course, regular_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=912, rating=3)
        with pytest.raises(HTTPException) as exc:
            await update_review(
                mock_request, review.review_uuid,
                CourseReviewUpdate.model_construct(rating=9, body=None),
                regular_user, db,
            )
        assert exc.value.status_code == 400

    @pytest.mark.asyncio
    async def test_author_can_delete_own_review(
        self, db, org, course, regular_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=913)
        result = await delete_review(mock_request, review.review_uuid, regular_user, db)
        assert "deleted" in str(result).lower()
        assert (await db.execute(select(CourseReview))).scalars().first() is None

    @pytest.mark.asyncio
    async def test_non_author_non_staff_cannot_delete(
        self, db, org, course, regular_user, mock_request
    ):
        other = await _make_user(db, org, id=77, username="bystander")
        review = await _make_review(db, org, course, regular_user.id, id=914)

        with pytest.raises(HTTPException) as exc:
            await delete_review(mock_request, review.review_uuid, other, db)
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_staff_can_delete_any_review(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=915)
        result = await delete_review(mock_request, review.review_uuid, admin_user, db)
        assert "deleted" in str(result).lower()


class TestPublicCourseVisibility:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("public", "published", "readable"),
        [
            (True, True, True),
            (True, False, False),
            (False, True, False),
            (False, False, False),
        ],
    )
    async def test_anonymous_list_and_summary_require_public_and_published(
        self, db, org, regular_user, anonymous_user, mock_request,
        public, published, readable,
    ):
        visibility = f"{int(public)}{int(published)}"
        hidden_course = await _make_course(
            db,
            org,
            id=890,
            uuid=f"course_visibility_{visibility}",
            public=public,
            published=published,
        )
        await _make_review(
            db, org, hidden_course, regular_user.id, id=890, rating=4
        )

        if readable:
            listing = await list_reviews_for_course(
                mock_request, hidden_course.course_uuid, anonymous_user, db
            )
            summary = await get_rating_summary(
                mock_request, hidden_course.course_uuid, anonymous_user, db
            )
            assert listing.total == 1
            assert summary.total_reviews == 1
            return

        for read in (
            lambda: list_reviews_for_course(
                mock_request, hidden_course.course_uuid, anonymous_user, db
            ),
            lambda: get_rating_summary(
                mock_request, hidden_course.course_uuid, anonymous_user, db
            ),
        ):
            with pytest.raises(HTTPException) as exc:
                await read()
            assert exc.value.status_code == 404
            assert exc.value.detail == "Course not found"

    @pytest.mark.asyncio
    async def test_owning_staff_can_list_and_summarize_hidden_course(
        self, db, org, regular_user, admin_user, mock_request
    ):
        hidden_course = await _make_course(
            db,
            org,
            id=891,
            uuid="course_hidden_staff",
            public=False,
            published=False,
        )
        await _make_review(
            db,
            org,
            hidden_course,
            regular_user.id,
            id=891,
            rating=2,
            status=CourseReviewStatusEnum.UNDER_REVIEW,
        )
        await _make_review(
            db, org, hidden_course, admin_user.id, id=892, rating=5
        )

        listing = await list_reviews_for_course(
            mock_request, hidden_course.course_uuid, admin_user, db
        )
        summary = await get_rating_summary(
            mock_request, hidden_course.course_uuid, admin_user, db
        )

        assert listing.total == 2
        assert {review.status for review in listing.reviews} == {
            CourseReviewStatusEnum.VISIBLE,
            CourseReviewStatusEnum.UNDER_REVIEW,
        }
        assert summary.total_reviews == 1
        assert summary.average_rating == 5.0


class TestRatingSummary:
    @pytest.mark.asyncio
    async def test_average_and_distribution(
        self, db, org, course, regular_user, admin_user, anonymous_user, mock_request
    ):
        u3 = await _make_user(db, org, id=81, username="rater3")
        u4 = await _make_user(db, org, id=82, username="rater4")
        # 5, 4, 4, 2 -> avg 3.75
        await _make_review(db, org, course, regular_user.id, id=920, rating=5)
        await _make_review(db, org, course, admin_user.id, id=921, rating=4)
        await _make_review(db, org, course, u3.id, id=922, rating=4)
        await _make_review(db, org, course, u4.id, id=923, rating=2)

        summary = await get_rating_summary(mock_request, course.course_uuid, anonymous_user, db)

        assert summary.total_reviews == 4
        assert summary.average_rating == 3.75
        assert summary.distribution.five == 1
        assert summary.distribution.four == 2
        assert summary.distribution.three == 0
        assert summary.distribution.two == 1
        assert summary.distribution.one == 0

    @pytest.mark.asyncio
    async def test_summary_excludes_non_visible(
        self, db, org, course, regular_user, admin_user, anonymous_user, mock_request
    ):
        await _make_review(db, org, course, regular_user.id, id=930, rating=5)
        await _make_review(
            db, org, course, admin_user.id, id=931, rating=1,
            status=CourseReviewStatusEnum.REMOVED,
        )

        summary = await get_rating_summary(mock_request, course.course_uuid, anonymous_user, db)
        assert summary.total_reviews == 1
        assert summary.average_rating == 5.0

    @pytest.mark.asyncio
    async def test_summary_unrated_course_is_none_not_zero(
        self, db, org, course, anonymous_user, mock_request
    ):
        summary = await get_rating_summary(mock_request, course.course_uuid, anonymous_user, db)
        assert summary.total_reviews == 0
        # None, so the UI can tell "unrated" from a real 0.0.
        assert summary.average_rating is None


class TestListReviews:
    @pytest.mark.asyncio
    async def test_non_staff_sees_only_visible(
        self, db, org, course, regular_user, admin_user, anonymous_user, mock_request
    ):
        await _make_review(db, org, course, regular_user.id, id=940, rating=5)
        await _make_review(
            db, org, course, admin_user.id, id=941, rating=1,
            status=CourseReviewStatusEnum.UNDER_REVIEW,
        )

        result = await list_reviews_for_course(
            mock_request, course.course_uuid, anonymous_user, db
        )
        assert result.total == 1
        assert all(r.status == CourseReviewStatusEnum.VISIBLE for r in result.reviews)

    @pytest.mark.asyncio
    async def test_staff_sees_all_statuses(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        await _make_review(db, org, course, regular_user.id, id=950, rating=5)
        await _make_review(
            db, org, course, admin_user.id, id=951, rating=1,
            status=CourseReviewStatusEnum.UNDER_REVIEW,
        )

        result = await list_reviews_for_course(
            mock_request, course.course_uuid, admin_user, db
        )
        assert result.total == 2

    @pytest.mark.asyncio
    async def test_public_projection_excludes_pii(
        self, db, org, course, regular_user, anonymous_user, mock_request
    ):
        await _make_review(db, org, course, regular_user.id, id=960, rating=5)

        result = await list_reviews_for_course(
            mock_request, course.course_uuid, anonymous_user, db
        )
        item = result.reviews[0]
        dumped = item.model_dump()
        # No internal id, no org/course id, and above all no email.
        assert "user_id" not in dumped
        assert "email" not in dumped
        assert "org_id" not in dumped
        serialized = str(dumped)
        assert "regular@test.com" not in serialized
        # Display identity is still present.
        assert item.author_username == "regular"
        assert item.author_user_uuid == "user_regular"

    @pytest.mark.asyncio
    async def test_pagination(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        u3 = await _make_user(db, org, id=91, username="pager3")
        await _make_review(db, org, course, regular_user.id, id=970, rating=5)
        await _make_review(db, org, course, admin_user.id, id=971, rating=4)
        await _make_review(db, org, course, u3.id, id=972, rating=3)

        page1 = await list_reviews_for_course(
            mock_request, course.course_uuid, admin_user, db, page=1, limit=2
        )
        page2 = await list_reviews_for_course(
            mock_request, course.course_uuid, admin_user, db, page=2, limit=2
        )
        assert page1.total == 3 and page2.total == 3
        assert len(page1.reviews) == 2
        assert len(page2.reviews) == 1


class TestCreatorResponse:
    @pytest.mark.asyncio
    async def test_creator_can_respond(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        now = str(datetime.now())
        db.add(ResourceAuthor(
            resource_uuid=course.course_uuid, user_id=admin_user.id,
            authorship=ResourceAuthorshipEnum.CREATOR,
            authorship_status=ResourceAuthorshipStatusEnum.ACTIVE,
            creation_date=now, update_date=now,
        ))
        await db.commit()
        review = await _make_review(db, org, course, regular_user.id, id=980, rating=2)

        result = await respond_to_review(
            mock_request, review.review_uuid, "Thanks, we're fixing module 3.",
            admin_user, db,
        )
        assert result.creator_response == "Thanks, we're fixing module 3."
        assert result.creator_response_at

    @pytest.mark.asyncio
    async def test_non_creator_cannot_respond(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=981, rating=2)

        with pytest.raises(HTTPException) as exc:
            await respond_to_review(
                mock_request, review.review_uuid, "Not my course", admin_user, db
            )
        assert exc.value.status_code == 403
        assert "creator" in str(exc.value.detail).lower()

    @pytest.mark.asyncio
    async def test_inactive_authorship_cannot_respond(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        now = str(datetime.now())
        db.add(ResourceAuthor(
            resource_uuid=course.course_uuid, user_id=admin_user.id,
            authorship=ResourceAuthorshipEnum.CREATOR,
            authorship_status=ResourceAuthorshipStatusEnum.INACTIVE,
            creation_date=now, update_date=now,
        ))
        await db.commit()
        review = await _make_review(db, org, course, regular_user.id, id=982, rating=2)

        with pytest.raises(HTTPException) as exc:
            await respond_to_review(
                mock_request, review.review_uuid, "Stale author", admin_user, db
            )
        assert exc.value.status_code == 403


class TestHelpfulVotes:
    @pytest.mark.asyncio
    async def test_toggle_on_then_off(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=990, rating=5)

        first = await toggle_helpful_vote(mock_request, review.review_uuid, admin_user, db)
        assert first["voted_helpful"] is True
        assert first["helpful_count"] == 1

        second = await toggle_helpful_vote(mock_request, review.review_uuid, admin_user, db)
        assert second["voted_helpful"] is False
        assert second["helpful_count"] == 0

        # Vote row is gone after toggling off.
        assert (await db.execute(select(ReviewVote))).scalars().first() is None

    @pytest.mark.asyncio
    async def test_vote_once_constraint(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        """A second row for the same (review, user) is refused by the DB."""
        review = await _make_review(db, org, course, regular_user.id, id=991, rating=5)
        await toggle_helpful_vote(mock_request, review.review_uuid, admin_user, db)

        dupe = ReviewVote(
            review_id=review.id, user_id=admin_user.id, helpful=True,
            vote_uuid="reviewvote_dupe", creation_date=str(datetime.now()),
        )
        db.add(dupe)
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()

    @pytest.mark.asyncio
    async def test_voted_helpful_reflected_in_list(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=992, rating=5)
        await toggle_helpful_vote(mock_request, review.review_uuid, admin_user, db)

        result = await list_reviews_for_course(
            mock_request, course.course_uuid, admin_user, db
        )
        assert result.reviews[0].voted_helpful is True
        assert result.reviews[0].helpful_count == 1

    @pytest.mark.asyncio
    async def test_hidden_review_uuid_returns_404_and_creates_no_vote(
        self, db, org, regular_user, admin_user, mock_request
    ):
        hidden_course = await _make_course(
            db,
            org,
            id=994,
            uuid="course_hidden_vote",
            public=True,
            published=False,
        )
        review = await _make_review(
            db, org, hidden_course, regular_user.id, id=994, rating=5
        )

        with pytest.raises(HTTPException) as exc:
            await toggle_helpful_vote(
                mock_request, review.review_uuid, admin_user, db
            )

        assert exc.value.status_code == 404
        assert exc.value.detail == "Review not found"
        assert (await db.execute(select(ReviewVote))).scalars().first() is None
        await db.refresh(review)
        assert review.helpful_count == 0

    @pytest.mark.asyncio
    async def test_anonymous_cannot_vote(
        self, db, org, course, regular_user, anonymous_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=993, rating=5)
        with pytest.raises(HTTPException) as exc:
            await toggle_helpful_vote(mock_request, review.review_uuid, anonymous_user, db)
        assert exc.value.status_code == 403


class TestReportAndModerate:
    @pytest.mark.asyncio
    async def test_member_can_report(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=1000, rating=1)

        result = await report_review(mock_request, review.review_uuid, admin_user, db)
        assert result["status"] == CourseReviewStatusEnum.UNDER_REVIEW

        # Now hidden from public listings.
        listing = await list_reviews_for_course(
            mock_request, course.course_uuid, None or regular_user, db
        )
        assert listing.total == 0

    @pytest.mark.asyncio
    async def test_staff_can_moderate_to_removed(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        review = await _make_review(db, org, course, regular_user.id, id=1001, rating=1)

        result = await moderate_review(
            mock_request, review.review_uuid,
            CourseReviewStatusEnum.REMOVED, admin_user, db,
        )
        assert result.status == CourseReviewStatusEnum.REMOVED

    @pytest.mark.asyncio
    async def test_non_staff_cannot_moderate(
        self, db, org, course, regular_user, mock_request
    ):
        other = await _make_user(db, org, id=95, username="notstaff")
        review = await _make_review(db, org, course, regular_user.id, id=1002, rating=1)

        with pytest.raises(HTTPException) as exc:
            await moderate_review(
                mock_request, review.review_uuid,
                CourseReviewStatusEnum.REMOVED, other, db,
            )
        assert exc.value.status_code == 403
        assert "staff" in str(exc.value.detail).lower()

    @pytest.mark.asyncio
    async def test_staff_can_restore_to_visible(
        self, db, org, course, regular_user, admin_user, mock_request
    ):
        review = await _make_review(
            db, org, course, regular_user.id, id=1003, rating=1,
            status=CourseReviewStatusEnum.UNDER_REVIEW,
        )
        result = await moderate_review(
            mock_request, review.review_uuid,
            CourseReviewStatusEnum.VISIBLE, admin_user, db,
        )
        assert result.status == CourseReviewStatusEnum.VISIBLE
