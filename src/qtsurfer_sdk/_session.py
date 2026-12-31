"""``auth(apikey)`` helper and :class:`AuthenticatedSession`.

One-call setup: exchange a long-lived API key for a short-lived JWT,
returning a session that transparently refreshes the JWT on 401 and
lets callers plug in a custom :class:`TokenStore`.

Mirrors the surface of the Java and TypeScript SDKs so adopters get the
same ergonomics across languages.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeVar

import httpx
from qtsurfer.api.client import AuthenticatedClient as _GenAuthClient
from qtsurfer.api.client import Client
from qtsurfer.api.client._generated.api.auth.authenticate import (
    sync_detailed as _auth_sync_detailed,
)
from qtsurfer.api.client._generated.models import (
    AuthTokenError,
    AuthTokenRejected,
    AuthTokenResponse,
)
from qtsurfer.api.client._generated.types import UNSET, Response, Unset
from qtsurfer.api.client.models import (
    BacktestKind,
    BacktestList,
    Collection,
    CollectionDeleted,
    CollectionList,
    DatasetCreated,
    DatasetWithLinks,
    EquityCurveOutMode,
    ExchangeListingPage,
    ExecuteSweepGroupRequest,
    ExecuteSweepRequest,
    GetLiveRunPaperEquityMeasure,
    InstrumentCatalogueResponse,
    ListDatasetsResponse200,
    ListExchangeListingsSegment,
    LiveInstrumentPage,
    LivePaperEquityCurve,
    LivePaperEquityCurves,
    LiveParamsUpdateResult,
    LiveRunDetail,
    LiveSignalPage,
    LiveTradePage,
    PlanList,
    SignalDeliveryPage,
    SweepGroupValidation,
    SweepValidation,
)

from qtsurfer_sdk._errors import QTSAuthError
from qtsurfer_sdk._tokens import InMemoryTokenStore, TokenStore

if TYPE_CHECKING:
    from qtsurfer_sdk._workflows import LivePaperSummarySnapshot, LiveRunSnapshot

APIKEY_ENV_VAR = "QTSURFER_APIKEY"
DEFAULT_BASE_URL = "https://api.qtsurfer.net/v1"

T = TypeVar("T")


class AuthenticatedSession:
    """Authenticated SDK session.

    Returned by :func:`auth`. Owns a JWT (in memory by default, or in
    the provided :class:`TokenStore`), exposes the underlying
    ``qtsurfer-api-client`` ``AuthenticatedClient`` for typed API calls,
    and transparently re-exchanges the API key for a fresh JWT when a
    call returns 401.

    Refresh policy: one shot — refresh once, retry the wrapped call
    once, surface the error if the retry also 401s. No loops.

    Thread-safety: :meth:`refresh` is guarded by an internal lock so
    concurrent callers piggy-back on a single in-flight mint.

    The returned :attr:`client` is the *same* object whose ``token``
    attribute is mutated on refresh, so any in-flight code holding a
    reference to it continues to see the latest JWT.
    """

    def __init__(
        self,
        apikey: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        store: TokenStore | None = None,
    ) -> None:
        self._apikey = apikey
        self.base_url = base_url
        self.store: TokenStore = store if store is not None else InMemoryTokenStore()
        self._lock = threading.RLock()
        self._cached: AuthTokenResponse | None = None
        # The mint client carries the apikey in the X-API-Key header (the
        # generated client treats `token` as the value of `auth_header_name`,
        # with an empty prefix giving us a raw `X-API-Key: <apikey>` header).
        self._mint_client = _GenAuthClient(
            base_url=base_url,
            token=apikey,
            prefix="",
            auth_header_name="X-API-Key",
        )
        # The session client carries the JWT — populated on first auth.
        # Use an empty placeholder token until `ensure_token` runs; the
        # auth_header_name + prefix defaults give `Authorization: Bearer ...`.
        # It also notes the last response of each thread, so a workflow can still
        # raise a typed error when the generated parser cannot read an error body.
        self._seen = threading.local()
        self.client = _GenAuthClient(
            base_url=base_url,
            token="",
            httpx_args={"event_hooks": {"response": [self._remember_response]}},
        )

    # ---- Token lifecycle ----

    @property
    def token(self) -> AuthTokenResponse | None:
        """Currently cached token, or ``None`` if no exchange has happened."""
        return self._cached

    def refresh(self) -> AuthTokenResponse:
        """Force a fresh JWT exchange. Bypasses the cache; writes the new
        token to :attr:`store` and updates :attr:`client` so subsequent
        calls carry the new Bearer header.
        """
        with self._lock:
            resp: Response[AuthTokenResponse | AuthTokenError | AuthTokenRejected | None] = (
                _auth_sync_detailed(client=self._mint_client)
            )
            if resp.status_code != 200 or not isinstance(resp.parsed, AuthTokenResponse):
                error = resp.parsed if isinstance(resp.parsed, AuthTokenError) else None
                rejected = resp.parsed if isinstance(resp.parsed, AuthTokenRejected) else None
                message = f"auth() failed: HTTP {resp.status_code}"
                if error is not None:
                    message += f": {error.message}"
                elif rejected is not None:
                    message += ": API key credentials are missing, unknown, revoked, or expired"
                raise QTSAuthError(
                    message,
                    status=int(resp.status_code),
                    code=error.code if error is not None else None,
                    error=rejected.error if rejected is not None else None,
                    server_message=error.message if error is not None else None,
                )
            self._cached = resp.parsed
            self.store.save(resp.parsed)
            self._apply_bearer(resp.parsed.access_token)
            return resp.parsed

    def ensure_token(self) -> AuthTokenResponse:
        """Return the cached token, seeding from :attr:`store` on first
        use and minting a new one if neither cache nor store hold one.
        """
        if self._cached is not None:
            return self._cached
        stored = self.store.load()
        if stored is not None:
            self._cached = stored
            self._apply_bearer(stored.access_token)
            return stored
        return self.refresh()

    def clear(self) -> None:
        """Drop the cached token (in memory and in the store)."""
        with self._lock:
            self._cached = None
            self.store.clear()
            self._apply_bearer("")

    def _apply_bearer(self, token: str) -> None:
        """Update both the api-client's ``token`` attribute *and* the live
        httpx.Client's headers, so a refresh swaps the Bearer header even
        after the client has been used (the api-client builds the header
        lazily on first ``get_httpx_client()`` and caches the dict — without
        this, refresh would only land on a brand-new client).
        """
        self.client.token = token
        # Use the private accessor (no public one in the generated client).
        httpx_client = getattr(self.client, "_client", None)
        if httpx_client is not None:
            if token:
                httpx_client.headers["Authorization"] = f"Bearer {token}"
            else:
                httpx_client.headers.pop("Authorization", None)

    # ---- Last response, per thread ----

    def _remember_response(self, response: httpx.Response) -> None:
        self._seen.response = response

    def _forget_response(self) -> None:
        self._seen.response = None

    def _last_response(self) -> httpx.Response | None:
        return getattr(self._seen, "response", None)

    # ---- Refresh-on-401 plumbing ----

    def call(self, fn: Callable[[_GenAuthClient], T]) -> T:
        """Run ``fn(self.client)`` once, refresh-on-401 once on failure.

        ``fn`` receives the session's underlying ``AuthenticatedClient``
        (its ``token`` attribute is kept in sync on every refresh). If
        the call returns a ``Response`` whose ``status_code`` is 401, or
        raises an exception that surfaces a 401, the SDK refreshes the
        JWT once and re-invokes ``fn`` exactly once.

        A second 401 is surfaced to the caller as-is — no retry loops.
        """
        self.ensure_token()
        try:
            result = fn(self.client)
        except Exception as exc:
            if not _is_unauthorized(exc):
                raise
            self._cached = None
            self.refresh()
            return fn(self.client)
        if _result_is_unauthorized(result):
            self._cached = None
            self.refresh()
            return fn(self.client)
        return result

    # ---- High-level workflows (parity with sdk-java / sdk-ts) ----

    def get_account(self):
        """Read the authenticated account's tier and limits."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_account(self)

    def get_account_usage(self):
        """Read the authenticated account's current resource and storage usage."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_account_usage(self)

    def start_live(self, strategy_id: str, request):
        from qtsurfer_sdk import _workflows as wf

        return wf.start_live(self, strategy_id, request)

    def attach_live_source(self, run_id: str, request):
        from qtsurfer_sdk import _workflows as wf

        return wf.attach_live_source(self, run_id, request)

    def detach_live_source(self, run_id: str, attachment_id: str):
        from qtsurfer_sdk import _workflows as wf

        return wf.detach_live_source(self, run_id, attachment_id)

    def get_live(self, strategy_id: str):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live(self, strategy_id)

    def stop_live(self, strategy_id: str):
        from qtsurfer_sdk import _workflows as wf

        return wf.stop_live(self, strategy_id)

    def list_live(self, *, cursor: str | None = None, limit: int | None = None):
        from qtsurfer_sdk import _workflows as wf

        return wf.list_live(self, cursor=cursor, limit=limit)

    def list_public_live(self, *, cursor: str | None = None, limit: int | None = None):
        """List publicly visible live runs."""
        from qtsurfer_sdk import _workflows as wf

        return wf.list_public_live(self, cursor=cursor, limit=limit)

    def get_live_run(self, run_id: str) -> LiveRunDetail | None:
        """Read an owned run by ID."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_run(self, run_id)

    def get_live_run_snapshot(
        self, run_id: str, *, if_none_match: str | None = None
    ) -> LiveRunSnapshot:
        """Read an owned run with its ETag or check whether it has changed."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_run_snapshot(self, run_id, if_none_match=if_none_match)

    def get_live_run_deliveries(
        self,
        run_id: str,
        *,
        status: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> SignalDeliveryPage | None:
        """Read one page of deliveries received by the run."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_run_deliveries(self, run_id, status=status, cursor=cursor, limit=limit)

    def get_live_run_instruments(
        self,
        run_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> LiveInstrumentPage | None:
        """Read one page of current and past instruments for the run."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_run_instruments(self, run_id, cursor=cursor, limit=limit)

    def get_live_run_trades(
        self,
        run_id: str,
        *,
        instrument: str | None = None,
        instrument_id: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> LiveTradePage | None:
        """Read one page of the run's closed paper trades."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_run_trades(
            self,
            run_id,
            instrument=instrument,
            instrument_id=instrument_id,
            cursor=cursor,
            limit=limit,
        )

    def get_next_live_run_deliveries(
        self, run_id: str, page: SignalDeliveryPage
    ) -> SignalDeliveryPage | None:
        """Read the next page of the run's deliveries when it exists."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_next_live_run_deliveries(self, run_id, page)

    def get_next_live_run_instruments(
        self, run_id: str, page: LiveInstrumentPage
    ) -> LiveInstrumentPage | None:
        """Read the next page of the run's instruments when it exists."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_next_live_run_instruments(self, run_id, page)

    def get_next_live_run_trades(self, run_id: str, page: LiveTradePage) -> LiveTradePage | None:
        """Read the next page of the run's trades when it exists."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_next_live_run_trades(self, run_id, page)

    def get_live_run_paper(self, run_id: str):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_run_paper(self, run_id)

    def get_live_run_paper_summary(
        self,
        run_id: str,
        *,
        windows: Sequence[str] | None = None,
        if_none_match: str | None = None,
    ) -> LivePaperSummarySnapshot:
        """Read paper totals per quote currency, optionally reusing a cached snapshot by ETag."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_run_paper_summary(
            self, run_id, windows=windows, if_none_match=if_none_match
        )

    def get_live_run_paper_equity(
        self,
        run_id: str,
        *,
        currency: str | None = None,
        instrument: str | None = None,
        measure: GetLiveRunPaperEquityMeasure | None = None,
        since_ms: int | None = None,
        out_mode: EquityCurveOutMode | None = None,
        resample: int | None = None,
        differential: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> LivePaperEquityCurve | None:
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_run_paper_equity(
            self,
            run_id,
            currency=currency,
            instrument=instrument,
            measure=measure,
            since_ms=since_ms,
            out_mode=out_mode,
            resample=resample,
            differential=differential,
            cursor=cursor,
            limit=limit,
        )

    def get_next_live_run_paper_equity(
        self, run_id: str, page: LivePaperEquityCurve
    ) -> LivePaperEquityCurve | None:
        from qtsurfer_sdk import _workflows as wf

        return wf.get_next_live_run_paper_equity(self, run_id, page)

    def get_live_run_paper_equity_curves(
        self,
        run_id: str,
        instruments: Sequence[str],
        *,
        measure: GetLiveRunPaperEquityMeasure | None = None,
        since_ms: int | None = None,
        out_mode: EquityCurveOutMode | None = None,
        resample: int | None = None,
        differential: bool | None = None,
    ) -> LivePaperEquityCurves | None:
        """Read several instruments' unpaged equity curves at once, in requested order."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_run_paper_equity_curves(
            self,
            run_id,
            instruments,
            measure=measure,
            since_ms=since_ms,
            out_mode=out_mode,
            resample=resample,
            differential=differential,
        )

    def send_live_command(
        self, run_id: str, command: str, *, properties: dict[str, object] | None = None
    ):
        from qtsurfer_sdk import _workflows as wf

        return wf.send_live_command(self, run_id, command, properties=properties)

    def update_live(self, run_id: str, request):
        from qtsurfer_sdk import _workflows as wf

        return wf.update_live(self, run_id, request)

    def update_live_params(self, run_id: str, request) -> LiveParamsUpdateResult | None:
        """Update parameters; a waiting run can omit the effective time."""
        from qtsurfer_sdk import _workflows as wf

        return wf.update_live_params(self, run_id, request)

    def get_live_signals(
        self,
        run_id: str,
        *,
        since_ms: int | None = None,
        instrument: str | None = None,
        signal_type: str | None = None,
        instrument_id: str | None = None,
        kind: str | None = None,
        order: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> LiveSignalPage | None:
        """Read recorded signals with optional comma-separated filters and order."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_live_signals(
            self,
            run_id,
            since_ms=since_ms,
            instrument=instrument,
            signal_type=signal_type,
            instrument_id=instrument_id,
            kind=kind,
            order=order,
            cursor=cursor,
            limit=limit,
        )

    def get_next_live_signals(self, run_id: str, page: LiveSignalPage) -> LiveSignalPage | None:
        from qtsurfer_sdk import _workflows as wf

        return wf.get_next_live_signals(self, run_id, page)

    def list_exchanges(self):
        """List the exchanges the platform serves."""
        from qtsurfer_sdk import _workflows as wf

        return wf.list_exchanges(self)

    def list_instruments(
        self, exchange_id: str, segment: str | None = None
    ) -> InstrumentCatalogueResponse | None:
        """Read a typed CEX instrument or DEX pool envelope for a discovered segment."""
        from qtsurfer_sdk import _workflows as wf

        return wf.list_instruments(self, exchange_id, segment)

    def get_exchange_listings(
        self,
        exchange_id: str,
        *,
        segment: ListExchangeListingsSegment | None = None,
        kind: str | None = None,
        symbol: str | None = None,
        since_ms: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ExchangeListingPage | None:
        """Read listing events newest first, subject to your plan's delay."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_exchange_listings(
            self,
            exchange_id,
            segment=segment,
            kind=kind,
            symbol=symbol,
            since_ms=since_ms,
            cursor=cursor,
            limit=limit,
        )

    def get_next_exchange_listings(
        self, exchange_id: str, page: ExchangeListingPage
    ) -> ExchangeListingPage | None:
        """Read a listing page's continuation without rebuilding its filters."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_next_exchange_listings(self, exchange_id, page)

    def compile_strategy(self, source: str):
        """Compile and register a Java strategy."""
        from qtsurfer_sdk import _workflows as wf

        return wf.compile_strategy(self, source)

    def validate_strategy(self, strategy_id: str):
        from qtsurfer_sdk import _workflows as wf

        return wf.validate_strategy(self, strategy_id)

    def get_strategy(self, strategy_id: str):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_strategy(self, strategy_id)

    def list_strategies(self, *, include_deleted: bool = False):
        from qtsurfer_sdk import _workflows as wf

        return wf.list_strategies(self, include_deleted=include_deleted)

    def delete_strategy(self, strategy_id: str):
        from qtsurfer_sdk import _workflows as wf

        return wf.delete_strategy(self, strategy_id)

    def get_strategy_code(self, strategy_id: str) -> str:
        from qtsurfer_sdk import _workflows as wf

        return wf.get_strategy_code(self, strategy_id)

    def prepare(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.prepare(self, **kwargs)

    def get_prepare_status(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_prepare_status(self, **kwargs)

    def execute(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.execute(self, **kwargs)

    def get_backtests(
        self,
        *,
        kind: str | BacktestKind | None = None,
        strategy_id: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> BacktestList | None:
        """Page your backtests, sweeps and sweep groups in submission order, newest first."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_backtests(
            self, kind=kind, strategy_id=strategy_id, limit=limit, cursor=cursor
        )

    def get_next_backtests(self, page: BacktestList) -> BacktestList | None:
        """Read the next history page, or return ``None`` after the last page."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_next_backtests(self, page)

    def get_backtest_result(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_backtest_result(self, **kwargs)

    def cancel_backtest(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.cancel_backtest(self, **kwargs)

    def sweep(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.sweep(self, **kwargs)

    def validate_sweep(
        self, *, exchange_id: str, type_: str, request_id: str, body: ExecuteSweepRequest
    ) -> SweepValidation | None:
        """Check a prepared sweep without submitting it or consuming quota."""
        from qtsurfer_sdk import _workflows as wf

        return wf.validate_sweep(
            self, exchange_id=exchange_id, type_=type_, request_id=request_id, body=body
        )

    def get_sweep_result(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_sweep_result(self, **kwargs)

    def get_sweep_sensitivity(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_sweep_sensitivity(self, **kwargs)

    def get_sweep_run_equity_curve(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_sweep_run_equity_curve(self, **kwargs)

    def cancel_sweep(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.cancel_sweep(self, **kwargs)

    def sweep_group(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.sweep_group(self, **kwargs)

    def validate_sweep_group(
        self, *, type_: str, body: ExecuteSweepGroupRequest
    ) -> SweepGroupValidation | None:
        """Check a sweep group without submitting jobs or consuming execution quota."""
        from qtsurfer_sdk import _workflows as wf

        return wf.validate_sweep_group(self, type_=type_, body=body)

    def get_sweep_group_result(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_sweep_group_result(self, **kwargs)

    def cancel_sweep_group(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.cancel_sweep_group(self, **kwargs)

    def create_dataset(
        self, *, name: str, instrument: str, collection_id: str | None = None
    ) -> DatasetCreated | None:
        """Create a dataset and its first upload session."""
        from qtsurfer_sdk import _workflows as wf

        return wf.create_dataset(
            self, name=name, instrument=instrument, collection_id=collection_id
        )

    def list_datasets(
        self, *, include_deleted: bool = False, collection_id: str | None = None
    ) -> ListDatasetsResponse200 | None:
        """Filter by collection id or by ``"none"`` for root datasets."""
        from qtsurfer_sdk import _workflows as wf

        return wf.list_datasets(self, include_deleted=include_deleted, collection_id=collection_id)

    def get_dataset(self, dataset_id: str):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_dataset(self, dataset_id)

    def delete_dataset(self, dataset_id: str):
        from qtsurfer_sdk import _workflows as wf

        return wf.delete_dataset(self, dataset_id)

    def create_collection(self, *, name: str, description: str | None = None) -> Collection | None:
        """Create a dataset collection."""
        from qtsurfer_sdk import _workflows as wf

        return wf.create_collection(self, name=name, description=description)

    def get_collections(self) -> CollectionList | None:
        """List this account's dataset collections."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_collections(self)

    def get_collection(self, collection_id: str) -> Collection | None:
        """Read one dataset collection."""
        from qtsurfer_sdk import _workflows as wf

        return wf.get_collection(self, collection_id)

    def update_collection(
        self,
        collection_id: str,
        *,
        name: str | Unset = UNSET,
        description: str | None | Unset = UNSET,
    ) -> Collection | None:
        """Rename a collection or change its description. Pass None to clear the description."""
        from qtsurfer_sdk import _workflows as wf

        return wf.update_collection(self, collection_id, name=name, description=description)

    def delete_collection(self, collection_id: str) -> CollectionDeleted | None:
        """Delete a collection and return its datasets to the root."""
        from qtsurfer_sdk import _workflows as wf

        return wf.delete_collection(self, collection_id)

    def move_dataset(
        self, dataset_id: str, *, collection_id: str | None
    ) -> DatasetWithLinks | None:
        """Move a dataset into a collection. Pass None to return it to the root."""
        from qtsurfer_sdk import _workflows as wf

        return wf.move_dataset(self, dataset_id, collection_id=collection_id)

    def open_dataset_upload(self, dataset_id: str):
        """Open the dataset's pending upload session or its next version's session."""
        from qtsurfer_sdk import _workflows as wf

        return wf.open_dataset_upload(self, dataset_id)

    def upload_dataset_file(self, upload, source):
        """PUT a local binary source to a dataset upload session's presigned URL."""
        from qtsurfer_sdk import _workflows as wf

        return wf.upload_dataset_file(upload, source)

    def finalize_dataset_upload(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.finalize_dataset_upload(self, **kwargs)

    def get_dataset_upload(self, **kwargs):
        from qtsurfer_sdk import _workflows as wf

        return wf.get_dataset_upload(self, **kwargs)


def auth(
    apikey: str | None = None,
    *,
    base_url: str = DEFAULT_BASE_URL,
    store: TokenStore | None = None,
) -> AuthenticatedSession:
    """Exchange a long-lived API key for an authenticated session.

    If ``apikey`` is ``None`` or empty, the SDK reads
    ``QTSURFER_APIKEY`` from the environment. The returned
    :class:`AuthenticatedSession` caches the JWT (in memory by default,
    or in the provided :class:`TokenStore`), exposes the underlying
    ``qtsurfer-api-client`` ``AuthenticatedClient`` via
    :attr:`AuthenticatedSession.client`, and transparently refreshes
    the JWT on 401 via :meth:`AuthenticatedSession.call`.

    :param apikey: Long-lived API key. When omitted, read from
        ``QTSURFER_APIKEY``.
    :param base_url: API base URL. Defaults to
        ``https://api.qtsurfer.net/v1`` (staging beta).
    :param store: Custom :class:`TokenStore`. Defaults to
        :class:`InMemoryTokenStore`.
    :raises QTSAuthError: when no apikey is available, or the initial JWT
        exchange fails.
    """
    resolved = _resolve_apikey(apikey)
    session = AuthenticatedSession(resolved, base_url=base_url, store=store)
    session.ensure_token()
    return session


def _resolve_apikey(explicit: str | None) -> str:
    if explicit and explicit.strip():
        return explicit
    env = os.environ.get(APIKEY_ENV_VAR)
    if env and env.strip():
        return env
    raise QTSAuthError(f"auth() requires an apikey (argument or {APIKEY_ENV_VAR} env var)")


def _result_is_unauthorized(result: object) -> bool:
    """Detect a 401 across the response types callers commonly return.

    * The generated ``qtsurfer-api-client`` ``Response`` (``*_detailed``).
    * Raw ``httpx.Response`` (when callers reach into ``client.get_httpx_client()``).
    * Any other object exposing a numeric ``status_code`` attribute.
    """
    status = getattr(result, "status_code", None)
    return status == 401


def _is_unauthorized(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None)
    if status == 401:
        return True
    status = getattr(exc, "status", None)
    if status == 401:
        return True
    cause = exc.__cause__
    if cause is not None and getattr(cause, "status_code", None) == 401:
        return True
    return False


@dataclass(frozen=True)
class PlanCatalogueSnapshot:
    """A public plan catalogue or an unchanged response, with its current ETag."""

    catalogue: PlanList | None
    etag: str | None
    not_modified: bool


def get_plans(*, base_url: str = DEFAULT_BASE_URL) -> PlanList | None:
    """Read the public catalogue of plan limits without credentials."""
    return get_plans_snapshot(base_url=base_url).catalogue


def get_plans_snapshot(
    *, base_url: str = DEFAULT_BASE_URL, if_none_match: str | None = None
) -> PlanCatalogueSnapshot:
    """Read the public catalogue with its ETag or revalidate a cached copy."""
    from qtsurfer.api.client.api.account import list_plans

    from qtsurfer_sdk._workflows import _parsed_response

    with Client(base_url=base_url) as client:
        response = list_plans.sync_detailed(
            client=client, if_none_match=if_none_match if if_none_match is not None else UNSET
        )
    etag = response.headers.get("ETag")
    if response.status_code == 304:
        return PlanCatalogueSnapshot(None, etag, not_modified=True)
    parsed = _parsed_response(response)
    return PlanCatalogueSnapshot(
        parsed if isinstance(parsed, PlanList) else None, etag, not_modified=False
    )
