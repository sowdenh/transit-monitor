"""The web side: a status page, a JSON API, health checks and metrics.

It only reads the database, so several copies can run at once.
"""

import logging
import signal
import sys
import time

from flask import Flask, Response, jsonify, render_template
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import database, health, settings as settings_module
from .settings import Settings

log = logging.getLogger("api")


def create_app(settings: Settings, clock=time.time) -> Flask:
    app = Flask(__name__)
    engine = database.connect(settings.database_url)

    def now() -> int:
        return int(clock())

    @app.get("/")
    def page():
        moment = now()
        with engine.connect() as db:
            stops = database.next_arrivals(db, moment, moment - health.SEEN_WITHIN_SECONDS)
            return render_template(
                "status.html",
                summary=health.summary(db, moment, settings),
                history=database.recent_alerts(db),
                stops=[{"name": s.name, "line": health.subject_for(s.route_id, s.stop_id),
                        "stop_id": s.stop_id,
                        "minutes": None if s.next is None else (s.next - moment) // 60}
                       for s in stops],
                limit=settings.max_wait_minutes,
                now=moment)

    @app.get("/api/status")
    def status():
        with engine.connect() as db:
            return jsonify(health.summary(db, now(), settings))

    @app.get("/api/stops/<stop_id>/arrivals")
    def stop_arrivals(stop_id: str):
        moment = now()
        with engine.connect() as db:
            name = database.station_name(db, stop_id)
            if name is None:
                return jsonify(error="unknown stop"), 404
            rows = database.arrivals_at(db, stop_id, moment)
        return jsonify(stop_id=stop_id, name=name, arrivals=[
            {"trip_id": r.trip_id, "route_id": r.route_id, "time": r.time,
             "minutes": round((r.time - moment) / 60, 1)} for r in rows])

    @app.get("/api/alerts")
    def alert_history():
        with engine.connect() as db:
            return jsonify([dict(row._mapping) for row in database.recent_alerts(db)])

    @app.get("/healthz")
    def healthz():
        """Is this program alive? It must not check the database.

        Kubernetes restarts a copy that fails this. If a database outage made it
        fail, every copy would restart again and again and fix nothing.
        """
        return "ok\n"

    @app.get("/readyz")
    def readyz():
        """Can this copy answer requests? If not, Kubernetes stops sending it any."""
        with engine.connect() as db:
            db.execute(text("SELECT 1"))
        return "ready\n"

    @app.get("/metrics")
    def metrics():
        with engine.connect() as db:
            body = metrics_text(health.summary(db, now(), settings))
        return Response(body, content_type="text/plain; version=0.0.4")

    @app.errorhandler(SQLAlchemyError)
    def database_problem(error):
        # Log the detail, but don't show visitors anything about the database.
        log.error("database problem: %s", type(error).__name__)
        return jsonify(error="the database is not available"), 503

    @app.template_filter("clock")
    def clock_time(seconds):
        return time.strftime("%H:%M:%S UTC", time.gmtime(seconds)) if seconds else ""

    return app


def metrics_text(summary: dict) -> str:
    """Write the numbers in the plain text format that Prometheus reads."""
    lines = []

    def add(name, help_text, samples):
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        for labels, value in samples:
            joined = ",".join(f'{key}="{_escape(label)}"' for key, label in labels.items())
            lines.append(f"{name}{{{joined}}} {value}" if joined else f"{name} {value}")

    for name, help_text in (("collector_age_seconds", "Seconds since the collector last ran"),
                            ("feed_age_seconds", "Seconds since the feed was made")):
        if summary[name] is not None:
            add(f"transit_{name}", help_text, [({}, summary[name])])
    add("transit_trains", "Trains in the last good feed", [({}, summary["trains"])])
    add("transit_status", "1 for the current overall status", [
        ({"status": s}, int(summary["status"] == s)) for s in ("good", "problem", "unknown")])
    add("transit_longest_wait_minutes", "Longest wait on each line, +Inf if no train is due", [
        ({"line": w["subject"]}, "+Inf" if w["minutes"] is None else w["minutes"])
        for w in summary["waits"]])
    add("transit_open_alerts", "Alerts open now", [({}, len(summary["open_alerts"]))])
    return "\n".join(lines) + "\n"


def _escape(value: str) -> str:
    return value.replace("\\", r"\\").replace('"', r"\"").replace("\n", r"\n")


def serve(settings: Settings, host: str = "0.0.0.0", port: int = 8080) -> None:
    from waitress import serve as waitress_serve
    waitress_serve(create_app(settings), host=host, port=port, threads=8)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # Containers are stopped with SIGTERM, which Python ignores there unless told otherwise.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    serve(settings_module.load())
