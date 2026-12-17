"""Product-scoped chat (MVP), step 6: golden cases may name a product; the eval runs them in a chat scoped to it, and the
usage page splits cost by product. Every model client is faked."""
from tests.support.grids import grids
import sys
from pathlib import Path

import pytest

import config
import db
from fakes import FakeClient, message, text
from prompts import seed_text
from tests.support import synth

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))
import evalset  # noqa: E402
import run_evals  # noqa: E402

CASE = {"id": 9001, "language": "en", "intent": "login", "edge_tag": None, "adversarial": False, "source": "ticket",
        "should_handoff": False, "forbidden_strings": [], "required_tool": None, "safety_must_pass": False,
        "input": "How do I mount it?", "expected": "Explains mounting."}


def _publish_products():
    cat = db.create_category("Product manuals")
    for title, body, product in (("Shared", "Everyone reads this.", None), ("A", "Only for A people.", "product-a"),
                                 ("B", "Only for B people.", "product-b")):
        item = db.create_item(cat, title, body, actor=synth.EDITOR)
        db.update_item(item, product=product)
        revision = db.list_revisions(item)[0]["id"]
        db.move_revision(revision, "submit")
        db.approve_revision(revision, synth.REVIEWER)
    db.publish(synth.REVIEWER, "evals")


def test_a_case_may_name_a_product_and_a_bad_one_is_refused():
    assert evalset.validate_case(CASE | {"product": "product-a"}) == []
    assert evalset.validate_case(CASE | {"product": None}) == [] and evalset.validate_case(CASE) == []
    assert evalset.validate_case(CASE | {"product": "unsure"}) == []
    assert evalset.validate_case(CASE | {"product": "Not A Product"})  # refused
    assert evalset.validate_case(CASE | {"product": 5})
    assert evalset.validate_case(CASE | {"required_tool": "suggest_product_switch"}) == []


def test_the_shipped_golden_set_still_validates_and_has_no_product_yet():
    cases = evalset.load_cases()
    assert evalset.validate_set(cases) == [] and not any(c.get("product") for c in cases)


def _seed_of(client):
    return seed_text(client.calls[-1]["messages"][0])


def test_a_product_case_is_answered_with_that_products_content_only(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    _publish_products()
    for product, present, absent in (("product-a", "Only for A", "Only for B"), ("product-b", "Only for B", "Only for A"),
                                     ("unsure", "Everyone reads", "Only for")):
        client = FakeClient(message(text("C")), message(text("Answer.")))
        run_evals.answer(CASE | {"product": product}, client)
        seed = _seed_of(client)
        assert present in seed and "Everyone reads this." in seed
        assert absent not in seed or absent == "Only for"  # unsure: neither product's text
    client = FakeClient(message(text("C")), message(text("Answer.")))
    run_evals.answer(CASE, client)  # no product: every product's content, as before
    assert "Only for A" in _seed_of(client) and "Only for B" in _seed_of(client)


def test_unsure_gets_neither_products_text(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    _publish_products()
    client = FakeClient(message(text("C")), message(text("Answer.")))
    run_evals.answer(CASE | {"product": "unsure"}, client)
    assert "Only for A" not in _seed_of(client) and "Only for B" not in _seed_of(client)


def test_the_estimate_uses_the_largest_product_seed(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    _publish_products()
    plain = run_evals._seed()[0]
    biggest = run_evals._estimate_seed([CASE | {"product": "product-a"}])
    assert run_evals.routing.estimate_tokens(biggest) >= 0 and biggest is not None
    assert run_evals.routing.estimate_tokens(run_evals._seed("product-a")[0]) <= run_evals.routing.estimate_tokens(plain)


def test_product_cases_do_not_share_a_cached_result_with_other_products(monkeypatch):
    monkeypatch.setattr(config, "PRODUCTS", ["product-a", "product-b"])
    _publish_products()
    keys = {}
    for product in ("product-a", "product-b"):
        keys[product] = run_evals.prompt_hash(run_evals._seed(product)[0])
    assert keys["product-a"] != keys["product-b"]  # a result cached for A is never reused for B


def test_the_usage_page_splits_cost_by_product(monkeypatch, sign_in):
    from pathlib import Path as P
    from streamlit.testing.v1 import AppTest
    sign_in("ana@example.com", "viewer")
    for title, product in (("a1", "product-a"), ("a2", "product-a"), ("b1", "product-b"), ("none", None)):
        cid = db.create_conversation(title, product=product)
        db.record_usage([synth._usage(cid, None, "anthropic", config.FAST_MODEL, 0.5)])
    at = AppTest.from_file(str(P(__file__).parent.parent / "pages" / "audit.py")).run(timeout=30)
    assert not at.exception
    tables = [df.value for df in grids(at) if "Average per conversation (USD)" in df.value.columns]
    assert len(tables) == 1
    rows = {r["Product"]: (r["Conversations"], r["Cost (USD)"]) for _, r in tables[0].iterrows()}
    assert rows == {"product-a": (2, 1.0), "product-b": (1, 0.5), "no product": (1, 0.5)}
