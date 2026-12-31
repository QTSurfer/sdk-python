# API coverage

This SDK targets OpenAPI **0.128.108** through `qtsurfer-api-client==0.128.108`.
Every OpenAPI operation is accounted for below. Endpoint-only entries
are deliberate choices, called with `session.call(...)`.

| Domain | SDK surface | DX boundary |
| --- | --- | --- |
| Authentication | `auth`, refresh-on-401, `TokenStore` | `auth()` owns API-key exchange and retries one `401`. |
| Exchange | `list_exchanges`, `list_instruments` | `download_tickers` and `download_klines` use the API client's public binary adapters. |
| Strategy | `compile_strategy`, `validate_strategy`, `get_strategy`, `list_strategies(include_deleted)`, `get_strategy_code`, `delete_strategy` | `compile_strategy` adapts `text/plain`, unsupported by the generator, and returns plan `requires`; `402` refusals expose an optional upgrade URL. Deleted entries carry `deleted_at`. |
| Backtesting | `get_backtests`, `get_next_backtests`, `prepare`, `get_prepare_status`, `execute`, `get_backtest_result`, `cancel_backtest` | Explicit stages preserve durable job ids for application-owned polling. `prepare` returns the effective plan cadence; plan cadence refusals are typed non-retryable `402` errors. `execute` takes one parameter vector as `params`. A `429` raises `QTSError` with `retry_after` (a response from a gateway without a JSON body included), except in `get_backtest_result`, which returns the raw response; [wait and read again](backtesting.md#poll-and-wait-out-a-429). |
| Sweeps | `validate_sweep`, `validate_sweep_group`, `sweep`, `get_sweep_result`, `get_sweep_sensitivity`, `get_sweep_run_equity_curve`, `cancel_sweep`, `sweep_group`, `get_sweep_group_result`, `cancel_sweep_group` | The caller owns pagination and polling policy. |
| Dataset | `create_dataset`, `list_datasets(include_deleted, collection_id)`, `get_dataset`, `delete_dataset`, `open_dataset_upload`, `upload_dataset_file`, `finalize_dataset_upload`, `get_dataset_upload` | `import_dataset` and `get_dataset_import` remain generated-client operations. Managed imports use plan cadence defaults; DEX per-trade history is retained when included in plan. Deleted entries carry `deleted_at`; presigned upload bytes never carry the API token. |
| Account | `get_account`, `get_account_usage` | `api_key_expires_at` identifies when the API key stops working; it matches `key_exp` on the token. `max_sweep_cartesian` reports the account's Cartesian sweep cap; check shared storage before retaining signals. |
| Live Execution | `start_live`, `attach_live_source`, `detach_live_source`, `get_live`, `get_live_run`, `get_live_run_snapshot`, `stop_live`, `list_live`, `list_public_live`, `update_live`, `update_live_params`, `send_live_command`, `get_live_signals`, `get_next_live_signals`, `get_live_run_deliveries`, `get_live_run_instruments`, `get_live_run_trades`, `get_live_run_paper`, `get_live_run_paper_equity`, `get_next_live_run_paper_equity` | A run can wait without a source, or read multiple sources on one feed; attachment calls report acceptance and the run reports progress. `sandbox_minutes` controls the plan-aware minimum trial length and is present on start/current-run responses. Paper simulation is opt-in; accounts can be per currency or per instrument. Paper equity exposes the shared curve contract and continuation preserves filters. `mint_live_connection_token` remains generated-client only because the SDK has no managed WebSocket client. |

The generated `qtsurfer-api-client` provides the endpoint-level surface. The SDK pins its version.

## Operation coverage

| OpenAPI operation | SDK method or deliberate endpoint-only access | Guide |
| --- | --- | --- |
| `authenticate` | `auth`, `ensure_token`, `refresh`, `TokenStore` | [Auth](auth.md) |
| `listPlans` | `get_plans`; `get_plans_snapshot` for conditional reads | [Account](account.md) |
| `getAccount` | `get_account` | [Account](account.md) |
| `getAccountUsage` | `get_account_usage` | [Account](account.md) |
| `listExchanges` | `list_exchanges` | [Exchange](exchange.md) |
| `listExchangeListings` | `get_exchange_listings`, `get_next_exchange_listings` | [Exchange](exchange.md#listings-and-delisting-events) |
| `listInstruments` | `list_instruments(exchange_id)` | [Exchange](exchange.md) |
| `listSegmentInstruments` | `list_instruments(exchange_id, segment)` | [Exchange](exchange.md) |
| `downloadTickers` | Endpoint-only public binary adapter `api.exchange.download_tickers`; application owns files/retries | [Exchange](exchange.md) |
| `downloadKlines` | Endpoint-only public binary adapter `api.exchange.download_klines`; application owns files/retries | [Exchange](exchange.md) |
| `compileStrategy` | `compile_strategy`; SDK adapts unsupported generated text/plain body | [Strategy](strategy.md) |
| `validateStrategy` | `validate_strategy` | [Strategy](strategy.md) |
| `getStrategy` | `get_strategy` | [Strategy](strategy.md) |
| `listStrategies` | `list_strategies(include_deleted=False)` | [Strategy](strategy.md) |
| `deleteStrategy` | `delete_strategy` | [Strategy](strategy.md) |
| `getStrategyCode` | `get_strategy_code` | [Strategy](strategy.md) |
| `listBacktests` | `get_backtests`, `get_next_backtests` | [Backtesting](backtesting.md#browse-backtest-history) |
| `prepareBacktest` | `prepare` | [Backtesting](backtesting.md) |
| `getPrepareStatus` | `get_prepare_status` | [Backtesting](backtesting.md) |
| `executeBacktest` | `execute` (`params` for one parameter vector) | [Backtesting](backtesting.md#run-one-parameter-vector) |
| `getBacktestResult` | `get_backtest_result` (raw HTTP response) | [Backtesting](backtesting.md) |
| `cancelBacktest` | `cancel_backtest` | [Backtesting](backtesting.md) |
| `validateSweep` | `validate_sweep` checks the same typed request without submitting it | [Backtesting](backtesting.md) |
| `executeSweep` | `sweep` | [Backtesting](backtesting.md) |
| `getSweepResult` | `get_sweep_result` | [Backtesting](backtesting.md) |
| `cancelSweep` | `cancel_sweep` | [Backtesting](backtesting.md) |
| `getSweepSensitivity` | `get_sweep_sensitivity` | [Backtesting](backtesting.md) |
| `getSweepRunEquityCurve` | `get_sweep_run_equity_curve` | [Backtesting](backtesting.md) |
| `validateSweepGroup` | `validate_sweep_group` previews datasets, offsets and run counts without submitting | [Backtesting](backtesting.md#sweep-several-datasets-at-once) |
| `executeSweepGroup` | `sweep_group` | [Backtesting](backtesting.md#sweep-several-datasets-at-once) |
| `getSweepGroupResult` | `get_sweep_group_result` | [Backtesting](backtesting.md#sweep-several-datasets-at-once) |
| `cancelSweepGroup` | `cancel_sweep_group` | [Backtesting](backtesting.md#sweep-several-datasets-at-once) |
| `createDataset` | `create_dataset` | [Datasets](datasets.md) |
| `listDatasets` | `list_datasets(include_deleted=False, collection_id=None)` | [Datasets](datasets.md) |
| `getDataset` | `get_dataset` | [Datasets](datasets.md) |
| `deleteDataset` | `delete_dataset` | [Datasets](datasets.md) |
| `moveDataset` | `move_dataset` | [Collections](datasets.md#collections) |
| `createCollection` | `create_collection` | [Collections](datasets.md#collections) |
| `listCollections` | `get_collections` | [Collections](datasets.md#collections) |
| `getCollection` | `get_collection` | [Collections](datasets.md#collections) |
| `updateCollection` | `update_collection` | [Collections](datasets.md#collections) |
| `deleteCollection` | `delete_collection` | [Collections](datasets.md#collections) |
| `openDatasetUpload` | `open_dataset_upload`; `upload_dataset_file` sends bytes separately | [Datasets](datasets.md) |
| `finalizeDatasetUpload` | `finalize_dataset_upload` | [Datasets](datasets.md) |
| `getDatasetUpload` | `get_dataset_upload` | [Datasets](datasets.md) |
| `importDataset` | Endpoint-only `api.dataset.import_dataset`; source-specific imports stay at endpoint layer | [Datasets](datasets.md#import-exchange-history) |
| `getDatasetImport` | Endpoint-only `api.dataset.get_dataset_import`; application persists ids and polls imports | [Datasets](datasets.md#import-exchange-history) |
| `startLive` | `start_live` | [Live](live.md) |
| `attachLiveSource` | `attach_live_source` | [Live](live.md#attach-and-detach-sources) |
| `detachLiveSource` | `detach_live_source` | [Live](live.md#attach-and-detach-sources) |
| `getLive` | `get_live` | [Live](live.md) |
| `stopLive` | `stop_live` | [Live](live.md) |
| `listLive` | `list_live` (owned runs) | [Live](live.md) |
| `listPublicLive` | `list_public_live` (public catalogue) | [Live](live.md) |
| `getLiveRun` | `get_live_run`, `get_live_run_snapshot` for conditional reads | [Live](live.md#run-ids-and-stream-urls) |
| `updateLive` | `update_live` | [Live](live.md) |
| `updateLiveParams` | `update_live_params` accepts a mapping or generated request | [Live](live.md) |
| `sendLiveCommand` | `send_live_command` | [Live](live.md) |
| `getLiveRunSignals` | `get_live_signals`, `get_next_live_signals` | [Live](live.md) |
| `listLiveRunDeliveries` | `get_live_run_deliveries`, `get_next_live_run_deliveries` | [Live](live.md#deliveries-instruments-and-closed-trades) |
| `listLiveRunInstruments` | `get_live_run_instruments`, `get_next_live_run_instruments` | [Live](live.md#deliveries-instruments-and-closed-trades) |
| `listLiveRunTrades` | `get_live_run_trades`, `get_next_live_run_trades` | [Live](live.md#deliveries-instruments-and-closed-trades) |
| `getLiveRunPaper` | `get_live_run_paper` | [Live](live.md) |
| `getLiveRunPaperEquity` | `get_live_run_paper_equity`, `get_next_live_run_paper_equity`, `get_live_run_paper_equity_curves` | [Live](live.md) |
| `getLiveRunPaperSummary` | `get_live_run_paper_summary`, with ETag and rolling windows | [Live](live.md) |
| `getLiveRunPaperInstruments` | Endpoint-only `api.live_execution.get_live_run_paper_instruments` | [Live](live.md#additional-paper-reads) |
| `getLiveRunPaperPnl` | Endpoint-only `api.live_execution.get_live_run_paper_pnl` | [Live](live.md#additional-paper-reads) |
| `getLivePaperRunsSummary` | Endpoint-only `api.live_execution.get_live_paper_runs_summary` | [Live](live.md#additional-paper-reads) |
| `getLivePaperAccounts` | Endpoint-only `api.live_execution.get_live_paper_accounts` | [Live](live.md#additional-paper-reads) |
| `getLivePaperCurvesAcrossRuns` | Endpoint-only `api.live_execution.get_live_paper_curves_across_runs` | [Live](live.md#additional-paper-reads) |
| `getLiveAttachmentSignals` | Endpoint-only `api.live_execution.get_live_attachment_signals` | [Live](live.md#recorded-attachment-signals) |
| `deleteLiveAttachmentSignals` | Endpoint-only `api.live_execution.delete_live_attachment_signals` | [Live](live.md#recorded-attachment-signals) |
| `rotateLiveStream` | Endpoint-only `api.live_execution.rotate_live_stream`; SDK has no managed connection | [Live](live.md#run-ids-and-stream-urls) |
| `revokeLiveStream` | Endpoint-only `api.live_execution.revoke_live_stream`; SDK has no managed connection | [Live](live.md#run-ids-and-stream-urls) |
| `mintLiveConnectionToken` | Endpoint-only `api.live_execution.mint_live_connection_token`; SDK has no managed connection | [Live](live.md#run-ids-and-stream-urls) |
| `cancelSignalSubscription` | Endpoint-only `api.signal_channels.cancel_signal_subscription` | [Signal channels](signals.md) |
| `createSignalChannel` | Endpoint-only `api.signal_channels.create_signal_channel` | [Signal channels](signals.md) |
| `createSignalOffer` | Endpoint-only `api.signal_channels.create_signal_offer` | [Signal channels](signals.md) |
| `deleteSignalChannel` | Endpoint-only `api.signal_channels.delete_signal_channel` | [Signal channels](signals.md) |
| `feedSignalSubscriptionRun` | Endpoint-only `api.signal_channels.feed_signal_subscription_run` | [Signal channels](signals.md) |
| `getSignalChannel` | Endpoint-only `api.signal_channels.get_signal_channel` | [Signal channels](signals.md) |
| `getSignalSubscription` | Endpoint-only `api.signal_channels.get_signal_subscription` | [Signal channels](signals.md) |
| `listPublicSignalChannels` | Endpoint-only `api.signal_channels.list_public_signal_channels` | [Signal channels](signals.md) |
| `listSignalChannels` | Endpoint-only `api.signal_channels.list_signal_channels` | [Signal channels](signals.md) |
| `listSignalCodes` | Endpoint-only `api.signal_channels.list_signal_codes` | [Signal channels](signals.md) |
| `listSignalDeliveries` | Endpoint-only `api.signal_channels.list_signal_deliveries` | [Signal channels](signals.md) |
| `listSignalNotices` | Endpoint-only `api.signal_channels.list_signal_notices` | [Signal channels](signals.md) |
| `listSignalOffers` | Endpoint-only `api.signal_channels.list_signal_offers` | [Signal channels](signals.md) |
| `listSignalSubscriptions` | Endpoint-only `api.signal_channels.list_signal_subscriptions` | [Signal channels](signals.md) |
| `mintSignalCodes` | Endpoint-only `api.signal_channels.mint_signal_codes` | [Signal channels](signals.md) |
| `publishSignalNotice` | Endpoint-only `api.signal_channels.publish_signal_notice` | [Signal channels](signals.md) |
| `publishSignalNoticeByHook` | Endpoint-only `api.signal_channels.publish_signal_notice_by_hook` | [Signal channels](signals.md) |
| `redeemSignalCode` | Endpoint-only `api.signal_channels.redeem_signal_code` | [Signal channels](signals.md) |
| `renewSignalSubscription` | Endpoint-only `api.signal_channels.renew_signal_subscription` | [Signal channels](signals.md) |
| `revokeSignalCode` | Endpoint-only `api.signal_channels.revoke_signal_code` | [Signal channels](signals.md) |
| `stopFeedingSignalSubscriptionRun` | Endpoint-only `api.signal_channels.stop_feeding_signal_subscription_run` | [Signal channels](signals.md) |
| `updateSignalChannel` | Endpoint-only `api.signal_channels.update_signal_channel` | [Signal channels](signals.md) |

AsyncAPI 0.4.0 `history` is also not part of the generated REST client. The SDK does not manage a
WebSocket connection, so callers that need it must use a compatible WebSocket/Centrifugo client.

## WebSocket coverage

AsyncAPI **0.5.0** adds the owner-only `run:<runId>` invalidation channel. Use the generated token
endpoint with an external WebSocket client. The SDK provides the [REST reads for initial state,
reconnection, and each change notice](live.md#recover-after-a-websocket-reconnect).
