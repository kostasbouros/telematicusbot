"""API prompt 4: idempotency_begin under a race. Many requests with one Idempotency-Key: exactly one claims it."""
import db
from tests.support import raw
from tests.support.race import ROUNDS, race, results

SCOPE = "chat:POST /v1/conversations"


def test_exactly_one_of_eight_concurrent_requests_claims_a_key():
    for round_ in range(ROUNDS):
        key = f"race-key-{round_:04d}"
        states = [r[0] for r in results(race([lambda: db.idempotency_begin(SCOPE, key, "h")] * 8))]
        assert states.count("new") == 1 and set(states) <= {"new", "in_progress"}, states


def test_a_claim_that_never_finished_is_replaced_after_five_minutes_but_a_finished_one_never_is():
    db.idempotency_begin(SCOPE, "abandoned", "h")
    db.idempotency_begin(SCOPE, "finished", "h")
    db.idempotency_finish(SCOPE, "finished", 201, '{"id": 3}')
    with raw.connect() as conn:  # both are 10 minutes old
        conn.execute("UPDATE api_idempotency SET created_at = ?", (raw.ago(minutes=10),))
    assert db.idempotency_begin(SCOPE, "abandoned", "h")[0] == "new"
    assert db.idempotency_begin(SCOPE, "finished", "h") == ("replay", 201, '{"id": 3}')
    assert db.idempotency_begin(SCOPE, "finished", "other")[0] == "mismatch"


def test_nothing_but_a_hash_is_stored():
    db.idempotency_begin(SCOPE, "k-secret-free", "a" * 64)
    with raw.connect() as conn:
        rows = conn.execute("SELECT request_hash FROM api_idempotency").fetchall()
    assert [tuple(r) for r in rows] == [("a" * 64,)]
