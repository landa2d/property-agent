# Phase 8 demo — Model comparison and README

```
for m in claude-haiku-5-5 claude-sonnet-5-5 claude-opus-5-5; do AGENT_MODEL=$m make eval; done
make readme                          # README tables from evals/results/
```

- **Comparison:** the full suite on the three models at commit `0e21aec`. The results are in
  `evals/results/2026-11-30_claude-claude-{haiku,sonnet,opus}-5-5_0e21aec.json`, and the table is
  in the README. Sonnet 5.5 is the only model that meets every gate and the D8c budget, so it
  stays the default (D35). The whole comparison cost about $2.10.
- **README:** what the repo shows, a contract excerpt with an English gloss (D12), the
  architecture diagram, the generated result tables, a two-minute demo, the key decisions and
  "at scale". `tests/test_readme.py` fails when the tables differ from the committed results.
- **For the video:**
  - `/live` shows chat, records, decision path and log side by side (D33);
  - `/how` explains each stage of the system;
  - `/operator` is where the owner approves.
