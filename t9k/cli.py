"""Command line for T9 Knowledge."""

import argparse
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from .index import find_files, import_catalog, import_list, import_rows, open_database
from .wiki import LocalModel, ask, read_allowlist, record_source, render_wiki

DEFAULT_STATE = Path.home() / "Library" / "Application Support" / "T9 Knowledge"


def project_name(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value):
        raise argparse.ArgumentTypeError("Use a project name of 1–64 letters, digits, dashes, or underscores")
    return value


def result_limit(value: str) -> int:
    limit = int(value)
    if not 1 <= limit <= 100:
        raise argparse.ArgumentTypeError("Limit must be between 1 and 100")
    return limit


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="t9k", description=__doc__)
    root.add_argument("--state", type=Path, default=DEFAULT_STATE, help="owner-only local state directory")
    commands = root.add_subparsers(dest="command", required=True)

    catalog = commands.add_parser("import-catalog", help="import an existing T9 Indexer SQLite catalog")
    catalog.add_argument("path", type=Path)
    catalog.add_argument("--label", default="T9 Indexer catalog")

    manifest = commands.add_parser("import-list", help="import an existing relative-path list")
    manifest.add_argument("path", type=Path)
    manifest.add_argument("--root", required=True, type=Path, help="recorded base path for list entries")
    manifest.add_argument("--label", required=True)

    ingest = commands.add_parser("ingest", help="refresh the wiki from a local allowlist")
    ingest.add_argument("--project", required=True, type=project_name)

    find = commands.add_parser("find", help="search recorded file names and paths")
    find.add_argument("query")
    find.add_argument("--limit", type=result_limit, default=10)
    find.add_argument("--json", action="store_true", help="return local results as JSON")

    recall = commands.add_parser("ask", help="recall source-linked recorded decisions and status")
    recall.add_argument("question")
    recall.add_argument("--project", type=project_name)
    recall.add_argument("--limit", type=result_limit, default=3)
    recall.add_argument("--history", action="store_true", help="include superseded decisions")
    recall.add_argument("--json", action="store_true", help="return local evidence as JSON")
    return root


def available(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def output_files(rows, json_output: bool) -> None:
    files = []
    for row in rows:
        result = dict(row)
        result["source_available"] = available(Path(row["source_path"]))
        files.append(result)
    if json_output:
        print(json.dumps(files, indent=2, ensure_ascii=False))
        return
    if not files:
        print("No matching recorded files.")
    for row in files:
        source_status = "available" if row["source_available"] else "unavailable"
        print(row["path"])
        print(f'  {row["source"]} · {row["source_kind"]} record · imported {row["imported_at"]}'
              f' · source {source_status}')


def output_claims(rows, json_output: bool) -> None:
    answers = []
    for row in rows:
        result = dict(row)
        result["source_available"] = available(Path(row["path"]))
        answers.append(result)
    if json_output:
        print(json.dumps(answers, indent=2, ensure_ascii=False))
        return
    if not answers:
        print("No matching recorded evidence.")
    for row in answers:
        availability = "available" if row["source_available"] else "unavailable"
        history = " · superseded" if not row["current"] else ""
        print(f'{row["heading"]} · {row["kind"]}{history}')
        print(row["evidence"])
        print(f'Source · {row["title"]} · {row["source_date"]} · local source {availability}')
        print(row["link"] or Path(row["path"]).as_uri())
        print()


def ingest_project(db, state: Path, project: str) -> int:
    sources = read_allowlist(state, project)
    failures = 0
    for source in sources:
        try:
            status = record_source(db, project, source, LocalModel())
            print(f"{source.title} · {status}")
        except (OSError, ValueError) as error:
            failures += 1
            print(f"{source.title} · {error}", file=sys.stderr)
    import_rows(
        db, "approved source", state / "sources.json", project, f"{project} wiki allowlist",
        ((str(source.path), source.path.name, None) for source in sources),
    )
    if db.execute("SELECT 1 FROM sources WHERE project=? LIMIT 1", (project,)).fetchone():
        render_wiki(db, state, project)
    return int(bool(failures))


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    os.umask(0o077)
    state = args.state.expanduser().resolve()
    try:
        with closing(open_database(state)) as db:
            if args.command == "import-catalog":
                print(f"Imported {import_catalog(db, args.path, args.label):,} catalog records.")
            elif args.command == "import-list":
                print(f"Imported {import_list(db, args.path, args.root, args.label):,} listed paths.")
            elif args.command == "ingest":
                return ingest_project(db, state, args.project)
            elif args.command == "find":
                output_files(find_files(db, args.query, args.limit), args.json)
            elif args.command == "ask":
                output_claims(ask(db, args.question, args.project, args.history, args.limit), args.json)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(f"t9k: {error}", file=sys.stderr)
        return 1
    return 0
