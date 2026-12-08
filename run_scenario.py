"""Evidence run: execute the scenario and write artifacts/ for results.md."""

from __future__ import annotations

import json
import os

from scenario import new_store, run_scenario

OUT = os.path.join(os.path.dirname(__file__), "artifacts")


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    store = new_store()
    obs = run_scenario(store)

    with open(os.path.join(OUT, "quote_q1_document.txt"), "wb") as f:
        f.write(obs["doc_first"])
    with open(os.path.join(OUT, "quote_q1_document_render2.txt"), "wb") as f:
        f.write(obs["doc_second"])

    quotes = {}
    for qid in ["Q-1001", "Q-1002", "Q-1003", "Q-1004", "Q-1005"]:
        try:
            q = store.get(qid)
        except KeyError:
            continue
        quotes[qid] = {**q.terms_snapshot(), "status": q.status,
                       "version": q.version, "parent_id": q.parent_id,
                       "history": q.history}
    with open(os.path.join(OUT, "quotes_snapshot.json"), "w") as f:
        json.dump(quotes, f, indent=2)

    with open(os.path.join(OUT, "exceptions.jsonl"), "w") as f:
        for e in obs["exceptions"]:
            f.write(json.dumps(e) + "\n")

    with open(os.path.join(OUT, "metrics.json"), "w") as f:
        json.dump({**obs["metrics"],
                   "doc_first_sha256": obs["doc_first_sha256"],
                   "doc_second_sha256": obs["doc_second_sha256"]},
                  f, indent=2)
    print(f"artifacts written to {OUT}")


if __name__ == "__main__":
    main()
