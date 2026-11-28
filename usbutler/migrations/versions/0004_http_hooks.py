"""Store configurable HTTP hooks."""

from alembic import op
import sqlalchemy as sa

revision = "0004_http_hooks"
down_revision = "0003_identifier_last_used"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "http_hooks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("trigger", sa.String(100), nullable=False),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("url_template", sa.Text(), nullable=False),
        sa.Column("headers", sa.JSON(), nullable=False),
        sa.Column("body_template", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("http_hooks")
