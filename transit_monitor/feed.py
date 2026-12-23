"""Downloads and reads a GTFS-Realtime feed.

GTFS-Realtime is the public format many transit agencies use for live
predictions. It is a compact binary format (Protocol Buffers), so a library
does the decoding and this file pulls out the parts the monitor needs.
"""

from dataclasses import dataclass

import requests
from google.protobuf.message import DecodeError
from google.transit import gtfs_realtime_pb2

TIMEOUT_SECONDS = 10
MAX_FEED_BYTES = 20_000_000
MAX_CLOCK_DIFFERENCE = 60


class FeedError(Exception):
    """The feed could not be downloaded or did not make sense."""


@dataclass(frozen=True)
class Arrival:
    trip_id: str
    route_id: str
    stop_id: str
    time: int  # seconds since 1970, in UTC


@dataclass(frozen=True)
class Feed:
    made_at: int  # when the agency says it produced this feed
    arrivals: list[Arrival]

    @property
    def trains(self) -> int:
        return len({arrival.trip_id for arrival in self.arrivals})


def download(url: str) -> bytes:
    """Fetch the raw feed, never waiting forever and never accepting an endless reply."""
    try:
        with requests.get(url, timeout=TIMEOUT_SECONDS, stream=True) as reply:
            reply.raise_for_status()
            body = bytearray()
            for chunk in reply.iter_content(65536):
                body += chunk
                if len(body) > MAX_FEED_BYTES:
                    raise FeedError("the feed is far larger than expected")
            return bytes(body)
    except requests.HTTPError as error:
        raise FeedError(f"the feed server answered {error.response.status_code}") from error
    except requests.RequestException as error:
        raise FeedError(f"could not reach the feed ({type(error).__name__})") from error


def parse(raw: bytes, now: int) -> Feed:
    """Turn raw bytes into predicted arrivals, dropping any that are already in the past."""
    message = gtfs_realtime_pb2.FeedMessage()
    try:
        message.ParseFromString(raw)
    except DecodeError as error:
        raise FeedError("the feed is not valid GTFS-Realtime") from error

    made_at = message.header.timestamp
    if not made_at:
        raise FeedError("the feed does not say when it was made")
    if made_at > now + MAX_CLOCK_DIFFERENCE:
        # Without this check, a feed dated in the future would never look old.
        raise FeedError("the feed is dated in the future")

    arrivals = {}
    for entity in message.entity:
        if not entity.HasField("trip_update"):
            continue
        trip = entity.trip_update.trip
        for stop in entity.trip_update.stop_time_update:
            # The first stop of a trip only has a departure time.
            time = stop.arrival.time or stop.departure.time
            if stop.stop_id and time >= now:
                key = (trip.trip_id, stop.stop_id)
                arrivals[key] = Arrival(trip.trip_id, trip.route_id, stop.stop_id, time)
    return Feed(made_at, list(arrivals.values()))
