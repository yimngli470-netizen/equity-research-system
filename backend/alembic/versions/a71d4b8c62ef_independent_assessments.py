"""Archive independent company assessments and their original evidence."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a71d4b8c62ef"
down_revision = "f6a2c9e01844"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("assessment_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("ticker", sa.String(10), nullable=False),
        sa.Column("origin", sa.String(24), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evidence_id", sa.String(64), sa.ForeignKey("research_evidence.id"), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("origin IN ('company_pipeline','batch_pipeline','archived_vintage')", name="ck_assessment_origin"))
    op.create_index("ix_assessment_history", "assessment_runs", ["ticker", "event_at", "id"])
    op.create_table("assessment_reports",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("assessment_runs.id"), nullable=False),
        sa.Column("author", sa.String(16), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("model", sa.String(100)),
        sa.Column("verdict", sa.String(100)),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("body", postgresql.JSONB(), nullable=False),
        sa.Column("evidence_id", sa.String(64), sa.ForeignKey("research_evidence.id"), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("run_id", "author", "attempt", name="uq_assessment_attempt"),
        sa.CheckConstraint("attempt > 0", name="ck_assessment_attempt"),
        sa.CheckConstraint("status IN ('published','failed')", name="ck_assessment_status"),
        sa.CheckConstraint("author IN ('house','opus','astra','opus_panel','opus_12m')", name="ck_assessment_author"))
    op.create_index("uq_assessment_publication", "assessment_reports", ["run_id", "author"],
                    unique=True, postgresql_where=sa.text("status = 'published'"))
    for table in ("assessment_runs", "assessment_reports"):
        op.execute(f"CREATE TRIGGER immutable_record BEFORE UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION accountability_immutable()")


def downgrade():
    op.execute("""DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM assessment_runs) THEN
        RAISE EXCEPTION 'Cannot discard recorded assessment history';
      END IF;
    END $$""")
    op.drop_table("assessment_reports")
    op.drop_table("assessment_runs")
