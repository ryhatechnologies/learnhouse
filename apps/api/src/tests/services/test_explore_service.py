"""Tests for src/services/explore/explore.py."""

import pytest
from fastapi import HTTPException
from sqlmodel import select

from src.db.organizations import Organization
from src.services.explore.explore import (
    get_course_for_explore,
    get_courses_for_an_org_explore,
    get_org_for_explore,
    get_orgs_for_explore,
    search_orgs_for_explore,
)


async def _set_explore(db, org, value: bool = True):
    org_row = (
        await db.execute(select(Organization).where(Organization.id == org.id))
    ).scalars().first()
    org_row.explore = value
    db.add(org_row)
    await db.commit()
    return org_row


class TestGetOrgsForExplore:
    @pytest.mark.asyncio
    async def test_returns_empty_when_no_explore_orgs(self, mock_request, db, org):
        result = await get_orgs_for_explore(mock_request, db)
        assert result.items == []
        assert result.total == 0

    @pytest.mark.asyncio
    async def test_returns_explore_orgs(self, mock_request, db, org):
        await _set_explore(db, org)

        result = await get_orgs_for_explore(mock_request, db)
        assert result.total == 1
        assert result.items[0].slug == "test-org"

    @pytest.mark.asyncio
    async def test_label_filter(self, mock_request, db, org):
        org_row = await _set_explore(db, org)
        org_row.label = "tech"
        db.add(org_row)
        await db.commit()

        matching = await get_orgs_for_explore(mock_request, db, label="tech")
        not_matching = await get_orgs_for_explore(mock_request, db, label="other")
        all_labels = await get_orgs_for_explore(mock_request, db, label="all")
        assert matching.total == 1
        assert not_matching.total == 0
        assert all_labels.total == 1

    @pytest.mark.asyncio
    async def test_enforces_max_limit(self, mock_request, db):
        result = await get_orgs_for_explore(mock_request, db, limit=9999)
        assert result.limit == 50


class TestGetCoursesForAnOrgExplore:
    @pytest.mark.asyncio
    async def test_returns_public_courses(self, mock_request, db, org, course):
        await _set_explore(db, org)

        result = await get_courses_for_an_org_explore(
            mock_request, db, org_uuid=org.org_uuid
        )
        assert result.total == 1
        assert result.items[0].name == "Test Course"

    @pytest.mark.asyncio
    async def test_raises_404_for_unknown_org(self, mock_request, db):
        with pytest.raises(HTTPException) as exc:
            await get_courses_for_an_org_explore(
                mock_request, db, org_uuid="nonexistent-uuid"
            )
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_raises_404_for_opted_out_org(self, mock_request, db, org):
        with pytest.raises(HTTPException) as exc:
            await get_courses_for_an_org_explore(
                mock_request, db, org_uuid=org.org_uuid
            )
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_returns_empty_when_no_public_courses(self, mock_request, db, org):
        await _set_explore(db, org)

        result = await get_courses_for_an_org_explore(
            mock_request, db, org_uuid=org.org_uuid
        )
        assert result.items == []
        assert result.total == 0


class TestGetOrgForExplore:
    @pytest.mark.asyncio
    async def test_returns_org_when_opted_in(self, mock_request, db, org):
        await _set_explore(db, org, True)

        result = await get_org_for_explore(mock_request, "test-org", db)
        assert result.slug == "test-org"
        assert result.name == "Test Org"

    @pytest.mark.asyncio
    async def test_raises_404_when_opted_out(self, mock_request, db, org):
        await _set_explore(db, org, False)

        with pytest.raises(HTTPException) as exc:
            await get_org_for_explore(mock_request, "test-org", db)
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_raises_404_for_unknown_slug(self, mock_request, db):
        with pytest.raises(HTTPException) as exc:
            await get_org_for_explore(mock_request, "nonexistent", db)
        assert exc.value.status_code == 404


class TestGetCourseForExplore:
    @pytest.mark.asyncio
    async def test_returns_course_with_no_authors(self, mock_request, db, org, course):
        await _set_explore(db, org)

        result = await get_course_for_explore(mock_request, course.course_uuid, db)
        assert result.name == "Test Course"
        assert result.authors == []

    @pytest.mark.asyncio
    async def test_raises_404_for_unknown_course(self, mock_request, db):
        with pytest.raises(HTTPException) as exc:
            await get_course_for_explore(mock_request, "course_nonexistent", db)
        assert exc.value.status_code == 404


class TestSearchOrgsForExplore:
    @pytest.mark.asyncio
    async def test_returns_empty_for_no_match(self, mock_request, db, org):
        result = await search_orgs_for_explore(
            mock_request, db, search_query="zzznomatch"
        )
        assert result.items == []
        assert result.total == 0

    @pytest.mark.asyncio
    async def test_returns_matching_explore_orgs(self, mock_request, db, org):
        await _set_explore(db, org)

        result = await search_orgs_for_explore(
            mock_request, db, search_query="Test Org"
        )
        assert result.total == 1

    @pytest.mark.asyncio
    async def test_terms_can_match_across_fields(self, mock_request, db, org):
        org_row = await _set_explore(db, org)
        org_row.description = "Teaches Python"
        db.add(org_row)
        await db.commit()

        result = await search_orgs_for_explore(
            mock_request, db, search_query="Python Test"
        )
        assert result.total == 1
