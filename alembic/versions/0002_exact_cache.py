"""Add optional exact-cache identity and expiry; legacy rows remain ineligible."""

from alembic import op
import sqlalchemy as sa

revision = "0002_exact_cache"
down_revision = "0001_storage_foundation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("cache_entries", sa.Column("exact_key", sa.String(64), nullable=True))
    op.add_column("cache_entries", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_entry_exact_metadata", "cache_entries",
        "(exact_key IS NULL AND expires_at IS NULL) OR (exact_key IS NOT NULL AND expires_at IS NOT NULL)",
    )
    op.create_unique_constraint("uq_entry_tenant_exact_key", "cache_entries", ["tenant_id", "exact_key"])


def downgrade():
    op.drop_constraint("uq_entry_tenant_exact_key", "cache_entries", type_="unique")
    op.drop_constraint("ck_entry_exact_metadata", "cache_entries", type_="check")
    op.drop_column("cache_entries", "expires_at")
    op.drop_column("cache_entries", "exact_key")
