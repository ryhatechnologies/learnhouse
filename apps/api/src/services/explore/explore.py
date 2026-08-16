from collections.abc import Sequence
from typing import Optional

from fastapi import HTTPException, Request
from sqlalchemy import String, cast, func, literal, or_
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.db.courses.courses import Course
from src.db.explore import (
    ExploreAuthorRead,
    ExploreCourseRead,
    ExploreOrganizationRead,
    ExplorePage,
)
from src.db.organizations import Organization
from src.db.resource_authors import (
    ResourceAuthor,
    ResourceAuthorshipStatusEnum,
)
from src.db.users import User
from src.services.search.normalization import (
    LIKE_ESCAPE_CHAR,
    build_like_pattern,
    normalize_search_term,
)


_MAX_PAGE = 10_000
_MAX_LIMIT = 50


def _visible_course_conditions():
    """The single marketplace visibility policy for every course query."""
    return (
        Organization.explore.is_(True),
        Course.public.is_(True),
        Course.published.is_(True),
    )


def _get_sort_expression(salt: str):
    if not salt:
        return Organization.name

    import re

    if not re.fullmatch(r"[a-zA-Z0-9_-]+", salt):
        return Organization.name
    return func.md5(func.concat(literal(salt), cast(Organization.id, String)))


def _bounded_page(page: int, limit: int) -> tuple[int, int]:
    return min(max(page, 1), _MAX_PAGE), min(max(limit, 1), _MAX_LIMIT)


async def _paginate(db_session: AsyncSession, statement, page: int, limit: int):
    total_statement = select(func.count()).select_from(statement.order_by(None).subquery())
    total = int((await db_session.execute(total_statement)).scalar_one())
    rows = (
        await db_session.execute(
            statement.offset((page - 1) * limit).limit(limit)
        )
    ).all()
    return rows, total


async def _authors_by_course(
    db_session: AsyncSession, courses: Sequence[Course]
) -> dict[str, list[ExploreAuthorRead]]:
    course_uuids = [course.course_uuid for course in courses]
    if not course_uuids:
        return {}

    statement = (
        select(ResourceAuthor.resource_uuid, User)
        .join(User, ResourceAuthor.user_id == User.id)
        .where(
            ResourceAuthor.resource_uuid.in_(course_uuids),
            ResourceAuthor.authorship_status == ResourceAuthorshipStatusEnum.ACTIVE,
        )
        .order_by(ResourceAuthor.creation_date, ResourceAuthor.id)
    )
    rows = (await db_session.execute(statement)).all()
    authors: dict[str, list[ExploreAuthorRead]] = {}
    for resource_uuid, user in rows:
        authors.setdefault(resource_uuid, []).append(
            ExploreAuthorRead.model_validate(user)
        )
    return authors


def _organization_read(org: Organization) -> ExploreOrganizationRead:
    return ExploreOrganizationRead.model_validate(org)


def _course_read(
    course: Course,
    org: Organization,
    authors: dict[str, list[ExploreAuthorRead]],
) -> ExploreCourseRead:
    return ExploreCourseRead(
        course_uuid=course.course_uuid,
        name=course.name,
        description=course.description,
        about=course.about,
        learnings=course.learnings,
        tags=course.tags,
        thumbnail_type=course.thumbnail_type,
        thumbnail_image=course.thumbnail_image,
        thumbnail_video=course.thumbnail_video,
        organization=_organization_read(org),
        authors=authors.get(course.course_uuid, []),
    )


async def _course_page(
    db_session: AsyncSession,
    statement,
    page: int,
    limit: int,
) -> ExplorePage[ExploreCourseRead]:
    page, limit = _bounded_page(page, limit)
    rows, total = await _paginate(db_session, statement, page, limit)
    courses = [course for course, _org in rows]
    authors = await _authors_by_course(db_session, courses)
    return ExplorePage[ExploreCourseRead](
        items=[_course_read(course, org, authors) for course, org in rows],
        total=total,
        page=page,
        limit=limit,
    )


async def get_courses_for_explore(
    request: Request,
    db_session: AsyncSession,
    page: int = 1,
    limit: int = 20,
) -> ExplorePage[ExploreCourseRead]:
    statement = (
        select(Course, Organization)
        .join(Organization, Course.org_id == Organization.id)
        .where(*_visible_course_conditions())
        .order_by(Course.creation_date.desc(), Course.id.desc())
    )
    return await _course_page(db_session, statement, page, limit)


async def search_courses_for_explore(
    request: Request,
    db_session: AsyncSession,
    search_query: str,
    page: int = 1,
    limit: int = 20,
) -> ExplorePage[ExploreCourseRead]:
    pattern = build_like_pattern(search_query)
    statement = (
        select(Course, Organization)
        .join(Organization, Course.org_id == Organization.id)
        .where(
            *_visible_course_conditions(),
            or_(
                Course.name.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
                Course.description.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
                Course.about.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
                Course.learnings.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
                Course.tags.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
                Organization.name.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
            ),
        )
        .order_by(Course.creation_date.desc(), Course.id.desc())
    )
    return await _course_page(db_session, statement, page, limit)


async def get_orgs_for_explore(
    request: Request,
    db_session: AsyncSession,
    page: int = 1,
    limit: int = 10,
    label: str = "",
    salt: str = "",
) -> ExplorePage[ExploreOrganizationRead]:
    page, limit = _bounded_page(page, limit)
    statement = select(Organization).where(Organization.explore.is_(True))
    if label and label != "all":
        statement = statement.where(Organization.label == label)
    statement = statement.order_by(_get_sort_expression(salt), Organization.id)

    total_statement = select(func.count()).select_from(statement.order_by(None).subquery())
    total = int((await db_session.execute(total_statement)).scalar_one())
    orgs = (
        await db_session.execute(
            statement.offset((page - 1) * limit).limit(limit)
        )
    ).scalars().all()
    return ExplorePage[ExploreOrganizationRead](
        items=[_organization_read(org) for org in orgs],
        total=total,
        page=page,
        limit=limit,
    )


async def get_courses_for_an_org_explore(
    request: Request,
    db_session: AsyncSession,
    org_uuid: str,
    page: int = 1,
    limit: int = 30,
) -> ExplorePage[ExploreCourseRead]:
    org = (
        await db_session.execute(
            select(Organization).where(
                Organization.org_uuid == org_uuid,
                Organization.explore.is_(True),
            )
        )
    ).scalars().first()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")

    statement = (
        select(Course, Organization)
        .join(Organization, Course.org_id == Organization.id)
        .where(
            Organization.id == org.id,
            *_visible_course_conditions(),
        )
        .order_by(Course.creation_date.desc(), Course.id.desc())
    )
    return await _course_page(db_session, statement, page, limit)


async def get_course_for_explore(
    request: Request,
    course_uuid: str,
    db_session: AsyncSession,
) -> ExploreCourseRead:
    row = (
        await db_session.execute(
            select(Course, Organization)
            .join(Organization, Course.org_id == Organization.id)
            .where(
                Course.course_uuid == course_uuid,
                *_visible_course_conditions(),
            )
        )
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Course not found")

    course, org = row
    authors = await _authors_by_course(db_session, [course])
    return _course_read(course, org, authors)


async def search_orgs_for_explore(
    request: Request,
    db_session: AsyncSession,
    search_query: str,
    label: Optional[str] = None,
    page: int = 1,
    limit: int = 10,
    salt: str = "",
) -> ExplorePage[ExploreOrganizationRead]:
    page, limit = _bounded_page(page, limit)
    search_terms = normalize_search_term(search_query).split()
    statement = select(Organization).where(Organization.explore.is_(True))
    for term in search_terms:
        pattern = build_like_pattern(term)
        statement = statement.where(
            or_(
                Organization.name.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
                Organization.about.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
                Organization.description.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
                Organization.label.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
            )
        )
    if label and label != "all":
        statement = statement.where(Organization.label == label)
    statement = statement.order_by(_get_sort_expression(salt), Organization.id)

    total_statement = select(func.count()).select_from(statement.order_by(None).subquery())
    total = int((await db_session.execute(total_statement)).scalar_one())
    orgs = (
        await db_session.execute(
            statement.offset((page - 1) * limit).limit(limit)
        )
    ).scalars().all()
    return ExplorePage[ExploreOrganizationRead](
        items=[_organization_read(org) for org in orgs],
        total=total,
        page=page,
        limit=limit,
    )


async def get_org_for_explore(
    request: Request,
    org_slug: str,
    db_session: AsyncSession,
) -> ExploreOrganizationRead:
    org = (
        await db_session.execute(
            select(Organization).where(
                Organization.slug == org_slug,
                Organization.explore.is_(True),
            )
        )
    ).scalars().first()
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    return _organization_read(org)
