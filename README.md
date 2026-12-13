# T9 Knowledge

Find a file from an existing inventory, or recall a project decision with its date and source. T9 Knowledge combines a metadata index with a local, source-linked Markdown wiki.

## Quick start

Use Python 3.11 or later with SQLite FTS5 enabled. Run `python3 -m t9k` from the checkout, or install locally with `python3 -m pip install .` and use the `t9k` command.

```sh
t9k import-catalog /example/catalog.sqlite
t9k import-list /example/recorded-paths.txt --root /example/source-drive --label "Approved batch list"
t9k find "Field report.pdf"
t9k ask "What screenshot is needed before shipping?" --project DEMO
```

The catalog importer reads the existing [T9 Indexer](https://github.com/prosperenergy/prosper-t9-indexer) SQLite catalog. Use a settled snapshot with no pending WAL. The list importer reads one relative path per line and treats its root as the recorded location. A list entry records inclusion in the list. Copy completion comes from a separate source, such as a closeout report.

## Build the wiki

The default state directory is `~/Library/Application Support/T9 Knowledge`. Make it accessible only to your user. You can also pass `--state /your/local/state` before any command. The state directory must be outside a Git checkout.

Place a local `sources.json` there using the [example](examples/sources.json). Give each approved Markdown or text file an absolute path, a title, and a source date. Use an optional HTTPS reference to cite the original record, or cite the local file. A shared `topic` on successive source notes gives a decision a stable identity so its newer dated version becomes current and earlier versions remain in history. An optional `kind` sets the category for a document devoted entirely to a decision, status, or open item.

Start Ollama in a separate local terminal with the local `llama3.2:3b` model installed:

```sh
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve
t9k ingest --project DEMO
t9k ask "What is the shipping proof?" --project DEMO --history
```

Only `ingest` needs Ollama. It sends the explicitly selected text to the loopback endpoint. Keep sources under 64 KiB, with short paragraphs or sections and closed code fences. Unchanged documents skip the model. If a selected document goes missing or model output fails validation, the last valid evidence is still available. Update the source date for a new decision you want to preserve alongside its preceding version.

Read `wiki/DEMO/index.md` under the state directory for links to decisions, recorded status, and open items. Each entry has literal source evidence and a reference. `ask` retrieves that evidence without making another model request. `find` and `ask` support `--json` and `--limit`; both work from the local snapshot if the source drive is disconnected.

The project follows the source and wiki separation described in [Karpathy’s LLM Wiki](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f). Local state contains the searchable snapshots and generated pages. This checkout contains code and synthetic examples.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

These tests use synthetic SQLite and document fixtures. They run without a model or network.
