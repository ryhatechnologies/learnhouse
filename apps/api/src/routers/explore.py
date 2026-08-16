from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from src.core.events.database import get_db_session
from src.db.explore import ExploreCourseRead, ExploreOrganizationRead, ExplorePage
from src.services.explore.explore import (
    get_course_for_explore,
    get_courses_for_an_org_explore,
    get_courses_for_explore,
    get_org_for_explore,
    get_orgs_for_explore,
    search_courses_for_explore,
    search_orgs_for_explore,
)


router = APIRouter()


@router.get("/courses", response_model=ExplorePage[ExploreCourseRead])
async def api_get_courses_for_explore(
    request: Request,
    search: Optional[str] = Query(default=None, min_length=1, max_length=200),
    page: int = Query(default=1, ge=1, le=10_000),
    limit: int = Query(default=20, ge=1, le=50),
    db_session: AsyncSession = Depends(get_db_session),
) -> ExplorePage[ExploreCourseRead]:
    if search is not None:
        return await search_courses_for_explore(
            request, db_session, search, page, limit
        )
    return await get_courses_for_explore(request, db_session, page, limit)


@router.get("/courses/{course_uuid}", response_model=ExploreCourseRead)
async def api_get_course_for_explore(
    request: Request,
    course_uuid: str = Path(min_length=1, max_length=100),
    db_session: AsyncSession = Depends(get_db_session),
) -> ExploreCourseRead:
    return await get_course_for_explore(request, course_uuid, db_session)


@router.get("/organizations", response_model=ExplorePage[ExploreOrganizationRead])
async def api_get_organizations_for_explore(
    request: Request,
    search: Optional[str] = Query(default=None, min_length=1, max_length=200),
    page: int = Query(default=1, ge=1, le=10_000),
    limit: int = Query(default=10, ge=1, le=50),
    label: Optional[str] = Query(default=None, max_length=100),
    salt: str = Query(default="", max_length=100),
    db_session: AsyncSession = Depends(get_db_session),
) -> ExplorePage[ExploreOrganizationRead]:
    if search is not None:
        return await search_orgs_for_explore(
            request, db_session, search, label, page, limit, salt
        )
    return await get_orgs_for_explore(
        request, db_session, page, limit, label or "", salt
    )


@router.get(
    "/organizations/search",
    response_model=ExplorePage[ExploreOrganizationRead],
)
async def api_search_organizations_for_explore(
    request: Request,
    query: Optional[str] = Query(default=None, min_length=1, max_length=200),
    search: Optional[str] = Query(default=None, min_length=1, max_length=200),
    page: int = Query(default=1, ge=1, le=10_000),
    limit: int = Query(default=10, ge=1, le=50),
    label: Optional[str] = Query(default=None, max_length=100),
    salt: str = Query(default="", max_length=100),
    db_session: AsyncSession = Depends(get_db_session),
) -> ExplorePage[ExploreOrganizationRead]:
    search_query = query or search
    if search_query is None:
        raise HTTPException(status_code=422, detail="query is required")
    return await search_orgs_for_explore(
        request, db_session, search_query, label, page, limit, salt
    )


@router.get(
    "/organizations/{org_uuid}/courses",
    response_model=ExplorePage[ExploreCourseRead],
)
async def api_get_courses_for_an_org_explore(
    request: Request,
    org_uuid: str = Path(min_length=1, max_length=100),
    page: int = Query(default=1, ge=1, le=10_000),
    limit: int = Query(default=30, ge=1, le=50),
    db_session: AsyncSession = Depends(get_db_session),
) -> ExplorePage[ExploreCourseRead]:
    return await get_courses_for_an_org_explore(
        request, db_session, org_uuid, page, limit
    )


@router.get("/organizations/{org_slug}", response_model=ExploreOrganizationRead)
async def api_get_org_for_explore(
    request: Request,
    org_slug: str = Path(min_length=1, max_length=100),
    db_session: AsyncSession = Depends(get_db_session),
) -> ExploreOrganizationRead:
    return await get_org_for_explore(request, org_slug, db_session)
