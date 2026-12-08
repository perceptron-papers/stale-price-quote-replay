"""The stale-price replay scenario, shared by verify.py and run_scenario.py.

Cast (all fictional):
  Distributor: Harborline Distribution Co.
  Customers:   North Pier Outfitters, Calloway Fixture Group, Bexley & Main
  Products:    BRG-2040 sealed bearing kit, VLV-118 brass valve,
               GSK-77 gasket assortment, MTR-9 circulation pump

Feed starts at: BRG-2040 $40.00, VLV-118 $12.00, GSK-77 $6.50, MTR-9 $210.00
"""

from __future__ import annotations

import hashlib
import threading

from quoting.core import (ConflictError, QuoteStore, SupplierFeed,
                          TermsLockedError, price_for, render_document)

DISTRIBUTOR = "Harborline Distribution Co."
START_COSTS = {"BRG-2040": 4000, "VLV-118": 1200, "GSK-77": 650, "MTR-9": 21000}


def new_store() -> QuoteStore:
    return QuoteStore(SupplierFeed(dict(START_COSTS)), DISTRIBUTOR)


def run_scenario(store: QuoteStore) -> dict:
    """Run all four cases against the store and return raw observations.
    Assertions live in verify.py; artifacts come from these observations."""
    obs: dict = {}

    # -- Case 1: clean quote, cost unchanged, approved ----------------------
    q1 = store.create_quote("North Pier Outfitters", "rep_dana",
                            [("BRG-2040", 40, 2500), ("GSK-77", 100, 3000)])
    obs["q1_terms_at_draft"] = q1.terms_snapshot()
    r1 = store.approve(q1.quote_id, "mgr_omar", expected_version=q1.version)
    obs["q1_result"] = r1
    obs["q1"] = store.get(q1.quote_id)

    # -- Case 2: cost changes between draft and approval --------------------
    q2 = store.create_quote("Calloway Fixture Group", "rep_dana",
                            [("VLV-118", 200, 2000), ("MTR-9", 4, 1500)])
    obs["q2_terms_at_draft"] = q2.terms_snapshot()
    # Supplier raises the valve price while the quote sits with the manager.
    store.feed.set_cost("VLV-118", 1475)
    r2 = store.approve(q2.quote_id, "mgr_omar", expected_version=q2.version)
    obs["q2_result"] = r2
    obs["q2_after_refusal"] = store.get(q2.quote_id).terms_snapshot()
    # The only way forward: an explicit revision at current cost.
    q2r = store.revise(q2.quote_id, "rep_dana")
    obs["q2_revision"] = q2r
    obs["q2_after_revision"] = store.get(q2.quote_id).terms_snapshot()
    r2r = store.approve(q2r.quote_id, "mgr_omar", expected_version=q2r.version)
    obs["q2_revision_result"] = r2r

    # -- Case 3: concurrent edits from two actors ---------------------------
    q3 = store.create_quote("Bexley & Main", "rep_dana",
                            [("BRG-2040", 10, 2500), ("GSK-77", 20, 3000)])
    base_version = q3.version
    barrier = threading.Barrier(2)
    outcome: dict[str, str] = {}

    def edit(actor: str, changes: dict) -> None:
        barrier.wait()  # both actors strike at the same moment
        try:
            store.edit_quote(q3.quote_id, actor,
                             expected_version=base_version, **changes)
            outcome[actor] = "applied"
        except ConflictError:
            outcome[actor] = "conflict"

    t_a = threading.Thread(target=edit, args=(
        "rep_dana", {"qty_changes": {"BRG-2040": 15}}))
    t_b = threading.Thread(target=edit, args=(
        "rep_leo", {"margin_changes": {"GSK-77": 3500}}))
    t_a.start(); t_b.start(); t_a.join(); t_b.join()
    obs["q3_concurrent_outcome"] = dict(outcome)

    # The loser reloads and reapplies on the current version. Deterministic
    # resolution: a conflict is never merged silently and never overwrites.
    loser = "rep_dana" if outcome["rep_dana"] == "conflict" else "rep_leo"
    loser_changes = ({"qty_changes": {"BRG-2040": 15}} if loser == "rep_dana"
                     else {"margin_changes": {"GSK-77": 3500}})
    store.edit_quote(q3.quote_id, loser,
                     expected_version=store.get(q3.quote_id).version,
                     **loser_changes)
    obs["q3"] = store.get(q3.quote_id)
    obs["q3_base_version"] = base_version

    # Approved terms cannot be edited at all.
    try:
        store.edit_quote(q1.quote_id, "rep_dana", expected_version=1,
                         qty_changes={"BRG-2040": 999})
        obs["q1_edit_after_approval"] = "applied"
    except TermsLockedError:
        obs["q1_edit_after_approval"] = "locked"
    obs["q1_after_edit_attempt"] = store.get(q1.quote_id).terms_snapshot()

    # -- Case 4: historical quote renders identically, twice ---------------
    doc_first = render_document(store, store.get(q1.quote_id))
    # Time passes in the only ways that matter here: prices move again and
    # other quotes are drafted and approved against the new prices.
    store.feed.set_cost("BRG-2040", 4600)
    store.feed.set_cost("GSK-77", 590)
    q4 = store.create_quote("North Pier Outfitters", "rep_leo",
                            [("BRG-2040", 5, 2500)])
    store.approve(q4.quote_id, "mgr_omar", expected_version=q4.version)
    doc_second = render_document(store, store.get(q1.quote_id))
    obs["doc_first"] = doc_first
    obs["doc_second"] = doc_second
    obs["doc_first_sha256"] = hashlib.sha256(doc_first).hexdigest()
    obs["doc_second_sha256"] = hashlib.sha256(doc_second).hexdigest()
    obs["q1_current_feed_price_would_be"] = price_for(
        store.feed.cost("BRG-2040"), 2500)

    obs["metrics"] = store.metrics()
    obs["exceptions"] = list(store.exceptions)
    return obs
