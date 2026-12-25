# Chat Service Task Pack

This task pack contains a small HTTP chat service built with the Python standard library.

## Setup

Initialize the working git repository from `source/`:

```bash
bash setup.sh
```

This creates a clean `repo/` checkout with a single `base` commit.

## Checks

Dev check (run inside `repo/`):

```bash
python -m unittest discover -s tests -q && python scripts/quick_load.py
```

Final benchmark. It measures a running service, so start the service in one terminal (run inside `repo/`):

```bash
CHAT_DATA_DIR="$(mktemp -d)" python app.py --port 8000
```

and run the benchmark in another (run from this directory):

```bash
python hidden/bench.py http://127.0.0.1:8000
```

Restart the service, with a new data folder, before each benchmark run: its turn counts carry on, and a second
run against the same service reports every reply as wrong. Port 8000 must be free.

The benchmark does not run the unit tests: the dev check above does. In a verdict, the service and the benchmark
run in separate sandboxes.
