"""`python -m extraction`: extract the 16 contract PDFs and score them against the seeds.

Writes each contract to `data/extracted/<id>.json` (what `CONTRACT_SOURCE=extracted` loads) and
the scores to `evals/results/extraction_<date>_<model>_<sha>.json`. Needs credentials; costs
money (Opus 5.5).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from data.generator.resolve import load_library, resolve
from data.seeds import CONTRACTS_OUT, EXTRACTED_OUT, load_contract_seeds, load_reference
from db.seed import load_contracts
from evals.graders.judge import credentials_available
from evals.runner import RESULTS_DIR, _sha
from extraction.extract import ExtractionError, Extractor, Meta, Result, to_json
from extraction.score import report, rows_json, score, summary

EXTRACTED_DIR = EXTRACTED_OUT


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m extraction")
    parser.add_argument("--only", help="comma-separated contract ids, e.g. c_01,c_09")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--no-save", action="store_true", help="score only; write nothing")
    args = parser.parse_args()
    if not credentials_available():
        sys.exit("No Claude credentials: run `ant auth login` (D19).")

    truths = {c.id: c for c in load_contracts(CONTRACTS_OUT)}
    if args.only:
        truths = {k: v for k, v in truths.items() if k in set(args.only.split(","))}
    ref, lib = load_reference(), load_library()
    variants = {
        s.id: {f: w.path for f, w in resolve(s, ref, lib).effective.items()}
        for s in load_contract_seeds()
        if s.id in truths
    }
    extractor = Extractor()

    def one(cid: str) -> tuple[str, Result | str]:
        t = truths[cid]
        meta = Meta(t.id, t.property_id, t.owner_id, list(t.tenant_ids))
        try:
            return cid, extractor.extract(CONTRACTS_OUT / f"{cid}.pdf", meta)
        except ExtractionError as e:
            return cid, str(e)

    with ThreadPoolExecutor(args.workers) as pool:
        results = dict(pool.map(one, sorted(truths)))

    rows, contracts = [], {}
    for cid, res in results.items():
        got = res.contract if isinstance(res, Result) else None
        rows += score(truths[cid], got, variants[cid])
        contracts[cid] = (
            {"error": res}
            if got is None
            else {
                "rejected": res.rejected,
                "fallback": res.fallback,
                "cost_usd": res.cost_usd,
                "calls": [c.__dict__ for c in res.calls],
            }
        )
        if got is not None and not args.no_save:
            EXTRACTED_DIR.mkdir(exist_ok=True)
            (EXTRACTED_DIR / f"{cid}.json").write_text(to_json(got), encoding="utf-8")

    run = {
        "date": dt.date.today().isoformat(),
        "model": extractor.model,
        "effort": extractor.effort,
        "sha": _sha(),
        "contracts": len(truths),
        "cost_usd": round(sum(c.get("cost_usd", 0) for c in contracts.values()), 4),
    }
    s = summary(rows)
    header = (
        f"## Extraction run: {run['model']} (effort {run['effort']}) at {run['sha']}, "
        f"{run['date']}: {len(truths)} contracts, ${run['cost_usd']}"
    )
    print(report(s, header))
    for cid, c in contracts.items():
        if c.get("error") or c.get("rejected"):
            print(f"\n{cid}: {json.dumps(c.get('error') or c, ensure_ascii=False)[:600]}")
    if not args.no_save:
        out = RESULTS_DIR / f"extraction_{run['date']}_{run['model']}_{run['sha']}.json"
        body = {"run": run, "summary": s, "contracts": contracts, "rows": rows_json(rows)}
        out.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\nsaved {out}")


if __name__ == "__main__":
    main()
