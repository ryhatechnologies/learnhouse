"""Course review and rating endpoints.

Read endpoints (list, summary) admit anonymous callers so public course pages
can render ratings; every write endpoint requires an authenticated session and
authorizes in the service layer (enrollment, authorship, creator, or staff).
"""

from typing import Union

from fastapi import APIRouter, Depends, Query, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from src.core.events.database import get_db_session
from src.db.reviews.reviews import (
    CourseReviewCreate,
    CourseReviewListResult,
    CourseReviewReadPublic,
    CourseReviewUpdate,
    CreatorResponseUpdate,
    RatingSummary,
    ReviewModerationUpdate,
)
from src.db.users import AnonymousUser, APITokenUser, PublicUser
from src.security.auth import get_current_user
from src.services.reviews.reviews import (
    create_review,
    delete_review,
    get_rating_summary,
    list_reviews_for_course,
    moderate_review,
    report_review,
    respond_to_review,
    toggle_helpful_vote,
    update_review,
)

router = APIRouter()


@router.post(
    "/course/{course_uuid}",
    response_model=CourseReviewReadPublic,
    summary="Create a review for a course",
    description=(
        "Create the calling user's review of a course. The caller must be "
        "enrolled in the course (verified server-side) and may hold only one "
        "review per course."
    ),
    responses={
        200: {"description": "The created review.", "model": CourseReviewReadPublic},
        400: {"description": "Invalid rating, or the user already reviewed this course."},
        403: {"description": "Not authenticated, or not enrolled in the course."},
        404: {"description": "Course not found."},
    },
)
async def api_create_review(
    request: Request,
    course_uuid: str,
    review_payload: CourseReviewCreate,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: Union[PublicUser, AnonymousUser, APITokenUser] = Depends(get_current_user),
) -> CourseReviewReadPublic:
    return await create_review(
        request, course_uuid, review_payload, current_user, db_session
    )


@router.get(
    "/course/{course_uuid}",
    response_model=CourseReviewListResult,
    summary="List reviews for a course",
    description=(
        "Paginated list of a course's reviews, newest first. Non-staff callers "
        "may read only public, published courses and see only visible reviews; "
        "owning organization staff may also read hidden courses and moderated "
        "reviews. Reviewer email and internal ids are never returned."
    ),
    responses={
        200: {"description": "One page of reviews.", "model": CourseReviewListResult},
        404: {"description": "Course not found."},
    },
)
async def api_list_reviews(
    request: Request,
    course_uuid: str,
    page: int = Query(default=1, ge=1, description="Page number"),
    limit: int = Query(default=10, ge=1, le=50, description="Items per page (max 50)"),
    db_session: AsyncSession = Depends(get_db_session),
    current_user: Union[PublicUser, AnonymousUser, APITokenUser] = Depends(get_current_user),
) -> CourseReviewListResult:
    return await list_reviews_for_course(
        request, course_uuid, current_user, db_session, page, limit
    )


@router.get(
    "/course/{course_uuid}/summary",
    response_model=RatingSummary,
    summary="Get a course's rating summary",
    description=(
        "Average rating, total count and 1-5 star distribution across the "
        "course's visible reviews. Public callers may read only public, published "
        "courses; owning organization staff retain hidden-course access."
    ),
    responses={
        200: {"description": "Rating summary.", "model": RatingSummary},
        404: {"description": "Course not found."},
    },
)
async def api_get_rating_summary(
    request: Request,
    course_uuid: str,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: Union[PublicUser, AnonymousUser, APITokenUser] = Depends(get_current_user),
) -> RatingSummary:
    return await get_rating_summary(request, course_uuid, current_user, db_session)


@router.put(
    "/{review_uuid}",
    response_model=CourseReviewReadPublic,
    summary="Update your own review",
    description="Update a review's rating and/or body. Only the review's author may do this.",
    responses={
        200: {"description": "The updated review.", "model": CourseReviewReadPublic},
        400: {"description": "Invalid rating."},
        403: {"description": "Caller is not the review's author."},
        404: {"description": "Review not found."},
    },
)
async def api_update_review(
    request: Request,
    review_uuid: str,
    review_payload: CourseReviewUpdate,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: Union[PublicUser, AnonymousUser, APITokenUser] = Depends(get_current_user),
) -> CourseReviewReadPublic:
    return await update_review(
        request, review_uuid, review_payload, current_user, db_session
    )


@router.delete(
    "/{review_uuid}",
    summary="Delete a review",
    description="Delete a review. Allowed for the review's author or organization staff.",
    responses={
        200: {"description": "Review deleted."},
        403: {"description": "Caller is neither the author nor staff."},
        404: {"description": "Review not found."},
    },
)
async def api_delete_review(
    request: Request,
    review_uuid: str,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: Union[PublicUser, AnonymousUser, APITokenUser] = Depends(get_current_user),
) -> dict:
    return await delete_review(request, review_uuid, current_user, db_session)


@router.put(
    "/{review_uuid}/response",
    response_model=CourseReviewReadPublic,
    summary="Respond to a review as the course creator",
    description="Attach a public creator response to a review. Only the course creator or maintainer may do this.",
    responses={
        200: {"description": "The review with the creator response.", "model": CourseReviewReadPublic},
        403: {"description": "Caller is not the course creator."},
        404: {"description": "Review or course not found."},
    },
)
async def api_respond_to_review(
    request: Request,
    review_uuid: str,
    response_payload: CreatorResponseUpdate,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: Union[PublicUser, AnonymousUser, APITokenUser] = Depends(get_current_user),
) -> CourseReviewReadPublic:
    return await respond_to_review(
        request, review_uuid, response_payload.creator_response, current_user, db_session
    )


@router.post(
    "/{review_uuid}/helpful",
    summary="Toggle a helpful vote on a review",
    description=(
        "Toggle the calling user's helpful vote. Voting is platform-global across "
        "organizations, but only visible reviews on public, published courses are "
        "eligible. Hidden and unknown review UUIDs both return 404."
    ),
    responses={
        200: {"description": "New vote state and helpful count."},
        403: {"description": "Not authenticated."},
        404: {"description": "Review not found."},
    },
)
async def api_toggle_helpful_vote(
    request: Request,
    review_uuid: str,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: Union[PublicUser, AnonymousUser, APITokenUser] = Depends(get_current_user),
) -> dict:
    return await toggle_helpful_vote(request, review_uuid, current_user, db_session)


@router.post(
    "/{review_uuid}/report",
    summary="Report a review",
    description=(
        "Flag a review for moderation. Any authenticated member of the review's "
        "organization may report; the review moves to 'under_review' pending a "
        "staff decision."
    ),
    responses={
        200: {"description": "The review's new moderation status."},
        403: {"description": "Not authenticated, or not a member of the organization."},
        404: {"description": "Review not found."},
    },
)
async def api_report_review(
    request: Request,
    review_uuid: str,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: Union[PublicUser, AnonymousUser, APITokenUser] = Depends(get_current_user),
) -> dict:
    return await report_review(request, review_uuid, current_user, db_session)


@router.put(
    "/{review_uuid}/moderate",
    response_model=CourseReviewReadPublic,
    summary="Moderate a review",
    description="Set a review's moderation status (visible / under_review / removed). Organization staff only.",
    responses={
        200: {"description": "The moderated review.", "model": CourseReviewReadPublic},
        403: {"description": "Caller is not organization staff."},
        404: {"description": "Review not found."},
    },
)
async def api_moderate_review(
    request: Request,
    review_uuid: str,
    moderation_payload: ReviewModerationUpdate,
    db_session: AsyncSession = Depends(get_db_session),
    current_user: Union[PublicUser, AnonymousUser, APITokenUser] = Depends(get_current_user),
) -> CourseReviewReadPublic:
    return await moderate_review(
        request, review_uuid, moderation_payload.status, current_user, db_session
    )
