from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field as PydanticField
from sqlalchemy import (
    Column,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlmodel import Field, SQLModel


class CourseReviewStatusEnum(str, Enum):
    """Moderation state of a review.

    ``VISIBLE`` is the only state shown to non-staff readers.
    ``UNDER_REVIEW`` is set when a review is reported and awaits a decision;
    ``REMOVED`` is the terminal moderated state. Reported and removed reviews
    are kept (not deleted) so moderation is auditable.
    """

    VISIBLE = "visible"
    UNDER_REVIEW = "under_review"
    REMOVED = "removed"


class CourseReviewBase(SQLModel):
    # 1-5. Enforced at the API boundary by the ``CourseReviewCreate`` /
    # ``CourseReviewUpdate`` payloads (ge=1, le=5) and re-checked in the
    # service, which is the only path that writes this column.
    rating: int
    body: Optional[str] = Field(default=None, sa_column=Column(Text))


class CourseReview(CourseReviewBase, table=True):
    __table_args__ = (
        # One review per user per course. The service does a check-then-insert,
        # which races under concurrent submits (double-clicked "submit"); the
        # DB constraint closes that window and the service converts the
        # resulting IntegrityError into a 400.
        UniqueConstraint("course_id", "user_id", name="uq_coursereview_course_user"),
        Index("ix_coursereview_org_id", "org_id"),
        Index("ix_coursereview_course_id", "course_id"),
        Index("ix_coursereview_user_id", "user_id"),
        # Covers the hot read path: visible reviews for one course, newest first.
        Index("ix_coursereview_course_status_created", "course_id", "status", "creation_date"),
    )
    id: Optional[int] = Field(default=None, primary_key=True)
    rating: int = Field(sa_column=Column(Integer, nullable=False))
    org_id: int = Field(
        sa_column=Column(Integer, ForeignKey("organization.id", ondelete="CASCADE"))
    )
    course_id: int = Field(
        sa_column=Column(Integer, ForeignKey("course.id", ondelete="CASCADE"))
    )
    user_id: int = Field(
        sa_column=Column(Integer, ForeignKey("user.id", ondelete="CASCADE"))
    )
    review_uuid: str = Field(default="", index=True)
    status: CourseReviewStatusEnum = Field(
        default=CourseReviewStatusEnum.VISIBLE,
        sa_column=Column(
            SAEnum(CourseReviewStatusEnum, name="course_review_status"),
            nullable=False,
            default=CourseReviewStatusEnum.VISIBLE,
        ),
    )
    # Legacy column name retained to avoid a schema migration. The value is set
    # from server-side TrailRun state and therefore means verified enrollment,
    # not payment. Public DTOs expose it under the truthful
    # ``verified_enrollment`` name; ``verified_purchase`` is computed from
    # commerce orders instead.
    verified_purchase: bool = Field(default=False)
    creator_response: Optional[str] = Field(default=None, sa_column=Column(Text))
    creator_response_at: Optional[str] = Field(default=None)
    # Denormalised count of helpful votes, kept in step with ReviewVote rows by
    # the vote service inside a single transaction.
    helpful_count: int = Field(default=0)
    creation_date: str = ""
    update_date: str = ""


class ReviewVote(SQLModel, table=True):
    __tablename__ = "reviewvote"
    __table_args__ = (
        # One vote per user per review; the toggle path relies on this.
        UniqueConstraint("review_id", "user_id", name="uq_reviewvote_review_user"),
        Index("ix_reviewvote_review_id", "review_id"),
        Index("ix_reviewvote_user_id", "user_id"),
    )
    id: Optional[int] = Field(default=None, primary_key=True)
    review_id: int = Field(
        sa_column=Column(Integer, ForeignKey("coursereview.id", ondelete="CASCADE"))
    )
    user_id: int = Field(
        sa_column=Column(Integer, ForeignKey("user.id", ondelete="CASCADE"))
    )
    helpful: bool = Field(default=True)
    vote_uuid: str = Field(default="", index=True)
    creation_date: str = ""


class CourseReviewCreate(SQLModel):
    rating: int = PydanticField(ge=1, le=5)
    body: Optional[str] = None


class CourseReviewUpdate(SQLModel):
    rating: Optional[int] = PydanticField(default=None, ge=1, le=5)
    body: Optional[str] = None


class CreatorResponseUpdate(SQLModel):
    creator_response: str


class ReviewModerationUpdate(SQLModel):
    status: CourseReviewStatusEnum


class CourseReviewReadPublic(BaseModel):
    """Public projection of a review.

    SECURITY: deliberately omits ``user_id``, ``org_id`` and the reviewer's
    email. Reviews are readable by anonymous visitors on public course pages,
    so the author is identified only by display name / username / avatar and
    the public ``user_uuid``. Do not add ``UserRead`` (or any field carrying
    email, signup_method, is_superadmin or extra_metadata) to this model.
    """

    review_uuid: str
    rating: int
    body: Optional[str] = None
    status: CourseReviewStatusEnum
    # Enrollment and purchase are deliberately separate claims. The legacy
    # database column called ``verified_purchase`` proves only TrailRun-backed
    # enrollment; the service maps it here. The compatibility
    # ``verified_purchase`` field is true only when commerce has a settled order.
    verified_enrollment: bool = False
    verified_purchase: bool = False
    creator_response: Optional[str] = None
    creator_response_at: Optional[str] = None
    helpful_count: int = 0
    creation_date: str = ""
    update_date: str = ""
    # Author display fields only — no email, no internal id.
    author_user_uuid: str = ""
    author_username: str = ""
    author_first_name: str = ""
    author_last_name: str = ""
    author_avatar_image: Optional[str] = ""
    # Whether the calling user has voted this review helpful. None for
    # anonymous callers.
    voted_helpful: Optional[bool] = None


class CourseReviewRead(CourseReviewReadPublic):
    """Staff/author projection: adds the ids used by moderation tooling."""

    id: int
    org_id: int
    course_id: int
    user_id: int


class RatingDistribution(BaseModel):
    """Count of reviews per star value."""

    one: int = 0
    two: int = 0
    three: int = 0
    four: int = 0
    five: int = 0


class RatingSummary(BaseModel):
    course_uuid: str = ""
    # None when a course has no visible reviews — distinct from 0.0, which
    # would misrepresent "unrated" as "rated zero".
    average_rating: Optional[float] = None
    total_reviews: int = 0
    distribution: RatingDistribution = RatingDistribution()


class CourseReviewListResult(BaseModel):
    """One page of reviews plus the unpaginated total for the same filter."""

    reviews: list[CourseReviewReadPublic] = []
    total: int = 0
    page: int = 1
    limit: int = 10
