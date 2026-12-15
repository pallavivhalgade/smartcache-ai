"""Database-enforced tenant boundaries and runtime role bindings."""

from alembic import op
import sqlalchemy as sa

revision = "0004_row_security"
down_revision = "0003_semantic_cache"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("runtime_identities",
        sa.Column("role_name", sa.String(63), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False))
    op.execute("ALTER TABLE runtime_identities ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE runtime_identities FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY own_identity ON runtime_identities FOR SELECT USING (role_name = current_user)")
    for table, column in (("tenants", "id"), ("cache_entries", "tenant_id")):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        rule = (f"{column} = (SELECT tenant_id FROM runtime_identities WHERE role_name = current_user) "
                f"AND {column} = nullif(current_setting('smartcache.tenant_id', true), '')::uuid")
        op.execute(f"CREATE POLICY tenant_boundary ON {table} USING ({rule}) WITH CHECK ({rule})")


def downgrade():
    for table in ("cache_entries", "tenants"):
        op.execute(f"DROP POLICY tenant_boundary ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    op.drop_table("runtime_identities")
