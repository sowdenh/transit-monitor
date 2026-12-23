"""Decides whether service is healthy.

The main idea: "we don't know" is a different answer from "all good". If the
feed is frozen or down, the monitor says so and stops judging the trains,
because old predictions can look perfectly normal.
"""

from dataclasses import dataclass

from sqlalchemy.engine import Connection

from . import database
from .settings import Settings

FEED_DOWN = "feed_down"
FEED_STALE = "feed_stale"
LONG_WAIT = "long_wait"

SEEN_WITHIN_SECONDS = 3600
DIRECTIONS = {"N": "northbound", "S": "southbound"}


@dataclass(frozen=True)
class Problem:
    kind: str
    subject: str
    message: str


@dataclass(frozen=True)
class Wait:
    """The longest wait on one route in one direction. None minutes means no train is due."""
    subject: str
    station: str
    minutes: float | None

    def is_longer_than(self, limit: int) -> bool:
        return self.minutes is None or self.minutes > limit


def subject_for(route_id: str, stop_id: str) -> str:
    """Name a route and direction. New York stop IDs end in N or S for the direction."""
    direction = DIRECTIONS.get(stop_id[-1:], "")
    return f"{route_id} {direction}".strip()


def longest_waits(db: Connection, now: int) -> list[Wait]:
    """Find the worst stop for each route and direction.

    Grouping matters: one missing train affects every stop on the line, and
    one alert is more useful than one alert for each stop.
    """
    worst: dict[str, Wait] = {}
    for row in database.next_arrivals(db, now, seen_since=now - SEEN_WITHIN_SECONDS):
        subject = subject_for(row.route_id, row.stop_id)
        minutes = None if row.next is None else (row.next - now) / 60
        wait = Wait(subject, row.name, minutes)
        current = worst.get(subject)
        if current is None or _sort_value(wait) > _sort_value(current):
            worst[subject] = wait
    return [worst[subject] for subject in sorted(worst)]


def _sort_value(wait: Wait) -> float:
    return float("inf") if wait.minutes is None else wait.minutes


def feed_problem(db: Connection, now: int, settings: Settings) -> Problem | None:
    """Return a problem if the predictions can't be trusted right now."""
    failures = database.failures_in_a_row(db)
    if failures >= settings.failures_before_alert:
        error = database.last_poll(db).error
        return Problem(FEED_DOWN, "feed", f"Can't read the feed: {error}")
    good = database.last_poll(db, only_good=True)
    if good and now - good.feed_made_at > settings.stale_after_seconds:
        return Problem(FEED_STALE, "feed", "The feed answers, but its data has stopped updating")
    return None


def update_alerts(db: Connection, now: int, settings: Settings) -> None:
    """Open an alert for each new problem and close alerts whose problem has gone."""
    feed = feed_problem(db, now, settings)
    if feed:
        problems = [feed]
    else:
        problems = [
            Problem(LONG_WAIT, wait.subject, _describe(wait))
            for wait in longest_waits(db, now)
            if wait.is_longer_than(settings.max_wait_minutes)]

    wanted = {(p.kind, p.subject): p for p in problems}
    already_open = {(a.kind, a.subject): a for a in database.open_alerts(db)}

    for key in wanted.keys() - already_open.keys():
        problem = wanted[key]
        database.open_alert(db, problem.kind, problem.subject, problem.message, now)
    for key in already_open.keys() - wanted.keys():
        if feed and key[0] == LONG_WAIT:
            continue  # we can't see the trains, so we can't say the wait is over
        database.close_alert(db, already_open[key].id, now)


def _describe(wait: Wait) -> str:
    if wait.minutes is None:
        return f"No train due at {wait.station}"
    return f"{wait.minutes:.0f} minute wait at {wait.station}"


def summary(db: Connection, now: int, settings: Settings) -> dict:
    """The overall answer shown on the status page: good, problem or unknown."""
    last = database.last_poll(db)
    good = database.last_poll(db, only_good=True)
    open_now = database.open_alerts(db)
    waits = longest_waits(db, now)
    feed = feed_problem(db, now, settings)

    if last is None:
        status, reason = "unknown", "No data has been collected yet"
    elif now - last.polled_at > settings.silent_after_seconds:
        # The collector can't raise an alert about itself once it has stopped,
        # so this is worked out here, when somebody asks.
        status, reason = "unknown", "The collector has stopped"
    elif feed:
        status, reason = "unknown", feed.message
    elif good is None:
        status, reason = "unknown", "The feed has not been read yet"
    elif open_now:
        status = "problem"
        reason = "; ".join(f"{alert.subject}: {alert.message}" for alert in open_now)
    else:
        status, reason = "good", "Trains are running at normal intervals"

    return {
        "status": status,
        "reason": reason,
        "trains": good.trains if good else 0,
        "collector_age_seconds": now - last.polled_at if last else None,
        "feed_age_seconds": max(0, now - good.feed_made_at) if good else None,
        "waits": [
            {"subject": w.subject, "station": w.station,
             "minutes": None if w.minutes is None else round(w.minutes, 1)}
            for w in waits],
        "open_alerts": [
            {"kind": a.kind, "subject": a.subject, "message": a.message, "opened_at": a.opened_at}
            for a in open_now],
    }
