from strategy_engine.daily import (
    validate_spec,
    validate_expr,
    macro_key,
    collect_symbols,
    collect_macro_refs,
    required_lookback,
    validate_spec_v2,
    collect_symbols_v2,
    required_lookback_v2,
    exit_buffer_for,
    INDEX_LABELS,
    VALID_OPS,
    VALID_SIDES,
    SELF,
)

# ── macro_key ──────────────────────────────────────────────────────────────────


def test_macro_key():
    assert macro_key("DGS10", "level") == "macro:DGS10:level"
    assert macro_key("CPIAUCSL", "yoy_growth") == "macro:CPIAUCSL:yoy_growth"


# ── v1 validate_spec ───────────────────────────────────────────────────────────

_MINIMAL_SPEC = {
    "version": 1,
    "timeframe": "daily",
    "when": {
        "op": "crosses_above",
        "left": {"fn": "close", "symbol": "AAPL"},
        "right": {"fn": "const", "value": 150.0},
    },
    "action": {
        "side": "buy",
        "symbol": "AAPL",
        "sizing": {"type": "notional", "amount_usd": 5000},
        "order_type": "Market",
        "time_in_force": "Day",
    },
}


def test_validate_spec_valid():
    assert validate_spec(_MINIMAL_SPEC) == []


def test_validate_spec_missing_version():
    s = {**_MINIMAL_SPEC, "version": 2}
    assert "version must be 1" in validate_spec(s)


def test_validate_spec_missing_when():
    s = {k: v for k, v in _MINIMAL_SPEC.items() if k != "when"}
    assert any("when" in e for e in validate_spec(s))


def test_validate_spec_bad_side():
    s = {**_MINIMAL_SPEC, "action": {**_MINIMAL_SPEC["action"], "side": "short"}}
    assert any("side" in e for e in validate_spec(s))


def test_validate_spec_bad_sizing_type():
    s = {
        **_MINIMAL_SPEC,
        "action": {**_MINIMAL_SPEC["action"], "sizing": {"type": "magic"}},
    }
    assert any("sizing" in e for e in validate_spec(s))


def test_validate_spec_notional_negative():
    s = {
        **_MINIMAL_SPEC,
        "action": {
            **_MINIMAL_SPEC["action"],
            "sizing": {"type": "notional", "amount_usd": -100},
        },
    }
    assert any("amount_usd" in e for e in validate_spec(s))


def test_validate_spec_portfolio_pct_over_100():
    s = {
        **_MINIMAL_SPEC,
        "action": {
            **_MINIMAL_SPEC["action"],
            "sizing": {"type": "portfolio_pct", "pct": 101},
        },
    }
    assert any("pct" in e for e in validate_spec(s))


def test_validate_spec_unknown_op():
    s = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "not_a_thing",
            "left": {"fn": "const", "value": 1},
            "right": {"fn": "const", "value": 2},
        },
    }
    assert any("op" in e for e in validate_spec(s))


def test_validate_spec_unknown_fn():
    s = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "gt",
            "left": {"fn": "magic_fn", "symbol": "AAPL"},
            "right": {"fn": "const", "value": 1},
        },
    }
    assert any("magic_fn" in e for e in validate_spec(s))


def test_validate_spec_macro_operand():
    spec = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "crosses_below",
            "left": {"fn": "macro", "series_id": "DGS10", "transform": "level"},
            "right": {"fn": "const", "value": 4.0},
        },
    }
    assert validate_spec(spec) == []


def test_validate_spec_macro_bad_transform():
    spec = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "gt",
            "left": {"fn": "macro", "series_id": "DGS10", "transform": "bad"},
            "right": {"fn": "const", "value": 1},
        },
    }
    assert any("transform" in e for e in validate_spec(spec))


def test_validate_spec_nested_all_any():
    spec = {
        **_MINIMAL_SPEC,
        "when": {
            "all": [
                {
                    "op": "gt",
                    "left": {"fn": "close", "symbol": "AAPL"},
                    "right": {"fn": "const", "value": 100},
                },
                {
                    "any": [
                        {
                            "op": "gt",
                            "left": {"fn": "close", "symbol": "MSFT"},
                            "right": {"fn": "const", "value": 200},
                        },
                        {
                            "op": "lt",
                            "left": {"fn": "close", "symbol": "GOOG"},
                            "right": {"fn": "const", "value": 300},
                        },
                    ]
                },
            ]
        },
    }
    assert validate_spec(spec) == []


def test_validate_spec_window_too_large():
    spec = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "gt",
            "left": {"fn": "moving_average", "symbol": "AAPL", "window": 9999},
            "right": {"fn": "const", "value": 1},
        },
    }
    assert any("window" in e for e in validate_spec(spec))


def test_validate_expr_bare():
    expr = {
        "op": "gt",
        "left": {"fn": "const", "value": 1},
        "right": {"fn": "const", "value": 2},
    }
    assert validate_expr(expr) == []


def test_validate_expr_bad_op():
    expr = {
        "op": "BAD",
        "left": {"fn": "const", "value": 1},
        "right": {"fn": "const", "value": 2},
    }
    assert validate_expr(expr) != []


# ── v1 introspection ───────────────────────────────────────────────────────────


def test_collect_symbols():
    assert "AAPL" in collect_symbols(_MINIMAL_SPEC)


def test_collect_symbols_multi():
    spec = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "gt",
            "left": {"fn": "pct_change", "symbol": "AAPL", "days": 5},
            "right": {"fn": "pct_change", "symbol": "MSFT", "days": 5},
        },
    }
    assert collect_symbols(spec) == {"AAPL", "MSFT"}


def test_collect_symbols_excludes_self():
    spec = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "gt",
            "left": {"fn": "close", "symbol": SELF},
            "right": {"fn": "const", "value": 1},
        },
    }
    assert SELF not in collect_symbols(spec)


def test_collect_macro_refs():
    spec = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "crosses_below",
            "left": {"fn": "macro", "series_id": "DGS10", "transform": "level"},
            "right": {"fn": "const", "value": 4.0},
        },
    }
    assert ("DGS10", "level") in collect_macro_refs(spec)


def test_required_lookback_const():
    spec = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "gt",
            "left": {"fn": "const", "value": 1},
            "right": {"fn": "const", "value": 2},
        },
    }
    assert required_lookback(spec) == 2


def test_required_lookback_moving_average():
    spec = {
        **_MINIMAL_SPEC,
        "when": {
            "op": "crosses_above",
            "left": {"fn": "moving_average", "symbol": "AAPL", "window": 50},
            "right": {"fn": "const", "value": 100},
        },
    }
    assert required_lookback(spec) == 52  # 50 + 2


# ── v2 validate_spec_v2 ────────────────────────────────────────────────────────

_V2_TICKER_SPEC = {
    "version": 2,
    "timeframe": "daily",
    "trigger": {"type": "on_signal"},
    "universe": {"type": "ticker", "symbol": "AAPL"},
    "entry": {
        "op": "crosses_above",
        "left": {"fn": "close", "symbol": "AAPL"},
        "right": {"fn": "moving_average", "symbol": "AAPL", "window": 50},
    },
    "exit": {"type": "stop_loss", "pct": 5.0},
    "action": {"side": "buy", "order_type": "Market", "time_in_force": "Day"},
    "sizing": {"type": "portfolio_pct", "pct": 10},
}


def test_validate_spec_v2_valid():
    assert validate_spec_v2(_V2_TICKER_SPEC) == []


def test_validate_spec_v2_missing_trigger():
    s = {k: v for k, v in _V2_TICKER_SPEC.items() if k != "trigger"}
    assert any("trigger" in e for e in validate_spec_v2(s))


def test_validate_spec_v2_schedule_weekly():
    spec = {
        **_V2_TICKER_SPEC,
        "trigger": {"type": "schedule", "cadence": "weekly", "day": "mon"},
    }
    assert validate_spec_v2(spec) == []


def test_validate_spec_v2_schedule_bad_day():
    spec = {
        **_V2_TICKER_SPEC,
        "trigger": {"type": "schedule", "cadence": "weekly", "day": "saturday"},
    }
    assert any("day" in e for e in validate_spec_v2(spec))


def test_validate_spec_v2_screener_universe():
    spec = {
        **_V2_TICKER_SPEC,
        "universe": {
            "type": "screener",
            "filters": {"sort_by": "market_cap", "sort_order": "desc", "limit": 20},
            "rank": {"by": {"fn": "pct_change", "days": 20}, "take": "top", "n": 5},
        },
    }
    assert validate_spec_v2(spec) == []


def test_validate_spec_v2_index_no_rank_error():
    # SP500 has 503 members > _MAX_UNIVERSE=50, so rank is required
    spec = {**_V2_TICKER_SPEC, "universe": {"type": "index", "index": "SP500"}}
    assert any("rank" in e for e in validate_spec_v2(spec))


def test_validate_spec_v2_index_djia_no_rank_ok():
    # DJIA has 30 members <= _MAX_UNIVERSE=50, rank not required
    spec = {**_V2_TICKER_SPEC, "universe": {"type": "index", "index": "DJIA"}}
    assert validate_spec_v2(spec) == []


def test_validate_spec_v2_exit_any():
    spec = {
        **_V2_TICKER_SPEC,
        "exit": {
            "type": "any",
            "of": [
                {"type": "stop_loss", "pct": 5},
                {"type": "take_profit", "pct": 15},
            ],
        },
    }
    assert validate_spec_v2(spec) == []


def test_validate_spec_v2_nested_any_exit_rejected():
    spec = {
        **_V2_TICKER_SPEC,
        "exit": {
            "type": "any",
            "of": [
                {"type": "any", "of": [{"type": "stop_loss", "pct": 5}]},
            ],
        },
    }
    assert any("nested" in e for e in validate_spec_v2(spec))


def test_validate_spec_v2_gate_with_self_rejected():
    spec = {
        **_V2_TICKER_SPEC,
        "gate": {
            "op": "gt",
            "left": {"fn": "close", "symbol": "$SELF"},
            "right": {"fn": "const", "value": 100},
        },
    }
    assert any("$SELF" in e for e in validate_spec_v2(spec))


def test_exit_buffer_for_screener():
    assert exit_buffer_for({"type": "screener", "filters": {}}) == 5


def test_exit_buffer_for_list():
    assert exit_buffer_for({"type": "list", "symbols": ["AAPL", "MSFT"]}) == 0


def test_exit_buffer_for_explicit():
    assert exit_buffer_for({"type": "screener", "filters": {}, "exit_buffer": 10}) == 10


def test_collect_symbols_v2():
    assert "AAPL" in collect_symbols_v2(_V2_TICKER_SPEC)


def test_required_lookback_v2():
    # MA(50) in entry → reach=50; +2 for edge
    assert required_lookback_v2(_V2_TICKER_SPEC) == 52
