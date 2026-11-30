"""One transactional research checkpoint per local database."""
import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

from sbq123.common.artifacts.artifact_io import canonical_json, sha256_bytes
from .contracts import Blocked, decode

SCHEMA = 1


def encode(state):
    # Preserve observation order (including across processes) separately in the state.
    data = canonical_json(state)
    return data, sha256_bytes(data)


def create(path, state):
    path = Path(path).absolute()
    fd, temp = tempfile.mkstemp(prefix=".research-", suffix=".db", dir=path.parent)
    os.close(fd)
    try:
        with closing(sqlite3.connect(temp)) as db, db:
            db.execute("CREATE TABLE session (slot INTEGER PRIMARY KEY CHECK(slot=1), body BLOB NOT NULL, digest TEXT NOT NULL)")
            db.execute("INSERT INTO session VALUES(1, ?, ?)", encode(state))
        os.link(temp, path)  # Atomic publication; never opens or replaces an existing target.
    finally:
        os.unlink(temp)


@contextmanager
def connection(path, mode):
    resolved = Path(path).resolve(strict=True)
    # Windows can return an extended local drive path. SQLite treats its '?' as a URI authority.
    if os.name == "nt" and resolved.drive.startswith("\\\\?\\") and resolved.drive[4:].endswith(":"):
        resolved = Path(str(resolved)[4:])
    uri = resolved.as_uri() + "?mode=" + mode
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        yield db


def load(db):
    row = db.execute("SELECT body,digest FROM session WHERE slot=1").fetchone()
    if row is None or sha256_bytes(row[0]) != row[1]:
        raise ValueError("Missing or corrupt session checkpoint")
    state = decode(row[0])
    if not isinstance(state, dict):
        raise ValueError("Expected a session checkpoint object")
    if state.get("schema_version") != SCHEMA:
        raise ValueError("Unsupported research session schema")
    return state


def inspect(path):
    with connection(path, "ro") as db:
        return load(db)


def update(path, operation, expected=None):
    with connection(path, "rw") as db, db:
        db.execute("BEGIN IMMEDIATE")
        state = load(db)
        if expected is not None and expected != state["generation"]:
            raise Blocked("Stale session generation; inspect the new checkpoint")
        original = encode(state)[1]
        result = operation(state)
        if encode(state)[1] != original:
            state["generation"] += 1
            db.execute("UPDATE session SET body=?, digest=? WHERE slot=1", encode(state))
        return state, result
