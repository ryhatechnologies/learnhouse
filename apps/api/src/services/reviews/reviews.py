"""Course reviews and ratings.

Authorization rules enforced here (never trusted from the client):
- Only a user ENROLLED in the course may create a review. Enrollment is proven
  by a ``TrailRun`` row for (user, course) — the same record the trail/progress
  system creates on enrollment.
- Only the review's author may update it.
- Only the course creator (an ACTIVE ``CREATOR``/``MAINTAINER`` ``ResourceAuthor``)
  may attach a creator response.
- Only org staff (admin/maintainer, or superadmin via ``is_org_admin``) may
  moderate. Staff also see non-visible reviews when listing.
- Deleting is allowed for the author or for staff.

Aggregates (average, per-star distribution, totals) are computed in SQL; review
rows are never loaded into Python to compute them.
"""

import logging
from datetime import datetime
from typing import Optional, Union
from uuid import uuid4

from fastapi import HTTPException, Request, status
from sqlalchemy import case, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy import update as sql_update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.db.commerce.orders import Order, OrderStatus
from src.db.courses.courses import Course
from src.db.resource_authors import (
    ResourceAuthor,
    ResourceAuthorshipEnum,
    ResourceAuthorshipStatusEnum,
)
from src.db.reviews.reviews import (
    CourseReview,
    CourseReviewCreate,
    CourseReviewListResult,
    CourseReviewReadPublic,
    CourseReviewStatusEnum,
    CourseReviewUpdate,
    RatingDistribution,
    RatingSummary,
    ReviewVote,
)
from src.db.trail_runs import TrailRun
from src.db.users import AnonymousUser, APITokenUser, PublicUser, User
from src.security.auth import resolve_acting_user_id
from src.security.org_auth import is_org_admin, is_org_member
from src.security.rbac import authorization_verify_if_user_is_anon

logger = logging.getLogger(__name__)

CurrentUser = Union[PublicUser, AnonymousUser, APITokenUser]

# Authorships that count as "the course creator" for the response feature.
_RESPONDER_AUTHORSHIPS = (
    ResourceAuthorshipEnum.CREATOR,
    ResourceAuthorshipEnum.MAINTAINER,
)

# These states all originate from a settled PAID order and still retain the
# learner's entitlement. Fully refunded orders are deliberately excluded.
_VERIFIED_PAID_ORDER_STATUSES = (
    OrderStatus.PAID,
    OrderStatus.REFUND_PENDING,
    OrderStatus.PARTIALLY_REFUNDED,
)


def _now() -> str:
    return str(datetime.now())


async def _get_course_or_404(course_uuid: str, db_session: AsyncSession) -> Course:
    course = (
        await db_session.execute(
            select(Course).where(Course.course_uuid == course_uuid)
        )
    ).scalars().first()
    if not course:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Course not found"
        )
    return course


async def _get_review_or_404(review_uuid: str, db_session: AsyncSession) -> CourseReview:
    review = (
        await db_session.execute(
            select(CourseReview).where(CourseReview.review_uuid == review_uuid)
        )
    ).scalars().first()
    if not review:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Review not found"
        )
    return review


def _api_token_matches_org(current_user: CurrentUser, org_id: int) -> bool:
    """Whether an org-scoped API token is bound to ``org_id``.

    Review routes are UUID-keyed, so the global request boundary cannot infer an
    organization from their path parameters. Session users are not org-bound;
    their operation-specific membership/authorship checks still apply.
    """
    return not isinstance(current_user, APITokenUser) or current_user.org_id == org_id


def _require_api_token_org(
    current_user: CurrentUser, org_id: int, resource: str
) -> None:
    """Fail closed without confirming a cross-org UUID exists."""
    if not _api_token_matches_org(current_user, org_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"{resource} not found"
        )


async def _get_course_for_review_read(
    course_uuid: str,
    current_user: CurrentUser,
    db_session: AsyncSession,
) -> tuple[Course, bool]:
    """Return a readable course and whether the caller is owning-org staff.

    Public review reads require both publication and the explicit public flag.
    Owning organization staff retain authenticated access to hidden courses for
    moderation. Everyone else receives the same 404 as an unknown course, so
    draft/private course UUIDs cannot be used as an existence oracle.
    """
    course = await _get_course_or_404(course_uuid, db_session)
    acting_user_id = resolve_acting_user_id(current_user)
    token_is_in_course_org = _api_token_matches_org(current_user, course.org_id)
    is_staff = (
        bool(acting_user_id)
        and token_is_in_course_org
        and await is_org_admin(acting_user_id, course.org_id, db_session)
    )
    if is_staff or (course.public and course.published):
        return course, bool(is_staff)
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Course not found"
    )


async def _get_public_visible_review_or_404(
    review_uuid: str, db_session: AsyncSession
) -> CourseReview:
    """Load only a review eligible for platform-global public interaction."""
    review = (
        await db_session.execute(
            select(CourseReview)
            .join(Course, Course.id == CourseReview.course_id)
            .where(
                CourseReview.review_uuid == review_uuid,
                CourseReview.status == CourseReviewStatusEnum.VISIBLE,
                Course.public == True,  # noqa: E712
                Course.published == True,  # noqa: E712
            )
        )
    ).scalars().first()
    if not review:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Review not found"
        )
    return review


async def _has_verified_paid_purchase(
    user_id: int, course_id: int, db_session: AsyncSession
) -> bool:
    """Return whether commerce proves a settled, still-entitled purchase."""
    order_id = (
        await db_session.execute(
            select(Order.id)
            .join(
                TrailRun,
                (TrailRun.user_id == Order.user_id)
                & (TrailRun.course_id == Order.course_id)
                & (TrailRun.org_id == Order.org_id),
            )
            .where(
                Order.user_id == user_id,
                Order.course_id == course_id,
                Order.status.in_(_VERIFIED_PAID_ORDER_STATUSES),  # type: ignore[attr-defined]
                Order.paid_at.is_not(None),  # type: ignore[union-attr]
                Order.total_minor > 0,
            )
        )
    ).scalars().first()
    return order_id is not None


async def is_enrolled_in_course(
    user_id: int, course_id: int, db_session: AsyncSession
) -> bool:
    """True when the user has a trail run for this course.

    A ``TrailRun`` is created when a user enrolls in / starts a course, so its
    presence is the server-side proof of enrollment. Status is not filtered:
    completed, paused and cancelled runs all mean the user did take the course
    and may review it.
    """
    run = (
        await db_session.execute(
            select(TrailRun.id).where(
                TrailRun.user_id == user_id,
                TrailRun.course_id == course_id,
            )
        )
    ).scalars().first()
    return run is not None


async def is_course_responder(
    user_id: int, course_uuid: str, db_session: AsyncSession
) -> bool:
    """True when the user is an ACTIVE creator/maintainer of the course."""
    author = (
        await db_session.execute(
            select(ResourceAuthor.id).where(
                ResourceAuthor.resource_uuid == course_uuid,
                ResourceAuthor.user_id == user_id,
                ResourceAuthor.authorship.in_(_RESPONDER_AUTHORSHIPS),  # type: ignore[attr-defined]
                ResourceAuthor.authorship_status
                == ResourceAuthorshipStatusEnum.ACTIVE,
            )
        )
    ).scalars().first()
    return author is not None


async def _require_not_anonymous(current_user: CurrentUser) -> int:
    """Reject anonymous callers and return the acting user id."""
    await authorization_verify_if_user_is_anon(current_user.id)
    user_id = resolve_acting_user_id(current_user)
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You should be logged in to perform this action",
        )
    return user_id


def _to_public(
    review: CourseReview,
    author: Optional[User] = None,
    voted_helpful: Optional[bool] = None,
    verified_purchase: bool = False,
) -> CourseReviewReadPublic:
    """Project a review for public consumption.

    SECURITY: only display fields of the author are copied across — never
    ``email`` or the internal ``user_id``.
    """
    return CourseReviewReadPublic(
        review_uuid=review.review_uuid,
        rating=review.rating,
        body=review.body,
        status=review.status,
        # The legacy persisted field records TrailRun enrollment only.
        verified_enrollment=review.verified_purchase,
        verified_purchase=verified_purchase,
        creator_response=review.creator_response,
        creator_response_at=review.creator_response_at,
        helpful_count=review.helpful_count,
        creation_date=review.creation_date,
        update_date=review.update_date,
        author_user_uuid=(author.user_uuid if author else ""),
        author_username=(author.username if author else ""),
        author_first_name=(author.first_name if author else ""),
        author_last_name=(author.last_name if author else ""),
        author_avatar_image=(author.avatar_image if author else ""),
        voted_helpful=voted_helpful,
    )


async def create_review(
    request: Request,
    course_uuid: str,
    review_payload: CourseReviewCreate,
    current_user: CurrentUser,
    db_session: AsyncSession,
) -> CourseReviewReadPublic:
    """Create the calling user's review of a course.

    Requires an authenticated caller who is enrolled in the course. One review
    per user per course.
    """
    user_id = await _require_not_anonymous(current_user)
    course = await _get_course_or_404(course_uuid, db_session)
    _require_api_token_org(current_user, course.org_id, "Course")

    if review_payload.rating < 1 or review_payload.rating > 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Rating must be between 1 and 5",
        )

    # SECURITY: enrollment is resolved from our own tables, never from the
    # request body. A foreign caller probing a hidden UUID gets the same 404 as
    # an unknown course; owning staff retain a useful enrollment error.
    enrolled = await is_enrolled_in_course(user_id, course.id, db_session)  # type: ignore[arg-type]
    if not enrolled:
        is_staff = await is_org_admin(user_id, course.org_id, db_session)
        if not (course.public and course.published) and not is_staff:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Course not found"
            )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You must be enrolled in this course to review it",
        )

    existing = (
        await db_session.execute(
            select(CourseReview).where(
                CourseReview.course_id == course.id,
                CourseReview.user_id == user_id,
            )
        )
    ).scalars().first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You have already reviewed this course",
        )

    now = _now()
    review = CourseReview(
        rating=review_payload.rating,
        body=review_payload.body,
        org_id=course.org_id,
        course_id=course.id,  # type: ignore[arg-type]
        user_id=user_id,
        review_uuid=f"review_{uuid4()}",
        status=CourseReviewStatusEnum.VISIBLE,
        # Legacy column: enrollment was just verified above. Despite its old
        # name this is not evidence of payment.
        verified_purchase=True,
        helpful_count=0,
        creation_date=now,
        update_date=now,
    )
    try:
        db_session.add(review)
        await db_session.commit()
    except IntegrityError:
        # Lost the race against a concurrent submit; the unique constraint held.
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You have already reviewed this course",
        )

    await db_session.refresh(review)
    author = (
        await db_session.execute(select(User).where(User.id == user_id))
    ).scalars().first()
    paid = await _has_verified_paid_purchase(user_id, course.id, db_session)  # type: ignore[arg-type]
    return _to_public(review, author, verified_purchase=paid)


async def update_review(
    request: Request,
    review_uuid: str,
    review_payload: CourseReviewUpdate,
    current_user: CurrentUser,
    db_session: AsyncSession,
) -> CourseReviewReadPublic:
    """Update a review. Only the review's author may do this."""
    user_id = await _require_not_anonymous(current_user)
    review = await _get_review_or_404(review_uuid, db_session)
    _require_api_token_org(current_user, review.org_id, "Review")

    # SECURITY: authorship is the only path to editing content. Staff moderate
    # via ``moderate_review``; they do not rewrite a learner's words.
    if review.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only edit your own review",
        )

    if review_payload.rating is not None:
        if review_payload.rating < 1 or review_payload.rating > 5:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Rating must be between 1 and 5",
            )
        review.rating = review_payload.rating
    if review_payload.body is not None:
        review.body = review_payload.body

    review.update_date = _now()
    db_session.add(review)
    await db_session.commit()
    await db_session.refresh(review)

    author = (
        await db_session.execute(select(User).where(User.id == user_id))
    ).scalars().first()
    paid = await _has_verified_paid_purchase(user_id, review.course_id, db_session)
    return _to_public(review, author, verified_purchase=paid)


async def delete_review(
    request: Request,
    review_uuid: str,
    current_user: CurrentUser,
    db_session: AsyncSession,
) -> dict:
    """Delete a review. Allowed for the author or for org staff."""
    user_id = await _require_not_anonymous(current_user)
    review = await _get_review_or_404(review_uuid, db_session)
    _require_api_token_org(current_user, review.org_id, "Review")

    is_author = review.user_id == user_id
    is_staff = await is_org_admin(user_id, review.org_id, db_session)
    if not (is_author or is_staff):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only delete your own review",
        )

    await db_session.delete(review)
    await db_session.commit()
    return {"detail": "Review deleted"}


async def list_reviews_for_course(
    request: Request,
    course_uuid: str,
    current_user: CurrentUser,
    db_session: AsyncSession,
    page: int = 1,
    limit: int = 10,
) -> CourseReviewListResult:
    """List a course's reviews, newest first.

    Non-staff callers only ever see visible reviews of public, published courses.
    Owning-org staff may read every moderation state on hidden courses. Paid
    verification is joined into the page query, so projection remains N+1-free.
    """
    limit = min(max(limit, 1), 50)
    page = max(page, 1)
    course, is_staff = await _get_course_for_review_read(
        course_uuid, current_user, db_session
    )

    acting_user_id = resolve_acting_user_id(current_user)
    is_anon = isinstance(current_user, AnonymousUser) or not acting_user_id

    # At most one row per paid user. Joining this projection avoids one commerce
    # lookup per review while keeping the public DTO's compatibility field true
    # only for settled, still-entitled orders.
    paid_users = (
        select(Order.user_id.label("user_id"))
        .join(
            TrailRun,
            (TrailRun.user_id == Order.user_id)
            & (TrailRun.course_id == Order.course_id)
            & (TrailRun.org_id == Order.org_id),
        )
        .where(
            Order.course_id == course.id,
            Order.status.in_(_VERIFIED_PAID_ORDER_STATUSES),  # type: ignore[attr-defined]
            Order.paid_at.is_not(None),  # type: ignore[union-attr]
            Order.total_minor > 0,
        )
        .distinct()
        .subquery()
    )
    query = (
        select(
            CourseReview,
            User,
            paid_users.c.user_id.is_not(None).label("verified_purchase"),
        )
        .join(User, User.id == CourseReview.user_id)
        .outerjoin(paid_users, paid_users.c.user_id == CourseReview.user_id)
        .where(CourseReview.course_id == course.id)
    )
    if not is_staff:
        query = query.where(CourseReview.status == CourseReviewStatusEnum.VISIBLE)

    query = query.order_by(CourseReview.creation_date.desc())  # type: ignore[attr-defined]

    total = (
        await db_session.execute(
            select(func.count()).select_from(query.order_by(None).subquery())
        )
    ).scalar_one()

    offset = (page - 1) * limit
    rows = (await db_session.execute(query.offset(offset).limit(limit))).all()

    # Resolve the caller's own votes for just this page, in one query, so the UI
    # can render toggle state without N+1 lookups.
    voted_ids: set[int] = set()
    if not is_anon:
        review_ids = [review.id for review, _author, _paid in rows]
        if review_ids:
            voted_ids = set(
                (
                    await db_session.execute(
                        select(ReviewVote.review_id).where(
                            ReviewVote.review_id.in_(review_ids),  # type: ignore[attr-defined]
                            ReviewVote.user_id == acting_user_id,
                            ReviewVote.helpful == True,  # noqa: E712
                        )
                    )
                ).scalars().all()
            )

    reviews = [
        _to_public(
            review,
            author,
            voted_helpful=(None if is_anon else review.id in voted_ids),
            verified_purchase=bool(paid),
        )
        for review, author, paid in rows
    ]

    return CourseReviewListResult(
        reviews=reviews, total=int(total), page=page, limit=limit
    )


async def get_rating_summary(
    request: Request,
    course_uuid: str,
    current_user: CurrentUser,
    db_session: AsyncSession,
) -> RatingSummary:
    """Average rating, total, and 1-5 distribution for a course.

    Computed entirely in SQL with a single aggregate query — no review rows are
    loaded into Python. Only ``visible`` reviews count towards public numbers.
    """
    course, _is_staff = await _get_course_for_review_read(
        course_uuid, current_user, db_session
    )

    def _star(value: int):
        return func.sum(case((CourseReview.rating == value, 1), else_=0))

    row = (
        await db_session.execute(
            select(
                func.avg(CourseReview.rating),
                func.count(CourseReview.id),
                _star(1),
                _star(2),
                _star(3),
                _star(4),
                _star(5),
            ).where(
                CourseReview.course_id == course.id,
                CourseReview.status == CourseReviewStatusEnum.VISIBLE,
            )
        )
    ).one()

    avg, count, s1, s2, s3, s4, s5 = row
    total = int(count or 0)

    return RatingSummary(
        course_uuid=course_uuid,
        # None (not 0.0) when unrated, so the UI can distinguish "no reviews"
        # from a genuine zero.
        average_rating=(round(float(avg), 2) if total and avg is not None else None),
        total_reviews=total,
        distribution=RatingDistribution(
            one=int(s1 or 0),
            two=int(s2 or 0),
            three=int(s3 or 0),
            four=int(s4 or 0),
            five=int(s5 or 0),
        ),
    )


async def respond_to_review(
    request: Request,
    review_uuid: str,
    response_body: str,
    current_user: CurrentUser,
    db_session: AsyncSession,
) -> CourseReviewReadPublic:
    """Attach the course creator's public response to a review."""
    user_id = await _require_not_anonymous(current_user)
    review = await _get_review_or_404(review_uuid, db_session)
    _require_api_token_org(current_user, review.org_id, "Review")

    course = (
        await db_session.execute(select(Course).where(Course.id == review.course_id))
    ).scalars().first()
    if not course:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Course not found"
        )

    # SECURITY: the response slot belongs to the course creator/maintainer.
    # Org staff who are not authors of this course do not get to speak in the
    # creator's voice.
    if not await is_course_responder(user_id, course.course_uuid, db_session):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the course creator can respond to reviews",
        )

    review.creator_response = response_body
    review.creator_response_at = _now()
    review.update_date = _now()
    db_session.add(review)
    await db_session.commit()
    await db_session.refresh(review)

    author = (
        await db_session.execute(select(User).where(User.id == review.user_id))
    ).scalars().first()
    paid = await _has_verified_paid_purchase(
        review.user_id, review.course_id, db_session
    )
    return _to_public(review, author, verified_purchase=paid)


async def toggle_helpful_vote(
    request: Request,
    review_uuid: str,
    current_user: CurrentUser,
    db_session: AsyncSession,
) -> dict:
    """Toggle the calling user's "helpful" vote on a review.

    Voting is intentionally platform-global: any authenticated user may vote
    regardless of organization membership. The review must nevertheless be
    visible and belong to a public, published course; hidden UUIDs return the
    same 404 as unknown reviews. One vote per user per review is guaranteed by a
    unique constraint, and the denormalized count changes in the same transaction.
    """
    user_id = await _require_not_anonymous(current_user)
    review = await _get_public_visible_review_or_404(review_uuid, db_session)

    existing = (
        await db_session.execute(
            select(ReviewVote).where(
                ReviewVote.review_id == review.id,
                ReviewVote.user_id == user_id,
            )
        )
    ).scalars().first()

    if existing:
        await db_session.delete(existing)
        await db_session.execute(
            sql_update(CourseReview)
            .where(CourseReview.id == review.id)
            # Floor at zero so a stale/duplicated decrement can't drive the
            # denormalised counter negative.
            .values(
                helpful_count=case(
                    (CourseReview.helpful_count > 0, CourseReview.helpful_count - 1),
                    else_=0,
                )
            )
        )
        await db_session.commit()
        await db_session.refresh(review)
        return {"voted_helpful": False, "helpful_count": review.helpful_count}

    vote = ReviewVote(
        review_id=review.id,  # type: ignore[arg-type]
        user_id=user_id,
        helpful=True,
        vote_uuid=f"reviewvote_{uuid4()}",
        creation_date=_now(),
    )
    try:
        db_session.add(vote)
        await db_session.execute(
            sql_update(CourseReview)
            .where(CourseReview.id == review.id)
            .values(helpful_count=CourseReview.helpful_count + 1)
        )
        await db_session.commit()
    except IntegrityError:
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You have already voted on this review",
        )

    await db_session.refresh(review)
    return {"voted_helpful": True, "helpful_count": review.helpful_count}


async def report_review(
    request: Request,
    review_uuid: str,
    current_user: CurrentUser,
    db_session: AsyncSession,
) -> dict:
    """Flag a review for moderation.

    Any authenticated org member may report. The review is moved to
    ``under_review`` (hiding it from public listings) pending a staff decision;
    an already-moderated review is left as-is.
    """
    user_id = await _require_not_anonymous(current_user)
    review = await _get_review_or_404(review_uuid, db_session)
    _require_api_token_org(current_user, review.org_id, "Review")

    if not await is_org_member(user_id, review.org_id, db_session):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You must be a member of this organization to report a review",
        )

    if review.status == CourseReviewStatusEnum.VISIBLE:
        review.status = CourseReviewStatusEnum.UNDER_REVIEW
        review.update_date = _now()
        db_session.add(review)
        await db_session.commit()
        await db_session.refresh(review)

    return {"review_uuid": review.review_uuid, "status": review.status}


async def moderate_review(
    request: Request,
    review_uuid: str,
    new_status: CourseReviewStatusEnum,
    current_user: CurrentUser,
    db_session: AsyncSession,
) -> CourseReviewReadPublic:
    """Set a review's moderation status. Org staff only."""
    user_id = await _require_not_anonymous(current_user)
    review = await _get_review_or_404(review_uuid, db_session)
    _require_api_token_org(current_user, review.org_id, "Review")

    # SECURITY: moderation is staff-only; membership or authorship is not
    # enough to hide or restore someone else's review.
    if not await is_org_admin(user_id, review.org_id, db_session):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only organization staff can moderate reviews",
        )

    review.status = new_status
    review.update_date = _now()
    db_session.add(review)
    await db_session.commit()
    await db_session.refresh(review)

    author = (
        await db_session.execute(select(User).where(User.id == review.user_id))
    ).scalars().first()
    paid = await _has_verified_paid_purchase(
        review.user_id, review.course_id, db_session
    )
    return _to_public(review, author, verified_purchase=paid)
