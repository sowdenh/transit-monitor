import gzip
import os

import pytest
from sqlalchemy import select

from conftest import START
from transit_monitor import backup, database


def everything(engine):
    with engine.connect() as db:
        return {name: sorted(map(repr, db.execute(select(table)).all()))
                for name, table in backup.TABLES.items()}


@pytest.fixture
def busy(world):
    """A database with some of everything in it."""
    world.poll(4)
    world.line.set_scenario("gap")
    world.poll(2)
    world.line.set_scenario("down")
    world.poll(3)
    return world


def test_restore_brings_back_exactly_what_was_lost(busy, tmp_path):
    before = everything(busy.engine)
    store = backup.FolderStore(tmp_path / "backups")
    backup.create(busy.engine, store, keep=14, now=START)
    database.metadata.drop_all(busy.engine)
    backup.restore(busy.engine, store, "latest")
    assert everything(busy.engine) == before
    assert all(before.values())


def test_the_monitor_carries_on_after_a_restore(busy):
    """PostgreSQL would reuse old row IDs here if its counters were not moved."""
    data = backup.dump(busy.engine)
    database.metadata.drop_all(busy.engine)
    backup.load(busy.engine, data)
    busy.line.set_scenario("normal")
    busy.poll(2)
    assert busy.open_alerts() == []
    busy.line.set_scenario("gap")
    busy.poll()
    assert busy.open_alerts() == [("long_wait", "X northbound")]


def test_restore_will_not_overwrite_by_accident(busy):
    before = everything(busy.engine)
    with pytest.raises(backup.BackupError, match="--replace"):
        backup.load(busy.engine, backup.dump(busy.engine))
    assert everything(busy.engine) == before


def test_a_failed_restore_changes_nothing(busy):
    """The backup below has a repeated row, so the restore fails partway through."""
    before = everything(busy.engine)
    tables = backup.read(backup.dump(busy.engine))
    tables["stations"].append(tables["stations"][0])
    original, backup.read = backup.read, lambda _data: tables
    try:
        with pytest.raises(Exception):
            backup.load(busy.engine, b"", replace=True)
    finally:
        backup.read = original
    assert everything(busy.engine) == before


def test_damaged_backups_are_refused(busy):
    good = backup.dump(busy.engine)
    edited = gzip.compress(gzip.decompress(good).replace(b"X northbound", b"X southbound"))
    for bad in (b"", b"hello", good[:-20], edited, gzip.compress(b"[]\n"), gzip.compress(b"{}\n")):
        with pytest.raises(backup.BackupError):
            backup.read(bad)


def test_only_the_newest_backups_are_kept(world, tmp_path):
    store = backup.FolderStore(tmp_path)
    names = [backup.create(world.engine, store, keep=3, now=START + i) for i in range(5)]
    assert store.names() == names[-3:]


def test_unknown_backup_name(world, tmp_path):
    with pytest.raises(backup.BackupError, match="no such backup"):
        backup.restore(world.engine, backup.FolderStore(tmp_path), "../secrets")


@pytest.mark.skipif(not os.environ.get("TEST_BLOB_CONNECTION_STRING"),
                    reason="needs Azurite; see docs/runbook.md")
def test_blob_storage(busy):
    import uuid
    store = backup.BlobStore(os.environ["TEST_BLOB_CONNECTION_STRING"], f"test-{uuid.uuid4().hex}")
    before = everything(busy.engine)
    for i in range(3):
        backup.create(busy.engine, store, keep=2, now=START + i)
    assert len(store.names()) == 2
    backup.restore(busy.engine, store, "latest", replace=True)
    assert everything(busy.engine) == before
