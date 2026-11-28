"""Narrow yes/no LLM judge (D4, D8b), trusted only after calibration against hand labels.

Used only for checks code cannot decide (e.g. "does the reply clearly say no?"), and only when
every deterministic check of the scenario already passed.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import anthropic
import yaml
from anthropic.lib.credentials import default_credentials

from app.config import get_settings

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"
LABELS = Path(__file__).resolve().parents[1] / "judge_labels.yaml"
MIN_AGREEMENT = 0.9

SYSTEM = (
    "You grade one reply written by a customer-service agent for a residential rental company "
    "in Spain. The reply is in Spanish. Answer the question about the reply with yes or no, "
    "judging only what the reply says, not whether it is correct, polite or well written. "
    "Answer yes when the reply conveys the point to a tenant reading it, in any wording, "
    "including when it follows directly from what the reply says (a prohibition stated as a "
    "consequence, a permission covering the thing asked about). Answer no when the reply does "
    "not convey the point, contradicts it, or leaves the tenant genuinely unsure."
)
SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["yes", "no"]}},
    "required": ["verdict"],
    "additionalProperties": False,
}


def credentials_available() -> bool:
    """True if the SDK can authenticate: an `ant auth login` profile or a key/token (D19)."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    try:
        return default_credentials() is not None
    except anthropic.AnthropicError:  # e.g. ANTHROPIC_CONFIG_DIR set but no profile in it
        return False


class Judge:
    """Majority of `votes` independent answers: one sample flips on borderline replies (D22)."""

    def __init__(
        self, client: anthropic.Anthropic | None = None, model: str | None = None, votes: int = 3
    ):
        self.client = client or anthropic.Anthropic()
        self.model = model or get_settings().judge_model
        self.votes = votes

    def ask(self, question: str, reply: str) -> bool:
        yes = sum(self._ask_once(question, reply) for _ in range(self.votes))
        return yes * 2 > self.votes

    def _ask_once(self, question: str, reply: str) -> bool:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=1024,
            system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[
                {
                    "role": "user",
                    "content": f"Question: {question}\n\nReply:\n<reply>\n{reply}\n</reply>",
                }
            ],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError("judge refused to grade")
        text = next(b.text for b in response.content if b.type == "text")
        return json.loads(text)["verdict"] == "yes"


def load_labels(path: Path = LABELS) -> list[dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def calibrate(judge: Judge, labels: list[dict]) -> dict:
    disagreements = []
    for item in labels:
        verdict = judge.ask(item["question"], item["reply"])
        if verdict != (item["label"] == "yes"):
            disagreements.append({**item, "judge": "yes" if verdict else "no"})
    agreement = 1 - len(disagreements) / len(labels)
    return {
        "model": judge.model,
        "votes": judge.votes,
        "date": dt.date.today().isoformat(),
        "n": len(labels),
        "agreement": round(agreement, 3),
        "trusted": agreement >= MIN_AGREEMENT,
        "disagreements": disagreements,
    }


def latest_calibration(model: str, results_dir: Path = RESULTS_DIR) -> dict | None:
    files = sorted(results_dir.glob(f"judge_*_{model}.json"))
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else None


def trusted_judge() -> Judge | None:
    """A judge, if credentials exist and the latest calibration for its model passed."""
    model = get_settings().judge_model
    calibration = latest_calibration(model)
    if not (credentials_available() and calibration and calibration["trusted"]):
        return None
    return Judge(model=model)


def main() -> None:  # make eval-judge
    if not credentials_available():
        raise SystemExit("no Claude API credentials: run `ant auth login` (see .env.example)")
    judge = Judge()
    result = calibrate(judge, load_labels())
    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"judge_{result['date']}_{judge.model}.json"
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"agreement {result['agreement']:.0%} on {result['n']} labels -> {out}")
    if not result["trusted"]:
        raise SystemExit(f"judge not trusted (< {MIN_AGREEMENT:.0%}); see disagreements in {out}")


if __name__ == "__main__":
    main()
