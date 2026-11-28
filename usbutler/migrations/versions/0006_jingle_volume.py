"""Store the global jingle playback volume."""

from alembic import op
import sqlalchemy as sa

revision = "0006_jingle_volume"
down_revision = "0005_jingles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    jingle_settings = op.create_table(
        "jingle_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("volume", sa.Integer(), server_default="100", nullable=False),
        sa.CheckConstraint("id = 1", name="ck_jingle_settings_singleton"),
        sa.CheckConstraint(
            "volume BETWEEN 0 AND 100", name="ck_jingle_settings_volume"
        ),
    )
    op.bulk_insert(jingle_settings, [{"id": 1, "volume": 100}])


def downgrade() -> None:
    op.drop_table("jingle_settings")
