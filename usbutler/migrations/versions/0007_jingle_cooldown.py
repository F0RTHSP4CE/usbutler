"""Replace daily jingle claims with UTC cooldown expiries."""

import os
from datetime import UTC, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from alembic import op
import sqlalchemy as sa

revision = "0007_jingle_cooldown"
down_revision = "0006_jingle_volume"
branch_labels = None
depends_on = None

users = sa.table(
    "users",
    sa.column("id", sa.Integer()),
    sa.column("last_jingle_day", sa.Date()),
    sa.column("jingle_cooldown_until", sa.DateTime()),
)


def _legacy_timezone() -> tzinfo:
    try:
        return ZoneInfo(os.getenv("JINGLE_TIMEZONE", "UTC"))
    except (ValueError, ZoneInfoNotFoundError):
        return UTC


def _convert_claims(source, target, convert) -> None:
    connection = op.get_bind()
    claims = connection.execute(
        sa.select(users.c.id, source).where(source.is_not(None))
    )
    values = [
        {"user_id": user_id, "converted_claim": convert(claim)}
        for user_id, claim in claims
    ]
    if values:
        connection.execute(
            users.update()
            .where(users.c.id == sa.bindparam("user_id"))
            .values({target: sa.bindparam("converted_claim", type_=target.type)}),
            values,
        )


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("jingle_cooldown_until", sa.DateTime(), nullable=True)
    )
    zone = _legacy_timezone()

    def scheduled_expiry(day):
        midnight = datetime.combine(day + timedelta(days=1), time.min, zone)
        return midnight.astimezone(UTC).replace(tzinfo=None)

    _convert_claims(
        users.c.last_jingle_day, users.c.jingle_cooldown_until, scheduled_expiry
    )
    op.drop_column("users", "last_jingle_day")


def downgrade() -> None:
    op.add_column("users", sa.Column("last_jingle_day", sa.Date(), nullable=True))
    zone = _legacy_timezone()

    def claim_day(expiry):
        claim = expiry.replace(tzinfo=UTC) - timedelta(hours=12)
        return claim.astimezone(zone).date()

    _convert_claims(users.c.jingle_cooldown_until, users.c.last_jingle_day, claim_day)
    op.drop_column("users", "jingle_cooldown_until")
