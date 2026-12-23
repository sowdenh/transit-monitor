"""Shared test setup.

Tests use SQLite by default. Set TEST_DATABASE_URL to run the same tests on
PostgreSQL; the database it names is wiped, so never point it at real data.
"""

import os
from dataclasses import replace

import pytest

from transit_monitor import collector, database, simulator
from transit_monitor.feed import FeedError
from transit_monitor.settings import Settings

START = 1_800_000_000


class World:
    """A simulated line, a clock the test controls, and a monitor watching them."""

    def __init__(self, url: str):
        self.now = START
        self.settings = replace(Settings(), database_url=url)
        self.engine = database.connect(url)
        self.line = simulator.Simulator(clock=lambda: self.now)

    def download(self, _url):
        body = self.line.feed()
        if body is None:
            raise FeedError("the feed server answered 503")
        return body

    def poll(self, times: int = 1, every: int = 15) -> None:
        for _ in range(times):
            collector.poll_once(self.engine, self.settings, self.now, self.download)
            self.now += every

    def open_alerts(self) -> list[tuple[str, str]]:
        with self.engine.connect() as db:
            return [(a.kind, a.subject) for a in database.open_alerts(db)]

    def status(self) -> str:
        from transit_monitor import health
        with self.engine.connect() as db:
            return health.summary(db, self.now, self.settings)["status"]


@pytest.fixture
def world(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    world = World(url)
    database.metadata.drop_all(world.engine)
    database.create_tables(world.engine)
    yield world
    world.engine.dispose()
