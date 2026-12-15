"""Enable pgvector and add tenant-owned storage records."""

from alembic import op
from pgvector.sqlalchemy import Vector
import sqlalchemy as sa

revision = "0001_storage_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_tenant_name_nonblank"),
    )
    op.create_table(
        "cache_entries",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("question", sa.String(2000), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("length(btrim(question)) > 0", name="ck_entry_question_nonblank"),
        sa.CheckConstraint("length(btrim(answer)) > 0", name="ck_entry_answer_nonblank"),
    )
    op.create_index("ix_cache_entries_tenant_id", "cache_entries", ["tenant_id"])


def downgrade():
    op.drop_index("ix_cache_entries_tenant_id", table_name="cache_entries")
    op.drop_table("cache_entries")
    op.drop_table("tenants")
    # Keep the extension: another schema/table may still depend on it.
