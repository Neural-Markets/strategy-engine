"""
Strategy spec grammar, validators, and introspection helpers.

v1 daily spec shape:
    {
      "version": 1,
      "timeframe": "daily",
      "when": <Expr>,
      "action": {
        "side": "buy" | "sell",
        "symbol": "<TICKER>",
        "sizing": {"type": "notional", "amount_usd": N}
                | {"type": "portfolio_pct", "pct": N}
                | {"type": "shares", "quantity": N},
        "order_type": "Market",
        "time_in_force": "Day"
      }
    }

    Expr       := {"all": [Expr, ...]} | {"any": [Expr, ...]} | Comparison
    Comparison := {"op": "crosses_above"|"crosses_below"|"gt"|"lt"|"gte"|"lte",
                   "left": Operand, "right": Operand}
    Operand    := {"fn": "close",          "symbol": S}
               | {"fn": "pct_change",     "symbol": S, "days": N}
               | {"fn": "moving_average", "symbol": S, "window": N}
               | {"fn": "macro", "series_id": F, "transform": "level"|"yoy_growth"}
               | {"fn": "spread", "left": Operand, "right": Operand}
               | {"fn": "const", "value": number}
               | {"fn": "scale", "operand": Operand, "factor": number}
               | {"fn": "realized_vol", "symbol": S, "window": N}
               | {"fn": "zscore", "operand": Operand, "window": N}
               | {"fn": "change", "operand": Operand, "days": N}

v2 lifecycle spec shape:
    {"version": 2, "timeframe": "daily",
     "trigger":  {"type": "on_signal"}
               | {"type": "schedule", "cadence": "daily"}
               | {"type": "schedule", "cadence": "weekly",  "day": "mon".."fri"}
               | {"type": "schedule", "cadence": "monthly", "day": "first_trading_day"}
               | {"type": "schedule", "cadence": "month_end"},
     "universe": {"type": "ticker", "symbol": S}
               | {"type": "list", "symbols": [S, ...]}
               | {"type": "screener", "filters": {...}, "rank"?: {...}, "exit_buffer"?: N}
               | {"type": "index", "index": "SP500"|"NDX"|"MID400"|"SML600"|"DJIA"|"R1000",
                  "rank"?: {...}, "exit_buffer"?: N},
     "gate":  Expr | null,
     "entry": Expr,
     "exit":  Exit | null,
     "sizing": (v1 sizing),
     "action": {"side": "buy"|"sell", "order_type": "Market", "time_in_force": "Day"}}

    Exit := {"type": "condition", "when": Expr}
          | {"type": "stop_loss",     "pct": P}
          | {"type": "take_profit",   "pct": P}
          | {"type": "trailing_stop", "pct": P}
          | {"type": "time", "hold_days": N}
          | {"type": "leaves_universe"}
          | {"type": "any", "of": [Exit, ...]}
"""
from __future__ import annotations

import logging
import math

logger = logging.getLogger(__name__)

# ── v1 constants ───────────────────────────────────────────────────────────────

VALID_OPS = {"crosses_above", "crosses_below", "gt", "lt", "gte", "lte"}
VALID_SIDES = {"buy", "sell"}
VALID_MACRO_TRANSFORMS = {"level", "yoy_growth"}
_MAX_LOOKBACK = 400  # sanity cap on days/window (≈19 trading months)

SELF = "$SELF"  # candidate placeholder in v2 entry/exit expressions

# Screener filter enums — must stay in sync with api/screener.py in firehose2
_VALID_CAP_TIERS = {"micro", "small", "mid", "large", "mega"}
_VALID_SORT_BY = {
    "market_cap", "price", "pe_ratio", "ps_ratio", "operating_margin",
    "net_margin", "gross_margin", "roic", "roe", "free_cash_flow", "revenue",
    "net_income", "beta",
}
_VALID_SORT_ORDER = {"asc", "desc"}
_VALID_PROFITABILITY = {"profitable", "fcf_positive"}


def macro_key(series_id: str, transform: str) -> str:
    """The series-dict key a macro operand reads from."""
    return f"macro:{series_id}:{transform}"


# ── v1 Validation ──────────────────────────────────────────────────────────────

def validate_spec(spec) -> list[str]:
    """Structural validation. Returns a list of error strings; empty = valid."""
    errors: list[str] = []
    if not isinstance(spec, dict):
        return ["spec must be an object"]
    if spec.get("version") != 1:
        errors.append("version must be 1")
    if spec.get("timeframe") != "daily":
        errors.append("timeframe must be 'daily'")

    if "when" not in spec:
        errors.append("missing 'when'")
    else:
        _validate_expr(spec["when"], errors, path="when")

    action = spec.get("action")
    if not isinstance(action, dict):
        errors.append("missing 'action'")
    else:
        if action.get("side") not in VALID_SIDES:
            errors.append("action.side must be 'buy' or 'sell'")
        if not _is_symbol(action.get("symbol")):
            errors.append("action.symbol must be a ticker string")
        if action.get("order_type", "Market") != "Market":
            errors.append("action.order_type must be 'Market' in v1")
        if action.get("time_in_force", "Day") != "Day":
            errors.append("action.time_in_force must be 'Day' in v1")
        _validate_sizing(action.get("sizing"), errors)
    return errors


def validate_expr(expr) -> list[str]:
    """Validate one bare condition tree (no action) — for read-only callers
    that replay the grammar as an event detector (api/series_query.py)."""
    errors: list[str] = []
    _validate_expr(expr, errors, path="when")
    return errors


def _validate_sizing(sizing, errors: list[str]) -> None:
    if not isinstance(sizing, dict):
        errors.append("action.sizing must be an object")
        return
    stype = sizing.get("type")
    if stype == "notional":
        if not _is_pos_number(sizing.get("amount_usd")):
            errors.append("sizing.amount_usd must be a positive number")
    elif stype == "portfolio_pct":
        pct = sizing.get("pct")
        if not _is_pos_number(pct) or pct > 100:
            errors.append("sizing.pct must be in (0, 100]")
    elif stype == "shares":
        if not _is_pos_number(sizing.get("quantity")):
            errors.append("sizing.quantity must be a positive number")
    else:
        errors.append("sizing.type must be notional | portfolio_pct | shares")


def _validate_expr(expr, errors: list[str], path: str) -> None:
    if not isinstance(expr, dict):
        errors.append(f"{path}: expression must be an object")
        return
    if "all" in expr or "any" in expr:
        key = "all" if "all" in expr else "any"
        children = expr[key]
        if not isinstance(children, list) or not children:
            errors.append(f"{path}.{key}: must be a non-empty array")
            return
        for i, child in enumerate(children):
            _validate_expr(child, errors, path=f"{path}.{key}[{i}]")
        return
    op = expr.get("op")
    if op not in VALID_OPS:
        errors.append(f"{path}: unknown op {op!r}")
        return
    for side in ("left", "right"):
        if side not in expr:
            errors.append(f"{path}: missing {side!r}")
        else:
            _validate_operand(expr[side], errors, path=f"{path}.{side}")


def _validate_operand(op, errors: list[str], path: str) -> None:
    if not isinstance(op, dict):
        errors.append(f"{path}: operand must be an object")
        return
    fn = op.get("fn")
    if fn == "close":
        if not _is_symbol(op.get("symbol")):
            errors.append(f"{path}: close needs a symbol")
    elif fn == "pct_change":
        if not _is_symbol(op.get("symbol")):
            errors.append(f"{path}: pct_change needs a symbol")
        if not _is_window(op.get("days")):
            errors.append(f"{path}: pct_change.days must be an int in [1, {_MAX_LOOKBACK}]")
        lag = op.get("lag")
        if lag is not None and (not isinstance(lag, int) or not (0 <= lag <= 60)):
            errors.append(f"{path}: pct_change.lag must be an int in [0, 60]")
    elif fn == "moving_average":
        if not _is_symbol(op.get("symbol")):
            errors.append(f"{path}: moving_average needs a symbol")
        if not _is_window(op.get("window")):
            errors.append(f"{path}: moving_average.window must be an int in [1, {_MAX_LOOKBACK}]")
    elif fn == "macro":
        series_id = op.get("series_id")
        if not isinstance(series_id, str) or not (0 < len(series_id) <= 40):
            errors.append(f"{path}: macro needs a series_id")
        if op.get("transform", "level") not in VALID_MACRO_TRANSFORMS:
            errors.append(f"{path}: macro.transform must be level | yoy_growth")
    elif fn == "spread":
        for side in ("left", "right"):
            if side not in op:
                errors.append(f"{path}: spread missing {side!r}")
            else:
                _validate_operand(op[side], errors, path=f"{path}.{side}")
    elif fn == "const":
        if not _is_number(op.get("value")):
            errors.append(f"{path}: const.value must be a number")
    elif fn == "scale":
        if "operand" not in op:
            errors.append(f"{path}: scale missing 'operand'")
        else:
            _validate_operand(op["operand"], errors, path=f"{path}.operand")
        factor = op.get("factor")
        if not _is_number(factor) or factor <= 0:
            errors.append(f"{path}: scale.factor must be a positive number")
    elif fn == "realized_vol":
        if not _is_symbol(op.get("symbol")):
            errors.append(f"{path}: realized_vol needs a symbol")
        if not _is_window(op.get("window")) or op["window"] < 2:
            errors.append(f"{path}: realized_vol.window must be an int in [2, {_MAX_LOOKBACK}]")
    elif fn == "zscore":
        if "operand" not in op:
            errors.append(f"{path}: zscore missing 'operand'")
        else:
            _validate_operand(op["operand"], errors, path=f"{path}.operand")
        if not _is_window(op.get("window")) or op["window"] < 2:
            errors.append(f"{path}: zscore.window must be an int in [2, {_MAX_LOOKBACK}]")
    elif fn == "change":
        if "operand" not in op:
            errors.append(f"{path}: change missing 'operand'")
        else:
            _validate_operand(op["operand"], errors, path=f"{path}.operand")
        if not _is_window(op.get("days")):
            errors.append(f"{path}: change.days must be an int in [1, {_MAX_LOOKBACK}]")
    else:
        errors.append(f"{path}: unknown fn {fn!r}")


def _is_symbol(v) -> bool:
    return isinstance(v, str) and 0 < len(v) <= 12


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_pos_number(v) -> bool:
    return _is_number(v) and v > 0


def _is_window(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= _MAX_LOOKBACK


# ── v1 Introspection ───────────────────────────────────────────────────────────

def collect_symbols(spec: dict) -> set[str]:
    """Every ticker referenced by the condition tree or the action."""
    symbols: set[str] = set()

    def walk(node):
        if not isinstance(node, dict):
            return
        if (
            _is_symbol(node.get("symbol"))
            and node.get("fn") in ("close", "pct_change", "moving_average", "realized_vol")
            and node["symbol"] != SELF
        ):
            symbols.add(node["symbol"])
        for value in node.values():
            if isinstance(value, dict):
                walk(value)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

    walk(spec.get("when", {}))
    action_symbol = (spec.get("action") or {}).get("symbol")
    if _is_symbol(action_symbol):
        symbols.add(action_symbol)
    return symbols


def collect_macro_refs(spec: dict) -> set[tuple[str, str]]:
    """Every (series_id, transform) macro reference in the condition tree."""
    refs: set[tuple[str, str]] = set()

    def walk(node):
        if not isinstance(node, dict):
            return
        if node.get("fn") == "macro" and isinstance(node.get("series_id"), str):
            refs.add((node["series_id"], node.get("transform", "level")))
        for value in node.values():
            if isinstance(value, dict):
                walk(value)
            elif isinstance(value, list):
                for item in value:
                    walk(item)

    walk(spec.get("when", {}))
    return refs


def operand_reach(op) -> int:
    """Bars of history one operand needs beyond bar t itself. Nested operands
    compound (zscore of an MA reaches window_z + window_ma), so this is a
    recursive sum along each branch, not a flat max."""
    if not isinstance(op, dict):
        return 0
    fn = op.get("fn")
    if fn == "pct_change" and _is_window(op.get("days")):
        return op["days"] + (op.get("lag") or 0)
    if fn == "moving_average" and _is_window(op.get("window")):
        return op["window"]  # strictly window-1 bars back; keep v1's 1-bar slack
    if fn == "realized_vol" and _is_window(op.get("window")):
        return op["window"]  # N returns need N+1 closes
    if fn == "spread":
        return max(operand_reach(op.get("left")), operand_reach(op.get("right")))
    if fn == "scale":
        return operand_reach(op.get("operand"))
    if fn == "zscore" and _is_window(op.get("window")):
        return (op["window"] - 1) + operand_reach(op.get("operand"))
    if fn == "change" and _is_window(op.get("days")):
        return op["days"] + operand_reach(op.get("operand"))
    return 0


def expr_reach(expr) -> int:
    """Deepest operand reach anywhere in a condition tree."""
    if not isinstance(expr, dict):
        return 0
    if "all" in expr or "any" in expr:
        children = expr.get("all", expr.get("any")) or []
        return max((expr_reach(c) for c in children), default=0)
    return max(operand_reach(expr.get("left")), operand_reach(expr.get("right")))


def required_lookback(spec: dict) -> int:
    """Max bars of history needed to evaluate at t AND t-1 (edge trigger)."""
    # +1 bar for bar t itself, +1 more for the t-1 evaluation
    return expr_reach(spec.get("when", {})) + 2


# ── v2 constants ───────────────────────────────────────────────────────────────

VALID_CADENCES = {"daily", "weekly", "monthly", "month_end"}
VALID_WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4}
VALID_EXIT_TYPES = {
    "condition", "stop_loss", "take_profit", "trailing_stop",
    "time", "leaves_universe", "any",
}
VALID_UNIVERSE_TYPES = {"ticker", "list", "screener", "index"}
# Index universes: members on each date come from Nereus.
# Approximate size decides whether a rank is required.
INDEX_LABELS = {
    "SP500": "S&P 500",
    "NDX": "Nasdaq-100",
    "MID400": "S&P MidCap 400",
    "SML600": "S&P SmallCap 600",
    "DJIA": "Dow Jones Industrial Average",
    "R1000": "Russell 1000",
}
_INDEX_SIZE = {"SP500": 503, "NDX": 101, "MID400": 400, "SML600": 600, "DJIA": 30, "R1000": 1020}
_MAX_UNIVERSE = 50        # names a strategy can hold: rank.n, an unranked pool
_MAX_RANKED_POOL = 500    # names a rank chooses from — an index
_MAX_HOLD_DAYS = 500

DEFAULT_SCREENER_EXIT_BUFFER = 5


# ── v2 Validation ──────────────────────────────────────────────────────────────

def validate_spec_v2(spec) -> list[str]:
    """Structural validation of a v2 lifecycle spec. Empty list = valid."""
    errors: list[str] = []
    if not isinstance(spec, dict):
        return ["spec must be an object"]
    if spec.get("version") != 2:
        errors.append("version must be 2")
    if spec.get("timeframe") != "daily":
        errors.append("timeframe must be 'daily'")

    _validate_trigger(spec.get("trigger"), errors)
    universe = spec.get("universe")
    _validate_universe(universe, errors)

    gate = spec.get("gate")
    if gate is not None:
        _validate_expr(gate, errors, path="gate")
        if _expr_uses_self(gate):
            errors.append("gate: $SELF is not allowed (gate has no candidate; "
                          "it is evaluated once per pass)")

    if "entry" not in spec:
        errors.append("missing 'entry'")
    else:
        _validate_expr(spec["entry"], errors, path="entry")

    exit_spec = spec.get("exit")
    if exit_spec is not None:
        _validate_exit(exit_spec, errors, path="exit", universe=universe)

    action = spec.get("action")
    if not isinstance(action, dict):
        errors.append("missing 'action'")
    else:
        side = action.get("side")
        if side not in VALID_SIDES:
            errors.append("action.side must be 'buy' or 'sell'")
        if action.get("order_type", "Market") != "Market":
            errors.append("action.order_type must be 'Market'")
        if action.get("time_in_force", "Day") != "Day":
            errors.append("action.time_in_force must be 'Day'")
    _validate_sizing(spec.get("sizing"), errors)
    return errors


def _validate_trigger(trigger, errors: list[str]) -> None:
    if not isinstance(trigger, dict):
        errors.append("missing 'trigger'")
        return
    ttype = trigger.get("type")
    if ttype == "on_signal":
        return
    if ttype != "schedule":
        errors.append("trigger.type must be 'on_signal' or 'schedule'")
        return
    cadence = trigger.get("cadence")
    if cadence not in VALID_CADENCES:
        errors.append(f"trigger.cadence must be one of {sorted(VALID_CADENCES)}")
        return
    if cadence == "weekly" and trigger.get("day", "mon") not in VALID_WEEKDAYS:
        errors.append("trigger.day must be mon|tue|wed|thu|fri for weekly cadence")
    if cadence == "monthly" and trigger.get("day", "first_trading_day") != "first_trading_day":
        errors.append("trigger.day must be 'first_trading_day' for monthly cadence")


def _validate_universe(universe, errors: list[str]) -> None:
    if not isinstance(universe, dict):
        errors.append("missing 'universe'")
        return
    utype = universe.get("type")
    if utype == "ticker":
        if not _is_symbol(universe.get("symbol")) or universe.get("symbol") == SELF:
            errors.append("universe.symbol must be a concrete ticker")
    elif utype == "list":
        symbols = universe.get("symbols")
        max_pool = _max_pool(universe)
        if (
            not isinstance(symbols, list)
            or not symbols
            or len(symbols) > max_pool
            or not all(_is_symbol(s) and s != SELF for s in symbols)
        ):
            errors.append(f"universe.symbols must be 1–{max_pool} concrete tickers")
        _validate_rank_and_buffer(universe, errors)
    elif utype == "screener":
        filters = universe.get("filters")
        if not isinstance(filters, dict) or not filters:
            errors.append("universe.filters must be a non-empty screener filter object")
        limit = (filters or {}).get("limit")
        max_pool = _max_pool(universe)
        if not isinstance(limit, int) or not (1 <= limit <= max_pool):
            errors.append(f"universe.filters.limit must be an int in [1, {max_pool}]"
                          + ("" if universe.get("rank") else " without a rank"))
        if isinstance(filters, dict):
            logger.debug("strategy_engine: validating screener filters: %r", filters)
            cap_tier = filters.get("cap_tier")
            if cap_tier is not None:
                if not isinstance(cap_tier, str) or cap_tier not in _VALID_CAP_TIERS:
                    err = (
                        f"universe.filters.cap_tier must be a string in "
                        f"{sorted(_VALID_CAP_TIERS)}, got {cap_tier!r} (type={type(cap_tier).__name__})"
                    )
                    logger.warning("strategy_engine: screener filter error: %s", err)
                    errors.append(err)
            sort_by = filters.get("sort_by")
            if sort_by is not None:
                if not isinstance(sort_by, str) or sort_by not in _VALID_SORT_BY:
                    err = (
                        f"universe.filters.sort_by must be a string in "
                        f"{sorted(_VALID_SORT_BY)}, got {sort_by!r} (type={type(sort_by).__name__})"
                    )
                    logger.warning("strategy_engine: screener filter error: %s", err)
                    errors.append(err)
            sort_order = filters.get("sort_order")
            if sort_order is not None:
                if not isinstance(sort_order, str) or sort_order not in _VALID_SORT_ORDER:
                    err = (
                        f"universe.filters.sort_order must be 'asc' or 'desc', "
                        f"got {sort_order!r} (type={type(sort_order).__name__})"
                    )
                    logger.warning("strategy_engine: screener filter error: %s", err)
                    errors.append(err)
            profitability = filters.get("profitability")
            if profitability is not None:
                if not isinstance(profitability, str) or profitability not in _VALID_PROFITABILITY:
                    err = (
                        f"universe.filters.profitability must be 'profitable' or 'fcf_positive', "
                        f"got {profitability!r} (type={type(profitability).__name__})"
                    )
                    logger.warning("strategy_engine: screener filter error: %s", err)
                    errors.append(err)
        _validate_rank_and_buffer(universe, errors)
    elif utype == "index":
        index = universe.get("index")
        if index not in INDEX_LABELS:
            errors.append(f"universe.index must be one of {sorted(INDEX_LABELS)}")
        elif _INDEX_SIZE[index] > _MAX_UNIVERSE and not universe.get("rank"):
            errors.append(f"universe.rank is required for {index}: a strategy holds at most "
                          f"{_MAX_UNIVERSE} names")
        _validate_rank_and_buffer(universe, errors)
    else:
        errors.append("universe.type must be ticker | list | screener | index")


def _max_pool(universe: dict) -> int:
    """A ranked pool can be index-sized: the rank picks at most rank.n to
    hold. Without a rank every member can be held."""
    return _MAX_RANKED_POOL if universe.get("rank") else _MAX_UNIVERSE


def _validate_rank_and_buffer(universe: dict, errors: list[str]) -> None:
    """rank and exit_buffer of a list or screener universe."""
    rank = universe.get("rank")
    if rank is not None:
        by = rank.get("by") if isinstance(rank, dict) else None
        if not isinstance(by, dict) or by.get("fn") != "pct_change" or not _is_window(by.get("days")):
            errors.append("universe.rank.by must be {fn: 'pct_change', days: N}")
        elif by.get("lag") is not None:
            lag = by.get("lag")
            if not isinstance(lag, int) or not (0 <= lag <= 60):
                errors.append("universe.rank.by.lag must be an int in [0, 60]")
        if isinstance(rank, dict):
            if rank.get("take", "top") not in ("top", "bottom"):
                errors.append("universe.rank.take must be 'top' or 'bottom'")
            n = rank.get("n")
            if not isinstance(n, int) or not (1 <= n <= _MAX_UNIVERSE):
                errors.append(f"universe.rank.n must be an int in [1, {_MAX_UNIVERSE}]")
    buffer = universe.get("exit_buffer")
    if buffer is not None and (not isinstance(buffer, int) or not (0 <= buffer <= _MAX_UNIVERSE)):
        errors.append(f"universe.exit_buffer must be an int in [0, {_MAX_UNIVERSE}]")


def _validate_exit(exit_spec, errors: list[str], path: str, universe) -> None:
    if not isinstance(exit_spec, dict):
        errors.append(f"{path}: exit must be an object")
        return
    etype = exit_spec.get("type")
    if etype not in VALID_EXIT_TYPES:
        errors.append(f"{path}: unknown exit type {etype!r}")
        return
    if etype == "condition":
        if "when" not in exit_spec:
            errors.append(f"{path}: condition exit missing 'when'")
        else:
            _validate_expr(exit_spec["when"], errors, path=f"{path}.when")
    elif etype in ("stop_loss", "take_profit", "trailing_stop"):
        pct = exit_spec.get("pct")
        if not _is_pos_number(pct) or pct >= 100:
            errors.append(f"{path}: {etype}.pct must be in (0, 100)")
    elif etype == "time":
        days = exit_spec.get("hold_days")
        if not isinstance(days, int) or not (1 <= days <= _MAX_HOLD_DAYS):
            errors.append(f"{path}: time.hold_days must be an int in [1, {_MAX_HOLD_DAYS}]")
    elif etype == "leaves_universe":
        if not isinstance(universe, dict) or universe.get("type") not in ("screener", "list", "index"):
            errors.append(f"{path}: leaves_universe requires a screener, list or index universe")
    elif etype == "any":
        of = exit_spec.get("of")
        if not isinstance(of, list) or not of:
            errors.append(f"{path}: any.of must be a non-empty array")
            return
        for i, child in enumerate(of):
            if isinstance(child, dict) and child.get("type") == "any":
                errors.append(f"{path}.of[{i}]: nested 'any' exits are not allowed")
            else:
                _validate_exit(child, errors, path=f"{path}.of[{i}]", universe=universe)


def _expr_uses_self(node) -> bool:
    if isinstance(node, dict):
        if node.get("symbol") == SELF:
            return True
        return any(_expr_uses_self(v) for v in node.values())
    if isinstance(node, list):
        return any(_expr_uses_self(v) for v in node)
    return False


# ── v2 utilities ───────────────────────────────────────────────────────────────

def exit_buffer_for(universe: dict) -> int:
    """The ONE exit-buffer rule for the live pass and the strategy test: the
    spec's value, else 5 for a screener (boundary churn on a wide ranked
    pool) and 0 for a list — a buffer wider than a short list means a held
    name can never leave it."""
    buffer = universe.get("exit_buffer")
    if buffer is not None:
        return int(buffer)
    return DEFAULT_SCREENER_EXIT_BUFFER if universe.get("type") in ("screener", "index") else 0


# ── v2 introspection ───────────────────────────────────────────────────────────

def collect_symbols_v2(spec: dict) -> set[str]:
    """Concrete tickers a v2 spec references before universe resolution:
    static universe members plus concrete symbols inside gate/entry/exit.
    Screener members are runtime-resolved and NOT included here."""
    symbols: set[str] = set()
    universe = spec.get("universe") or {}
    if universe.get("type") == "ticker":
        symbols.add(universe["symbol"])
    elif universe.get("type") == "list":
        symbols.update(universe.get("symbols") or [])
    for expr in _spec_exprs(spec):
        symbols |= collect_symbols({"when": expr, "action": {}})
    return symbols


def collect_macro_refs_v2(spec: dict) -> set[tuple[str, str]]:
    refs: set[tuple[str, str]] = set()
    for expr in _spec_exprs(spec):
        refs |= collect_macro_refs({"when": expr})
    return refs


def _spec_exprs(spec: dict):
    """Every condition tree in a v2 spec (gate, entry, condition exits)."""
    if spec.get("gate"):
        yield spec["gate"]
    if spec.get("entry"):
        yield spec["entry"]

    def exit_exprs(exit_spec):
        if not isinstance(exit_spec, dict):
            return
        if exit_spec.get("type") == "condition" and "when" in exit_spec:
            yield exit_spec["when"]
        elif exit_spec.get("type") == "any":
            for child in exit_spec.get("of") or []:
                yield from exit_exprs(child)

    yield from exit_exprs(spec.get("exit"))


def required_lookback_v2(spec: dict) -> int:
    """Bars needed to evaluate every expr at t and t-1. Trailing stops
    additionally need bars back to each entry — the caller extends the fetch
    window by bars-held per open position."""
    reach = max((expr_reach(e) for e in _spec_exprs(spec)), default=0)
    rank = (spec.get("universe") or {}).get("rank")
    if isinstance(rank, dict) and isinstance(rank.get("by"), dict):
        reach = max(reach, operand_reach(rank["by"]))
    return reach + 2
