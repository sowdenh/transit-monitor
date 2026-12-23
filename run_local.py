"""Runs everything on your own computer, with no Docker and no cloud account.

    python run_local.py          a made-up train line you can break on purpose
    python run_local.py --live   the real L train, from the MTA's public feed
"""

import argparse
import logging
import threading
import time
from dataclasses import replace

from transit_monitor import api, collector, settings, simulator

LIVE_FEED = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-l"
LIVE_STATIONS = "https://rrgtfsfeeds.s3.amazonaws.com/gtfs_subway.zip"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="watch the real L train")
    live = parser.parse_args().live

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = settings.load()
    if live:
        # Trains run up to 20 minutes apart overnight, so allow longer waits.
        config = replace(config, feed_url=LIVE_FEED, station_names_url=LIVE_STATIONS,
                         database_url="sqlite:///data/live.db", poll_seconds=30,
                         max_wait_minutes=25)
    else:
        config = replace(config, station_names_url="http://127.0.0.1:9000/stations.zip",
                         poll_seconds=5)
        threading.Thread(target=simulator.serve, args=("127.0.0.1", 9000), daemon=True).start()
        time.sleep(1)

    threading.Thread(target=collector.run, args=(config,), daemon=True).start()
    print("\n  Status page:  http://127.0.0.1:8080")
    if not live:
        print("  Break things: http://127.0.0.1:9000")
    print("  Press Ctrl+C to stop.\n", flush=True)
    try:
        api.serve(config, "127.0.0.1", 8080)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
