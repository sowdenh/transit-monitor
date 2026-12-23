"""Backs up the whole database to a folder or to Azure Blob Storage, and restores it.

    python -m transit_monitor.backup create
    python -m transit_monitor.backup list
    python -m transit_monitor.backup restore latest --replace

A backup is compressed text with one row on each line, so it does not depend on
the database. One made from SQLite can be restored into PostgreSQL.
"""

import argparse
import gzip
import hashlib
import json
import time
from pathlib import Path

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.engine import Engine

from . import database, settings as settings_module
from .settings import Settings

VERSION = 1
PREFIX, SUFFIX = "transit-", ".jsonl.gz"
TABLES = {table.name: table for table in database.metadata.sorted_tables}


class BackupError(Exception):
    pass


# --- Turning the database into bytes and back -------------------------------

def dump(engine: Engine) -> bytes:
    """Copy every table as it was at a single moment, even while the collector writes."""
    lines = []
    with engine.connect() as db:
        if engine.dialect.name == "postgresql":
            db = db.execution_options(isolation_level="REPEATABLE READ")
        else:
            db.exec_driver_sql("BEGIN")
        for name, table in TABLES.items():
            for row in db.execute(select(table)):
                lines.append(json.dumps([name, dict(row._mapping)]))
    body = "\n".join(lines).encode()
    header = {"version": VERSION, "rows": len(lines), "sha256": hashlib.sha256(body).hexdigest()}
    return gzip.compress(json.dumps(header).encode() + b"\n" + body)


def read(data: bytes) -> dict[str, list[dict]]:
    """Check a backup and return its rows. Anything damaged is refused."""
    try:
        header_line, _, body = gzip.decompress(data).partition(b"\n")
        header = json.loads(header_line)
        if header["version"] != VERSION:
            raise BackupError(f"this backup has version {header['version']}, not {VERSION}")
        if hashlib.sha256(body).hexdigest() != header["sha256"]:
            raise BackupError("the backup is damaged: its checksum does not match")
        rows = {name: [] for name in TABLES}
        for line in body.splitlines():
            name, row = json.loads(line)
            rows[name].append(row)
        return rows
    except (OSError, EOFError, ValueError, KeyError, TypeError) as error:
        raise BackupError("the backup is damaged or is not a backup") from error


def load(engine: Engine, data: bytes, replace: bool = False) -> int:
    """Put a backup into the database: all of it, or none of it if anything fails."""
    tables = read(data)  # check everything before touching the database
    database.create_tables(engine)
    with engine.begin() as db:
        if not replace and any(db.scalar(select(func.count()).select_from(t))
                               for t in TABLES.values()):
            raise BackupError("the database already has data; add --replace to overwrite it")
        for table in reversed(TABLES.values()):
            db.execute(delete(table))
        for name, rows in tables.items():
            if rows:
                db.execute(insert(TABLES[name]), rows)
        if engine.dialect.name == "postgresql":
            _continue_numbering(db)
    return sum(len(rows) for rows in tables.values())


def _continue_numbering(db) -> None:
    """PostgreSQL counts row IDs separately, so move the counter past the restored rows.

    Without this, the first new poll after a restore reuses an ID and fails.
    """
    for name in ("polls", "alerts"):
        db.execute(text(
            f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), "
            f"(SELECT COALESCE(MAX(id), 0) + 1 FROM {name}), false)"))


# --- Where backups are kept --------------------------------------------------

class FolderStore:
    def __init__(self, folder: str):
        self.folder = Path(folder)

    def save(self, name: str, data: bytes) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        # Write under another name first, so a crash can't leave half a backup.
        unfinished = self.folder / f"{name}.part"
        unfinished.write_bytes(data)
        unfinished.replace(self.folder / name)

    def read(self, name: str) -> bytes:
        return (self.folder / name).read_bytes()

    def names(self) -> list[str]:
        return sorted(p.name for p in self.folder.glob(f"{PREFIX}*{SUFFIX}"))

    def delete(self, name: str) -> None:
        (self.folder / name).unlink()


class BlobStore:
    """Azure Blob Storage, or Azurite, Microsoft's free local copy of it."""

    def __init__(self, connection_string: str, container: str):
        from azure.core.exceptions import ResourceExistsError
        from azure.storage.blob import BlobServiceClient
        service = BlobServiceClient.from_connection_string(connection_string)
        self.container = service.get_container_client(container)
        try:
            self.container.create_container()
        except ResourceExistsError:
            pass

    def save(self, name: str, data: bytes) -> None:
        self.container.upload_blob(name, data)

    def read(self, name: str) -> bytes:
        return self.container.download_blob(name).readall()

    def names(self) -> list[str]:
        return sorted(b.name for b in self.container.list_blobs(name_starts_with=PREFIX))

    def delete(self, name: str) -> None:
        self.container.delete_blob(name)


def open_store(settings: Settings):
    if settings.blob_connection_string:
        return BlobStore(settings.blob_connection_string, settings.blob_container)
    return FolderStore(settings.backup_folder)


# --- The three commands ------------------------------------------------------

def create(engine: Engine, store, keep: int, now: float) -> str:
    """Save a backup, read it back to prove it works, then delete the oldest ones."""
    name = f"{PREFIX}{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(now))}{SUFFIX}"
    store.save(name, dump(engine))
    read(store.read(name))
    for old in store.names()[:-keep]:
        store.delete(old)
    return name


def restore(engine: Engine, store, name: str, replace: bool = False) -> tuple[str, int]:
    names = store.names()
    if name == "latest" and names:
        name = names[-1]
    if name not in names:
        raise BackupError("no such backup; use list to see them")
    return name, load(engine, store.read(name), replace)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m transit_monitor.backup")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create")
    commands.add_parser("list")
    restoring = commands.add_parser("restore")
    restoring.add_argument("name", help="a name from list, or latest")
    restoring.add_argument("--replace", action="store_true", help="overwrite existing data")
    options = parser.parse_args()

    settings = settings_module.load()
    store = open_store(settings)
    if options.command == "list":
        print("\n".join(store.names()) or "no backups yet")
        return
    engine = database.connect(settings.database_url)
    try:
        if options.command == "create":
            print("saved", create(engine, store, settings.backups_to_keep, time.time()))
        else:
            name, rows = restore(engine, store, options.name, options.replace)
            print(f"restored {rows} rows from {name}")
    except BackupError as error:
        raise SystemExit(f"error: {error}") from None


if __name__ == "__main__":
    main()
