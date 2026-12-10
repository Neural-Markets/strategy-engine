# nm-strategy-spec

Neural Markets strategy spec grammar, validators, and introspection helpers.

Shared between `firehose2` (spec compiler + backtest engine) and the
trade-execution microservice (live nautilusTrader node).

## Install (pin to a tag)

```
nm-strategy-spec @ git+https://github.com/<ORG>/nm-strategy-spec.git@v0.1.0
```

## Usage

```python
from strategy_engine import validate_spec, validate_spec_v2, validate_intraday_spec

errors = validate_spec(spec)           # v1 daily
errors = validate_spec_v2(spec)        # v2 lifecycle
errors = validate_intraday_spec(spec)  # intraday
```

Full grammar is documented in `strategy_engine/daily.py` and `strategy_engine/intraday.py`.
