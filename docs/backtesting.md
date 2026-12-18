# Backtests and parameter sweeps

Start with an authenticated session; every example below uses `session`:

```python
from qtsurfer_sdk import auth

session = auth()  # reads QTSURFER_APIKEY
```

The Python SDK exposes explicit stages so applications can persist job ids and own polling. `prepare`
requires `exchange_id`, `from_`, and `to`; set either `instrument` or `dataset_id` (optionally pin
`dataset_version_id`). `type_` defaults to `ticker`; `cadence` is optional.

Managed `ticker`, `funding`, and `kline` preparations accept the same fifteen labels:
`1s`, `5s`, `1m`, `3m`, `5m`, `15m`, `30m`, `1h`, `2h`, `4h`, `8h`, `12h`, `1d`,
`1w`, `1q`. The account plan determines which cadences are available and its default; omission
uses that default. A cadence outside the plan returns `402` (`PlanRequiredError`, non-retryable)
with an optional upgrade URL. `prepare()` returns `PrepareAccepted`, whose `cadence` is the value
actually selected. Kline cadence selects bar width once at preparation.
Dataset preparation defaults to its version's cadence and accepts an exact multiple
of that cadence; `rt` data can be resampled to any fixed cadence.
For `exchange_id="user"`, `type_="kline"` requires the selected ready dataset version to have
`type_ == "klines"`; `type_="ticker"` accepts either ticker or candle data. The type is inferred
from ingested rows, so a candle CSV upload is a `klines` dataset once its version is ready.

```python
compiled = session.compile_strategy(source)
prepared = session.prepare(
    exchange_id="binance", type_="ticker", instrument="BTC/USDT", from_=from_, to=to
)
execution = session.execute(
    exchange_id="binance",
    type_="ticker",
    prepare_job_id=prepared.job_id,
    strategy_id=compiled.strategy_id,
)
response = session.get_backtest_result(
    exchange_id="binance", type_="ticker", job_id=execution.job_id
)
```

`get_prepare_status(exchange_id, type_, job_id)` reads preparation state. `execute(exchange_id,
type_, prepare_job_id, strategy_id, store_signals=False)` submits execution; request signal storage
only when needed because it consumes account quota. `get_backtest_result(...)` returns a raw
`httpx.Response`: inspect `status_code` (`202` still running, `200` terminal) before parsing JSON.
`cancel_backtest(exchange_id, type_, job_id)` requests cancellation.
If `execute()` raises `QTSError` with status `409`, the compiled strategy is incompatible with the
current platform. Re-register its source with `compile_strategy()` and resubmit with the returned
strategy id; see [strategy compatibility](strategy.md).

```python
status = session.get_prepare_status(exchange_id="binance", type_="ticker", job_id=prepared.job_id)
execution = session.execute(
    exchange_id="binance",
    type_="ticker",
    prepare_job_id=prepared.job_id,
    strategy_id=compiled.strategy_id,
    store_signals=False,
)
response = session.get_backtest_result(
    exchange_id="binance",
    type_="ticker",
    job_id=execution.job_id,
)
if response.status_code == 202:
    session.cancel_backtest(exchange_id="binance", type_="ticker", job_id=execution.job_id)
```

## Equity curves and sweeps

`sweep(...)` takes the prepared `request_id`, strategy id, and parameter axes. Defaults are grid
sampling, Sharpe objective, no stored signals, and no walk-forward folds. `samples` and `seed` apply
to samplers that use them; `walk_forward` selects fold-based validation.

```python
sweep = session.sweep(
    exchange_id="binance",
    type_="ticker",
    request_id=prepared.job_id,
    strategy_id=compiled.strategy_id,
    params={"ema.fast": {"values": [9, 12]}, "ema.slow": {"values": [21, 26]}},
)
result = session.get_sweep_result(
    exchange_id="binance",
    type_="ticker",
    request_id=prepared.job_id,
    sweep_id=sweep.sweep_id,
)
```

`get_sweep_sensitivity(...)` aggregates parameter marginals and heatmaps. `get_sweep_run_equity_curve`
reads one curve only if retained; unretained trials return `404`. `cancel_sweep(...)` requests stop.
An incompatible compiled strategy is rejected with `409` before a sweep is queued; re-register
the source and submit the new strategy id. See [strategy compatibility](strategy.md).

The shared API [equity-curve guide](https://www.qtsurfer.com/docs/developers/api/equity_curves) defines
transforms and metadata.

Walk-forward changes the operation into per-fold optimize-then-score validation. Its rows represent
folds rather than parameter-grid positions.


A strategy that detaches its source ends a backtest or sweep trial with the results read so far.
The result is `Completed`, and its processed point count can be below the planned size.
Detaching leaves orders and positions as they were. For entry sizing, the configured percentage
applies to the account's funds, capped by the available balance. Strategy code can override the
percentage for an individual entry.

## Simulate a late attachment

To model a live source that arrives later than the prepared data starts, pass `offset` as a
duration after the first data point or as an ISO date-time. An optional `attach_delay` adds to that
time. The server attaches on the first point at or after the resulting time and reports the
effective epoch millisecond in `attachedAt`. An attach outside the usable range fails.

```python
accepted = session.execute(
    exchange_id="binance",
    type_="ticker",
    prepare_job_id=prepare_job_id,
    strategy_id=strategy_id,
    offset="10m",
    attach_delay="5s",
)

sweep = session.sweep(
    exchange_id="binance",
    type_="ticker",
    request_id=prepare_job_id,
    strategy_id=strategy_id,
    params={"lookback": {"values": [10, 20]}},
    offsets=["5m", "10m"],
    attach_delay="5s",
)
```

A multi-offset sweep takes 2–16 distinct offsets of the same kind (all durations or all
date-times). It cannot be combined with a single `offset` or with walk-forward. Quotas count
`total_runs`, the product of `grid_size` and the number of offsets. The default `robust`
leaderboard ranks each vector at its worst offset and carries its rows in `by_offset`. Request
`order=natural` through the generated order enum for a flat leaderboard. Pass one of the sweep's
offsets to `get_sweep_result(..., offset=...)` or `get_sweep_sensitivity(..., offset=...)` to read
the selected offset alone.

## Execution and trade outcomes

Both `execute` and `sweep` accept a `SweepBaseConfig` with an `ExecutionEmulator`:

```python
from qtsurfer_sdk import ExecutionEmulator, SweepBaseConfig

base_config = SweepBaseConfig(emulator=ExecutionEmulator(kind="classic"))
```

The result reports the applied emulator configuration. Pool emulators default to the next bar's
close for backtests and sweeps. Job IDs also depend on the execution engine version. After an
engine upgrade the same input can produce a new job ID.

Backtest results and sweep rows include trade-outcome metrics such as profit factor, expectancy,
and recovery factor when defined. A sweep row's `refused_orders` describes refused simulated
orders. The backtest equivalent is the `strategy.orders-refused` notice.
