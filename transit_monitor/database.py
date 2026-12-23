"""The database: its tables, and every query the monitor makes.

SQLite is used on a laptop and PostgreSQL in Docker and Kubernetes. SQLAlchemy
writes the SQL for both, so the rest of the code does not know which is in use.
Times are stored as whole seconds in UTC.
"""

from pathlib import Path

from sqlalchemy import (
    BigInteger, Boolean, Column, Index, Integer, MetaData, String, Table,
    create_engine, delete, event, func, insert, select, update,
)
from sqlalchemy.engine import Connection, Engine, make_url

from .feed import Feed

metadata = MetaData()
# SQLite only numbers rows automatically when the column is a plain INTEGER.
row_id = BigInteger().with_variant(Integer, "sqlite")

stations = Table(
    "stations", metadata,
    Column("stop_id", String(50), primary_key=True),
    Column("name", String(200), nullable=False),
)

# Which routes call at which stops, learned by watching the feed. Without this,
# a stop that loses all its trains would vanish instead of raising an alert.
stops_served = Table(
    "stops_served", metadata,
    Column("stop_id", String(50), primary_key=True),
    Column("route_id", String(50), primary_key=True),
    Column("last_seen_at", BigInteger, nullable=False),
)

# Only the newest prediction for each train and stop.
arrivals = Table(
    "arrivals", metadata,
    Column("trip_id", String(200), primary_key=True),
    Column("stop_id", String(50), primary_key=True),
    Column("route_id", String(50), nullable=False),
    Column("time", BigInteger, nullable=False),
    Index("arrivals_by_stop", "stop_id", "time"),
)

# One row for every attempt to read the feed, including failures.
polls = Table(
    "polls", metadata,
    Column("id", row_id, primary_key=True, autoincrement=True),
    Column("polled_at", BigInteger, nullable=False, index=True),
    Column("ok", Boolean, nullable=False),
    Column("feed_made_at", BigInteger),
    Column("trains", Integer),
    Column("error", String(300)),
)

alerts = Table(
    "alerts", metadata,
    Column("id", row_id, primary_key=True, autoincrement=True),
    Column("kind", String(50), nullable=False),
    Column("subject", String(100), nullable=False),
    Column("message", String(300), nullable=False),
    Column("opened_at", BigInteger, nullable=False),
    Column("closed_at", BigInteger),
)
# The database itself refuses a second open alert for the same problem.
Index(
    "one_open_alert", alerts.c.kind, alerts.c.subject, unique=True,
    sqlite_where=alerts.c.closed_at.is_(None),
    postgresql_where=alerts.c.closed_at.is_(None),
)


def connect(url: str) -> Engine:
    """Open the database. This does not create the tables; see create_tables."""
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite":
        # pre_ping replaces connections that died while the database was restarting.
        return create_engine(parsed, pool_pre_ping=True, connect_args={"connect_timeout": 3})

    if parsed.database and parsed.database != ":memory:":
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(parsed, connect_args={"timeout": 10})

    @event.listens_for(engine, "connect")
    def use_write_ahead_log(connection, _record):
        # Lets the web page read while the collector writes.
        connection.execute("PRAGMA journal_mode=WAL")

    return engine


def create_tables(engine: Engine) -> None:
    metadata.create_all(engine)


def save_feed(db: Connection, feed: Feed, now: int) -> None:
    """Replace the predictions with the newest ones and record a good poll."""
    db.execute(insert(polls).values(
        polled_at=now, ok=True, feed_made_at=feed.made_at, trains=feed.trains))
    db.execute(delete(arrivals))
    if not feed.arrivals:
        return
    db.execute(insert(arrivals), [
        {"trip_id": a.trip_id, "stop_id": a.stop_id, "route_id": a.route_id, "time": a.time}
        for a in feed.arrivals])

    known_names = set(db.scalars(select(stations.c.stop_id)))
    new_stops = {a.stop_id for a in feed.arrivals} - known_names
    if new_stops:
        # Until a real name is loaded, a stop is shown by its ID.
        db.execute(insert(stations), [{"stop_id": s, "name": s} for s in sorted(new_stops)])

    known = {(row.stop_id, row.route_id) for row in db.execute(select(stops_served))}
    seen = {(a.stop_id, a.route_id) for a in feed.arrivals}
    if seen & known:
        db.execute(
            update(stops_served)
            .where(stops_served.c.stop_id.in_(select(arrivals.c.stop_id)
                   .where(arrivals.c.route_id == stops_served.c.route_id)))
            .values(last_seen_at=now))
    if seen - known:
        db.execute(insert(stops_served), [
            {"stop_id": stop, "route_id": route, "last_seen_at": now}
            for stop, route in sorted(seen - known)])


def save_failure(db: Connection, error: str, now: int) -> None:
    db.execute(insert(polls).values(polled_at=now, ok=False, error=error[:300]))


def save_station_names(db: Connection, names: dict[str, str]) -> None:
    known = set(db.scalars(select(stations.c.stop_id)))
    for stop_id in names.keys() & known:
        db.execute(update(stations).where(stations.c.stop_id == stop_id)
                   .values(name=names[stop_id]))
    new = [{"stop_id": s, "name": names[s]} for s in sorted(names.keys() - known)]
    if new:
        db.execute(insert(stations), new)


def last_poll(db: Connection, only_good: bool = False):
    query = select(polls).order_by(polls.c.id.desc()).limit(1)
    if only_good:
        query = query.where(polls.c.ok)
    return db.execute(query).first()


def failures_in_a_row(db: Connection) -> int:
    last_good = select(func.coalesce(func.max(polls.c.id), 0)).where(polls.c.ok).scalar_subquery()
    return db.scalar(select(func.count()).select_from(polls).where(polls.c.id > last_good))


def next_arrivals(db: Connection, now: int, seen_since: int) -> list:
    """Every stop served recently, with its next train, or None if no train is due."""
    due = (
        select(arrivals.c.stop_id, arrivals.c.route_id, func.min(arrivals.c.time).label("next"))
        .where(arrivals.c.time >= now)
        .group_by(arrivals.c.stop_id, arrivals.c.route_id)
        .subquery())
    return db.execute(
        select(stops_served.c.stop_id, stops_served.c.route_id, stations.c.name, due.c.next)
        .join(stations, stations.c.stop_id == stops_served.c.stop_id)
        .outerjoin(due, (due.c.stop_id == stops_served.c.stop_id)
                   & (due.c.route_id == stops_served.c.route_id))
        .where(stops_served.c.last_seen_at >= seen_since)
        .order_by(stops_served.c.route_id, stops_served.c.stop_id)).all()


def arrivals_at(db: Connection, stop_id: str, now: int, limit: int = 10) -> list:
    return db.execute(
        select(arrivals.c.trip_id, arrivals.c.route_id, arrivals.c.time)
        .where(arrivals.c.stop_id == stop_id, arrivals.c.time >= now)
        .order_by(arrivals.c.time).limit(limit)).all()


def station_name(db: Connection, stop_id: str) -> str | None:
    return db.scalar(select(stations.c.name).where(stations.c.stop_id == stop_id))


def open_alerts(db: Connection) -> list:
    return db.execute(
        select(alerts).where(alerts.c.closed_at.is_(None)).order_by(alerts.c.id)).all()


def recent_alerts(db: Connection, limit: int = 20) -> list:
    return db.execute(select(alerts).order_by(alerts.c.id.desc()).limit(limit)).all()


def open_alert(db: Connection, kind: str, subject: str, message: str, now: int) -> None:
    db.execute(insert(alerts).values(
        kind=kind, subject=subject, message=message, opened_at=now))


def close_alert(db: Connection, alert_id: int, now: int) -> None:
    db.execute(update(alerts).where(alerts.c.id == alert_id).values(closed_at=now))


def delete_old(db: Connection, before: int) -> None:
    """Keep the database from growing forever. Open alerts always stay."""
    db.execute(delete(polls).where(polls.c.polled_at < before))
    db.execute(delete(alerts).where(alerts.c.closed_at < before))
    db.execute(delete(stops_served).where(stops_served.c.last_seen_at < before))
