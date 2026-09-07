"""scope api keys to agents

Closes the other half of the API-key authorization gap. `require_api_key` only
checked that a key was active; the webhook, `/api/chat/stream` and
`GET /api/conversations/{agent_id}/{session_id}/messages` then loaded whatever
`agent_id` the caller named. So every valid key could talk to every agent — and
read its stored history — regardless of who the key was issued to. Flagged in
the 2026-08-09 log entry and left open.

  api_key_agents         which agents this key may use
  api_keys.all_agents    explicit wildcard, off by default

**Existing keys are grandfathered to `all_agents = true`.** They already had
exactly that reach, so this migration changes nobody's access — it writes down a
power that used to be implied by the absence of a check, in a column an operator
can read, audit and revoke. Leaving them `false` would have been a silent
breaking change for every integration in the field.

That is the opposite of the sibling `documents_write` decision one migration
back, and for the opposite reason: no key could touch documents before, so there
the closed default *was* the truth.

Revision ID: e9232f149975
Revises: 2929f81a2dc6
Create Date: 2026-09-07 23:52:11.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e9232f149975'
down_revision: Union[str, Sequence[str], None] = '2929f81a2dc6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # NOTE: autogenerate also proposed dropping ix_document_chunks_document_id,
    # ix_document_chunks_embedding_hnsw and ix_documents_domain_id — the known
    # false positive documented in .claude/skills/db-migration/SKILL.md: those
    # indexes are created with raw op.execute()/op.create_index() in 542eb8b7605b
    # and are not in SQLAlchemy model metadata, so the DB-vs-metadata diff reads
    # them as removed. Dropping the HNSW one would turn every knowledge_search
    # into a sequential scan. Intentionally not touching them.
    op.create_table(
        'api_key_agents',
        sa.Column('api_key_id', sa.UUID(), nullable=False),
        sa.Column('agent_id', sa.UUID(), nullable=False),
        # CASCADE both ways: a pure join row must not outlive either parent and
        # keep granting access to an id that no longer means anything. Safe on
        # the agent side because agent deletion is soft (`is_active=False`), so
        # this only fires on a real hard delete.
        sa.ForeignKeyConstraint(['api_key_id'], ['api_keys.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('api_key_id', 'agent_id'),
    )
    op.add_column(
        'api_keys',
        sa.Column('all_agents', sa.Boolean(), server_default='false', nullable=False),
    )

    # Grandfather every key that already exists. `server_default='false'` above
    # is what NEW keys get; this line is about the ones already in the field.
    # Runs once, so "every row right now" is exactly "every pre-existing key".
    op.execute("UPDATE api_keys SET all_agents = true")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('api_keys', 'all_agents')
    op.drop_table('api_key_agents')
