"""In-memory run record and event log (prototype for Firestore).

Each model and tool call is written before and after it runs, so a killed
run can be replayed from the log without paying twice.
"""
import hashlib
import json
import threading
import time

FINAL = {"passed", "failed", "out_of_budget", "error"}
_STATUSES = {"created", "running"} | FINAL
_KINDS = {"model", "tool", "launch"}


class Conflict(Exception):
    """Conflicting run or event state."""


class StaleWriter(Exception):
    """Caller fence token is behind the run's current fence."""


def _jcopy(value):
    return json.loads(json.dumps(value))


def _money(value):
    if type(value) is not int or value < 0:
        raise ValueError(f"money must be a whole number of millionths, 0 or more: {value!r}")
    return value


def _hash_request(request):
    canonical = json.dumps(request, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class MemoryStore:
    """Thread-safe in-memory run record and event log using JSON copies."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._runs = {}

    def create(self, run_id, task, caps):
        run_id, task_copy, caps_copy = _jcopy(run_id), _jcopy(task), _jcopy(caps)
        with self._lock:
            entry = self._runs.get(run_id)
            if entry is not None:
                run = entry["run"]
                if run["task"] != task_copy or run["caps"] != caps_copy:
                    raise Conflict(f"run {run_id!r} exists with different task or caps")
                return _jcopy(run), False
            run = {
                "run_id": run_id, "task": task_copy, "caps": caps_copy,
                "status": "created", "fence": 0, "created_at": self._clock(),
            }
            self._runs[run_id] = {"run": run, "events": [], "by_key": {}}
            return _jcopy(run), True

    def get(self, run_id):
        with self._lock:
            return _jcopy(self._runs[run_id]["run"])

    def set_status(self, run_id, status, *, fence=0):
        if status not in _STATUSES:
            raise ValueError(f"unknown status: {status!r}")
        with self._lock:
            run = self._runs[run_id]["run"]
            if fence != run["fence"]:
                raise StaleWriter(f"stale fence {fence}, current {run['fence']}")
            if run["status"] == status:
                return
            if run["status"] in FINAL:
                raise Conflict(f"final status {run['status']!r} cannot change")
            run["status"] = status

    def take_over(self, run_id):
        with self._lock:
            run = self._runs[run_id]["run"]
            run["fence"] += 1
            return run["fence"]

    def begin(self, run_id, node, step, kind, request, *, fence=0, reserve_micro_usd=0, admit=None):
        if kind not in _KINDS:
            raise ValueError(f"unknown kind: {kind!r}")
        req_hash = _hash_request(request)
        key = (_jcopy(node), _jcopy(step))
        reserve = _money(reserve_micro_usd)
        with self._lock:
            entry = self._runs[run_id]
            run = entry["run"]
            existing = entry["by_key"].get(key)
            if existing is not None:
                if existing["kind"] != kind or existing["request_hash"] != req_hash:
                    raise Conflict(f"conflicting call for {key!r}")
                if existing["state"] == "done":
                    return _jcopy(existing)
            if fence != run["fence"]:
                raise StaleWriter(f"stale fence {fence}, current {run['fence']}")
            if run["status"] in FINAL:
                raise Conflict(f"run {run_id!r} is in final status {run['status']!r}")
            if admit is not None:
                admit(_jcopy(run), self._totals(entry), kind, reserve)
            if existing is None:
                event = {
                    "seq": len(entry["events"]), "node": key[0], "step": key[1], "kind": kind,
                    "request_hash": req_hash, "state": "started", "attempts": 1,
                    "reserved_micro_usd": reserve, "attempt_micro_usd": reserve, "lost_micro_usd": 0,
                    "cost_micro_usd": 0, "response": None,
                    "started_at": self._clock(), "finished_at": None,
                }
                entry["events"].append(event)
                entry["by_key"][key] = event
                return _jcopy(event)
            existing["lost_micro_usd"] += existing["attempt_micro_usd"]
            existing["attempt_micro_usd"] = reserve
            existing["attempts"] += 1
            existing["reserved_micro_usd"] += reserve
            return _jcopy(existing)

    def finish(self, run_id, node, step, response, *, cost_micro_usd=0, fence=0):
        resp_copy, cost = _jcopy(response), _money(cost_micro_usd)
        with self._lock:
            entry = self._runs[run_id]
            run = entry["run"]
            if fence != run["fence"]:
                raise StaleWriter(f"stale fence {fence}, current {run['fence']}")
            event = entry["by_key"][(_jcopy(node), _jcopy(step))]
            if event["state"] == "done":
                raise Conflict(f"event {(node, step)!r} already done")
            event["state"] = "done"
            event["response"] = resp_copy
            event["cost_micro_usd"] = cost
            event["finished_at"] = self._clock()
            return _jcopy(event)

    def events(self, run_id):
        with self._lock:
            return [_jcopy(e) for e in self._runs[run_id]["events"]]

    def totals(self, run_id):
        with self._lock:
            return self._totals(self._runs[run_id])

    @staticmethod
    def _totals(entry):
        events = entry["events"]
        return {
            "model_calls": sum(e["attempts"] for e in events if e["kind"] == "model"),
            "tool_calls": sum(e["attempts"] for e in events if e["kind"] == "tool"),
            "launches": sum(e["attempts"] for e in events if e["kind"] == "launch"),
            "steps": len(events),
            "spent_micro_usd": sum(
                e["reserved_micro_usd"] if e["state"] == "started" else e["cost_micro_usd"] + e["lost_micro_usd"]
                for e in events
            ),
        }
