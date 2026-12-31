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
actually selected. Kline cadence selects bar width once at preparation. `1w` and `1q` bars
open on Mondays at 00:00 UTC. `1q` spans 13 weeks.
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
`httpx.Response`: inspect `status_code` (`202` still running) and, on a `200`, `state.status`
(`Completed`, `Aborted` or `Failed` are terminal) before reading `results`.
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

## Browse backtest history

`get_backtests(kind=None, strategy_id=None, limit=None, cursor=None)` lists your retained
backtests, sweeps and sweep groups newest first. It requires the `backtests:read` scope. The
optional `kind` is `backtest`, `sweep` or `group`. Each summary includes its status and result
link. The list excludes prepares and a group's child sweeps.

```python
page = session.get_backtests(kind="sweep", strategy_id=strategy_id, limit=20)
while page is not None:
    for result in page.backtests:
        print(result.kind, result.status, result.field_links.result.href)
    page = session.get_next_backtests(page)
```

## Poll, and wait out a `429`

The SDK does not poll and does not retry on its own: you read a job until it ends, and you decide how
long to wait between reads. A `429` while you do so means "too many requests right now", so wait and
read again. It can come from the API or from a proxy or gateway in front of it, and the latter often
sends no `Retry-After` and no JSON body.

| Call | How a `429` reaches you |
| --- | --- |
| `prepare`, `execute`, `sweep`, `sweep_group` | `QTSError` with `status == 429` |
| `get_prepare_status`, `get_sweep_result`, `get_sweep_sensitivity`, `get_sweep_group_result` | `QTSError` with `status == 429` |
| `get_backtest_result` | Nothing is raised: the `httpx.Response` has `status_code == 429` |

On a `QTSError`, `retry_after` is the text of the `Retry-After` header, or `None` when the response
has none. It is usually a number of seconds but can also be an HTTP date, so read it as a number
only when it is one. `retryable` is `False` when waiting will not help, such as a limit of your plan:
raise instead of waiting. Leave a missing `retryable` (`None`) to your own judgement. `status` and
`retry_after` are there whatever the body of the response was.

```python
import time

from qtsurfer_sdk import QTSError, QTSTimeoutError

MAX_WAIT = 30.0  # seconds, for the backoff that stands in for a missing Retry-After


def rate_limit_wait(retry_after: str | None, attempt: int) -> float:
    """Seconds to wait after a 429 (attempt 0, 1, 2...)."""
    if retry_after is not None and retry_after.strip().isdecimal():
        return max(float(retry_after), 1.0)  # the server's own wait, in full
    return min(2.0**attempt, MAX_WAIT)  # no Retry-After, or an HTTP date: 1, 2, 4... up to 30


def pause(seconds: float, deadline: float) -> None:
    time.sleep(max(0.0, min(seconds, deadline - time.monotonic())))


def wait_for_prepare(session, *, exchange_id, type_, job_id, timeout=600.0):
    deadline = time.monotonic() + timeout
    throttled = 0
    while time.monotonic() < deadline:
        try:
            state = session.get_prepare_status(exchange_id=exchange_id, type_=type_, job_id=job_id)
        except QTSError as error:
            if error.status != 429 or error.retryable is False:
                raise
            pause(rate_limit_wait(error.retry_after, throttled), deadline)
            throttled += 1
            continue
        throttled = 0
        if state.status in ("Completed", "Aborted", "Failed"):
            return state
        pause(3, deadline)
    raise QTSTimeoutError(f"prepare {job_id} did not finish in {timeout:.0f} s")


def wait_for_result(session, *, exchange_id, type_, job_id, timeout=1800.0):
    deadline = time.monotonic() + timeout
    throttled = 0
    while time.monotonic() < deadline:
        response = session.get_backtest_result(exchange_id=exchange_id, type_=type_, job_id=job_id)
        if response.status_code == 429:
            pause(rate_limit_wait(response.headers.get("Retry-After"), throttled), deadline)
            throttled += 1
            continue
        throttled = 0
        response.raise_for_status()
        if response.status_code == 200:
            body = response.json()
            if body["state"]["status"] in ("Completed", "Aborted", "Failed"):
                return body
        pause(3, deadline)  # a 202 (empty body), or a 200 that is not terminal yet
    raise QTSTimeoutError(f"backtest {job_id} did not finish in {timeout:.0f} s")
```

A `Retry-After` the server sends is waited in full. Without one, the wait grows with each
consecutive `429` (1 s, 2 s, 4 s, up to 30 s) and starts again after a read that is not rate
limited. The deadline bounds the whole wait. Submitting again after a `429` is safe: the same
`prepare` or `execute` request gives the same `job_id`, so it does not enqueue the work twice.

## Run one parameter vector

`execute` takes `params`, one parameter vector for this run: a flat mapping of strategy property
name to a number, text or boolean. It is applied without recompiling the strategy, so compile once
and run as many vectors as you need. The names are the `name` of each entry in
`get_strategy(strategy_id).declared_properties`. A property you leave out keeps its default.

```python
accepted = session.execute(
    exchange_id="binance",
    type_="ticker",
    prepare_job_id=prepare_job_id,
    strategy_id=strategy_id,
    params={"ema.fast.period": 9, "ema.slow.period": 21, "risk.pct": 0.5, "useStop": True},
)
```

This is the way to read a sweep row as an ordinary backtest result, with its equity curve: pass the
row's own vector, `params=row.params.to_dict()`, to `execute` over the same prepare, with the same
`base_config` (an emulator included) and, if the sweep had them, the same `offset`, `attach_delay`
and `attach_context`. The two then agree on every leaderboard metric.

* The SDK checks only that every value is a number, text or boolean. A list, tuple, mapping or
  `None` as a value, or a number that is not finite, raises `ValueError` before any request is sent:
  a list is a sweep axis, so use `sweep`, and `None` is not a value, so leave the key out.
* The server applies the rest and answers `400` to it: at most 64 entries, valid key names, and the
  names the platform keeps for itself (`strategyId`, `storeSignals`, `equityCurve`,
  `backtestEnabled`, `backtestFakeExecution`). A name the strategy does not declare fails the job
  instead of running at the defaults.
* `None` (the default) and `{}` leave the field out and run the strategy's own defaults.
* The vector is part of the job: another vector over the same prepare is another `job_id`, and `9`
  and `9.0` are the same one.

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
the selected offset alone. On the combined result, pass `rank="winRate,totalPnlPct"` to rank by
metrics computed across offsets instead of the worst offset. Each vector then includes
`across_offsets`.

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

Live notices and `attach_context` accept strings, numbers and booleans. The strategy reads values
as text in `onAttach`, and results echo the normalized strings. Use at most 32 entries. Keys
preserve their case, for example `risk.delaySec`, and keys that differ only by case are refused.
Each key is at most 64 characters, with parts separated by dots. Text values are 1 to 256
characters. Invalid input raises `QTSError` with status `400`; use `field` and `reason` when supplied.
The default is `None`. Leaving it out or sending `{}` gives the strategy an empty context.

```python
accepted = session.execute(
    exchange_id="binance",
    type_="ticker",
    prepare_job_id=prepare_job_id,
    strategy_id=strategy_id,
    attach_context={"risk.score": 72, "risk.enabled": True},
)

sweep = session.sweep(
    exchange_id="binance",
    type_="ticker",
    request_id=prepare_job_id,
    strategy_id=strategy_id,
    params={"maxRisk": {"values": [40, 60, 80]}},
    attach_context={"risk.score": 72, "risk.enabled": True},
)
```

The map is part of the job or sweep: the same request with another map is another `job_id` or
`sweep_id`, and a request without it keeps the id it had. A sweep gives the same map to every run,
at every offset and in every walk-forward fold. The JSON of a backtest result echoes it as
`attachContext`, and a sweep result echoes it as `attach_context`. A sweep group does not take it yet.

## Check a sweep before submitting it

```python
from qtsurfer_sdk import ExecuteSweepRequest

body = ExecuteSweepRequest.from_dict({
    "strategyId": strategy_id,
    "sweep": {"params": {"maxRisk": {"values": [40, 60, 80]}}, "sampler": "grid"},
    "offsets": ["1m", "5m"],
})
check = session.validate_sweep(
    exchange_id="binance", type_="ticker", request_id=prepare_job_id, body=body
)
if check is not None:
    for entry in check.out_of_range:
        print(entry.offset, entry.reason)
    print(check.grid_size, check.total_runs, check.shards)
```

Validation queues no work and does not reserve capacity. A sweep reports completed, failed and
cancelled counts in its progress. Cancelling an already completed or partial sweep preserves
its terminal status. The `store_signals` option has no effect on sweeps.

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
| `offsets` | `None` | Run every dataset at 2–16 distinct attach offsets of the same kind, all durations or all date-times. |
| `attach_delay` | `None` | The server default is `0s`; it adds to the attach offsets. |

Name the datasets in exactly one of two ways, `collection_id` (optionally with
`exclude_dataset_ids`) or `dataset_ids`. Sending both, neither, or `exclude_dataset_ids` alone, a
group of fewer than two datasets, walk-forward or `attach_context` is `400`. Choose either
`offset` or `offsets`. A dataset that cannot be run produces a `400` giving the reason.

Use `validate_sweep_group` with the same typed payload to resolve dataset versions, count runs
and find out-of-range offsets without queuing a group. The run count is the grid size multiplied
by the number of datasets and attach offsets. The server returns offsets in chronological order.

```python
from qtsurfer_sdk import ExecuteSweepGroupRequest

body = ExecuteSweepGroupRequest.from_dict({
    "strategyId": strategy_id,
    "datasetIds": [dataset_a, dataset_b],
    "sweep": {"params": {"rsiPeriod": {"values": [7, 28]}}, "sampler": "grid", "objective": "sharpe"},
    "offsets": ["1m", "7m"],
})
preview = session.validate_sweep_group(type_="ticker", body=body)
if preview is not None:
    print(preview.total_runs)
    for problem in preview.out_of_range:
        print(problem.dataset_id, problem.offset, problem.reason)
```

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

`get_sweep_group_result(type_, group_id, rank=None, offset=None)` orders the leaderboard with
`winRate`, `profitRatio` and `totalPnlPct` in descending order. Use comma-separated metrics in
priority order, such as `rank="winRate,totalPnlPct"`. Omitted metrics break ties in the default
order of `winRate`, `profitRatio` and `totalPnlPct`. `total` remains an alias for `totalPnlPct`,
and the single-metric `GetSweepGroupResultRank` values still work. With a multi-offset group,
pass an `offset` from the group's `offsets` to read its own leaderboard.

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
through `get_sweep_result` and `get_sweep_run_equity_curve`. For a multi-offset group, `runs`
counts the dataset-offset trials and each cell includes its `offset`. Compute the underlying
`run_ix` as `offset_ix * grid_size + grid_ix`, using the offset's zero-based index in the group's
ordered `offsets`.

## Run info

Every result says what produced it in `run_info`: the `engine_versions` that computed it (each
once, in ascending order), `api_version`, `contract_version`, the `emulator` and `economy` it used
with every default filled in, and a `config_hash` that says whether two results were asked the same
question. It is on the typed results of `get_sweep_result` and `get_sweep_group_result`, and in the
`runInfo` of a backtest result's JSON, which adds `firstDataAt`. A result stored before the block
existed has none, so on a typed result it is `UNSET`. Paper runs carry a `run_info` too; see the
[live guide](live.md).

Set `SweepBaseConfig.initial_funding` to one amount or use `FundingByCurrency.from_dict({"SOL": 10,
"WETH": 0.5})` to set amounts by quote currency. Each group dataset reports its own `currency`
and `funding`; the group-wide `run_info.economy.funding` is omitted when amounts differ.

Use `entry_pct` to size each entry. An explicit `lockPcnt` strategy parameter or sweep axis
sets the size for its run. The old request field `percent_amount_to_lock` is deprecated.
Send only one field. Responses use `entry_pct` on typed economy models and `entryPct` in JSON.
Economy settings outside their allowed ranges raise `QTSError` with status `400` and the
rejected `field` when reported by the API.
