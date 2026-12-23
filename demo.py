"""Causes six problems and shows how the monitor reacts. Takes a few seconds.

The clock is simulated, so more than an hour and a half of service passes almost at once.
"""

import tempfile
from dataclasses import replace
from pathlib import Path

from transit_monitor import backup, collector, database, health, simulator
from transit_monitor.feed import FeedError
from transit_monitor.settings import Settings

STEP = 15  # seconds between polls
START = 1_800_000_000

# What to do, and for how many minutes
SCRIPT = [
    ("normal", 10), ("gap", 45), ("normal", 10), ("frozen", 8), ("normal", 5),
    ("down", 5), ("normal", 5), ("garbage", 5), ("normal", 5),
]


class Demo:
    def __init__(self, folder: Path):
        self.now = START
        self.settings = replace(Settings(), poll_seconds=STEP)
        self.engine = database.connect(f"sqlite:///{folder / 'demo.db'}")
        database.create_tables(self.engine)
        with self.engine.begin() as db:
            database.save_station_names(db, simulator.station_names())
        self.line = simulator.Simulator(clock=lambda: self.now)
        self.store = backup.FolderStore(folder / "backups")

    def download(self, _url: str) -> bytes:
        body = self.line.feed()
        if body is None:
            raise FeedError("the feed server answered 503")
        return body

    def status(self) -> dict:
        with self.engine.connect() as db:
            return health.summary(db, self.now, self.settings)

    def say(self, text: str) -> None:
        minutes, seconds = divmod(self.now - START, 60)
        print(f"  {minutes:3d}:{seconds:02d}  {text}")

    def run_line(self) -> None:
        shown = None
        for scenario, minutes in SCRIPT:
            self.line.set_scenario(scenario)
            self.say(f"--- {simulator.SCENARIOS[scenario]}")
            for _ in range(minutes * 60 // STEP):
                collector.poll_once(self.engine, self.settings, self.now, self.download)
                status = self.status()
                if status["status"] != shown:
                    shown = status["status"]
                    self.say(f"{shown.upper():8s} {status['reason']}")
                self.now += STEP

    def stop_collector(self) -> None:
        self.say("--- The collector itself stops")
        while self.status()["status"] == "good":
            self.now += STEP
        status = self.status()
        self.say(f"{status['status'].upper():8s} {status['reason']}")

    def lose_database(self) -> None:
        self.say("--- The database is backed up, then lost")
        name = backup.create(self.engine, self.store, keep=14, now=self.now)
        with self.engine.connect() as db:
            before = len(database.recent_alerts(db))
        database.metadata.drop_all(self.engine)
        _, rows = backup.restore(self.engine, self.store, name)
        with self.engine.connect() as db:
            after = len(database.recent_alerts(db))
        self.say(f"RESTORED {rows} rows; alerts before {before}, after {after}")


def main() -> None:
    logging_off()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        demo = Demo(Path(folder))
        print("\n  Time    What happened (minutes:seconds)\n")
        demo.run_line()
        demo.stop_collector()
        demo.lose_database()
        demo.engine.dispose()
    print()


def logging_off() -> None:
    import logging
    logging.disable(logging.CRITICAL)


if __name__ == "__main__":
    main()
