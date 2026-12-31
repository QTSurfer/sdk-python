# Changelog

All notable changes to `qtsurfer-sdk` are documented here.

## [0.18.0] — 2026-12-31

### Added

- Browse retained backtests, sweeps and sweep groups with `get_backtests` and
  `get_next_backtests`, with optional kind and strategy filters.
- Preview a group without submitting it with `validate_sweep_group`. Submit a group across
  several attach offsets and select an offset when reading the result. Rank groups and
  multi-offset sweeps with a comma-separated list of metrics.
- Set initial funding by quote currency for backtests, sweeps and live paper runs. Read
  each group dataset's funding and currency, each paper account's lost positions, and each
  live paper run's unfunded instruments.

### Changed

- Adopt OpenAPI 0.128.108. Use `entry_pct` on typed response economy models. The API still
  accepts `percent_amount_to_lock` in requests during migration.
- Weekly and 13-week bars now open Monday at 00:00 UTC. An explicit `lockPcnt` strategy
  parameter takes precedence over the shared entry percentage.

## [0.17.0] — 2026-12-22

### Added

- Compare plan limits without credentials with `get_plans` and revalidate a cached catalogue
  with `get_plans_snapshot`. The authenticated account reports
  live-run limits, and live-run snapshots expose their feed status.
- Check sweep grid and run counts, shards and invalid offsets with `validate_sweep` before
  submitting work. Read the rejected field path as `QTSError.field` when supplied.

### Changed

- Adopt OpenAPI 0.128.104. Backtest and sweep attach context supports strings, numbers and
  booleans, with normalized text on readback. Read sweep completion counts and preserve its
  terminal status when requesting cancellation on a completed sweep.
- An explicit pool emulator on a new paper run defaults to `nextClose` when landing is omitted.

## [0.16.0] — 2026-12-19

### Added

- Run a backtest with one parameter vector by passing `params` to `execute`: a flat map of strategy
  property name to a number, text or boolean, applied without recompiling. Use it to re-run a sweep
  row as an ordinary backtest result with its equity curve. The vector is part of the job. A list, a
  mapping, `None` or a number that is not finite as a value raises `ValueError` before any request
  is sent; the server applies the remaining limits. `None` and `{}` leave the field out.
- Guide for waiting out a `429` while you poll a preparation, a backtest or a sweep, with a loop that
  honours `Retry-After` and otherwise backs off from 1 s to 30 s. The SDK still does not poll or
  retry for you.

### Fixed

- A `429` from a gateway in front of the API, with no body, an HTML page or JSON without a `code`,
  raised the generated parser's `KeyError` or `ValueError` from `prepare`, `execute`, `sweep` and
  `sweep_group` instead of `QTSError`. It now raises `QTSError` with `status` and `retry_after`,
  like the same refusal from the API, and so does any other documented error status whose body the
  parser cannot read.
- `compile_strategy` now carries `retry_after` on the error it raises for a `429`.

## [0.15.0] — 2026-12-19

### Added

- Rank one parameter grid across several of your datasets with `sweep_group`, naming them with
  `collection_id` (and `exclude_dataset_ids`) or `dataset_ids`. Read the cross-dataset leaderboard with
  `get_sweep_group_result`, optionally ordered with `rank`, and stop a group with
  `cancel_sweep_group`. The caller polls until the status is no longer `RUNNING`, as for a sweep.
- Give the strategy the data a notice carries live by passing `attach_context`, a flat text-to-text
  map, to `execute` or `sweep`. The strategy reads it in `onAttach`, and the map is part of the job or
  sweep.

### Changed

- Adopt OpenAPI 0.128.101 (`qtsurfer-api-client==0.128.101`). Backtest, sweep, and group results
  carry `run_info` with the versions and configuration fingerprint that produced them. Paper
  snapshots and summaries carry it too, and each paper account reports the `effective` emulator and
  economy it trades on.

## [0.14.0] — 2026-12-18

### Added

- Read plan-delayed market listings and delistings with `get_exchange_listings` and
  `get_next_exchange_listings`.
- Simulate late attachment with `offset` and `attach_delay` on a backtest or sweep. Pass `offsets`
  to compare parameter vectors across several attach points, or select a single offset in a
  leaderboard or sensitivity read. Backtests and sweeps accept execution emulator settings.
- Read per-currency paper totals and rolling PnL windows with
  `get_live_run_paper_summary`, including conditional requests, and batch instrument curves
  with `get_live_run_paper_equity_curves`.

### Changed

- Adopt OpenAPI 0.128.99. Paper snapshots expose trade-outcome metrics, and sweep results
  include refused orders and per-offset diagnostics where available.

## [0.13.0] — 2026-12-01

### Added

- Read a run directly with `get_live_run`, or avoid fetching an unchanged representation with
  `get_live_run_snapshot(if_none_match=...)`.
- Read run deliveries, instrument history, and closed paper trades with
  `get_live_run_deliveries`, `get_live_run_instruments`, and `get_live_run_trades`. Each returns a
  typed page and has a continuation helper.
- Read strategy parameter metadata, attachment data and transitions, and account collection limits
  through their typed responses.

### Changed

- Adopt OpenAPI `0.128.81`. Recorded signals can be read newest first and filtered by instrument ID
  and kind. Following a next link preserves its filters even when the current page is short.

## [0.12.0] — 2026-11-25

### Added ✨

- Manage dataset collections with `create_collection`, `get_collections`, `get_collection`,
  `update_collection`, and `delete_collection`. Use `move_dataset` to file or move a dataset
  back to the root, and `list_datasets(collection_id="none")` to list datasets at the root.
- Document signal channels, offers, codes, subscriptions and deliveries through the
  generated client.

### Changed 🔄

- Adopt OpenAPI `0.128.70`. Explore Solana pool catalogues, follow tokens by mint,
  inspect strategy identity and dataset provenance, and read exchange import quotas.
- Parameter updates on waiting runs can omit the effective time. Inspect REST system
  signals for strategy-initiated detaches.

## [0.11.0] — 2026-11-19

### Added ✨

- Add `session.attach_live_source()` and `session.detach_live_source()`; both return the typed
  accepted attachment state while the run reports progress.
- Preserve the API's generic invalid-credentials response as `QTSAuthError.error`, separate from
  the typed scope-refusal `QTSAuthError.code`.

### Changed 🔄

- Target OpenAPI `0.128.57`, including API-key expiry metadata, expanded CSV timestamp forms, and
  live runs that can wait without sources or attach/detach sources while running.
- Document `AuthTokenResponse.key_exp` and `Account.api_key_expires_at`.

## [0.10.0] — 2026-11-04

### Changed 🔄

- Target OpenAPI `0.128.54` through `qtsurfer-api-client==0.128.54`.
- Document recovery from incompatible compiled strategies (`409`) for backtests, sweeps, and live starts.
  The SDK raises `QTSError` with the HTTP status and server message.
- Retry dataset uploads once with the first DNS label changed from `storage` to `storage2` when the
  presigned primary host connection fails; HTTP error responses are returned as upload errors without
  host failover.

## [0.9.0] — 2026-10-29

### Added ✨

- Document candle-only Solana DEX imports with the generated client, including the plan-default cadence,
  case-sensitive base58 pool address, 180-day history limit, and sparse candle bars.

### Changed 🔄

- Pin `qtsurfer-api-client==0.128.50` for OpenAPI `0.128.50`.

## [0.8.0] — 2026-10-26

### Changed 🔄

- Target OpenAPI `0.128.49` through `qtsurfer-api-client==0.128.49`.
- Document plan-specific managed-data cadences and the effective cadence returned by preparation.
- Document cadence-based `402` refusals and the plan-dependent candle/per-trade defaults for DEX imports.

## [0.7.0] — 2026-10-26

### Added ✨

- `compile_strategy()` returns the compiled source's plan requirements, such as
  `CompileStrategyResponse200RequiresItem.INDICATORS_PRO`. Plan refusals raise `QTSError` with
  `status == 402`, `retryable == False`, and an optional `upgrade_url`.
- `start_live()` accepts `StartLiveRequest.sandbox_minutes` and returns the stream-aware
  `LiveRunWithStream` model with the granted duration.

### Changed 🔄

- Target OpenAPI `0.128.48` through `qtsurfer-api-client==0.128.48`; the strategy and live guides
  explain capability checks, trial defaults, limits, and retry behavior.

```python
from pathlib import Path

from qtsurfer.api.client.models import (
    LiveSourceRequest,
    LiveSourceRequestType,
    LiveSourceRequestVenueType,
    StartLiveRequest,
)
from qtsurfer_sdk import auth

session = auth()  # reads QTSURFER_APIKEY
compiled = session.compile_strategy(Path("MyStrategy.java").read_text())
print(compiled.requires)
source = LiveSourceRequest(
    venue_type=LiveSourceRequestVenueType.CEX,
    exchange="binance",
    segment="spot",
    type_=LiveSourceRequestType.TICKER,
    instruments=["BTC/USDT"],
)
run = session.start_live(
    compiled.strategy_id,
    StartLiveRequest(sources=[source], sandbox_minutes=120),
)
print(run.sandbox_minutes)
```

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.6.0] — 2026-10-23

### Added ✨

- Raise `QTSInsufficientScopeError` for protected operations refused with `403`; it exposes the
  typed `insufficient_scope` code and required `resource:action` scope.
- Read the revised paper-equity curve with account or instrument selection, PnL measures, transforms,
  and continuation that preserves all filters. Paper results now expose per-instrument metrics and
  mark-to-market positions.
- Preserve the API's `retryable` flag on generic workflow `QTSError` instances.

### Changed 🔄

- Target OpenAPI `0.128.46` through `qtsurfer-api-client==0.128.46`.
- A ready dataset's type reflects its ingested data, and kline preparation requires a `klines` version.
- Paper accounts can be shared by quote currency or isolated per instrument.

## [0.5.0] — 2026-10-17

### Added ✨

- Discover decentralized pools through `list_instruments(exchange_id, segment)` while retaining
  the typed catalogue envelope and `meta.venue_type`. Public exports include `PoolDetail`,
  `PoolListResponse`, `InstrumentListResponse` and `InstrumentCatalogueResponse`.
- Inspect nonempty API-key grants as a `KeyScopes` resource-to-actions map on token and account
  responses. JSON-backed token stores preserve grants and metadata; historical empty arrays
  round-trip as empty maps. Individual operation scopes are reported but not yet enforced.
- Authentication `QTSAuthError` preserves `.status`, typed `.code`, and the server's exact
  `.message`. A `403` `apikey_without_scopes` is not retried: create a key with at least one
  scope in the web app where the deployment requires scopes.
- Workflow `QTSError` now retains `.reason`, typed `.next_call`, and `.retry_after` so callers
  can handle structured recovery without parsing the server message.
- Guides cover DEX live sources, centralized-exchange history imports and their asynchronous
  failures, and hourly binary adapters with provisional metadata and seven-day recovery.

### Changed 🔄

- Target OpenAPI `0.128.37`: live source venue types are `cex` / `dex` enums; exchange discovery
  requires venue and segment metadata, instrument symbols are required, and absent market values
  are `UNSET`. Replace old `venue_type="cx"` construction with `LiveSourceRequestVenueType.CEX`.
- Hourly downloads use the API client's public binary adapters. Lastra timestamps are microseconds;
  retain response headers and retry recent unavailable hours or import older history as a dataset.
- Imports remain deliberate endpoint-layer operations through `session.call(...)`; the dataset
  guide provides a complete typed CEX submission and resumable polling example.

## [0.4.2] — 2026-10-10

### Added

- `start_live()` supports `StartLiveRequest(sandbox=True)` to repeat the sandbox trial for a
  strategy that already passed it. Update the pinned generated client to `0.128.25`, which also
  exposes the intervening live-execution API additions.

## [0.4.1] — 2026-09-30

### Fixed

- Raise `QTSError` for non-2xx workflow responses, preserving the HTTP status and server message instead of returning an error model as a successful result.
- Keep expired live-signal cursors mapped to `QTSLiveSignalCursorExpiredError`.

## [0.4.0] — 2026-09-30

### Added

- Simulate live fills with `StartLiveRequest.paper`, inspect account state with `get_live_run_paper()`, and page equity history with filter-preserving `get_next_live_run_paper_equity()`.
- Deliver owner-only transient strategy commands with `send_live_command()` and arbitrary JSON `properties` without restarting a run.
- Include soft-deleted strategies and datasets in `list_strategies(include_deleted=True)` and `list_datasets(include_deleted=True)`; retain signal-type filters across page continuation.

### Changed

- Target OpenAPI `0.128.14` through `qtsurfer-api-client==0.128.14`; account limits include `max_sweep_cartesian` and live-run details include an optional stop/failure `reason`.
- Default `auth()` to the staging beta API at `https://api.qtsurfer.net/v1` rather than the reserved production host.

## [0.3.1] — 2026-09-23

- Use absolute GitHub URLs for README guide and license links so they resolve on PyPI.

## [0.3.0] — 2026-09-23

### Account visibility and storage

- Read account limits with `get_account()` and current dataset, strategy, signal, and storage usage
  with `get_account_usage()` before starting storage-consuming workflows.

### Live execution

- Start, inspect, stop, and update live runs with `start_live()`, `get_live()`, `stop_live()`, and
  `update_live()`; adjust active strategy parameters with `update_live_params()` using a plain
  Python mapping.
- Browse owned and public runs separately with `list_live()` and `list_public_live()`. Read
  retained signal history with `get_live_signals()` and follow pages with
  `get_next_live_signals()`; expired cursors raise `QTSLiveSignalCursorExpiredError` with the
  earliest available timestamp when supplied by the API.
- Signal relay remains opt-in (`relay=False` by default) because retained signals use shared account
  storage. Check account usage before enabling it for high-volume runs.

### Dataset uploads

- Create, list, inspect, upload, finalize, resume, and delete user datasets. Upload files directly to
  the presigned URL without sending API credentials; finalize each upload to begin ingestion and
  poll until it is ready before using it in `prepare()`.
- Reopening a pending upload is safe; finalized upload sessions cannot be reused (`409`). Upload
  failures raise `QTSUploadError` without exposing the temporary URL.

### Compatibility

- Target OpenAPI 0.126.2 through `qtsurfer-api-client==0.126.2`.

### Added

- `open_dataset_upload(dataset_id)` opens a dataset's current upload session or
  its next version's session after finalization.
- `upload_dataset_file(upload, source)` streams a `Path` or open binary file to
  the session's presigned URL without sending the SDK JWT or API key. Failed PUTs
  and unreadable local files raise `QTSUploadError` without exposing the URL.

### Changed

- Public reads now use explicit names: `list_exchanges`, `list_instruments`,
  `get_strategy`, `get_prepare_status`, `get_backtest_result`,
  `get_sweep_result`, `get_sweep_sensitivity`, `get_sweep_run_equity_curve`,
  `finalize_dataset_upload`, and `get_dataset_upload` replace their terse
  predecessors.
- The generated client dependency is pinned to `qtsurfer-api-client==0.126.2`.
  A spent upload session now has the API's documented `409` finalization response;
  open a new session instead of reusing that upload id.

## [0.2.0] — 2026-08-27

### Added

- High-level workflow surface over `qtsurfer-api-client`, parity with the Java /
  TypeScript SDKs (module `qtsurfer_sdk._workflows`):
  - Strategy: `compile_strategy`, `validate_strategy`, `strategy_state`,
    `list_strategies`, `delete_strategy`, `get_strategy_code`.
  - Catalog: `exchanges`, `instruments` (with optional segment).
  - Backtest: `prepare`, `prepare_status`, `execute`, `backtest_result`,
    `cancel_backtest`.
  - Sweep: `sweep`, `sweep_result`, `sweep_sensitivity`,
    `sweep_run_equity_curve`, `cancel_sweep`.
  - Dataset: `create_dataset`, `list_datasets`, `get_dataset`,
    `delete_dataset`, `finalize_upload`, `dataset_upload`.
- Error hierarchy parity: `QTSCompileError`, `QTSPreparationError`,
  `QTSExecutionError`, `QTSTimeoutError`, `QTSCanceledError`, `QTSDownloadError`.
- `backtest_result` returns a raw `httpx.Response` (not the generated
  `sync` value), so poll loops can handle the `202`-running state without
  the generated parser KeyError'ing on a partially-populated `results`
  body (missing `strategyId` while running).

### Changed

- Workflows exposed as methods on `AuthenticatedSession`
  (`session.exchanges()`, `session.prepare(...)`, `session.backtest_result(...)`,
  ...) in addition to the `_workflows` module functions — parity with the
  Java/TS SDK `AuthenticatedClient` surface.
- README rewritten to document the full workflow surface with reproducible
  examples.
- Dependency pinned to `qtsurfer-api-client==0.110.3` (OpenAPI spec 0.110.3;
  adds the Dataset feature and dataset-backed prepare/execute).
- `import` fixed for the generated auth endpoint moved to
  `qtsurfer.api.client._generated.api.auth.authenticate` in 0.110.3.

### Fixed

- `AuthenticatedSession` now imports the auth operation from its new module
  path, restoring `auth()` against `qtsurfer-api-client` 0.110.x.

## [0.1.0] — 2026-05-25

### Added

- Initial release. `auth(apikey)` helper exchanges a long-lived API key for a short-lived JWT in one call and returns an `AuthenticatedSession`.
  - Reads `QTSURFER_APIKEY` from the environment when no apikey is passed.
  - Caches the JWT in memory by default; adopters can plug in a custom `TokenStore` (file, secret manager, desktop keychain).
  - `session.call(fn)` wraps any `qtsurfer-api-client` call with refresh-on-401: refresh once, retry once, surface the error otherwise.
  - `session.client` exposes the underlying `qtsurfer-api-client` `AuthenticatedClient` for direct typed calls; its `token` attribute is mutated on refresh so in-flight references see the latest JWT.
- `TokenStore` protocol (`load` / `save` / `clear`) with the default `InMemoryTokenStore`.
- `QTSAuthError` (subclass of `QTSError`) for missing-apikey and JWT-exchange failures.
- Depends on `qtsurfer-api-client >= 0.95.1` (provides the `auth` operation and `AuthTokenResponse` / `AuthTokenError` schemas).
