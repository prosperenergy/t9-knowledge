"""Import existing metadata into a local, searchable snapshot."""

import hashlib
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

SCHEMA = """
CREATE TABLE IF NOT EXISTS imports (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, source TEXT NOT NULL,
    root TEXT NOT NULL, label TEXT NOT NULL, imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY, import_id TEXT NOT NULL REFERENCES imports(id),
    path TEXT NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL, size_bytes INTEGER,
    UNIQUE(import_id, path)
);
CREATE INDEX IF NOT EXISTS files_name ON files(name_key);
CREATE INDEX IF NOT EXISTS files_path ON files(path);
CREATE VIRTUAL TABLE IF NOT EXISTS file_search USING fts5(name, path,
    tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS files_added AFTER INSERT ON files BEGIN
    INSERT INTO file_search(rowid, name, path) VALUES (new.id, new.name, new.path);
END;
CREATE TRIGGER IF NOT EXISTS files_removed AFTER DELETE ON files BEGIN
    DELETE FROM file_search WHERE rowid = old.id;
END;
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, path TEXT NOT NULL, title TEXT NOT NULL,
    source_date TEXT NOT NULL, link TEXT, fingerprint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, topic TEXT NOT NULL, statement TEXT NOT NULL, evidence TEXT NOT NULL,
    heading TEXT NOT NULL, UNIQUE(source_id, kind, topic, evidence)
);
CREATE INDEX IF NOT EXISTS claims_source ON claims(source_id);
CREATE INDEX IF NOT EXISTS claims_topic ON claims(topic);
CREATE VIRTUAL TABLE IF NOT EXISTS claim_search USING fts5(topic, statement, evidence, heading,
    tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS claims_added AFTER INSERT ON claims BEGIN
    INSERT INTO claim_search(rowid, topic, statement, evidence, heading)
    VALUES (new.id, new.topic, new.statement, new.evidence, new.heading);
END;
CREATE TRIGGER IF NOT EXISTS claims_removed AFTER DELETE ON claims BEGIN
    DELETE FROM claim_search WHERE rowid = old.id;
END;
"""


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stable_id(*values: str) -> str:
    return hashlib.sha256("\0".join(values).encode()).hexdigest()


def open_database(state: Path) -> sqlite3.Connection:
    state = state.expanduser().resolve()
    for ancestor in (state, *state.parents):
        if (ancestor / ".git").exists():
            raise ValueError("Choose a state directory outside any Git checkout")
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.stat().st_mode & 0o077:
        raise ValueError(f"State directory must be accessible only by its owner: {state}")
    path = state / "knowledge.sqlite"
    if path.is_symlink():
        raise ValueError("The local database must be a regular file")
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    if not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError("The local database must be a user-only regular file")
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


def import_rows(db, kind, source, root, label, rows):
    import_id = stable_id(kind, str(source), str(root))
    with db:
        db.execute(
            """INSERT INTO imports VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET label=excluded.label, imported_at=excluded.imported_at""",
            (import_id, kind, str(source), str(root), label, timestamp()),
        )
        db.execute("DELETE FROM files WHERE import_id = ?", (import_id,))
        db.executemany(
            "INSERT OR IGNORE INTO files(import_id, path, name, name_key, size_bytes) VALUES (?, ?, ?, ?, ?)",
            ((import_id, path, name, name.casefold(), size) for path, name, size in rows),
        )
        return db.execute("SELECT count(*) FROM files WHERE import_id = ?", (import_id,)).fetchone()[0]


def import_catalog(db, source: Path, label: str) -> int:
    source = source.expanduser().resolve(strict=True)
    wal = source.with_name(source.name + "-wal")
    if wal.exists() and wal.stat().st_size > 0:
        raise ValueError("Catalog has a live WAL. Use a settled SQLite snapshot.")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as catalog:
        rows = catalog.execute("SELECT path, name, size_bytes FROM files WHERE path IS NOT NULL")
        return import_rows(db, "catalog", source, "", label, rows)


def import_list(db, source: Path, root: Path, label: str) -> int:
    source = source.expanduser().resolve(strict=True)
    root = root.expanduser().absolute()

    def read_rows(lines):
        for number, line in enumerate(lines, 1):
            entry = line.rstrip("\r\n")
            if not entry:
                continue
            relative = PurePosixPath(entry)
            if relative.is_absolute() or ".." in relative.parts or not relative.name or "\0" in entry:
                raise ValueError(f"Invalid relative path on list line {number}")
            yield str(root / relative), relative.name, None

    with source.open(encoding="utf-8", newline="") as lines:
        return import_rows(db, "manifest", source, root, label, read_rows(lines))


def search_terms(query: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold())))[:16]


FILE_COLUMNS = """f.path, f.name, f.size_bytes, i.label AS source, i.kind AS source_kind,
                   i.imported_at, i.source AS source_path"""


def find_files(db, query: str, limit: int):
    exact = db.execute(
        f"""SELECT {FILE_COLUMNS} FROM files f JOIN imports i ON i.id=f.import_id
            WHERE f.path=? OR f.name_key=? ORDER BY f.path, i.label LIMIT ?""",
        (query, query.casefold(), limit),
    ).fetchall()
    if exact:
        return exact
    terms = search_terms(query)
    if not terms:
        return []
    match = " AND ".join(f'"{term}"' for term in terms)
    return db.execute(
        f"""SELECT {FILE_COLUMNS} FROM file_search JOIN files f ON f.id=file_search.rowid
            JOIN imports i ON i.id=f.import_id WHERE file_search MATCH ?
            ORDER BY bm25(file_search, 5.0, 1.0), f.path LIMIT ?""",
        (match, limit),
    ).fetchall()
