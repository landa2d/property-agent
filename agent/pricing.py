"""USD cost of one model call (D8 table; re-check prices before publishing the README)."""

from __future__ import annotations

# $/MTok: input, output, cache read. 5-minute cache writes cost 1.25x input.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}


def cost_usd(model: str, usage) -> float | None:
    if model not in PRICES:
        return None
    inp, out, read = PRICES[model]
    write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    cached = getattr(usage, "cache_read_input_tokens", 0) or 0
    total = usage.input_tokens * inp + write * inp * 1.25 + cached * read
    return round((total + usage.output_tokens * out) / 1_000_000, 6)
