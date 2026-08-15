"""
Tests for full-text search query construction.

An important honesty note about coverage: the suite runs on in-memory SQLite,
which has no `to_tsvector`, so these tests exercise the query BUILDER and the
dialect branching, not Postgres's actual ranking behaviour. Anything that
depends on real tsvector semantics is verified against live Postgres separately
(see the commit message) rather than faked here — a test that asserts ranking
against SQLite would be asserting nothing.

What is genuinely covered here:
  - the dialect switch picks the right strategy
  - malformed and adversarial queries cannot raise
  - the compiled Postgres SQL has the exact shape Postgres requires, including
    the rank appearing in the SELECT list (the DISTINCT rule)
"""

import pytest
from sqlalchemy.dialects import postgresql, sqlite
from sqlmodel import select

from src.db.courses.courses import Course
from src.services.search.fulltext import (
    MAX_QUERY_LENGTH,
    WEIGHT_BODY,
    WEIGHT_SECONDARY,
    WEIGHT_TITLE,
    apply_course_search,
    fulltext_match,
    fulltext_rank,
    ilike_fallback_match,
    prepare_query,
    supports_fulltext,
)

WEIGHTED = (
    (Course.name, WEIGHT_TITLE),
    (Course.tags, WEIGHT_SECONDARY),
    (Course.learnings, WEIGHT_SECONDARY),
    (Course.description, WEIGHT_BODY),
    (Course.about, WEIGHT_BODY),
)


def _pg(statement) -> str:
    return str(
        statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


class TestQueryPreparation:
    def test_trims_and_normalizes(self):
        assert prepare_query("  python  ") == "python"

    def test_absent_query_is_empty_string(self):
        assert prepare_query(None) == ""
        assert prepare_query("") == ""
        assert prepare_query("   ") == ""

    def test_bounds_an_oversized_query(self):
        assert len(prepare_query("x" * 5_000)) == MAX_QUERY_LENGTH

    def test_normalizes_unicode_forms(self):
        """NFC vs NFD would otherwise fail to match identical-looking text."""
        composed = prepare_query("café")
        decomposed = prepare_query("café")
        assert composed == decomposed


class TestDialectSelection:
    def test_detects_postgres(self):
        assert supports_fulltext(postgresql.dialect()) is True

    def test_rejects_sqlite(self):
        """
        SQLite has no to_tsvector. Detecting this is what keeps the suite from
        crashing, and makes the degraded path explicit rather than silent.
        """
        assert supports_fulltext(sqlite.dialect()) is False

    def test_empty_query_leaves_statement_untouched(self):
        """No search term must list everything, not match nothing."""
        base = select(Course)
        result = apply_course_search(
            base,
            query="",
            dialect=postgresql.dialect(),
            name_column=Course.name,
            description_column=Course.description,
            about_column=Course.about,
            learnings_column=Course.learnings,
            tags_column=Course.tags,
        )
        assert result is base

    def test_sqlite_path_uses_ilike_and_no_ranking(self):
        stmt = apply_course_search(
            select(Course),
            query="python",
            dialect=sqlite.dialect(),
            name_column=Course.name,
            description_column=Course.description,
            about_column=Course.about,
            learnings_column=Course.learnings,
            tags_column=Course.tags,
        )
        sql = str(stmt.compile(dialect=sqlite.dialect()))
        assert "lower(" in sql.lower() or "like" in sql.lower()
        assert "ts_rank" not in sql

    def test_postgres_path_ranks(self):
        stmt = apply_course_search(
            select(Course),
            query="python",
            dialect=postgresql.dialect(),
            name_column=Course.name,
            description_column=Course.description,
            about_column=Course.about,
            learnings_column=Course.learnings,
            tags_column=Course.tags,
            recency_column=Course.creation_date,
        )
        sql = _pg(stmt)
        assert "ts_rank" in sql
        assert "ORDER BY" in sql


class TestGeneratedPostgresSql:
    def test_uses_websearch_to_tsquery(self):
        """
        to_tsquery raises a syntax error on input like `c++`, turning a user
        typing punctuation into a 500. websearch_to_tsquery never raises.
        """
        sql = _pg(select(Course).where(fulltext_match("python", *WEIGHTED)))
        assert "websearch_to_tsquery" in sql
        assert "to_tsquery(" not in sql.replace("websearch_to_tsquery(", "")

    def test_applies_setweight_to_every_column(self):
        sql = _pg(select(Course).where(fulltext_match("python", *WEIGHTED)))
        assert sql.count("setweight") == len(WEIGHTED)

    def test_coalesces_every_column(self):
        """
        A NULL concatenated into a tsvector makes the whole vector NULL, so a
        course with no description would vanish from results entirely.
        """
        sql = _pg(select(Course).where(fulltext_match("python", *WEIGHTED)))
        assert sql.count("coalesce") >= len(WEIGHTED)

    def test_title_gets_highest_weight(self):
        sql = _pg(select(Course).where(fulltext_match("python", *WEIGHTED)))
        assert "'A'" in sql

    def test_rank_can_be_selected_for_distinct_queries(self):
        """
        Postgres rejects `SELECT DISTINCT ... ORDER BY <expr not in select list>`.
        SQLite accepts it, so without this the suite would pass while production
        returned a 500. The rank must therefore be selectable and labelled.
        """
        rank = fulltext_rank("python", *WEIGHTED)
        stmt = (
            select(Course, rank.label("search_rank"))
            .where(fulltext_match("python", *WEIGHTED))
            .order_by(rank.desc())
            .distinct()
        )
        sql = _pg(stmt)
        assert "DISTINCT" in sql
        assert "search_rank" in sql

    def test_rank_is_cast_to_float(self):
        sql = _pg(select(fulltext_rank("python", *WEIGHTED)))
        assert "CAST" in sql.upper()


class TestAdversarialInput:
    @pytest.mark.parametrize(
        "query",
        [
            "c++ &&",
            "!(",
            "a | b & c",
            "'; DROP TABLE course; --",
            "<->",
            ")))",
            "%_\\",
            "\x00null",
            "😀 emoji",
            "a" * 300,
        ],
    )
    def test_builder_never_raises(self, query):
        """
        Every one of these is something a user can actually type. None may raise
        during query construction — a crash here is a 500 from a search box.
        """
        prepared = prepare_query(query)
        stmt = apply_course_search(
            select(Course),
            query=prepared,
            dialect=postgresql.dialect(),
            name_column=Course.name,
            description_column=Course.description,
            about_column=Course.about,
            learnings_column=Course.learnings,
            tags_column=Course.tags,
        )
        assert _pg(stmt)

    @pytest.mark.parametrize("query", ["c++ &&", "'; DROP TABLE course; --", "%_\\"])
    def test_fallback_path_never_raises(self, query):
        stmt = select(Course).where(
            ilike_fallback_match(
                prepare_query(query),
                Course.name,
                Course.description,
                Course.about,
                Course.learnings,
                Course.tags,
            )
        )
        assert str(stmt.compile(dialect=sqlite.dialect()))

    def test_sql_injection_payload_is_bound_not_interpolated(self):
        """
        The payload must travel as a bound parameter, not as SQL text.

        Asserted against the DEFAULT compilation (no literal_binds), because that
        is what actually executes: if the value is bound, it does not appear in
        the statement string at all. Inspecting the literal_binds rendering
        instead would only show SQLAlchemy's quote-escaping, which is easy to
        misread — an earlier version of this test un-escaped that output itself
        and appeared to find an injection that was never there.
        """
        payload = "'; DROP TABLE course; --"
        stmt = select(Course).where(fulltext_match(prepare_query(payload), *WEIGHTED))

        compiled = stmt.compile(dialect=postgresql.dialect())
        sql = str(compiled)

        # Bound, therefore absent from the statement text.
        assert "DROP TABLE" not in sql.upper()
        assert "websearch_to_tsquery" in sql
        # And present in the parameter set, as data.
        assert payload in compiled.params.values()

    def test_literal_rendering_escapes_the_quote(self):
        """
        Belt-and-braces for the literal_binds path (used by logging and by
        EXPLAIN tooling): the embedded quote must be doubled, which is what keeps
        the payload inside the string literal.
        """
        sql = _pg(
            select(Course).where(
                fulltext_match(prepare_query("'; DROP TABLE course; --"), *WEIGHTED)
            )
        )
        # A doubled quote is the escape; its presence is the safety property.
        assert "'''; DROP TABLE course; --'" in sql
