import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

from t9k.cli import main
from t9k.index import find_files, import_catalog, import_list, open_database
from t9k.wiki import Source, ask, read_allowlist, record_source, render_wiki


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.state = self.root / "state"
        self.db = open_database(self.state)
        self.addCleanup(self.db.close)

    def test_catalog_and_manifest_use_metadata_only(self):
        catalog = self.root / "original.sqlite"
        offline = self.root / "offline"
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute("CREATE TABLE files (path, name, size_bytes)")
            db.execute("INSERT INTO files VALUES (?, ?, 12)", (str(offline / "Field report.pdf"), "Field report.pdf"))
        original = catalog.read_bytes()
        self.assertEqual(import_catalog(self.db, catalog, "Existing catalog"), 1)
        self.assertEqual(catalog.read_bytes(), original)
        listing = self.root / "paths.txt"
        listing.write_text("Media/Aerial view.jpg\nMedia/Aerial view.jpg\n")
        self.assertEqual(import_list(self.db, listing, offline, "Approved path list"), 1)
        listing.unlink()
        catalog.unlink()
        self.assertEqual(find_files(self.db, "Field report.pdf", 10)[0]["source_kind"], "catalog")
        hit = find_files(self.db, 'Aerial "view"', 10)[0]
        self.assertEqual(hit["path"], str(offline / "Media/Aerial view.jpg"))
        self.assertEqual(hit["source_kind"], "manifest")
        self.assertIsNone(hit["size_bytes"])
        self.assertFalse(offline.exists())

    def test_invalid_manifest_rolls_back_to_last_good_snapshot(self):
        listing = self.root / "paths.txt"
        listing.write_text("Approved/Photo.jpg\n")
        import_list(self.db, listing, self.root, "Original list")
        listing.write_text("Approved/Other.jpg\n../escape.jpg\n")
        with self.assertRaises(ValueError):
            import_list(self.db, listing, self.root, "Replacement list")
        self.assertEqual(len(find_files(self.db, "Photo.jpg", 10)), 1)
        self.assertEqual(find_files(self.db, "Other.jpg", 10), [])

    def source(self, filename, text, day, topic="shipping-screenshot"):
        path = self.root / filename
        path.write_text(text)
        return Source(path, "Handoff notes", day, "https://example.com/notes", topic)

    def test_unchanged_source_skips_model_and_retains_offline_evidence(self):
        source = self.source("note.md", "# Packing instructions\n\nCapture a screenshot.\n\n"
                             "```sh\nexample --size A B\nexample --list A B\n```\n", "2026-01-01")
        model = Mock(return_value=[{"block": 0, "kind": "decision", "topic": "shipping",
                                    "summary": "A screenshot is required."}])
        self.assertEqual(record_source(self.db, "DEMO", source, model), "updated")
        self.assertEqual(record_source(self.db, "DEMO", source, model), "unchanged")
        model.assert_called_once()
        source.path.unlink()
        self.assertEqual(record_source(self.db, "DEMO", source, model), "unavailable")
        answer = ask(self.db, "What screenshot?", "DEMO", False, 3)
        self.assertEqual(len(answer), 1)
        self.assertIn("example --size A B\nexample --list A B", answer[0]["evidence"])
        self.assertEqual(answer[0]["link"], "https://example.com/notes")

    def test_newer_decision_supersedes_and_invalid_update_keeps_history(self):
        older = self.source("old.md", "Need screenshot of one drive.", "2026-01-01")
        newer = self.source("new.md", "Need screenshot of both drives.", "2026-01-02")
        model = Mock(return_value=[{"block": 0, "kind": "decision", "topic": "shipping",
                                    "summary": "Screenshot required."}])
        record_source(self.db, "DEMO", older, model)
        record_source(self.db, "DEMO", newer, model)
        render_wiki(self.db, self.state, "DEMO")
        wiki = self.state / "wiki" / "DEMO" / "decision.md"
        published = wiki.read_bytes()
        newer.path.write_text("Different screenshot requirement.")
        model.return_value = [{"block": 99, "kind": "decision", "topic": "shipping", "summary": "Bad"}]
        with self.assertRaises(ValueError):
            record_source(self.db, "DEMO", newer, model)
        render_wiki(self.db, self.state, "DEMO")
        self.assertEqual(wiki.read_bytes(), published)
        current = ask(self.db, "screenshot", "DEMO", False, 10)
        self.assertEqual([row["evidence"] for row in current], ["Need screenshot of both drives."])
        history = ask(self.db, "screenshot", "DEMO", True, 10)
        self.assertEqual({row["current"] for row in history}, {0, 1})

    def test_cli_rejects_project_traversal(self):
        with self.assertRaises(SystemExit) as error:
            main(["--state", str(self.state), "ingest", "--project", "../../"])
        self.assertEqual(error.exception.code, 2)

    def test_state_is_outside_git_and_wiki_allowlist_is_required(self):
        checkout = self.root / "checkout"
        (checkout / ".git").mkdir(parents=True)
        with self.assertRaises(ValueError):
            open_database(checkout / "local")
        (self.state / "sources.json").write_text("{}")
        with self.assertRaises(ValueError):
            read_allowlist(self.state, "DEMO")


if __name__ == "__main__":
    unittest.main()
