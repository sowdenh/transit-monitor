from dataclasses import replace

import pytest

from transit_monitor import api, simulator


@pytest.fixture
def client(world):
    return api.create_app(world.settings, clock=lambda: world.now).test_client()


@pytest.fixture
def broken_client(tmp_path, world):
    """An app whose database can't be opened, because its path is a folder."""
    settings = replace(world.settings, database_url=f"sqlite:///{tmp_path}")
    return api.create_app(settings).test_client()


def test_status(world, client):
    world.poll()
    body = client.get("/api/status").json
    assert body["status"] == "good"
    assert {w["subject"] for w in body["waits"]} == {"X northbound", "X southbound"}


def test_page_shows_a_problem(world, client):
    world.poll()
    world.line.set_scenario("gap")
    world.poll()
    page = client.get("/").text
    assert "Service problem" in page and "X northbound" in page


def test_page_works_before_any_data(client):
    assert "Status unknown" in client.get("/").text


def test_arrivals_are_in_time_order(world, client):
    world.poll()
    times = [a["time"] for a in client.get("/api/stops/X04N/arrivals").json["arrivals"]]
    assert times and times == sorted(times)


def test_unknown_stop_is_404(client):
    assert client.get("/api/stops/nowhere/arrivals").status_code == 404


def test_alert_history(world, client):
    world.poll()
    world.line.set_scenario("down")
    world.poll(3)
    assert client.get("/api/alerts").json[0]["kind"] == "feed_down"


def test_database_outage_fails_ready_but_not_alive(broken_client):
    assert broken_client.get("/healthz").status_code == 200
    assert broken_client.get("/readyz").status_code == 503


def test_errors_do_not_leak_details(broken_client, tmp_path):
    reply = broken_client.get("/api/status")
    assert reply.status_code == 503
    assert tmp_path.name not in reply.text and "sqlite" not in reply.text


def test_metrics(world, client):
    world.poll()
    text = client.get("/metrics").text
    assert 'transit_status{status="good"} 1' in text
    assert 'transit_longest_wait_minutes{line="X northbound"}' in text


def test_metric_labels_are_escaped():
    assert api._escape('a"b\\c\n') == r'a\"b\\c\n'


def test_names_from_the_feed_cannot_add_html(world, client):
    from transit_monitor import database
    world.poll()
    with world.engine.begin() as db:
        database.save_station_names(db, {"X01N": "<script>alert(1)</script>"})
    assert "<script>" not in client.get("/").text


def test_simulator_pages():
    client = simulator.create_app().test_client()
    assert client.get("/feed").status_code == 200
    assert client.post("/scenario/down").status_code == 303
    assert client.get("/feed").status_code == 503
    assert client.post("/scenario/made-up").status_code == 404
