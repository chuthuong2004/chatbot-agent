"""scope api keys to documents per domain

Lets an integration manage one knowledge base with an API key instead of the
root Basic credential. Before this, every endpoint in `document/router.py` was
behind `require_admin`, and that credential also authorizes
`POST`/`DELETE /api/domains`, `PUT /api/domains/{id}/agents`, `GET /api/analytics`
and the API-key registry — so "keep one corpus in sync" required "can delete
every corpus".

Two independent things, both required to reach a document:

  api_keys.documents_write   the capability
  api_key_domains            which knowledge bases it applies to

Existing keys get `documents_write = false` and no rows in `api_key_domains`,
which is **no change in reach for anyone**: no key could touch documents before
this migration, so there is nothing to grandfather. That is the opposite of the
agent-scope decision, where existing keys had to be migrated to a wildcard
because they already had that power implicitly. Here the closed default is
simply the truth.

Revision ID: 2929f81a2dc6
Revises: 673ac43868ff
Create Date: 2026-09-07 23:07:17.459911

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '2929f81a2dc6'
down_revision: Union[str, Sequence[str], None] = '673ac43868ff'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # NOTE: autogenerate also proposed dropping ix_document_chunks_document_id,
    # ix_document_chunks_embedding_hnsw and ix_documents_domain_id — the known
    # false positive documented in .claude/skills/db-migration/SKILL.md: those
    # indexes are created with raw op.execute()/op.create_index() in 542eb8b7605b
    # and are not represented in SQLAlchemy model metadata, so the
    # DB-vs-metadata diff mistakes them for removed. Dropping the HNSW index
    # would silently turn every knowledge_search into a sequential scan.
    # Intentionally not touching them.
    op.create_table(
        'api_key_domains',
        sa.Column('api_key_id', sa.UUID(), nullable=False),
        sa.Column('domain_id', sa.UUID(), nullable=False),
        # CASCADE on both sides: this is a pure join row. A revoked-then-deleted
        # key, or a deleted domain, must not leave a row granting access to an
        # id that no longer means anything.
        sa.ForeignKeyConstraint(['api_key_id'], ['api_keys.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['domain_id'], ['domains.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('api_key_id', 'domain_id'),
    )
    # `server_default` and not just a Python-side default: existing rows need a
    # value, and the column is NOT NULL because "unknown capability" is not a
    # state this rule should have to interpret.
    op.add_column(
        'api_keys',
        sa.Column('documents_write', sa.Boolean(), server_default='false', nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Only what upgrade() added. The three indexes autogenerate wanted to
    # recreate here were never dropped, so recreating them would fail.
    op.drop_column('api_keys', 'documents_write')
    op.drop_table('api_key_domains')
