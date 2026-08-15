"""
PostgreSQL full-text search with relevance ranking.

The existing search matches with `ILIKE '%term%'`, which has three problems that
matter at any real catalogue size:

1. **No relevance.** A course whose title is exactly the query ranks the same as
   one that mentions the word once in a long description. Results come back in
   whatever order the planner produced.
2. **No index.** A leading-wildcard LIKE cannot use a B-tree, so every query is a
   sequential scan over every row.
3. **No stemming.** Searching "testing" misses a course titled "Test", because
   substring matching has no notion of word forms.

This module replaces that with `to_tsvector` / `ts_rank`, weighting the title
above the description so a title hit wins, with recency as a tiebreaker.

Two constraints shaped the implementation:

- **The query must not be able to raise.** `to_tsquery` has its own operator
  syntax (`&`, `|`, `!`, `<->`, parentheses), so a user typing `c++ &&` produces a
  syntax error and a 500. `websearch_to_tsquery` never raises on malformed input,
  which is why it is used here instead of `plainto_tsquery` or `to_tsquery`.
- **The test suite runs on SQLite.** `to_tsvector` does not exist there, so the
  builder is dialect-aware and falls back to the existing ILIKE behaviour rather
  than crashing the suite. The fallback is a correctness compromise, not a
  feature: it exists so tests can run, and `supports_fulltext` makes which path
  ran explicit rather than silently degrading in production.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import ColumnElement, Float, cast, func, literal, or_
from sqlalchemy.engine import Dialect

from src.services.search.normalization import (
    LIKE_ESCAPE_CHAR,
    build_like_pattern,
    normalize_search_term,
)

# Postgres text search configuration. 'english' gives stemming and stopword
# removal. Deliberately not 'simple', which would skip stemming entirely.
#
# NOTE for the India-first roadmap: Postgres ships no Tamil or Hindi
# configuration, so those languages currently fall back to 'english' stemming,
# which will not stem them correctly. Proper support needs either the 'simple'
# config per-language or an extension; tracked rather than pretended.
TS_CONFIG = "english"

MAX_QUERY_LENGTH = 200
"""
Bound the query before it reaches the database. An unbounded term is both a
pointless parse cost and a way to bloat logs; 200 characters is far beyond any
genuine search.
"""

# Rank weights. Postgres supports four labels A-D; A is highest.
WEIGHT_TITLE = "A"
WEIGHT_SECONDARY = "B"
WEIGHT_BODY = "C"


def supports_fulltext(dialect: Dialect) -> bool:
    """
    Whether the connected database can run the full-text path.

    Checked explicitly so a caller can log or assert which strategy was used,
    rather than discovering months later that production silently ran the ILIKE
    fallback because of a misconfiguration.
    """
    return dialect.name == "postgresql"


def prepare_query(raw: Optional[str]) -> str:
    """
    Normalise and bound a user-supplied search term.

    Returns "" for an absent or whitespace-only query, which callers must treat
    as "no search" rather than "match nothing".
    """
    normalized = normalize_search_term(raw)
    return normalized[:MAX_QUERY_LENGTH]


def _tsquery(query: str):
    """
    Build the tsquery expression.

    `websearch_to_tsquery` is the only one of the three converters that cannot
    raise on arbitrary input: it treats operators as literal text and supports the
    quoting conventions users already expect from web search. `to_tsquery` would
    raise a syntax error on `c++`, and `plainto_tsquery` would raise on some
    inputs too — either becomes a 500 from a user simply typing punctuation.
    """
    return func.websearch_to_tsquery(literal(TS_CONFIG), query)


def _weighted_vector(*columns_with_weights: tuple[ColumnElement, str]):
    """
    Concatenate several columns into one weighted tsvector.

    `coalesce` on each column matters: in Postgres, NULL concatenated into a
    tsvector makes the WHOLE vector NULL, so a single missing description would
    silently exclude an otherwise matching row.
    """
    vector = None
    for column, weight in columns_with_weights:
        piece = func.setweight(
            func.to_tsvector(literal(TS_CONFIG), func.coalesce(column, "")),
            weight,
        )
        vector = piece if vector is None else vector.op("||")(piece)
    return vector


def fulltext_match(
    query: str,
    *columns_with_weights: tuple[ColumnElement, str],
) -> ColumnElement:
    """The WHERE clause: does this row's weighted vector match the query?"""
    return _weighted_vector(*columns_with_weights).op("@@")(_tsquery(query))


def fulltext_rank(
    query: str,
    *columns_with_weights: tuple[ColumnElement, str],
) -> ColumnElement:
    """
    The relevance score, for ORDER BY.

    Cast to Float so the ordering is numeric rather than dependent on the
    driver's type inference.
    """
    return cast(
        func.ts_rank(_weighted_vector(*columns_with_weights), _tsquery(query)),
        Float,
    )


def ilike_fallback_match(
    query: str, *columns: ColumnElement
) -> ColumnElement:
    """
    Substring matching, used when the dialect has no full-text support.

    This is the pre-existing behaviour, preserved verbatim (including the escape
    character, without which the wildcard escaping is cosmetic) so the fallback
    path is not a second, subtly different implementation.
    """
    pattern = build_like_pattern(query)
    return or_(
        *[
            column.ilike(pattern, escape=LIKE_ESCAPE_CHAR)  # type: ignore[attr-defined]
            for column in columns
        ]
    )


def apply_course_search(
    statement,
    *,
    query: str,
    dialect: Dialect,
    name_column: ColumnElement,
    description_column: ColumnElement,
    about_column: ColumnElement,
    learnings_column: ColumnElement,
    tags_column: ColumnElement,
    recency_column: Optional[ColumnElement] = None,
):
    """
    Apply search filtering and relevance ordering to a course statement.

    Returns the statement unchanged for an empty query, so "no search term"
    lists everything rather than matching nothing.

    On Postgres: filters by weighted vector match and orders by rank descending,
    with `recency_column` as a tiebreaker so equally relevant results are stable
    and favour newer content. On other dialects: falls back to ILIKE with no
    ranking, because there is none to compute.
    """
    if not query:
        return statement

    if not supports_fulltext(dialect):
        return statement.where(
            ilike_fallback_match(
                query,
                name_column,
                description_column,
                about_column,
                learnings_column,
                tags_column,
            )
        )

    weighted = (
        (name_column, WEIGHT_TITLE),
        (tags_column, WEIGHT_SECONDARY),
        (learnings_column, WEIGHT_SECONDARY),
        (description_column, WEIGHT_BODY),
        (about_column, WEIGHT_BODY),
    )
    statement = statement.where(fulltext_match(query, *weighted))
    order_by = [fulltext_rank(query, *weighted).desc()]
    if recency_column is not None:
        order_by.append(recency_column.desc())
    return statement.order_by(*order_by)
