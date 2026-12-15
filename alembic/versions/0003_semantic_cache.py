"""Track compatible embedding representations without invalidating old exact rows."""

from alembic import op
import sqlalchemy as sa

revision = "0003_semantic_cache"
down_revision = "0002_exact_cache"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("cache_entries", sa.Column("semantic_context_key", sa.String(64), nullable=True))
    op.add_column("cache_entries", sa.Column("embedding_model", sa.String(200), nullable=True))
    op.add_column("cache_entries", sa.Column("embedding_dimensions", sa.Integer(), nullable=True))
    op.add_column("cache_entries", sa.Column("embedding_version", sa.String(64), nullable=True))
    op.create_check_constraint(
        "ck_entry_embedding_metadata", "cache_entries",
        "(embedding_model IS NULL AND embedding_dimensions IS NULL AND embedding_version IS NULL) OR "
        "(embedding IS NOT NULL AND embedding_model IS NOT NULL AND embedding_dimensions > 0 "
        "AND embedding_dimensions IS NOT NULL AND embedding_version IS NOT NULL "
        "AND semantic_context_key IS NOT NULL AND exact_key IS NOT NULL "
        "AND vector_dims(embedding) = embedding_dimensions)",
    )


def downgrade():
    op.drop_constraint("ck_entry_embedding_metadata", "cache_entries", type_="check")
    for column in ("embedding_version", "embedding_dimensions", "embedding_model", "semantic_context_key"):
        op.drop_column("cache_entries", column)
