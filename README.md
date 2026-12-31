# qtsurfer-sdk

<p align="center">
  <a href="https://github.com/QTSurfer/sdk-python/actions/workflows/ci.yml"><img src="https://github.com/QTSurfer/sdk-python/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/qtsurfer-sdk/"><img src="https://img.shields.io/pypi/v/qtsurfer-sdk.svg" alt="PyPI"></a>
  <img src="https://img.shields.io/pypi/pyversions/qtsurfer-sdk.svg" alt="Python versions">
  <a href="https://qtsurfer.github.io/sdk-python/"><img src="https://img.shields.io/badge/docs-pdoc-blue" alt="pdoc"></a>
  <a href="https://github.com/QTSurfer/sdk-python/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-blue.svg" alt="License"></a>
</p>

Opinionated Python SDK for [QTSurfer](https://qtsurfer.com), built on top of
[`qtsurfer-api-client`](https://github.com/QTSurfer/api-client-python).

Where `qtsurfer-api-client` gives you one function per API endpoint, this package
adds **auth helpers**, **token refresh**, **pluggable token storage**, and
**high-level workflows** (strategies, backtest, sweep, datasets, live execution) — go from an API
key to a typed backtest in a few lines.

> The strategy code itself stays on the JVM — QTSurfer's backtest engine is Java.
> This SDK is for orchestration: minting tokens, calling endpoints, processing results.

## Guides

The hand-written guides mirror the SDK family structure.

- [Authentication](https://github.com/QTSurfer/sdk-python/blob/main/docs/auth.md)
- [Exchanges and instruments](https://github.com/QTSurfer/sdk-python/blob/main/docs/exchange.md)
- [Strategies and validation](https://github.com/QTSurfer/sdk-python/blob/main/docs/strategy.md)
- [Backtests and parameter sweeps](https://github.com/QTSurfer/sdk-python/blob/main/docs/backtesting.md)
- [Dataset uploads](https://github.com/QTSurfer/sdk-python/blob/main/docs/datasets.md)
- [Account limits and storage usage](https://github.com/QTSurfer/sdk-python/blob/main/docs/account.md)
- [Live execution](https://github.com/QTSurfer/sdk-python/blob/main/docs/live.md)
- [Signal channels](https://github.com/QTSurfer/sdk-python/blob/main/docs/signals.md)
- [API coverage](https://github.com/QTSurfer/sdk-python/blob/main/docs/api-coverage.md)

Use `get_plans()` to compare public plan limits, `session.get_backtests()` to find retained
results, and `session.validate_sweep()` or `session.validate_sweep_group()` to check a sweep
before submitting it.

## Installation

```bash
pip install qtsurfer-sdk
# or, with uv:
uv add qtsurfer-sdk
```

Requires Python 3.11+. The transitive [`qtsurfer-api-client`](https://github.com/QTSurfer/api-client-python)
(auto-generated from the OpenAPI spec) comes along automatically.

> **Import path**: this package imports as `qtsurfer_sdk` (sibling to the
> auto-generated `qtsurfer.api.client.*` tree). Two top-level names keep the SDK
> and the raw client cleanly separate.

## Quick start

```python
from qtsurfer_sdk import auth

# Reads QTSURFER_APIKEY from env when no argument is passed.
session = auth()

# Or configure a different deployment:
# session = auth("ak_...", base_url="https://api.example/v1")

exchanges = session.list_exchanges()
for ex in exchanges:
    print(ex.id, ex.name)
```

JWT refresh on 401 is handled for you (refresh once, retry once).

## Workflows

The SDK exposes a workflow surface mirroring `sdk-java` / `sdk-ts`. Every method
is routed through the session (refresh-on-401) and returns the api-client's
typed model objects.

### Strategy

```python
src = """public class EmaCross extends AbstractTickerStrategy { ... }"""

comp = session.compile_strategy(src)  # CompileStrategyResponse200
sid = comp.strategy_id
print(comp.requires)  # e.g. [CompileStrategyResponse200RequiresItem.INDICATORS_PRO]

session.validate_strategy(sid)  # 202/pending or already-recorded verdict
state = session.get_strategy(sid)  # validation, notices, required sources and declared properties
session.list_strategies()  # your registered strategies
code = session.get_strategy_code(sid)  # read back the exact source
session.delete_strategy(sid)  # release it
```

### Catalog

```python
session.list_exchanges()  # [Exchange, ...]
session.list_instruments("binance")  # typed instrument envelope
session.list_instruments("binance", segment="spot")  # a specific segment
session.list_instruments("robinhood", segment="uniswap-v3")  # typed DEX pool envelope
```

Read listing or delisting activity with `get_exchange_listings` and follow each page with
`get_next_exchange_listings`. Results respect your plan's listing delay.

Catalogue responses retain `data`, `meta`, and links; read `catalogue.data` for entries.
Discovery reports `venue_type`, `segments` and `live_segments`; see the
[exchange guide](https://github.com/QTSurfer/sdk-python/blob/main/docs/exchange.md) for
pool discovery, missing values and recent-hour binary downloads. Token and account `scopes`
are resource-to-actions maps (`KeyScopes`), preserved by token stores; see the
[authentication guide](https://github.com/QTSurfer/sdk-python/blob/main/docs/auth.md).

### Backtest

```python
# 1. prepare a data window -> a job id
acc = session.prepare(
    exchange_id="binance",
    type_="ticker",
    instrument="BTC/USDT",
    from_="2026-08-18",
    to="2026-08-19",
)
pid = acc.job_id

# 2. poll until Completed
import time

while True:
    st = session.get_prepare_status(exchange_id="binance", type_="ticker", job_id=pid)
    if st.status == "Completed":
        break
    time.sleep(3)

# 3. execute a compiled strategy over the prepared window
ex = session.execute(
    exchange_id="binance",
    type_="ticker",
    prepare_job_id=pid,
    strategy_id=sid,
)
jid = ex.job_id

# 4. poll the raw result (202 while running; parse results only on 200)
while True:
    resp = session.get_backtest_result(exchange_id="binance", type_="ticker", job_id=jid)
    if resp.status_code == 202:
        time.sleep(3)
        continue
    resp.raise_for_status()
    results = resp.json()["results"]  # pnl, totalTrades, sharpeRatio, equityCurve...
    break
```

The `PrepareAccepted` response includes the effective cadence. For managed exchanges, the plan
sets the available cadences and the default used when `cadence` is omitted; a disallowed cadence
raises `QTSError` with `status == 402`, `retryable == False`, and an optional `upgrade_url`. See the
[backtesting guide](https://github.com/QTSurfer/sdk-python/blob/main/docs/backtesting.md) for the
dataset cadence rules and full workflow.

### Sweep

```python
accepted = session.sweep(
    exchange_id="binance",
    type_="ticker",
    request_id=pid,  # the prepare job id
    strategy_id=sid,
    params={"cycle.seconds": {"values": [10, 20, 30]}},  # note: annotation name, not field
    objective="sharpe",
)
swid = accepted.sweep_id

res = session.get_sweep_result(exchange_id="binance", type_="ticker", request_id=pid, sweep_id=swid)
for row in res.leaderboard:
    print(row.rank, row.sharpe, row.params)

session.get_sweep_sensitivity(exchange_id="binance", type_="ticker", request_id=pid, sweep_id=swid)
session.get_sweep_run_equity_curve(..., run_ix=0)  # a retained trial's curve
session.cancel_sweep(...)
```

`execute` and `sweep` accept `attach_context`, a map of strings, numbers and booleans such as
`{"risk.score": 72}` that the strategy reads in `onAttach`. To rank each parameter vector across
several of your datasets at once, submit a group and poll it until it is no longer `RUNNING`:

```python
group = session.sweep_group(
    type_="ticker",
    strategy_id=sid,
    params={"cycle.seconds": {"values": [10, 20, 30]}},
    collection_id=collection_id,  # or dataset_ids=[...]
)
result = session.get_sweep_group_result(type_="ticker", group_id=group.group_id)
session.cancel_sweep_group(type_="ticker", group_id=group.group_id)
```

See the [backtesting guide](https://github.com/QTSurfer/sdk-python/blob/main/docs/backtesting.md)
for every parameter and default, the group statuses, and `run_info` on results.

### Datasets (bring your own data)

```python
created = session.create_dataset(name="My BTC ticks", instrument="BTC/USDT")
# created.dataset_id, created.upload_id, created.upload.url (presigned R2 URL)
# PUT your CSV to created.upload.url (no auth header needed), then:
session.finalize_dataset_upload(dataset_id=created.dataset_id, upload_id=created.upload_id)
# poll:
state = session.get_dataset_upload(dataset_id=created.dataset_id, upload_id=created.upload_id)
# state.status == "ready" -> backtest against it with exchange_id="user":
acc = session.prepare(
    exchange_id="user",
    type_="ticker",
    dataset_id=created.dataset_id,
    dataset_version_id=state.version.id,
    from_=...,
    to=...,
)

session.list_datasets()
session.get_dataset(dataset_id)
session.delete_dataset(dataset_id)
```

To upload the file itself, pass the creation result or an upload session together
with a `pathlib.Path` (or an open binary file) to `upload_dataset_file`. The PUT
goes directly to the presigned URL without the session JWT or API key. A successful
PUT only stores the bytes; call `finalize_dataset_upload` to queue ingest.

```python
from pathlib import Path

session.upload_dataset_file(created, Path("BTC_USDT.csv"))
session.finalize_dataset_upload(dataset_id=created.dataset_id, upload_id=created.upload_id)

# Add a subsequent version after the earlier upload has finalized:
next_upload = session.open_dataset_upload(created.dataset_id)
session.upload_dataset_file(next_upload, Path("BTC_USDT_corrected.csv"))
```

`open_dataset_upload` is safe to retry while an upload is open: it returns the
same session. Once an upload has produced a version, its `upload_id` is spent;
`finalize_dataset_upload` returns `409` and a new session is required.

### Raw client access

Every workflow goes through the session's underlying generated
`AuthenticatedClient`. To call an endpoint the workflows don't wrap, or to
inspect a raw `Response`:

```python
from qtsurfer.api.client.api.exchange import list_exchanges

session.call(lambda c: list_exchanges.sync(client=c))  # plain
resp = session.call(lambda c: list_exchanges.sync_detailed(client=c))  # raw Response
```

## Environment

| Variable          | Purpose                                              |
| ----------------- | ---------------------------------------------------- |
| `QTSURFER_APIKEY` | API key consumed by `auth()` when no arg is passed   |

## Pluggable token storage

Tokens are kept in memory by default. Implement `TokenStore` (a `Protocol`) to
back them by file, secret manager, or keychain:

```python
import json
from pathlib import Path
from qtsurfer.api.client._generated.models import AuthTokenResponse
from qtsurfer_sdk import TokenStore, auth


class FileStore(TokenStore):
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> AuthTokenResponse | None:
        return (
            AuthTokenResponse.from_dict(json.loads(self.path.read_text()))
            if self.path.exists()
            else None
        )

    def save(self, token: AuthTokenResponse) -> None:
        self.path.write_text(json.dumps(token.to_dict()))

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


session = auth(store=FileStore(Path.home() / ".qtsurfer" / "token.json"))
```

## Error hierarchy

```python
from qtsurfer_sdk import QTSError, QTSAuthError, QTSPreparationError, QTSExecutionError
```

* `QTSError` — base for all SDK errors (carries optional `.status`, `.retryable`, and `.upgrade_url`).
  Workflow methods raise it for non-2xx HTTP responses; `.status` contains the HTTP status and
  the exception message uses the server-provided error message when available.
  `.reason`, `.next_call` (`ErrorNextCall`), `.retry_after`, and `.retryable` preserve structured
  recovery information when provided. Unknown reason tokens should be handled like absent ones.
* `QTSInsufficientScopeError` — a protected operation returned `403`; `.required` names the missing
  `resource:action` scope and `.code` is `InsufficientScopeErrorCode.INSUFFICIENT_SCOPE`. Grant the
  scope to the key before retrying; this is not an authentication refresh condition.
* `QTSAuthError` — missing/invalid apikey, or non-2xx from `POST /auth/token`.
  `.code` preserves `AuthTokenErrorCode` and `.message` the server text. A `403`
  `apikey_without_scopes` is not retried; create an API key with at least one scope in the web app.
* `QTSCompileError` — `POST /strategy` could not compile/register.
* `QTSPreparationError` — a `prepare` stage failed.
* `QTSExecutionError` — a backtest/sweep execution failed.
* `QTSTimeoutError`, `QTSCanceledError`, `QTSDownloadError` — reserved (poll deadline, cancel, downloads).

## Roadmap

* **v0.3 — async overload** mirroring `*_asyncio` api-client variants
* **v0.4 — domain handles** (`Strategy`, `Backtest`) with progress callbacks

## License

Apache-2.0 — see [LICENSE](https://github.com/QTSurfer/sdk-python/blob/main/LICENSE).
