"""scope api keys to agents

Closes the "any valid API key can call any agent" hole: adds the
``api_key_agents`` link table plus ``api_keys.all_agents``, and enforcement
lives in ``app/modules/apikey/deps.authorize_agent``.

**Existing keys are grandfathered to ``all_agents = True``.** They already had
that reach; flipping them to closed would take every live integration down at
deploy time, and a security fix that arrives as an outage gets reverted. The
difference is that the reach is now written on the row — visible in
``GET /api/api-keys``, revocable one key at a time by setting a real scope —
instead of being implied by the absence of a check. New keys default to closed.

Revision ID: b9c1a7d4e5f2
Revises: 673ac43868ff
Create Date: 2026-08-25 22:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b9c1a7d4e5f2'
down_revision: Union[str, Sequence[str], None] = '673ac43868ff'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "api_keys",
        sa.Column("all_agents", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )

    op.create_table(
        "api_key_agents",
        sa.Column("api_key_id", sa.UUID(), nullable=False),
        sa.Column("agent_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["api_key_id"], ["api_keys.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("api_key_id", "agent_id"),
    )

    # Grandfather every key that exists at deploy time, including revoked ones:
    # a revoked key is rejected earlier by `require_api_key`, and rewriting
    # history for rows nobody can use would only make the audit misleading.
    op.execute("UPDATE api_keys SET all_agents = true")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("api_key_agents")
    op.drop_column("api_keys", "all_agents")
