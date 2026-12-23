import io
import threading
import zipfile
from dataclasses import replace

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from transit_monitor import collector, database, health, settings


def count(world, table):
    with world.engine.connect() as db:
        return db.scalar(select(func.count()).select_from(table))


def test_a_failure_halfway_saves_nothing(world, monkeypatch):
    world.poll()
    before = count(world, database.polls)

    def broken(*_):
        raise RuntimeError("stopped halfway")
    monkeypatch.setattr(health, "update_alerts", broken)
    with pytest.raises(RuntimeError):
        world.poll()
    assert count(world, database.polls) == before


def test_old_predictions_are_replaced_not_piled_up(world):
    world.poll()
    first = count(world, database.arrivals)
    world.poll(40)
    assert abs(count(world, database.arrivals) - first) < 20


def test_keeps_going_through_a_database_outage(world, monkeypatch, tmp_path):
    """Two failed attempts, then a good one, without anyone restarting it."""
    stop, calls = threading.Event(), []

    def flaky(*_):
        calls.append(1)
        if len(calls) == 3:
            stop.set()
            return True
        raise OperationalError("poll", {}, Exception("connection refused"))
    monkeypatch.setattr(collector, "poll_once", flaky)
    monkeypatch.setattr(collector, "HEARTBEAT", tmp_path / "heartbeat")
    # The loop's wait is skipped so the test is quick.
    monkeypatch.setattr(stop, "wait", lambda _seconds: None)
    collector.run(world.settings, stop)
    assert len(calls) == 3
    assert (tmp_path / "heartbeat").exists()


def test_loads_station_names(world, monkeypatch):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("stops.txt", "stop_id,stop_name\nX01N,Harbor\nX99N,New Stop\n")

    class Reply:
        content = archive.getvalue()
        def raise_for_status(self): pass
    monkeypatch.setattr(collector.requests, "get", lambda *_a, **_k: Reply())
    world.poll()
    assert collector.load_station_names(world.engine, "http://example/stops.zip") == 2
    with world.engine.connect() as db:
        assert database.station_name(db, "X01N") == "Harbor"
        assert database.station_name(db, "X99N") == "New Stop"


def test_settings_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("MAX_WAIT_MINUTES", "20")
    assert settings.load() == replace(settings.Settings(), max_wait_minutes=20)


@pytest.mark.parametrize("bad", ["soon", "0", "-5"])
def test_bad_settings_stop_the_program_at_once(monkeypatch, bad):
    monkeypatch.setenv("POLL_SECONDS", bad)
    with pytest.raises(SystemExit, match="POLL_SECONDS"):
        settings.load()
