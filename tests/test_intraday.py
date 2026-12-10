from strategy_engine.intraday import validate_intraday_spec, KNOWN_FNS

_MINIMAL_INTRADAY = {
    "timeframe": "intraday",
    "bar_interval": "1-MINUTE",
    "universe": {"type": "ticker", "symbol": "AAPL"},
    "entry": {
        "window": {"start": "09:30", "end": "15:30"},
        "one_per_session": True,
        "condition": {"fn": "gt", "left": {"fn": "bar_close"}, "right": {"fn": "vwap"}},
    },
    "exit": {"type": "eod", "time": "15:45"},
    "sizing": {"type": "shares", "quantity": 100},
    "direction": "long",
}


def test_validate_intraday_spec_valid():
    assert validate_intraday_spec(_MINIMAL_INTRADAY) == []


def test_validate_intraday_spec_wrong_timeframe():
    s = {**_MINIMAL_INTRADAY, "timeframe": "daily"}
    assert any("timeframe" in e for e in validate_intraday_spec(s))


def test_validate_intraday_spec_missing_key():
    for key in ("universe", "entry", "exit", "sizing"):
        s = {k: v for k, v in _MINIMAL_INTRADAY.items() if k != key}
        errors = validate_intraday_spec(s)
        assert any(key in e for e in errors), f"expected error for missing {key!r}"


def test_validate_intraday_spec_unknown_fn():
    s = {
        **_MINIMAL_INTRADAY,
        "entry": {
            **_MINIMAL_INTRADAY["entry"],
            "condition": {"fn": "magic_fn"},
        },
    }
    errors = validate_intraday_spec(s)
    assert any("magic_fn" in e for e in errors)


def test_known_fns_contains_expected():
    for fn in ("bar_close", "vwap", "const", "gt", "pct_diff", "rolling_vwap"):
        assert fn in KNOWN_FNS
