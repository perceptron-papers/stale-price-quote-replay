# Stale-price quote replay

A distributor quoting core that freezes per-line cost, price, and margin snapshots at draft time, re-reads the supplier feed at approval, and refuses quotes whose costs moved.

The code behind the Perceptron Papers paper [Stale-price quote replay](https://perceptronpapers.com/posts/stale-price-quote-replay), published here automatically when an editor approved the submission. What is in this repo is the validated tree from the submitted archive, not the raw archive: the exact files the desk's validation extracted, scanned and hashed.

- Article: https://perceptronpapers.com/posts/stale-price-quote-replay
- Runs on: Python 3.12, standard library only. Run make verify.
- Perceptron submission a17b6e82-57b5-4365-88f7-947a213eaa51 (marker line: repo publishing checks for it, do not remove)

## Validation

Archive code.zip, sha256 3bdea07c3f605aec..., validated 2026-12-08T20:47:57.900Z. 12 files in the validated tree.

- extract: passed. 12 files extracted under the size and path guards; 0 entries excluded.
- secret scan: passed. No known secret patterns or secret-bearing filenames in the extracted files.
- structure: passed. No package.json at the archive root.
- build smoke: skipped. Submitted code is never executed in the web service. Install, build and run checks belong to a sandbox runner, which is not wired in yet.

## Run it

See the files at the root of this repo and the paper for how the code runs.
