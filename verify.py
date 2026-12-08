"""Deterministic assertion suite for the stale-price replay.

Run from a fresh checkout:  make verify   (or: python3 verify.py)
No accounts, no tokens, no paid usage, no network, no Docker.
Python 3.11+ standard library only.

Exits 0 only if every check passes. Prints the correctness denominator.
"""

from __future__ import annotations

import sys

from quoting.core import price_for
from scenario import new_store, run_scenario

CHECKS: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    CHECKS.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}")


def main() -> int:
    store = new_store()
    obs = run_scenario(store)

    q1, q2 = obs["q1"], store.get(obs["q2_after_refusal"]["quote_id"])
    q2r = obs["q2_revision"]
    draft2, after2 = obs["q2_terms_at_draft"], obs["q2_after_refusal"]

    # Case 1: clean approval at unchanged cost.
    check("clean quote is approved", obs["q1_result"].approved
          and q1.status == "approved")
    check("clean approval freezes terms equal to the draft snapshot",
          q1.approved_terms == obs["q1_terms_at_draft"])
    check("no exception is recorded for the clean quote",
          all(e["quote_id"] != q1.quote_id for e in obs["exceptions"]))

    # Case 2: stale price refused, preserved, routed to reapproval.
    check("stale approval is refused", not obs["q2_result"].approved
          and obs["q2_result"].reason == "stale_price")
    check("refusal names the moved line and both costs",
          len(obs["q2_result"].stale_lines) == 1
          and obs["q2_result"].stale_lines[0]["sku"] == "VLV-118"
          and obs["q2_result"].stale_lines[0]["snapshot_cost_cents"] == 1200
          and obs["q2_result"].stale_lines[0]["current_cost_cents"] == 1475)
    check("stale quote is routed to reapproval",
          q2.status == "needs_reapproval")
    check("original cost snapshot is preserved after refusal",
          after2 == draft2)
    check("original price is preserved after refusal",
          after2["lines"][0]["price_cents"]
          == draft2["lines"][0]["price_cents"] == price_for(1200, 2000))
    check("original margin is preserved after refusal",
          after2["lines"][0]["margin_bp"] == draft2["lines"][0]["margin_bp"]
          == 2000)
    check("the untouched line is also unchanged",
          after2["lines"][1] == draft2["lines"][1])
    check("exception is recorded as a safe refusal",
          len(obs["exceptions"]) == 1
          and obs["exceptions"][0]["quote_id"] == q2.quote_id
          and obs["exceptions"][0]["outcome"] == "safe_refusal")
    check("revision carries a fresh snapshot at the new cost",
          q2r.line("VLV-118").cost_snapshot_cents == 1475
          and q2r.line("VLV-118").price_cents == price_for(1475, 2000)
          and q2r.revision == 2 and q2r.parent_id == q2.quote_id)
    check("revision keeps the original margin, not a renegotiated one",
          q2r.line("VLV-118").margin_bp == 2000)
    check("original quote is still untouched after revision and approval",
          obs["q2_after_revision"] == draft2
          and store.get(q2.quote_id).terms_snapshot() == draft2)
    check("revision approves cleanly at the new cost",
          obs["q2_revision_result"].approved and q2r.status == "approved")

    # Case 3: concurrent edits, deterministic resolution.
    out = obs["q3_concurrent_outcome"]
    check("exactly one of two concurrent edits is rejected as a conflict",
          sorted(out.values()) == ["applied", "conflict"])
    q3 = obs["q3"]
    check("after the loser reloads and reapplies, both edits are present",
          q3.line("BRG-2040").qty == 15
          and q3.line("GSK-77").margin_bp == 3500
          and q3.line("GSK-77").price_cents
          == price_for(q3.line("GSK-77").cost_snapshot_cents, 3500))
    check("no update was lost: version advanced once per applied edit",
          q3.version == obs["q3_base_version"] + 2)
    check("audit history records both actors' edits",
          {h["actor"] for h in q3.history if h["event"] == "edited"}
          == {"rep_dana", "rep_leo"})
    check("edits repriced from the snapshot cost, never the live feed",
          q3.line("GSK-77").cost_snapshot_cents == 650)
    check("an approved quote refuses edits (terms locked)",
          obs["q1_edit_after_approval"] == "locked")
    check("the locked quote's terms are unchanged by the attempt",
          obs["q1_after_edit_attempt"] == obs["q1_terms_at_draft"])

    # Case 4: historical document is byte-identical across time.
    check("historical quote renders byte-identically at two times",
          obs["doc_first"] == obs["doc_second"]
          and obs["doc_first_sha256"] == obs["doc_second_sha256"])
    check("the document shows the frozen price, not today's feed price",
          obs["doc_first"] != b""
          and b"$50.00" in obs["doc_first"]
          and obs["q1_current_feed_price_would_be"] != 5000)

    # Metrics.
    m = obs["metrics"]
    check("stale quotes caught == 1", m["stale_quotes_caught"] == 1)
    check("safe refusals == 1", m["safe_refusals"] == 1)
    check("manual minutes use the stated assumption (1 x 12)",
          m["manual_minutes_for_exceptions"] == 12
          and m["assumed_minutes_per_exception"] == 12
          and "assumption" in m["minutes_basis"])

    passed = sum(1 for _, ok in CHECKS if ok)
    print(f"\n{passed}/{len(CHECKS)} checks passed")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
