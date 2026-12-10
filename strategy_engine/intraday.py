"""
Intraday strategy spec grammar and validator.

Spec shape:
{
  "timeframe": "intraday",
  "bar_interval": "1-MINUTE",
  "universe": <Universe>,
  "entry": {
    "window": {"start": "HH:MM", "end": "HH:MM"},
    "one_per_session": true,
    "condition": <Expr>
  },
  "exit": <Exit>,
  "sizing": <Sizing>,
  "direction": "long"
}

Universe:
  {"type": "ticker",   "symbol": "AAPL"}
  {"type": "symbols",  "symbols": ["AAPL", "MSFT", ...]}
  {"type": "screener", "filters": {sort_by, sort_order, limit, cap_tier?, sector?}}

Expr fn values (condition operands):
  bar_close, bar_high, bar_low, bar_volume   — current 1-min bar
  vwap                                        — session VWAP (cumulative from open)
  vwap_std                                    — volume-weighted std dev around VWAP
  rolling_vwap (n: int)                       — VWAP over last n 1-minute bars
  rolling_vwap_std (n: int)                   — std dev around rolling_vwap(n)
  subtract (left, right)                      — left − right
  const (value: float)
  pct_diff (left, right)                      — (left-right)/right * 100
  gt, gte, lt, lte (left, right)
  and, or (operands: [...])
"""
from __future__ import annotations

_KNOWN_FNS = frozenset({
    "bar_close", "bar_high", "bar_low", "bar_volume", "vwap", "vwap_std", "const",
    "bar_close_n", "gt", "gte", "lt", "lte", "and", "or", "pct_diff",
    "rolling_vwap", "rolling_vwap_std", "subtract",
})

# Public alias (consumers should use this name)
KNOWN_FNS = _KNOWN_FNS


def _validate_expr_fns(expr: dict) -> list[str]:
    """Return list of unknown fn names found in the expression tree."""
    if not isinstance(expr, dict):
        return []
    fn = expr.get("fn")
    errors = []
    if fn and fn not in _KNOWN_FNS:
        errors.append(fn)
    for key in ("left", "right", "operand"):
        if key in expr:
            errors.extend(_validate_expr_fns(expr[key]))
    for sub in expr.get("operands", []):
        errors.extend(_validate_expr_fns(sub))
    return errors


def validate_intraday_spec(spec: dict) -> list[str]:
    """Return list of validation errors for an intraday spec."""
    errors = []
    if spec.get("timeframe") != "intraday":
        errors.append("spec.timeframe must be 'intraday'")
    for key in ("universe", "entry", "exit", "sizing"):
        if key not in spec:
            errors.append(f"spec.{key} is required")
    entry = spec.get("entry") or {}
    if "condition" in entry:
        bad_fns = _validate_expr_fns(entry["condition"])
        if bad_fns:
            errors.append(f"Unknown expression fn(s): {', '.join(bad_fns)}")
    return errors
