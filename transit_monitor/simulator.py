"""A made-up train line that publishes a real GTFS-Realtime feed.

It lets you cause problems on purpose, which you can't do to a real railway.
The monitor reads it exactly as it would read a real agency's feed.
"""

import io
import signal
import sys
import time
import zipfile

from flask import Flask, Response, abort, redirect, render_template
from google.transit import gtfs_realtime_pb2

ROUTE = "X"
STATIONS = ["Harbor", "Market St", "City Hall", "Museum", "University", "Park Ave",
            "Riverside", "Airport"]
MINUTES_BETWEEN_TRAINS = 6
MINUTES_BETWEEN_STATIONS = 2
LOOK_AHEAD_MINUTES = 40
GAP_TRAINS = 4

SCENARIOS = {
    "normal": "Trains every 6 minutes",
    "gap": "Four northbound trains in a row are cancelled",
    "frozen": "The feed keeps answering, but its data stops updating",
    "down": "The feed server returns errors",
    "garbage": "The feed sends nonsense",
}


class Simulator:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.scenario = "normal"
        self.changed_at = 0

    def set_scenario(self, name: str) -> None:
        if name not in SCENARIOS:
            raise ValueError(f"unknown scenario {name!r}")
        self.scenario = name
        self.changed_at = int(self.clock())

    def feed(self) -> bytes | None:
        """The feed as bytes, or None if the pretend server is down."""
        if self.scenario == "down":
            return None
        if self.scenario == "garbage":
            return b"this is not a train feed"
        moment = self.changed_at if self.scenario == "frozen" else int(self.clock())
        return self._build(moment)

    def _build(self, now: int) -> bytes:
        message = gtfs_realtime_pb2.FeedMessage()
        message.header.gtfs_realtime_version = "2.0"
        message.header.timestamp = now

        every = MINUTES_BETWEEN_TRAINS * 60
        hop = MINUTES_BETWEEN_STATIONS * 60
        whole_trip = hop * (len(STATIONS) - 1)
        first = (now - whole_trip) // every
        last = (now + LOOK_AHEAD_MINUTES * 60) // every

        for direction in "NS":
            for number in range(first, last + 1):
                leaves = number * every
                if direction == "N" and self._cancelled(leaves):
                    continue
                entity = message.entity.add()
                entity.id = f"{direction}{number}"
                entity.trip_update.trip.trip_id = f"{ROUTE}-{direction}-{number}"
                entity.trip_update.trip.route_id = ROUTE
                order = range(len(STATIONS)) if direction == "N" else reversed(range(len(STATIONS)))
                for position, station in enumerate(order):
                    due = leaves + position * hop
                    if due >= now:
                        stop = entity.trip_update.stop_time_update.add()
                        stop.stop_id = f"X{station + 1:02d}{direction}"
                        stop.arrival.time = due
        return message.SerializeToString()

    def _cancelled(self, leaves: int) -> bool:
        gap = GAP_TRAINS * MINUTES_BETWEEN_TRAINS * 60
        return self.scenario == "gap" and self.changed_at <= leaves < self.changed_at + gap


def station_names() -> dict[str, str]:
    return {f"X{number:02d}{direction}": name
            for number, name in enumerate(STATIONS, start=1) for direction in "NS"}


def create_app(simulator: Simulator | None = None) -> Flask:
    app = Flask(__name__)
    simulator = simulator or Simulator()

    @app.get("/")
    def page():
        return render_template("simulator.html", scenarios=SCENARIOS, current=simulator.scenario)

    @app.get("/feed")
    def feed():
        body = simulator.feed()
        if body is None:
            return "simulated outage\n", 503
        return Response(body, content_type="application/x-protobuf")

    @app.get("/stations.zip")
    def stations():
        return Response(_stations_zip(), content_type="application/zip")

    @app.post("/scenario/<name>")
    def change(name: str):
        if name not in SCENARIOS:
            abort(404)
        simulator.set_scenario(name)
        return redirect("/", code=303)

    return app


def _stations_zip() -> bytes:
    """Station names in the same kind of file a real agency publishes."""
    buffer = io.BytesIO()
    rows = [f"{stop_id},{name}" for stop_id, name in station_names().items()]
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("stops.txt", "\n".join(["stop_id,stop_name", *rows]))
    return buffer.getvalue()


def serve(host: str = "0.0.0.0", port: int = 9000) -> None:
    from waitress import serve as waitress_serve
    waitress_serve(create_app(), host=host, port=port, threads=4)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    serve()
