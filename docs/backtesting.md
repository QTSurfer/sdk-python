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

## Give the strategy notice data

Live, a notice can carry text the strategy reads in `onAttach`. A backtest or sweep takes the same
text from `attach_context`, a flat map of text to text with the limits of a notice's data: at most
32 entries, keys such as `risk.score` (lower case, parts separated by `.`, up to 64 characters), and
string values of 1 to 256 characters. Send a number as text. A key or value outside the limits
raises `QTSError` with status `400`. The default is `None`: the field is left out and the strategy
reads no data. `{}` is the same as leaving it out.

```python
accepted = session.execute(
    exchange_id="binance",
    type_="ticker",
    prepare_job_id=prepare_job_id,
    strategy_id=strategy_id,
    attach_context={"risk.score": "72"},
)

sweep = session.sweep(
    exchange_id="binance",
    type_="ticker",
    request_id=prepare_job_id,
    strategy_id=strategy_id,
    params={"maxRisk": {"values": [40, 60, 80]}},
    attach_context={"risk.score": "72"},
)
```

The map is part of the job or sweep: the same request with another map is another `job_id` or
`sweep_id`, and a request without it keeps the id it had. A sweep gives the same map to every run,
at every offset and in every walk-forward fold. The JSON of a backtest result echoes it as
`attachContext`, and a sweep result echoes it as `attach_context`. A sweep group does not take it yet.

## Sweep several datasets at once

`sweep_group(...)` runs one grid over several of your datasets and ranks every parameter vector
across all of them. Nothing is prepared first: each dataset runs over the whole span of its current
version, so there is no `exchange_id`, `request_id`, `from_` or `to`.

| Parameter | Default | Notes |
| --- | --- | --- |
| `type_` | required | `ticker` or `kline`. A `kline` group needs every dataset to hold `klines`; a `ticker` group takes either. |
| `strategy_id` | required | A compiled strategy id. |
| `params` | required | The grid, as for `sweep`. It is the same for every dataset. |
| `sampler` | `"grid"` | As for `sweep`. |
| `objective` | `"sharpe"` | As for `sweep`; it orders each dataset's own sweep, not the group leaderboard. |
| `samples` | `None` | Sent only when set, for samplers that use it. |
| `seed` | `None` | Omitted, the server picks a new seed, so the submit is a new group each time. |
| `collection_id` | `None` | Every dataset of the collection that you have not deleted. |
| `exclude_dataset_ids` | `None` | Datasets of the collection to leave out; only with `collection_id`. An id that is not in the collection is `400`. |
| `dataset_ids` | `None` | The datasets to run, at least two. |
| `base_config` | `None` | A `SweepBaseConfig` shared by every trial of every dataset. |
| `offset` | `None` | Attach every dataset late, as for `sweep`; omitted attaches on the first data point. |
| `attach_delay` | `None` | The server default is `0s`; it adds to `offset`. |

Name the datasets in exactly one of two ways, `collection_id` (optionally with
`exclude_dataset_ids`) or `dataset_ids`. Sending both, neither, or `exclude_dataset_ids` alone, a
group of fewer than two datasets, `offsets`, walk-forward or `attach_context` is `400`. A dataset
that cannot be run is never skipped silently: the `400` names every one and why, and nothing is
created.

The submit freezes the selection and returns an `ExecuteSweepGroupAccepted` with the `group_id`,
`queued`, `grid_size`, `total_runs`, the effective `seed`, and the `datasets` in ascending
`dataset_id` order. Each carries its version, span, and the `request_id` and `sweep_id` of its own
sweep. Repeating an identical submit returns the same `group_id` with `queued=False`; send back the
`seed` the first answer carried to repeat a group.

```python
import time

from qtsurfer_sdk import ExecuteSweepGroupResultStatus, GetSweepGroupResultRank

group = session.sweep_group(
    type_="ticker",
    strategy_id=strategy_id,
    params={"rsiPeriod": {"from": 7, "to": 28, "step": 1}},
    seed=487221,
    collection_id=collection_id,
    exclude_dataset_ids=[dataset_id_to_skip],
    offset="7m",
)

while True:
    result = session.get_sweep_group_result(
        type_="ticker", group_id=group.group_id, rank=GetSweepGroupResultRank.TOTAL
    )
    if result.status is not ExecuteSweepGroupResultStatus.RUNNING:
        break
    time.sleep(5)

# COMPLETED, PARTIAL (see result.failed) or CANCELLED
for vector in result.leaderboard:
    print(vector.rank, vector.params, vector.wins, vector.entries, vector.total_pnl_pct)
    for cell in vector.by_dataset:
        print("  ", cell.dataset_id, cell.entered, cell.pnl_pct)

# To stop a group that is still running:
session.cancel_sweep_group(type_="ticker", group_id=group.group_id)
```

`get_sweep_group_result(type_, group_id, rank=None)` takes `rank` as `winRate` (the server default
when omitted), `profitRatio` or `total`, as text or as `GetSweepGroupResultRank`. Any other text
raises `ValueError` before a request is sent. It is the only query option: the leaderboard is ranked by the group's own figures, not by
`objective`.

| `status` | Terminal | Meaning |
| --- | --- | --- |
| `RUNNING` | no | The sweep of at least one dataset has not ended. The leaderboard counts only the datasets that have finished, so its order can change. |
| `COMPLETED` | yes | Every dataset's sweep completed. |
| `PARTIAL` | yes | Every sweep has ended and at least one did not complete; `failed` names each dataset and its reason. |
| `CANCELLED` | yes | The group was cancelled. It reports this at once, even while runs already in flight finish. |

Poll until the status is no longer `RUNNING`; the SDK does not wait for you. `progress` counts
datasets and runs, and each entry of `datasets` has the `status` of its own sweep and, when it did
not complete, a `fail_reason`. `leaderboard_size` is the number of vectors with a result and
`truncated` is `True` when the leaderboard shows fewer. A group counts as one of your running
executions until a read shows it has ended or you cancel it, so read it through to the end.

`cancel_sweep_group(type_, group_id)` returns a typed `status` of `cancelling` and the `group_id`.
Cancelling is a request, not a stop: runs already in flight finish, datasets that had already
finished stay in the leaderboard, and the ones cut short add nothing. An unknown, expired or foreign
group is `404`.

Each leaderboard entry reports `rank`, `grid_ix`, `params`, `datasets` (those with a result for the
vector), `entries`, `wins`, `total_pnl_pct`, `aborted` and `by_dataset`. A dataset is an entry when
the vector closed at least one trade there and its run did not abort. Every `by_dataset` cell carries
`entered`, which is exactly that rule for one dataset, together with `trades`, `pnl_pct`, `pnl` and
`aborted`. When `entered` is `False` the cell's figures are not a gain or a loss of the vector.

A vector with no entries has no `win_rate` and no `profit_ratio`: both are `UNSET`, never `None`. So
does a vector that never lost on any dataset it entered, which has no `profit_ratio` and ranks as
the best on it. `entries` tells the cases apart. Sums are of `pnl_pct`, never `pnl`, because a
collection mixes currencies; `pnl` is for reading one dataset at a time. `grid_ix` is the vector's
`run_ix` in each dataset's own sweep, which you open with that dataset's `request_id` and `sweep_id`
through `get_sweep_result` and `get_sweep_run_equity_curve`.

## Run info

Every result says what produced it in `run_info`: the `engine_versions` that computed it (each
once, in ascending order), `api_version`, `contract_version`, the `emulator` and `economy` it used
with every default filled in, and a `config_hash` that says whether two results were asked the same
question. It is on the typed results of `get_sweep_result` and `get_sweep_group_result`, and in the
`runInfo` of a backtest result's JSON, which adds `firstDataAt`. A result stored before the block
existed has none, so on a typed result it is `UNSET`. Paper runs carry a `run_info` too; see the
[live guide](live.md).
