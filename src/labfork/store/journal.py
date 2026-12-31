"""The local durable journal: SQLite in WAL mode. Intent is written before the provider is asked.

One journal owns its resources through the label `journal=<id>`, so two checkouts that share a cluster
never remove each other's.
"""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..domain.model import NEXT, Lab, LabState, NodePoint, NodeRef, Operation, Owned, Template, TemplateState

SCHEMA = """
create table if not exists meta(key text primary key, value text not null);
create table if not exists templates(id text primary key, name text not null, version integer not null, state text not null,
  body text not null, unique(name, version));
create table if not exists labs(id text primary key, state text not null, body text not null);
create table if not exists operations(id text primary key, kind text not null, target text not null, phase text not null,
  key text unique, seq integer not null, body text not null);
create table if not exists resources(name text primary key, kind text not null, owner text not null, generation integer not null,
  operation text not null, provider_id text not null, state text not null);
create index if not exists resources_owner on resources(owner, generation);
"""
FORMAT = "1"


class Busy(RuntimeError):
    """Another process works on this target."""


class BadTransition(RuntimeError):
    pass


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Journal:
    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory = directory
        self._lock = threading.RLock()
        self._db = sqlite3.connect(directory / "journal.db", check_same_thread=False, isolation_level=None, timeout=30)
        self._db.execute("pragma journal_mode=wal")
        self._db.execute("pragma synchronous=full")
        self._db.executescript(SCHEMA)
        with self.transaction():
            self._db.execute("insert or ignore into meta values('format', ?), ('id', ?)", (FORMAT, uuid.uuid4().hex[:12]))
        if (have := self._meta("format")) != FORMAT:
            raise RuntimeError(f"journal format {have} is not {FORMAT}")
        self.id = self._meta("id")

    def _meta(self, key: str) -> str:
        return str(self._db.execute("select value from meta where key=?", (key,)).fetchone()[0])

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        with self._lock:
            if self._db.in_transaction:  # joined to the outer one
                yield
                return
            self._db.execute("begin immediate")
            try:
                yield
            except BaseException:
                self._db.execute("rollback")
                raise
            self._db.execute("commit")

    def _all(self, sql: str, *args: Any) -> list[tuple[Any, ...]]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # -- locks: held by the operating system, so a crash lets them go ----------

    @contextmanager
    def lock(self, target: str, patience: float = 0.0) -> Iterator[None]:
        """Waits up to `patience` seconds for the process that has it."""
        folder = self.directory / "locks"
        folder.mkdir(exist_ok=True)
        handle = os.open(folder / target.replace("/", "_"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            end = time.monotonic() + patience
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= end:
                        raise Busy(f"{target} is busy: another labfork process works on it") from None
                    time.sleep(0.1)
            yield
        finally:
            os.close(handle)

    def locked(self, target: str) -> bool:
        """Whether a living process has this lock."""
        try:
            with self.lock(target):
                return False
        except Busy:
            return True

    # -- templates ------------------------------------------------------------

    def save_template(self, t: Template) -> Template:
        with self.transaction():
            self._db.execute("insert into templates values(?,?,?,?,?) on conflict(id) do update set state=excluded.state, "
                             "body=excluded.body", (t.id, t.name, t.version, t.state, json.dumps(asdict(t))))
        return t

    def templates(self) -> list[Template]:
        rows = self._all("select body from templates where state != ? order by name, version", TemplateState.DELETED)
        return [_template(json.loads(r[0])) for r in rows]

    def next_version(self, name: str) -> int:
        return int(self._all("select coalesce(max(version), 0) + 1 from templates where name=?", name)[0][0])

    # -- labs -----------------------------------------------------------------

    def save_lab(self, lab: Lab) -> Lab:
        with self.transaction():
            before = self.lab(lab.id)
            if before and before.state != lab.state and lab.state not in NEXT[before.state] and before.state != LabState.DELETED:
                raise BadTransition(f"lab {lab.id}: {before.state} cannot become {lab.state}")
            # what only a saved lab has is written only for one: an older LabFork then reads every other record as before
            body = {k: v for k, v in asdict(lab).items() if v or k not in ("saved_until", "saved_healthy")}
            self._db.execute("insert into labs values(?,?,?) on conflict(id) do update set state=excluded.state, "
                             "body=excluded.body", (lab.id, lab.state, json.dumps(body)))
        return lab

    def lab(self, id: str) -> Lab | None:
        rows = self._all("select body from labs where id=?", id)
        return _lab(json.loads(rows[0][0])) if rows else None

    def labs(self) -> list[Lab]:
        rows = self._all("select body from labs where state != ? order by id", LabState.DELETED)
        return [_lab(json.loads(r[0])) for r in rows]

    # -- operations -----------------------------------------------------------

    def begin(self, kind: str, target: str, key: str | None = None) -> Operation:
        op = Operation(id=uuid.uuid4().hex[:12], kind=kind, target=target, phase="started", key=key, created_at=now())
        with self.transaction():
            if key:  # a failed attempt may be tried again under the same key
                for (body,) in self._all("select body from operations where key=?", key):
                    before = json.loads(body)
                    op.attempts = before["attempts"] + 1
                    self._db.execute("update operations set key=null where id=?", (before["id"],))
            seq = self._all("select coalesce(max(seq), 0) + 1 from operations")[0][0]
            self._db.execute("insert into operations values(?,?,?,?,?,?,?)",
                             (op.id, kind, target, op.phase, key, seq, json.dumps(asdict(op))))
        return op

    def save_operation(self, op: Operation) -> None:
        with self.transaction():
            self._db.execute("update operations set phase=?, body=? where id=?", (op.phase, json.dumps(asdict(op)), op.id))

    def operation_by_key(self, key: str) -> Operation | None:
        rows = self._all("select body from operations where key=?", key)
        return Operation(**json.loads(rows[0][0])) if rows else None

    def interrupt_unfinished(self, in_work: Collection[str] = ()) -> list[Operation]:
        """Mark what a process that ended left open. Only for the holder of the lock. in_work: templates that are being built."""
        cut = [op for op in self.operations() if op.phase not in ("done", "failed", "interrupted")
               and op.result.get("template") not in in_work]
        for op in cut:
            op.error, op.phase = f"interrupted while: {op.phase}", "interrupted"
            self.save_operation(op)
        return cut

    def operations(self, last: int = 1000) -> list[Operation]:
        rows = self._all("select body from operations order by seq desc limit ?", last)
        return [Operation(**json.loads(r[0])) for r in rows][::-1]

    # -- resources ------------------------------------------------------------

    def intend(self, r: Owned) -> None:
        with self.transaction():
            self._db.execute("insert into resources values(?,?,?,?,?,?,?)",
                             (r.name, r.kind, r.owner, r.generation, r.operation, r.provider_id, r.state))

    def present(self, name: str, provider_id: str) -> None:
        with self.transaction():
            self._db.execute("update resources set provider_id=?, state='present' where name=?", (provider_id, name))

    def gone(self, name: str) -> None:
        with self.transaction():
            self._db.execute("update resources set state='deleted' where name=?", (name,))

    def resources(self, owner: str | None = None, deleted: bool = False) -> list[Owned]:
        rows = self._all("select name, kind, owner, generation, operation, provider_id, state from resources order by rowid")
        found = [Owned(*r) for r in rows]
        return [r for r in found if (deleted or r.state != "deleted") and owner in (None, r.owner)]


def _nodes(raw: dict[str, Any]) -> dict[str, NodeRef]:
    return {n: NodeRef(**v) for n, v in raw.items()}


def _lab(raw: dict[str, Any]) -> Lab:
    return replace(Lab(**raw), state=LabState(raw["state"]), nodes=_nodes(raw["nodes"]))


def _template(raw: dict[str, Any]) -> Template:
    return replace(Template(**raw), state=TemplateState(raw["state"]), source=_nodes(raw["source"]),
                   points={n: NodePoint(**v) for n, v in raw["points"].items()})
