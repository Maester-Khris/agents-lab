"""Run record and event log, in memory or on Firestore.

Each model and tool call is written before and after it runs, so a killed
run can be replayed from the log without paying twice.
"""
import contextlib
import functools
import hashlib
import json
import re
import threading
import time

FINAL = {"passed", "failed", "out_of_budget", "error"}
_STATUSES = {"created", "running"} | FINAL
_KINDS = {"model": "model_calls", "tool": "tool_calls", "launch": "launches"}  # kind: its running total
_SIMPLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")


class Conflict(Exception):
    """Conflicting run or event state."""


class StaleWriter(Exception):
    """Caller fence token is behind the run's current fence."""


class LeaseHeld(Exception):
    """Another owner holds the run, until `expires_at` unless it renews."""

    def __init__(self, expires_at):
        super().__init__(f"the run is held until {expires_at}")
        self.expires_at = expires_at


class StoreUnavailable(Exception):
    """The store cannot be reached for now. It says nothing about the run, which stays as it is and can be resumed."""


def _jcopy(value):
    return json.loads(json.dumps(value))


def _money(value):
    if type(value) is not int or value < 0:
        raise ValueError(f"money must be a whole number of millionths, 0 or more: {value!r}")
    return value


def _hash_request(request):
    canonical = json.dumps(request, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _check_fence(run, fence):
    if fence != run["fence"]:
        raise StaleWriter(f"stale fence {fence}, current {run['fence']}")


# The lease decides who may start, the fence who may write: a write never looks at the clock.

def _acquire(run, owner, ttl, now):
    lease = run["lease"]
    if lease is None or lease["owner"] != owner:  # the same owner again is a retry after a lost answer
        if lease is not None and now < lease["expires_at"]:
            raise LeaseHeld(lease["expires_at"])
        run["fence"] += 1
        run["owners"].append({"fence": run["fence"], "owner": owner, "at": now})
    run["lease"] = {"owner": owner, "expires_at": now + ttl}
    return run["fence"]


def _renew(run, owner, fence, ttl, now):
    _check_fence(run, fence)
    if run["lease"] is None or run["lease"]["owner"] != owner:
        raise StaleWriter("the lease was released")
    run["lease"]["expires_at"] = now + ttl


def _release(run, owner, fence):
    if fence == run["fence"] and run["lease"] is not None and run["lease"]["owner"] == owner:
        run["lease"] = None


def _take_over(run):
    run["fence"] += 1
    run["lease"] = None
    return run["fence"]


def _try(fence, at, reserve):
    return {"fence": fence, "at": at, "reserved_micro_usd": reserve}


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
                "status": "created", "fence": 0, "created_at": self._clock(), "lease": None, "owners": [],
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
            _check_fence(run, fence)
            if run["status"] == status:
                return
            if run["status"] in FINAL:
                raise Conflict(f"final status {run['status']!r} cannot change")
            run["status"] = status

    def take_over(self, run_id):
        with self._lock:
            return _take_over(self._runs[run_id]["run"])

    def acquire(self, run_id, owner, ttl):
        """Hold the run for `ttl` seconds and return the fence to write under, or raise LeaseHeld."""
        with self._lock:
            return _acquire(self._runs[run_id]["run"], owner, ttl, self._clock())

    def renew(self, run_id, owner, fence, ttl):
        """Hold it for `ttl` seconds from now, or raise StaleWriter."""
        with self._lock:
            _renew(self._runs[run_id]["run"], owner, fence, ttl, self._clock())

    def release(self, run_id, owner, fence):
        """Let the next owner in at once. Nothing happens if there is one already."""
        with self._lock:
            _release(self._runs[run_id]["run"], owner, fence)

    def begin(self, run_id, node, step, kind, request, *, fence=0, reserve_micro_usd=0, admit=None):
        if kind not in _KINDS:
            raise ValueError(f"unknown kind: {kind!r}")
        req_hash = _hash_request(request)
        key = (_jcopy(node), _jcopy(step))
        reserve = _money(reserve_micro_usd)
        with self._lock:
            entry = self._runs[run_id]
            run = entry["run"]
            _check_fence(run, fence)  # first: a stale owner is served no replay either
            existing = entry["by_key"].get(key)
            if existing is not None:
                if existing["kind"] != kind or existing["request_hash"] != req_hash:
                    raise Conflict(f"conflicting call for {key!r}")
                if existing["state"] == "done":
                    return _jcopy(existing)
            if run["status"] in FINAL:
                raise Conflict(f"run {run_id!r} is in final status {run['status']!r}")
            if admit is not None:
                admit(_jcopy(run), self._totals(entry), kind, reserve)
            now = self._clock()
            if existing is None:
                event = {
                    "seq": len(entry["events"]), "node": key[0], "step": key[1], "kind": kind,
                    "request_hash": req_hash, "state": "started", "attempts": 1,
                    "reserved_micro_usd": reserve, "attempt_micro_usd": reserve, "lost_micro_usd": 0,
                    "cost_micro_usd": 0, "response": None,
                    "started_at": now, "finished_at": None, "tries": [_try(fence, now, reserve)],
                }
                entry["events"].append(event)
                entry["by_key"][key] = event
                return _jcopy(event)
            existing["lost_micro_usd"] += existing["attempt_micro_usd"]
            existing["attempt_micro_usd"] = reserve
            existing["attempts"] += 1
            existing["reserved_micro_usd"] += reserve
            existing["tries"].append(_try(fence, now, reserve))
            return _jcopy(existing)

    def finish(self, run_id, node, step, response, *, cost_micro_usd=0, fence=0):
        resp_copy, cost = _jcopy(response), _money(cost_micro_usd)
        with self._lock:
            entry = self._runs[run_id]
            run = entry["run"]
            _check_fence(run, fence)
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


def _row(run, totals):
    return {"run": json.dumps(run), "totals": json.dumps(totals)}


def _event(snapshot):
    data = snapshot.to_dict()
    return None if data is None else json.loads(data["event"])


class FirestoreStore:
    """The same record and log on Firestore, for callers in separate processes.

    Documents hold JSON strings: Firestore refuses nested arrays and deep maps, and responses are model output.
    Only an event's seq is a field of its own, to order by.
    """

    def __init__(self, client=None, *, collection="runs", clock=time.time, max_attempts=25):
        from google.api_core import exceptions  # here, so the in-memory default needs no cloud package
        from google.auth.exceptions import TransportError
        from google.cloud import firestore

        self._outages = (exceptions.ServerError, exceptions.RetryError, exceptions.TooManyRequests, exceptions.Aborted,
                         ConnectionError, TransportError)  # the last two: the network dropped before an answer
        self._transactional = firestore.transactional
        self._client = client or firestore.Client()
        self._runs = self._client.collection(collection)
        self._clock, self._max_attempts = clock, max_attempts
        # Every write of a run goes through its one document. This process's threads take turns, or they abort each
        # other until the retries run out; other processes are held off by the transaction.
        # ponytail: one lock for all runs; one per run if a process ever drives several at once.
        self._lock = threading.Lock()

    def _ref(self, run_id):
        simple = isinstance(run_id, str) and _SIMPLE_ID.fullmatch(run_id)
        return self._runs.document(f"id-{run_id}" if simple else f"h-{_hash_request(run_id)}")

    @contextlib.contextmanager
    def _reaching(self):
        try:
            yield
        except self._outages as err:
            raise StoreUnavailable(type(err).__name__) from err
        except ValueError as err:
            # The client raises this over the real error when a transaction cannot start or keeps being aborted.
            hidden = err.__cause__ or err.__context__
            if not isinstance(hidden, self._outages):
                raise
            raise StoreUnavailable(type(hidden).__name__) from err

    def _transact(self, work):
        with self._lock, self._reaching():
            return self._transactional(work)(self._client.transaction(max_attempts=self._max_attempts))

    @staticmethod
    def _read(ref, run_id, transaction=None):
        data = ref.get(transaction=transaction).to_dict()
        if data is None:
            raise KeyError(run_id)
        return json.loads(data["run"]), json.loads(data["totals"])

    def create(self, run_id, task, caps):
        run_id, task, caps = _jcopy(run_id), _jcopy(task), _jcopy(caps)
        ref, now = self._ref(run_id), functools.cache(self._clock)  # read once, however often it is retried

        def work(transaction):
            data = ref.get(transaction=transaction).to_dict()
            if data is not None:
                run = json.loads(data["run"])
                if run["task"] != task or run["caps"] != caps:
                    raise Conflict(f"run {run_id!r} exists with different task or caps")
                return run, False
            run = {
                "run_id": run_id, "task": task, "caps": caps, "status": "created", "fence": 0, "created_at": now(),
                "lease": None, "owners": [],
            }
            totals = dict.fromkeys([*_KINDS.values(), "steps", "spent_micro_usd"], 0)
            transaction.create(ref, _row(run, totals))
            return run, True

        return self._transact(work)

    def get(self, run_id):
        with self._reaching():
            return self._read(self._ref(run_id), run_id)[0]

    def set_status(self, run_id, status, *, fence=0):
        if status not in _STATUSES:
            raise ValueError(f"unknown status: {status!r}")
        ref = self._ref(run_id)

        def work(transaction):
            run, totals = self._read(ref, run_id, transaction)
            _check_fence(run, fence)
            if run["status"] == status:
                return
            if run["status"] in FINAL:
                raise Conflict(f"final status {run['status']!r} cannot change")
            transaction.set(ref, _row({**run, "status": status}, totals))

        self._transact(work)

    def _change_run(self, run_id, change):
        ref = self._ref(run_id)

        def work(transaction):
            run, totals = self._read(ref, run_id, transaction)
            result = change(run)
            transaction.set(ref, _row(run, totals))
            return result

        return self._transact(work)

    def take_over(self, run_id):
        return self._change_run(run_id, _take_over)

    def acquire(self, run_id, owner, ttl):
        return self._change_run(run_id, lambda run: _acquire(run, owner, ttl, self._clock()))

    def renew(self, run_id, owner, fence, ttl):
        self._change_run(run_id, lambda run: _renew(run, owner, fence, ttl, self._clock()))

    def release(self, run_id, owner, fence):
        self._change_run(run_id, lambda run: _release(run, owner, fence))

    def begin(self, run_id, node, step, kind, request, *, fence=0, reserve_micro_usd=0, admit=None):
        if kind not in _KINDS:
            raise ValueError(f"unknown kind: {kind!r}")
        req_hash = _hash_request(request)
        node, step = _jcopy(node), _jcopy(step)
        reserve = _money(reserve_micro_usd)
        ref, now = self._ref(run_id), functools.cache(self._clock)
        event_ref = ref.collection("events").document(_hash_request([node, step]))

        def work(transaction):
            run, totals = self._read(ref, run_id, transaction)
            _check_fence(run, fence)  # first: a stale owner is served no replay either
            event = _event(event_ref.get(transaction=transaction))
            if event is not None:
                if event["kind"] != kind or event["request_hash"] != req_hash:
                    raise Conflict(f"conflicting call for {(node, step)!r}")
                if event["state"] == "done":
                    return event
            if run["status"] in FINAL:
                raise Conflict(f"run {run_id!r} is in final status {run['status']!r}")
            if admit is not None:  # in the transaction, so the check and the write are one step
                admit(_jcopy(run), dict(totals), kind, reserve)
            if event is None:
                event = {
                    "seq": totals["steps"], "node": node, "step": step, "kind": kind,
                    "request_hash": req_hash, "state": "started", "attempts": 1,
                    "reserved_micro_usd": reserve, "attempt_micro_usd": reserve, "lost_micro_usd": 0,
                    "cost_micro_usd": 0, "response": None,
                    "started_at": now(), "finished_at": None, "tries": [],
                }
                totals["steps"] += 1
            else:
                event["lost_micro_usd"] += event["attempt_micro_usd"]
                event["attempt_micro_usd"] = reserve
                event["attempts"] += 1
                event["reserved_micro_usd"] += reserve
            event["tries"].append(_try(fence, now(), reserve))
            totals[_KINDS[kind]] += 1
            totals["spent_micro_usd"] += reserve
            transaction.set(event_ref, {"seq": event["seq"], "event": json.dumps(event)})
            transaction.set(ref, _row(run, totals))
            return event

        return self._transact(work)

    def finish(self, run_id, node, step, response, *, cost_micro_usd=0, fence=0):
        response, cost = _jcopy(response), _money(cost_micro_usd)
        node, step = _jcopy(node), _jcopy(step)
        ref, now = self._ref(run_id), functools.cache(self._clock)
        event_ref = ref.collection("events").document(_hash_request([node, step]))

        def work(transaction):
            run, totals = self._read(ref, run_id, transaction)
            _check_fence(run, fence)
            event = _event(event_ref.get(transaction=transaction))
            if event is None:
                raise KeyError((node, step))
            if event["state"] == "done":
                raise Conflict(f"event {(node, step)!r} already done")
            # A started event has spent lost + attempt; a finished one, lost + cost.
            totals["spent_micro_usd"] += cost - event["attempt_micro_usd"]
            event.update(state="done", response=response, cost_micro_usd=cost, finished_at=now())
            transaction.set(event_ref, {"seq": event["seq"], "event": json.dumps(event)})
            transaction.set(ref, _row(run, totals))
            return event

        return self._transact(work)

    def events(self, run_id):
        ref = self._ref(run_id)
        with self._reaching():
            self._read(ref, run_id)
            return [_event(doc) for doc in ref.collection("events").order_by("seq").stream()]

    def totals(self, run_id):
        with self._reaching():
            return self._read(self._ref(run_id), run_id)[1]
