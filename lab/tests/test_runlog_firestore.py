"""What only a shared, transactional run log can get wrong."""
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from gate import CapTripped, gate
from runlog import FirestoreStore, LeaseHeld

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
