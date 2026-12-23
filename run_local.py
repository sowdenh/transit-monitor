"""Runs everything on your own computer, with no Docker and no cloud account.

    python run_local.py          a made-up train line you can break on purpose
    python run_local.py --live   the real L train, from the MTA's public feed
"""

import argparse
import logging
import os
import socket
import threading
import time
from dataclasses import replace

from transit_monitor import api, collector, settings, simulator

LIVE_FEED = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-l"
LIVE_STATIONS = "https://rrgtfsfeeds.s3.amazonaws.com/gtfs_subway.zip"


def usable_port(wanted: int, spare: int) -> int:
    """Return the wanted port, or another one if this computer won't allow it.

    Another program may be using it. Windows also reserves blocks of ports for
    itself, and refuses them with "WinError 10013" even when nothing uses them.
    """
    for port in (wanted, spare, 0):  # 0 asks the system to pick any free port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as test:
            if os.name != "nt":
                # Allow a quick restart. On Windows this option means something else:
                # it would hide the fact that another program has the port.
                test.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                test.bind(("127.0.0.1", port))
            except OSError:
                continue
            found = test.getsockname()[1]
        if found != wanted:
            print(f"  Port {wanted} is not available, so using {found} instead.")
        return found
    raise SystemExit("No port is available on this computer.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="watch the real L train")
    live = parser.parse_args().live

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = settings.load()
    web_port = usable_port(8080, 8765)
    if live:
        # Trains run up to 20 minutes apart overnight, so allow longer waits.
        config = replace(config, feed_url=LIVE_FEED, station_names_url=LIVE_STATIONS,
                         database_url="sqlite:///data/live.db", poll_seconds=30,
                         max_wait_minutes=25)
    else:
        line_port = usable_port(9000, 9765)
        line = f"http://127.0.0.1:{line_port}"
        config = replace(config, feed_url=f"{line}/feed", station_names_url=f"{line}/stations.zip",
                         poll_seconds=5)
        threading.Thread(target=simulator.serve, args=("127.0.0.1", line_port), daemon=True).start()
        time.sleep(1)

    threading.Thread(target=collector.run, args=(config,), daemon=True).start()
    print(f"\n  Status page:  http://127.0.0.1:{web_port}")
    if not live:
        print(f"  Break things: {line}")
    print("  Press Ctrl+C to stop.\n", flush=True)
    try:
        api.serve(config, "127.0.0.1", web_port)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
