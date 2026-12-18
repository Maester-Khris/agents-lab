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

Final benchmark (run from this directory):

```bash
python hidden/bench.py repo
```
