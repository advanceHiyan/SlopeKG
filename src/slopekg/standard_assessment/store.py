"""Independent assessment schemas sharing the SQLite transaction mechanism."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from .contract import encoded


class _RecordStore:
    tables: dict[str, str]

    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def _reader(self):
        # Looking up history must not recreate a retired empty file. An existing
        # store can still contain unrelated historical tables; do not migrate it.
        if not self.path.is_file():
            yield None
            return
        db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=20)
        try:
            db.execute("BEGIN")
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            yield db if names.intersection(self.tables) else None
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=20)
        try:
            db.execute("PRAGMA busy_timeout=20000")
            db.execute("BEGIN IMMEDIATE")
            for name in self.tables:
                db.execute(f"CREATE TABLE IF NOT EXISTS {name} (record_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def get(self, table: str, record_id: str, db=None) -> dict:
        if table not in self.tables:
            raise ValueError("unknown table")
        if db is None:
            with self._reader() as session:
                if session is None:
                    raise KeyError(record_id)
                return self.get(table, record_id, session)
        row = db.execute(f"SELECT payload FROM {table} WHERE record_id=?", (record_id,)).fetchone()
        if row is None:
            raise KeyError(record_id)
        return json.loads(row[0])

    def rows(self, table: str, db=None) -> list[dict]:
        if table not in self.tables:
            raise ValueError("unknown table")
        if db is None:
            with self._reader() as session:
                return [] if session is None else self.rows(table, session)
        return [json.loads(r[0]) for r in db.execute(f"SELECT payload FROM {table} ORDER BY rowid")]

    def put(self, table: str, record: dict, db) -> None:
        if table not in self.tables:
            raise ValueError("unknown table")
        rid = record[self.tables[table]]
        text = encoded(record)
        previous = db.execute(f"SELECT payload FROM {table} WHERE record_id=?", (rid,)).fetchone()
        if previous is not None:
            if previous[0] != text:
                raise ValueError(f"immutable {table} collision: {rid}")
            return
        db.execute(f"INSERT INTO {table}(record_id,payload) VALUES(?,?)", (rid, text))

    def export(self) -> dict:
        with self._reader() as db:
            return {name: [] if db is None else self.rows(name, db) for name in self.tables}


class HybridAssessmentStore(_RecordStore):
    """Current slope assessments use immutable cases, results and reviews."""
    tables = {
        "hybrid_case": "case_id", "hybrid_result": "result_id", "hybrid_review": "review_id",
    }


class AssessmentStore(_RecordStore):
    """The independent standard-assessment pilot and its debug workspace."""
    tables = {
        "assessment_case": "case_id", "fact_assertion": "fact_id", "derivation_run": "derivation_id",
        "case_resolution": "resolution_id", "assessment_result": "result_id", "review_decision": "review_id",
        "identity_binding": "binding_id", "evidence_context": "context_id", "source_record": "record_ref_id",
    }

    def update_case(self, case: dict, db) -> None:
        # All old resolutions and outputs remain immutable and versioned.
        db.execute("UPDATE assessment_case SET payload=? WHERE record_id=?", (encoded(case), case["case_id"]))
