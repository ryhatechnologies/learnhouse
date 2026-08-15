"""Course full-text search GIN index

Adds a GIN index over the weighted tsvector expression used by
`search_courses`, so relevance search is index-backed rather than a sequential
scan over every course row.

The index expression must match the query expression EXACTLY — same
configuration ('english'), same column order, same setweight labels, same
coalesce wrapping — or Postgres silently ignores the index and falls back to a
sequential scan. That failure is invisible: results stay correct and only
latency degrades, which is why the expression here is written to mirror
`src/services/search/fulltext.py` literally rather than being "equivalent".

Created CONCURRENTLY so building it does not hold a write lock on `course`. That
requires running outside a transaction, hence the autocommit block below.

Revision ID: c7f3a91b2d84
Revises: 251aa622a4c4
Create Date: 2026-08-15

"""

from typing import Sequence, Union

from alembic import op

revision: str = "c7f3a91b2d84"
down_revision: Union[str, None] = "251aa622a4c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "ix_course_fulltext_search"

# Mirrors fulltext.py: name=A, tags/learnings=B, description/about=C.
# coalesce on every column is required — concatenating a NULL tsvector in
# Postgres makes the WHOLE vector NULL, which would exclude any course with a
# missing description from its own index entry.
VECTOR_EXPRESSION = (
    "setweight(to_tsvector('english', coalesce(name, '')), 'A') || "
    "setweight(to_tsvector('english', coalesce(tags, '')), 'B') || "
    "setweight(to_tsvector('english', coalesce(learnings, '')), 'B') || "
    "setweight(to_tsvector('english', coalesce(description, '')), 'C') || "
    "setweight(to_tsvector('english', coalesce(about, '')), 'C')"
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        # to_tsvector does not exist on other dialects; the search service
        # already falls back to ILIKE there, so there is nothing to index.
        return

    # CONCURRENTLY cannot run inside a transaction block.
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
            f"ON course USING GIN (({VECTOR_EXPRESSION}))"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
