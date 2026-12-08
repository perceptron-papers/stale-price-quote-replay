"""Quoting core for the stale-price replay.

Rules the core enforces:

- A quote draft snapshots the supplier cost for every line at draft time.
  The quoted price is computed from that snapshot and the line margin,
  and the snapshot is part of the quote's record from then on.
- Approval re-reads the CURRENT supplier cost for every line and compares
  it to the snapshot. Any difference is a stale price: approval is refused,
  the quote is routed to reapproval, and the original price and margin on
  record are left exactly as drafted. Nothing is silently repriced.
- The only way forward from a stale quote is an explicit revision: a new
  revision of the quote with a fresh snapshot. The original revision is
  never modified.
- Edits use optimistic concurrency. An edit carries the version the actor
  read; if the quote has moved since, the edit is rejected as a conflict
  and the actor must reload and reapply. No lost updates, no overwrites.
- Approved quotes are locked. Their terms cannot be edited at all.
- A rendered quote document is a pure function of the quote's frozen
  record. It never reads the supplier feed, so a historical quote renders
  byte-identically forever.

All money is integer cents. Margins are integer basis points.
All timestamps are a logical sequence counter, never wall-clock time,
which keeps every run deterministic.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

# Operator-time assumption used only for the exception metric. It is an
# assumption, stated here and in results.md, not a measured value: one
# stale-price exception takes an operator 12 minutes to work by hand
# (notice the change, find the quote, call the customer, redraft).
ASSUMED_MINUTES_PER_EXCEPTION = 12


class ConflictError(Exception):
    """An edit was based on a version the quote has already moved past."""


class TermsLockedError(Exception):
    """An edit was attempted on an approved quote."""


class NotRepriceableError(Exception):
    """A revision was requested for a quote that is not awaiting reapproval."""


def price_for(cost_cents: int, margin_bp: int) -> int:
    """Unit price from a cost snapshot and a margin, round-half-up, in cents."""
    return (cost_cents * (10000 + margin_bp) + 5000) // 10000


def money(cents: int) -> str:
    return f"${cents // 100}.{cents % 100:02d}"


def margin_str(margin_bp: int) -> str:
    return f"{margin_bp // 100}.{margin_bp % 100:02d}%"


class SupplierFeed:
    """The distributor's current supplier costs. Mutable: prices move."""

    def __init__(self, costs: dict[str, int]):
        self._costs = dict(costs)
        self._version = 0
        self._lock = threading.Lock()

    def cost(self, sku: str) -> int:
        with self._lock:
            return self._costs[sku]

    def set_cost(self, sku: str, cents: int) -> None:
        with self._lock:
            self._costs[sku] = cents
            self._version += 1

    @property
    def version(self) -> int:
        return self._version


@dataclass
class QuoteLine:
    sku: str
    qty: int
    cost_snapshot_cents: int
    margin_bp: int
    price_cents: int  # computed from the snapshot at snapshot time


@dataclass
class Quote:
    quote_id: str
    customer: str
    lines: list[QuoteLine]
    status: str  # draft | approved | needs_reapproval
    version: int
    revision: int
    created_seq: int
    parent_id: str | None = None
    history: list[dict] = field(default_factory=list)
    approved_terms: dict | None = None

    def line(self, sku: str) -> QuoteLine:
        for ln in self.lines:
            if ln.sku == sku:
                return ln
        raise KeyError(sku)

    def total_cents(self) -> int:
        return sum(ln.price_cents * ln.qty for ln in self.lines)

    def terms_snapshot(self) -> dict:
        """The quote's priced terms, as a plain dict. This is what approval
        freezes and what the document renderer reads."""
        return {
            "quote_id": self.quote_id,
            "revision": self.revision,
            "customer": self.customer,
            "lines": [
                {
                    "sku": ln.sku,
                    "qty": ln.qty,
                    "cost_snapshot_cents": ln.cost_snapshot_cents,
                    "margin_bp": ln.margin_bp,
                    "price_cents": ln.price_cents,
                }
                for ln in self.lines
            ],
            "total_cents": self.total_cents(),
        }


@dataclass
class ApprovalResult:
    approved: bool
    reason: str  # "ok" | "stale_price" | "version_conflict"
    stale_lines: list[dict] = field(default_factory=list)


class QuoteStore:
    def __init__(self, feed: SupplierFeed, distributor: str):
        self.feed = feed
        self.distributor = distributor
        self._quotes: dict[str, Quote] = {}
        self._seq = 0
        self._next_id = 1001
        self._lock = threading.Lock()
        self.exceptions: list[dict] = []

    def _tick(self) -> int:
        self._seq += 1
        return self._seq

    # -- drafting ---------------------------------------------------------

    def create_quote(self, customer: str, actor: str,
                     lines: list[tuple[str, int, int]]) -> Quote:
        """lines: (sku, qty, margin_bp). Costs are snapshotted NOW."""
        with self._lock:
            qid = f"Q-{self._next_id}"
            self._next_id += 1
            qlines = []
            for sku, qty, margin_bp in lines:
                cost = self.feed.cost(sku)
                qlines.append(QuoteLine(
                    sku=sku, qty=qty, cost_snapshot_cents=cost,
                    margin_bp=margin_bp,
                    price_cents=price_for(cost, margin_bp)))
            q = Quote(quote_id=qid, customer=customer, lines=qlines,
                      status="draft", version=1, revision=1,
                      created_seq=self._tick())
            q.history.append({"seq": q.created_seq, "actor": actor,
                              "event": "created",
                              "detail": "draft created with cost snapshot"})
            self._quotes[qid] = q
            return q

    def get(self, quote_id: str) -> Quote:
        return self._quotes[quote_id]

    # -- editing (optimistic concurrency) ---------------------------------

    def edit_quote(self, quote_id: str, actor: str, expected_version: int,
                   qty_changes: dict[str, int] | None = None,
                   margin_changes: dict[str, int] | None = None) -> Quote:
        """Apply edits if and only if the actor's version is current.

        Edits never touch the cost snapshot: a quantity or margin edit
        reprices from the SNAPSHOT cost, never from the live feed. Pulling
        the live cost in is what a revision is for, and a revision is an
        explicit act."""
        with self._lock:
            q = self._quotes[quote_id]
            if q.status == "approved":
                raise TermsLockedError(
                    f"{quote_id} is approved; its terms are locked")
            if expected_version != q.version:
                raise ConflictError(
                    f"{quote_id} is at version {q.version}, "
                    f"edit was based on version {expected_version}")
            detail = []
            for sku, qty in (qty_changes or {}).items():
                q.line(sku).qty = qty
                detail.append(f"qty {sku} -> {qty}")
            for sku, bp in (margin_changes or {}).items():
                ln = q.line(sku)
                ln.margin_bp = bp
                ln.price_cents = price_for(ln.cost_snapshot_cents, bp)
                detail.append(f"margin {sku} -> {margin_str(bp)}")
            q.version += 1
            q.history.append({"seq": self._tick(), "actor": actor,
                              "event": "edited", "detail": "; ".join(detail)})
            return q

    # -- approval -----------------------------------------------------------

    def approve(self, quote_id: str, actor: str,
                expected_version: int) -> ApprovalResult:
        """Approve only if every line's current supplier cost still equals
        the snapshot. On any difference: refuse, preserve, route to
        reapproval, record the exception."""
        with self._lock:
            q = self._quotes[quote_id]
            if q.status == "approved":
                return ApprovalResult(True, "ok")
            if expected_version != q.version:
                return ApprovalResult(False, "version_conflict")
            stale = []
            for ln in q.lines:
                current = self.feed.cost(ln.sku)
                if current != ln.cost_snapshot_cents:
                    stale.append({
                        "sku": ln.sku,
                        "snapshot_cost_cents": ln.cost_snapshot_cents,
                        "current_cost_cents": current,
                        "quoted_price_cents": ln.price_cents,
                        "margin_bp": ln.margin_bp,
                    })
            seq = self._tick()
            if stale:
                q.status = "needs_reapproval"
                q.history.append({
                    "seq": seq, "actor": actor, "event": "approval_refused_stale",
                    "detail": "supplier cost moved on "
                              + ", ".join(s["sku"] for s in stale)
                              + "; original price and margin preserved; "
                                "routed to reapproval"})
                self.exceptions.append({
                    "seq": seq, "quote_id": quote_id, "actor": actor,
                    "outcome": "safe_refusal", "stale_lines": stale})
                return ApprovalResult(False, "stale_price", stale)
            q.status = "approved"
            q.approved_terms = q.terms_snapshot()
            q.history.append({"seq": seq, "actor": actor, "event": "approved",
                              "detail": "all line costs match snapshot"})
            return ApprovalResult(True, "ok")

    # -- revision (the only way past a stale quote) -------------------------

    def revise(self, quote_id: str, actor: str) -> Quote:
        """Create the next revision with a fresh cost snapshot. The original
        revision is not modified in any way."""
        with self._lock:
            orig = self._quotes[quote_id]
            if orig.status != "needs_reapproval":
                raise NotRepriceableError(
                    f"{quote_id} is {orig.status}, not needs_reapproval")
            qid = f"Q-{self._next_id}"
            self._next_id += 1
            qlines = []
            for ln in orig.lines:
                cost = self.feed.cost(ln.sku)
                qlines.append(QuoteLine(
                    sku=ln.sku, qty=ln.qty, cost_snapshot_cents=cost,
                    margin_bp=ln.margin_bp,
                    price_cents=price_for(cost, ln.margin_bp)))
            q = Quote(quote_id=qid, customer=orig.customer, lines=qlines,
                      status="draft", version=1, revision=orig.revision + 1,
                      created_seq=self._tick(), parent_id=orig.quote_id)
            q.history.append({
                "seq": q.created_seq, "actor": actor, "event": "created",
                "detail": f"revision of {orig.quote_id} with fresh cost "
                          "snapshot after stale-price refusal"})
            self._quotes[qid] = q
            return q

    # -- metrics ------------------------------------------------------------

    def metrics(self) -> dict:
        caught = len({e["quote_id"] for e in self.exceptions})
        refusals = len(self.exceptions)
        return {
            "stale_quotes_caught": caught,
            "safe_refusals": refusals,
            "exception_events": refusals,
            "assumed_minutes_per_exception": ASSUMED_MINUTES_PER_EXCEPTION,
            "manual_minutes_for_exceptions":
                refusals * ASSUMED_MINUTES_PER_EXCEPTION,
            "minutes_basis": "assumption, not measured: "
                             f"{ASSUMED_MINUTES_PER_EXCEPTION} operator "
                             "minutes per exception worked by hand",
        }


def render_document(store: QuoteStore, quote: Quote) -> bytes:
    """Render a quote document from its frozen record only.

    Pure function of the quote: no feed reads, no wall clock, fixed field
    order and formatting. A historical quote renders byte-identically at
    any later time, whatever has happened to prices since."""
    terms = quote.approved_terms if quote.status == "approved" \
        else quote.terms_snapshot()
    out = []
    out.append(f"QUOTE {terms['quote_id']} (revision {terms['revision']})")
    out.append(f"Distributor: {store.distributor}")
    out.append(f"Customer: {terms['customer']}")
    out.append(f"Status: {quote.status.upper()}")
    out.append(f"Issued at sequence: {quote.created_seq}")
    out.append("Lines:")
    for ln in terms["lines"]:
        out.append(
            f"  {ln['sku']}  qty {ln['qty']}  "
            f"unit price {money(ln['price_cents'])}  "
            f"(cost basis {money(ln['cost_snapshot_cents'])}, "
            f"margin {margin_str(ln['margin_bp'])})  "
            f"line total {money(ln['price_cents'] * ln['qty'])}")
    out.append(f"Total: {money(terms['total_cents'])}")
    out.append("Terms are as quoted. A supplier cost change after this "
               "quote is issued does not change this document.")
    return ("\n".join(out) + "\n").encode("utf-8")
