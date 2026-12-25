"""What only a shared, transactional run log can get wrong."""
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from gate import CapTripped, gate
from runlog import FirestoreStore, LeaseHeld, StoreUnavailable

CAPS = {"max_micro_usd": 1000, "max_model_calls": 100, "max_calls": 200, "max_launches": 2, "deadline": 4e9}


@pytest.fixture
def collection():
    return f"runs-{uuid.uuid4().hex}"


def test_two_processes_cannot_pass_a_cap_together(firestore_client, collection):
    stores = [FirestoreStore(firestore_client, collection=collection) for _ in range(2)]
    stores[0].create("r", "demo", CAPS)
    assert stores[1].get("r")["task"] == "demo"

    def one(step):
        try:
            stores[step % 2].begin("r", "n", step, "model", {}, reserve_micro_usd=200, admit=gate())
            return True
        except CapTripped:
            return False

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(one, range(24))) == 5
    assert sorted(e["seq"] for e in stores[1].events("r")) == list(range(5))
    assert stores[0].totals("r")["spent_micro_usd"] == 1000 and stores[0].totals("r")["steps"] == 5


def test_a_retried_transaction_admits_again_and_reads_the_clock_once(firestore_client, collection, monkeypatch):
    from google.api_core.exceptions import Aborted
    from google.cloud.firestore_v1.transaction import Transaction

    ticks = iter(range(1000, 2000))
    store = FirestoreStore(firestore_client, collection=collection, clock=lambda: next(ticks))
    store.create("r", "demo", CAPS)
    commit, aborted, seen = Transaction._commit, [], []

    def abort_once(self):
        if not aborted:
            aborted.append(True)
            self._rollback()
            raise Aborted("contention")
        return commit(self)

    monkeypatch.setattr(Transaction, "_commit", abort_once)
    event = store.begin("r", "n", 0, "model", {}, reserve_micro_usd=200, admit=lambda *a: seen.append(a))
    assert aborted and len(seen) == 2 and event["started_at"] == 1001
    assert store.totals("r")["spent_micro_usd"] == 200 and store.totals("r")["model_calls"] == 1
    assert len(store.events("r")) == 1


def test_two_processes_creating_one_run_agree_on_who_made_it(firestore_client, collection):
    stores = [FirestoreStore(firestore_client, collection=collection) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        made = list(pool.map(lambda store: store.create("r", "demo", CAPS), stores))
    assert sorted(created for _, created in made) == [False, True] and made[0][0] == made[1][0]


def test_two_processes_acquire_and_one_wins(firestore_client, collection):
    stores = [FirestoreStore(firestore_client, collection=collection) for _ in range(2)]
    stores[0].create("r", "demo", CAPS)

    def take(n):
        try:
            return stores[n].acquire("r", f"owner-{n}", 60)
        except LeaseHeld:
            return "held"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(take, range(2)), key=str) == [1, "held"]
    assert len(stores[0].get("r")["owners"]) == 1


TAKE = """import sys
import conftest
from google.cloud import firestore
from runlog import FirestoreStore, LeaseHeld

store = FirestoreStore(firestore.Client(project="test"), collection=sys.argv[1])
store.get("r")
print("ready", flush=True)
sys.stdin.readline()
try:
    print(store.acquire("r", sys.argv[2], 60))
except LeaseHeld:
    print("held")
"""


def test_real_processes_acquire_at_once_and_one_wins(firestore_client, collection):
    store = FirestoreStore(firestore_client, collection=collection)
    store.create("r", "demo", CAPS)
    takers = [subprocess.Popen([sys.executable, "-B", "-c", TAKE, collection, f"owner-{n}"], text=True,
                               cwd=Path(__file__).parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
              for n in range(4)]
    try:
        assert [taker.stdout.readline() for taker in takers] == ["ready\n"] * 4
        for taker in takers:
            taker.stdin.write("\n")
            taker.stdin.flush()
        assert sorted(taker.communicate(timeout=60)[0] for taker in takers) == ["1\n", "held\n", "held\n", "held\n"]
    finally:
        for taker in takers:
            taker.kill()
            taker.communicate()
    assert len(store.get("r")["owners"]) == 1


CALLS = {"get": lambda s: s.get("r"), "events": lambda s: s.events("r"), "totals": lambda s: s.totals("r"),
         "begin": lambda s: s.begin("r", "n", 1, "tool", {}), "finish": lambda s: s.finish("r", "n", 0, "x"),
         "set_status": lambda s: s.set_status("r", "running"), "acquire": lambda s: s.acquire("r", "a", 60)}


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("rpc", ["begin_transaction", "batch_get_documents", "run_query", "commit"])
def test_an_outage_says_so_wherever_it_hits(firestore_client, collection, monkeypatch, call, rpc):
    from google.api_core.exceptions import ServiceUnavailable

    store = FirestoreStore(firestore_client, collection=collection)
    store.create("r", "demo", CAPS)
    store.begin("r", "n", 0, "tool", {})
    before, hit = (store.get("r"), store.events("r")), []

    def down(*args, **kwargs):
        hit.append(rpc)
        raise ServiceUnavailable("no route")

    with monkeypatch.context() as patch:
        patch.setattr(firestore_client._firestore_api, rpc, down)
        try:
            CALLS[call](store)
        except StoreUnavailable:
            assert hit
        else:
            assert not hit  # this call does not use that request
    if hit:
        assert (store.get("r"), store.events("r")) == before


def test_endless_contention_is_an_outage_and_a_refused_write_is_not(firestore_client, collection, monkeypatch):
    from google.api_core.exceptions import Aborted, InvalidArgument

    store = FirestoreStore(firestore_client, collection=collection, max_attempts=2)
    store.create("r", "demo", CAPS)
    for error, seen in ((Aborted("contention"), StoreUnavailable), (InvalidArgument("too big"), InvalidArgument)):
        def fail(*args, error=error, **kwargs):
            raise error

        with monkeypatch.context() as patch:
            patch.setattr(firestore_client._firestore_api, "commit", fail)
            with pytest.raises(seen):
                store.set_status("r", "running")
    with pytest.raises(ValueError):  # the caller's own mistake inside the transaction stays what it is
        store.begin("r", "n", 0, "model", {}, admit=gate())


@pytest.mark.parametrize("kind", ["socket", "token refresh"])
def test_a_dropped_network_is_an_outage_too(firestore_client, collection, monkeypatch, kind):
    from google.auth.exceptions import TransportError

    dropped = {"socket": ConnectionError, "token refresh": TransportError}[kind]
    store = FirestoreStore(firestore_client, collection=collection)
    store.create("r", "demo", CAPS)

    def down(*args, **kwargs):
        raise dropped("no route")

    monkeypatch.setattr(firestore_client._firestore_api, "commit", down)
    with pytest.raises(StoreUnavailable):
        store.set_status("r", "running")

