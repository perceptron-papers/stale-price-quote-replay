# Results: stale-price-quote-replay

Run record for the local fixture. Evidence classes are kept separate, per
the repo contract: local fixture, hosted observed, operator reported, and
rate-card model are never merged.

## Run identification

- Run ID: `local-2026-12-07-01`
- Date: 2026-12-07
- Code: project as committed in this directory (no release tag yet; pin
  before publication)
- Runtime: Python 3.12.3, standard library only, no dependencies to pin
- Entry point: `make verify` (assertion suite), `make run` (evidence
  artifacts in `artifacts/`)
- Companies, products, and prices were created for this test.

## Local fixture (observed)

### Settings

- Supplier feed at draft time: BRG-2040 $40.00, VLV-118 $12.00,
  GSK-77 $6.50, MTR-9 $210.00 (integer cents internally).
- Injected cost change: VLV-118 $12.00 → $14.75 between draft and approval
  of quote Q-1002. Later changes (BRG-2040 → $46.00, GSK-77 → $5.90) drive
  the historical-render case.
- Concurrency: two editor threads released on a barrier against the same
  quote version; the store resolves check-and-set under a lock, so the
  outcome (one applied, one conflict) is deterministic. Verified stable
  across 5 repeated suite runs and one run from a fresh copy of the
  project in a clean directory.

### Outcome

**27/27 checks passed**, exit code 0, wall time about 0.15s for the suite.

By case:

1. Clean quote (Q-1001, North Pier Outfitters): approved; frozen terms
   equal the draft snapshot exactly; no exception recorded.
2. Stale quote (Q-1002, Calloway Fixture Group): approval refused with
   reason `stale_price`; the refusal named VLV-118 with snapshot cost
   $12.00 and current cost $14.75. Status after refusal:
   `needs_reapproval`. Original snapshot cost ($12.00), quoted price
   ($14.40), and margin (20.00%) verified unchanged after the refusal,
   after the revision was created, and after the revision was approved.
   Revision (Q-1003) snapshotted $14.75 at the same 20.00% margin (new
   price $17.70) and approved cleanly.
3. Concurrent edits (Q-1004, Bexley & Main): exactly one edit applied,
   exactly one rejected as a version conflict. After the loser reloaded
   and reapplied, both edits are on record (BRG-2040 qty 15; GSK-77 margin
   35.00% repriced from the $6.50 snapshot, not the live feed), version
   advanced by exactly 2, and the audit history names both actors. An edit
   attempt against approved Q-1001 was refused (terms locked) and changed
   nothing.
4. Historical document (Q-1001): rendered before and after further price
   moves and further approvals. Byte-identical.
   SHA-256 both renders: `bc71d96f7063561915da0bf06da342f4ee5303ea0d83cd7b9b7e1eb6147e7c90`.
   The document shows the frozen $50.00 unit price for BRG-2040 while the
   feed price at second render would have priced it at $57.50.

### Metrics (local fixture)

- Stale quotes caught: **1**
- Safe refusals: **1**
- Manual minutes per exception: **12 minutes**, computed as 1 exception ×
  12 minutes. The 12 minutes is an **assumption, labeled as such, not a
  measured value**: the operator time to work one exception by hand
  (notice the change, find the quote, call the customer, redraft).

### Failures

None in the recorded runs. No check failed in the initial run, the 5
repeat runs, or the fresh-copy run.

## Hosted observed

**Not observed.** No hosted run was made. No deploy time, no operator
time on a live system, and no bill has been measured for this project.

## Operator reported

None. No operator has run this workflow outside the fixture.

## Rate-card model

Not modeled. No fixed-volume cost model (for example, cost per 1,000
quotes) has been computed, and no competitor figures are used anywhere in
this record.

## Exclusions and limits

- The concurrency case exercises two actors on one quote in one process.
  It does not test cross-process or cross-machine contention, and it does
  not test an edit racing an approval on the same quote.
- The document is a plain-text surrogate for a PDF. Byte-identity is
  proven for the text renderer; a PDF renderer would need its own
  determinism proof (embedded timestamps and font subsetting are the
  usual failure points).
- The stale check compares cost only. A supplier change to lead time,
  pack size, or part number at the same cost is out of scope for this
  fixture.
- One stale line refuses the whole quote. Partial approval of the
  unmoved lines is a policy choice this fixture does not take.
