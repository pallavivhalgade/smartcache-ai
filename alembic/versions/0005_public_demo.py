"""Shared public-demo quotas and prior-generation token baselines."""

from alembic import op
import sqlalchemy as sa

revision = "0005_public_demo"
down_revision = "0004_row_security"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        op.add_column("cache_entries", sa.Column(name, sa.Integer(), nullable=True))
    op.create_check_constraint("ck_entry_usage", "cache_entries",
        "(input_tokens IS NULL AND output_tokens IS NULL AND total_tokens IS NULL) OR "
        "(input_tokens IS NOT NULL AND output_tokens IS NOT NULL AND total_tokens IS NOT NULL "
        "AND input_tokens >= 0 AND output_tokens >= 0 AND total_tokens >= 0)")
    op.create_table("public_demo_buckets",
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("window_key", sa.String(40), primary_key=True),
        sa.Column("used", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("used >= 1", name="ck_demo_used_positive"))
    op.execute("ALTER TABLE public_demo_buckets ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public_demo_buckets FORCE ROW LEVEL SECURITY")
    rule = ("tenant_id = (SELECT tenant_id FROM runtime_identities WHERE role_name=current_user) "
            "AND tenant_id = nullif(current_setting('smartcache.tenant_id', true), '')::uuid")
    op.execute(f"CREATE POLICY tenant_boundary ON public_demo_buckets USING ({rule}) WITH CHECK ({rule})")
    connection = op.get_bind()
    for role in connection.execute(sa.text("SELECT role_name FROM runtime_identities")).scalars():
        quoted = connection.dialect.identifier_preparer.quote(role)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public_demo_buckets TO {quoted}")


def downgrade():
    op.drop_table("public_demo_buckets")
    op.drop_constraint("ck_entry_usage", "cache_entries", type_="check")
    for name in ("total_tokens", "output_tokens", "input_tokens"):
        op.drop_column("cache_entries", name)
