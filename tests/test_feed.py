import pytest
from google.transit import gtfs_realtime_pb2

from conftest import START
from transit_monitor import feed
from transit_monitor.simulator import Simulator


def message(made_at=START):
    m = gtfs_realtime_pb2.FeedMessage()
    m.header.gtfs_realtime_version = "2.0"
    if made_at is not None:
        m.header.timestamp = made_at
    return m


def add_trip(m, stop_id="X01N", arrival=0, departure=0):
    entity = m.entity.add(id=str(len(m.entity)))
    entity.trip_update.trip.trip_id = f"trip-{len(m.entity)}"
    entity.trip_update.trip.route_id = "X"
    stop = entity.trip_update.stop_time_update.add(stop_id=stop_id)
    if arrival:
        stop.arrival.time = arrival
    if departure:
        stop.departure.time = departure


def test_reads_the_simulated_feed():
    result = feed.parse(Simulator(clock=lambda: START).feed(), START)
    assert result.made_at == START
    assert result.trains > 5
    assert {a.route_id for a in result.arrivals} == {"X"}


def test_uses_departure_time_at_the_first_stop():
    m = message()
    add_trip(m, departure=START + 60)
    assert feed.parse(m.SerializeToString(), START).arrivals[0].time == START + 60


@pytest.mark.parametrize("offset, kept", [(-1, 0), (0, 1), (1, 1)])
def test_drops_trains_that_have_already_gone(offset, kept):
    m = message()
    add_trip(m, arrival=START + offset)
    assert len(feed.parse(m.SerializeToString(), START).arrivals) == kept


def test_ignores_entries_that_are_not_trips():
    m = message()
    m.entity.add(id="1").vehicle.trip.trip_id = "somewhere"
    assert feed.parse(m.SerializeToString(), START).arrivals == []


@pytest.mark.parametrize("raw", [b"", b"<html>Sorry</html>", b"\xff" * 50])
def test_refuses_nonsense(raw):
    with pytest.raises(feed.FeedError):
        feed.parse(raw, START)


def test_refuses_a_feed_with_no_time():
    with pytest.raises(feed.FeedError, match="when it was made"):
        feed.parse(message(made_at=None).SerializeToString(), START)


def test_refuses_a_feed_from_the_future():
    feed.parse(message(START + 60).SerializeToString(), START)  # small clock differences are fine
    with pytest.raises(feed.FeedError, match="future"):
        feed.parse(message(START + 61).SerializeToString(), START)


def test_download_problems_become_feed_errors():
    with pytest.raises(feed.FeedError, match="could not reach"):
        feed.download("http://127.0.0.1:1/feed")
