"""The collector: reads the feed every few seconds, stores it and updates alerts."""

import csv
import io
import logging
import os
import signal
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import requests
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from . import database, feed, health, settings as settings_module
from .settings import Settings

log = logging.getLogger("collector")

# Kubernetes checks how old this file is, to tell a working collector from a stuck one.
HEARTBEAT = Path(os.environ.get("HEARTBEAT_FILE")
                 or Path(tempfile.gettempdir()) / "transit-collector-heartbeat")
DAY = 86400


def poll_once(engine: Engine, settings: Settings, now: int, download=feed.download) -> bool:
    """Read the feed once. Returns True if it worked.

    Saving the data and updating the alerts share one transaction, so nobody
    ever sees new trains with old alerts, or half of an update.
    """
    try:
        latest, error = feed.parse(download(settings.feed_url), now), None
    except feed.FeedError as problem:
        latest, error = None, str(problem)

    with engine.begin() as db:
        if latest:
            database.save_feed(db, latest, now)
        else:
            database.save_failure(db, error, now)
        health.update_alerts(db, now, settings)
        database.delete_old(db, before=now - settings.keep_days * DAY)

    if latest:
        log.info("read %d trains, feed is %d seconds old", latest.trains, now - latest.made_at)
    else:
        log.warning("poll failed: %s", error)
    return latest is not None


def load_station_names(engine: Engine, url: str) -> int:
    """Read station names from the stops.txt file inside a GTFS zip."""
    reply = requests.get(url, timeout=60)
    reply.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(reply.content)) as archive:
        text = archive.read("stops.txt").decode("utf-8-sig")
    names = {row["stop_id"]: row["stop_name"][:200] for row in csv.DictReader(io.StringIO(text))}
    with engine.begin() as db:
        database.save_station_names(db, names)
    return len(names)


def run(settings: Settings, stop: threading.Event | None = None) -> None:
    """Poll until told to stop. A failure is logged and tried again, never fatal."""
    stop = stop or threading.Event()
    engine = database.connect(settings.database_url)
    ready = False
    names_loaded = not settings.station_names_url

    while not stop.is_set():
        started = time.monotonic()
        try:
            if not ready:
                database.create_tables(engine)
                ready = True
            poll_once(engine, settings, int(time.time()))
            if not names_loaded:
                names_loaded = True  # names are nice to have, so try only once
                count = load_station_names(engine, settings.station_names_url)
                log.info("loaded %d station names", count)
        except SQLAlchemyError as error:
            ready = False  # the database may come back empty, so check the tables again
            log.error("database problem, will try again: %s", type(error).__name__)
        except (requests.RequestException, zipfile.BadZipFile, KeyError) as error:
            log.warning("could not load station names: %s", type(error).__name__)
        HEARTBEAT.touch()
        stop.wait(max(0, settings.poll_seconds - (time.monotonic() - started)))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # Containers are stopped with SIGTERM. Finish the current poll, then leave.
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    run(settings_module.load(), stopping)
