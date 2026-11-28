"""Store per-door jingle settings, clips, and daily playback claims."""

from alembic import op
import sqlalchemy as sa

revision = "0005_jingles"
down_revision = "0004_http_hooks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "doors",
        sa.Column(
            "jingle_enabled", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )
    op.add_column("users", sa.Column("last_jingle_day", sa.Date(), nullable=True))
    op.create_table(
        "jingles",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("slot", sa.Integer(), primary_key=True),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=False),
        sa.Column("wav", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("slot BETWEEN 1 AND 3", name="ck_jingles_slot"),
    )


def downgrade() -> None:
    op.drop_table("jingles")
    op.drop_column("users", "last_jingle_day")
    op.drop_column("doors", "jingle_enabled")
