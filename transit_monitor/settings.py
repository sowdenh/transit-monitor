"""Settings, read from environment variables.

The same code runs on a laptop, in Docker and in Kubernetes. Only the
environment changes, so nothing here needs editing between them.
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///data/transit.db"
    feed_url: str = "http://127.0.0.1:9000/feed"
    station_names_url: str = ""  # a GTFS zip holding stops.txt; blank means skip it
    poll_seconds: int = 15
    stale_after_seconds: int = 120  # a feed older than this can't be trusted
    max_wait_minutes: int = 12  # a longer wait than this is a problem
    failures_before_alert: int = 3  # one failed download is normal, three in a row is not
    keep_days: int = 7  # older history is deleted
    backup_folder: str = "backups"
    backups_to_keep: int = 14
    blob_connection_string: str = ""  # set this to store backups in Azure Blob Storage
    blob_container: str = "transit-backups"

    @property
    def silent_after_seconds(self) -> int:
        """If the collector has written nothing for this long, assume it has stopped."""
        return max(60, self.poll_seconds * 4)


def load() -> Settings:
    """Build settings from variables such as MAX_WAIT_MINUTES, keeping defaults for the rest."""
    values = {}
    for name, field in Settings.__dataclass_fields__.items():
        text = os.environ.get(name.upper())
        if not text:
            continue
        if field.type is int or field.type == "int":
            try:
                values[name] = int(text)
            except ValueError:
                raise SystemExit(f"{name.upper()} must be a whole number, not {text!r}") from None
            if values[name] < 1:
                raise SystemExit(f"{name.upper()} must be 1 or more")
        else:
            values[name] = text
    return Settings(**values)
