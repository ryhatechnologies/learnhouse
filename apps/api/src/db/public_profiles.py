"""Strict public DTOs for anonymous creator marketplace pages.

These models intentionally do not inherit from any internal user or course model.
Adding an internal field to those models therefore cannot expand this public API.
"""

from pydantic import BaseModel, ConfigDict, Field


class PublicCreatorCourse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    course_uuid: str
    name: str
    description: str | None = None
    thumbnail_image: str | None = None
    organization_slug: str
    organization_uuid: str


class PublicCreatorCoursePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PublicCreatorCourse]
    page: int = Field(ge=1)
    limit: int = Field(ge=1, le=50)
    total: int = Field(ge=0)
    total_pages: int = Field(ge=0)


class PublicCreatorProfile(BaseModel):
    """The complete allowlist for public creator identity."""

    model_config = ConfigDict(extra="forbid")

    public_id: str
    username: str
    display_name: str
    biography: str | None = None
    profile_image: str | None = None
    courses: PublicCreatorCoursePage
