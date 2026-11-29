"""Migration tests for fresh and unversioned legacy SQLite databases."""

from datetime import datetime

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

import app.migrations as migration_bootstrap


def config(project_dir, url: str) -> Config:
    result = Config(str(project_dir / "alembic.ini"))
    result.set_main_option("script_location", str(project_dir / "migrations"))
    result.set_main_option("sqlalchemy.url", url)
    return result


def test_fresh_database_migrates_to_data_rotation_schema(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'fresh.db'}"
    engine = create_engine(url)
    monkeypatch.setattr(migration_bootstrap, "engine", engine)
    monkeypatch.setattr(migration_bootstrap.settings, "DATABASE_URL", url)

    migration_bootstrap.run_migrations()

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {"mifare_credentials", "mifare_uuid_values"} <= tables
    assert {"http_hooks", "jingles", "jingle_settings"} <= tables
    assert "uid_reservations" not in tables
    assert "uid_rotation_attempts" not in tables
    assert "mifare_rotation_enabled" in {
        column["name"] for column in inspector.get_columns("users")
    }
    identifier_columns = {
        column["name"] for column in inspector.get_columns("identifiers")
    }
    assert identifier_columns == {"id", "value", "type", "user_id", "last_used_at"}

    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO users (username, status) VALUES ('future', 'ACTIVE')")
        )
        assert (
            connection.execute(
                text(
                    "SELECT mifare_rotation_enabled FROM users "
                    "WHERE username = 'future'"
                )
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            == "0007_jingle_cooldown"
        )


def test_unversioned_legacy_database_is_stamped_and_preserved(tmp_path, monkeypatch):
    project_dir = migration_bootstrap.Path(__file__).resolve().parent.parent
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    command.upgrade(config(project_dir, url), "0001_legacy_schema")

    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users "
                "(id, username, status, api_token_hash, api_allowed_sources) "
                "VALUES (1, 'legacy', 'ACTIVE', NULL, NULL)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO identifiers (id, value, type, user_id) "
                "VALUES (1, '01:02:03:04', 'UID', 1)"
            )
        )
        connection.execute(text("DROP TABLE alembic_version"))

    monkeypatch.setattr(migration_bootstrap, "engine", engine)
    monkeypatch.setattr(migration_bootstrap.settings, "DATABASE_URL", url)
    migration_bootstrap.run_migrations()

    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT mifare_rotation_enabled FROM users WHERE id = 1")
            ).scalar_one()
            == 0
        )
        assert (
            connection.execute(
                text("SELECT value FROM identifiers WHERE id = 1")
            ).scalar_one()
            == "01:02:03:04"
        )
        assert (
            connection.execute(
                text("SELECT last_used_at FROM identifiers WHERE id = 1")
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM mifare_credentials")
            ).scalar_one()
            == 0
        )


def test_http_hooks_upgrade_preserves_versioned_database(tmp_path, monkeypatch):
    project_dir = migration_bootstrap.Path(__file__).resolve().parent.parent
    url = f"sqlite:///{tmp_path / 'versioned.db'}"
    command.upgrade(config(project_dir, url), "0003_identifier_last_used")
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO doors (id, name, gpio_pin, gpio_active_low, open_hold_time) "
                "VALUES (1, 'Front', 17, 0, 0.5)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO door_events (door_id, event_type, timestamp) "
                "VALUES (1, 'BUTTON', '2026-01-01 12:00:00')"
            )
        )

    monkeypatch.setattr(migration_bootstrap, "engine", engine)
    monkeypatch.setattr(migration_bootstrap.settings, "DATABASE_URL", url)
    migration_bootstrap.run_migrations()

    with engine.connect() as connection:
        assert connection.scalar(text("SELECT COUNT(*) FROM http_hooks")) == 0
        assert connection.scalar(text("SELECT name FROM doors WHERE id = 1")) == "Front"
        assert connection.scalar(text("SELECT jingle_enabled FROM doors WHERE id = 1")) == 0
        assert connection.scalar(text("SELECT event_type FROM door_events")) == "BUTTON"
        assert connection.scalar(text("SELECT volume FROM jingle_settings")) == 100
    engine.dispose()


def test_jingle_cooldown_upgrade_preserves_scheduled_expiry(tmp_path, monkeypatch):
    project_dir = migration_bootstrap.Path(__file__).resolve().parent.parent
    url = f"sqlite:///{tmp_path / 'jingle-cooldowns.db'}"
    migration_config = config(project_dir, url)
    command.upgrade(migration_config, "0006_jingle_volume")
    monkeypatch.setenv("JINGLE_TIMEZONE", "Asia/Tbilisi")

    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (id, username, status, last_jingle_day) "
                "VALUES (1, 'played', 'ACTIVE', '2026-08-01'), (2, 'new', 'ACTIVE', NULL)"
            )
        )

    command.upgrade(migration_config, "head")
    assert "last_jingle_day" not in {
        column["name"] for column in inspect(engine).get_columns("users")
    }
    with engine.connect() as connection:
        expiries = connection.scalars(
            text("SELECT jingle_cooldown_until FROM users ORDER BY id")
        ).all()
        assert datetime.fromisoformat(expiries[0]) == datetime(2026, 8, 1, 20)
        assert expiries[1] is None

    command.downgrade(migration_config, "0006_jingle_volume")
    with engine.connect() as connection:
        assert connection.scalars(
            text("SELECT last_jingle_day FROM users ORDER BY id")
        ).all() == ["2026-08-01", None]
    engine.dispose()
