"""Allowlisted response models for the anonymous explore API."""

from typing import Generic, Optional, TypeVar

from pydantic import BaseModel, ConfigDict

from src.db.courses.courses import ThumbnailType


class ExploreAuthorRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    username: str
    first_name: str
    last_name: str
    avatar_image: Optional[str] = ""
    bio: Optional[str] = ""


class ExploreOrganizationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    slug: str
    org_uuid: str
    description: Optional[str] = None
    about: Optional[str] = None
    socials: Optional[dict] = None
    links: Optional[dict] = None
    logo_image: Optional[str] = None
    thumbnail_image: Optional[str] = None
    label: Optional[str] = None


class ExploreCourseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    course_uuid: str
    name: str
    description: Optional[str] = None
    about: Optional[str] = None
    learnings: Optional[str] = None
    tags: Optional[str] = None
    thumbnail_type: Optional[ThumbnailType] = ThumbnailType.IMAGE
    thumbnail_image: Optional[str] = ""
    thumbnail_video: Optional[str] = ""
    organization: ExploreOrganizationRead
    authors: list[ExploreAuthorRead]


ItemT = TypeVar("ItemT")


class ExplorePage(BaseModel, Generic[ItemT]):
    items: list[ItemT]
    total: int
    page: int
    limit: int
