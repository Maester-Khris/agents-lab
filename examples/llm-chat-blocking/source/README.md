# Chat Service

A small HTTP chat service that persists session turns to JSONL files and replies using `llm_client.complete`.

## Endpoints

- `GET /health`
  - Returns `200 OK` with `{"ok": true}`.
- `POST /chat`
  - Request JSON: `{"session": "<id>", "message": "<text>"}`
  - Response JSON: `{"reply": "<text>", "turns": <int>}`
  - Returns `400 Bad Request` with `{"error": "..."}` on missing or invalid input.

## CLI

```bash
python app.py --port 8000
```

Set `CHAT_DATA_DIR` to change the directory where session files are stored (default: `./data`).

## Running Tests and Quick Load

Run the unit tests:

```bash
python -m unittest discover -s tests -q
```

Run the quick load check:

```bash
python scripts/quick_load.py
```
