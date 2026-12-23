"""What the monitor says while things go wrong."""

import pytest
from sqlalchemy import insert, select, func
from sqlalchemy.exc import IntegrityError

from conftest import START
from transit_monitor import database, health


def test_normal_service_is_good(world):
    world.poll(240)  # an hour
    assert world.status() == "good"
    assert world.open_alerts() == []


def test_unknown_before_any_data(world):
    assert world.status() == "unknown"


def test_a_service_gap_opens_one_alert_for_the_whole_line(world):
    world.poll(4)
    world.line.set_scenario("gap")
    world.poll()
    assert world.open_alerts() == [("long_wait", "X northbound")]
    assert world.status() == "problem"


def test_the_gap_alert_closes_when_trains_return(world):
    world.poll(4)
    world.line.set_scenario("gap")
    world.poll(4)
    world.line.set_scenario("normal")
    world.poll()
    assert world.open_alerts() == []
    assert world.status() == "good"


def test_a_line_that_loses_every_train_raises_an_alert(world):
    world.poll(4)
    world.line._cancelled = lambda leaves: True  # every northbound train
    world.poll()
    assert world.open_alerts() == [("long_wait", "X northbound")]


@pytest.mark.parametrize("minutes, too_long", [(12, False), (12.1, True), (None, True)])
def test_wait_limit(minutes, too_long):
    assert health.Wait("X", "Harbor", minutes).is_longer_than(12) is too_long


def test_frozen_feed_is_unknown_not_good(world):
    world.poll(4)
    world.line.set_scenario("frozen")
    world.poll(8)  # up to 105 seconds old: still trusted
    assert world.status() == "good"
    world.poll(3)
    assert world.open_alerts() == [("feed_stale", "feed")]
    assert world.status() == "unknown"


@pytest.mark.parametrize("scenario", ["down", "garbage"])
def test_feed_failures_alert_on_the_third_in_a_row(world, scenario):
    world.poll(4)
    world.line.set_scenario(scenario)
    world.poll(2)
    assert world.open_alerts() == []
    world.poll()
    assert world.open_alerts() == [("feed_down", "feed")]
    assert world.status() == "unknown"


def test_occasional_failures_do_not_alert(world):
    for _ in range(5):
        world.line.set_scenario("down")
        world.poll(2)
        world.line.set_scenario("normal")
        world.poll()
    assert world.open_alerts() == []


def test_feed_outage_does_not_close_a_real_train_alert(world):
    world.poll(4)
    world.line.set_scenario("gap")
    world.poll()
    world.line.set_scenario("down")
    world.poll(3)
    assert set(world.open_alerts()) == {("long_wait", "X northbound"), ("feed_down", "feed")}


def test_status_is_unknown_when_the_collector_stops(world):
    world.poll()
    world.now = START + world.settings.silent_after_seconds
    assert world.status() == "good"
    world.now += 1
    assert world.status() == "unknown"


def test_the_database_refuses_a_second_open_alert(world):
    row = dict(kind="long_wait", subject="X", message="m", opened_at=1)
    with world.engine.begin() as db:
        db.execute(insert(database.alerts).values(**row, closed_at=2))
        db.execute(insert(database.alerts).values(**row))
    with pytest.raises(IntegrityError), world.engine.begin() as db:
        db.execute(insert(database.alerts).values(**row))


def test_old_history_is_deleted_but_open_alerts_stay(world):
    with world.engine.begin() as db:
        database.open_alert(db, "feed_down", "feed", "very old", START - 100 * 86400)
        database.save_failure(db, "very old", START - 100 * 86400)
        database.delete_old(db, before=START)
        assert len(database.open_alerts(db)) == 1
        assert db.scalar(select(func.count()).select_from(database.polls)) == 0
