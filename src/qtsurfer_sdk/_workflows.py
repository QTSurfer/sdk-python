"""High-level workflows for :class:`AuthenticatedSession`.

Adds the parity surface with the Java / TypeScript SDKs: strategy
management, catalog, backtest, sweep, and dataset workflows — each built
on the generated ``qtsurfer-api-client`` and routed through
:meth:`AuthenticatedSession.call` for refresh-on-401.

The methods here are thin, typed wrappers. They return the generated
client's model objects directly (``AcceptedJob``, ``ReturnMap``,
``SweepRunRow``, ``DatasetCreated``, ...) so a consumer gets full typed
data without the SDK hiding the API shape.
"""

from __future__ import annotations

import math
import shutil
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, NoReturn, TypeVar, cast
from urllib.parse import parse_qs, urlparse, urlsplit, urlunsplit

import httpx
from qtsurfer.api.client import AuthenticatedClient
from qtsurfer.api.client._generated.models import (
    Account,
    AccountUsage,
    AttachContext,
    AttachLiveSourceRequest,
    BacktestKind,
    BacktestList,
    CancelSweepGroupResponse200,
    Collection,
    CollectionCreateRequest,
    CollectionDeleted,
    CollectionList,
    CollectionUpdateRequest,
    CompileStrategyResponse200,
    CreateDatasetBody,
    DatasetCreated,
    DatasetMoveRequest,
    DatasetUploadSession,
    DatasetWithLinks,
    DataSourceType,
    EquityCurveOutMode,
    ErrorNextCall,
    ExchangeListingPage,
    ExecuteBacktestBody,
    ExecuteBacktestBodyParams,
    ExecuteSweepGroupAccepted,
    ExecuteSweepGroupRequest,
    ExecuteSweepGroupResult,
    ExecuteSweepRequest,
    GetLiveRunPaperEquityMeasure,
    GetLiveRunSignalsOrder,
    InstrumentListResponse,
    InsufficientScopeError,
    ListDatasetsResponse200,
    ListExchangeListingsSegment,
    LiveAttachmentAccepted,
    LiveCommandResult,
    LiveInstrumentPage,
    LiveListResponse,
    LivePaper,
    LivePaperEquityCurve,
    LivePaperEquityCurves,
    LivePaperSummary,
    LiveParamsUpdateResult,
    LiveRun,
    LiveRunDetail,
    LiveRunWithStream,
    LiveSignalPage,
    LiveTradePage,
    PoolListResponse,
    PrepareRequest,
    PublicLiveListResponse,
    SendLiveCommandRequest,
    SendLiveCommandRequestProperties,
    SignalDeliveryPage,
    StartLiveRequest,
    SweepBaseConfig,
    SweepGroupValidation,
    SweepSpecRequest,
    SweepSpecRequestObjective,
    SweepSpecRequestParams,
    SweepSpecRequestSampler,
    SweepValidation,
    UpdateLiveParamsRequest,
    UpdateLiveParamsRequestParams,
    UpdateLiveRequest,
    WalkForwardRequest,
)
from qtsurfer.api.client._generated.types import UNSET, Response, Unset
from qtsurfer.api.client.models import GetSweepGroupResultRank

from qtsurfer_sdk._errors import (
    QTSCompileError,
    QTSError,
    QTSInsufficientScopeError,
    QTSLiveSignalCursorExpiredError,
    QTSUploadError,
)

if TYPE_CHECKING:
    from qtsurfer_sdk._session import AuthenticatedSession

T = TypeVar("T")


def _parsed_call(
    session: AuthenticatedSession,
    fn: Callable[[AuthenticatedClient], Response[T]],
) -> T | None:
    """Run a generated detailed call so the session can observe and refresh a 401.

    A documented error status whose body is not the API's JSON error (a gateway's ``429`` with
    no body, an HTML page, JSON without ``code``) still raises :class:`QTSError`, with its
    ``status`` and ``retry_after``, instead of the generated parser's ``KeyError`` or
    ``ValueError``.
    """
    session._forget_response()
    try:
        response = session.call(fn)
    except (KeyError, TypeError, ValueError) as exc:
        raw = session._last_response()
        if raw is None or raw.is_success:
            raise
        _raise_http_error(raw.status_code, raw.headers, None, cause=exc)
    return _parsed_response(response)


def _parsed_response(response: Response[T]) -> T | None:
    if not 200 <= response.status_code < 300:
        _raise_http_error(response.status_code, response.headers, response.parsed)
    return cast(T | None, response.parsed)


def _raise_http_error(
    status_code: int,
    headers: Mapping[str, str],
    error: object,
    *,
    cause: BaseException | None = None,
) -> NoReturn:
    message = getattr(error, "message", None) or f"HTTP {status_code}"
    reason = getattr(error, "reason", None)
    field = getattr(error, "field", None)
    next_call = getattr(error, "next_", None)
    required = getattr(error, "required", None)
    retryable = getattr(error, "retryable", None)
    upgrade_url = getattr(error, "upgrade_url", None)
    if isinstance(required, str):
        raise QTSInsufficientScopeError(message, required=required, status=status_code)
    raise QTSError(
        message,
        status=status_code,
        cause=cause,
        reason=reason if isinstance(reason, str) else None,
        field=field if isinstance(field, str) else None,
        next_call=next_call if isinstance(next_call, ErrorNextCall) else None,
        retry_after=headers.get("Retry-After") or headers.get("retry-after"),
        retryable=retryable if isinstance(retryable, bool) else None,
        upgrade_url=upgrade_url if isinstance(upgrade_url, str) else None,
    )


def _attach_context(value: Mapping[str, str | int | float | bool] | None) -> AttachContext | Unset:
    """Build the request's ``attachContext`` map, or leave the field out."""
    return AttachContext.from_dict(dict(value)) if value is not None else UNSET


def _execute_params(
    value: Mapping[str, int | float | str | bool] | None,
) -> ExecuteBacktestBodyParams | Unset:
    """Build the request's ``params`` vector, or leave the field out.

    Only what costs nothing is checked here: every value must be a number, text or boolean.
    A list or mapping is a sweep axis, and ``None`` is not a value (leave the key out). The
    server applies its own limits (entry count, key names, declared properties). An empty
    mapping is the same as no vector and is not sent.
    """
    if not value:
        return UNSET
    for name, item in value.items():
        if not isinstance(item, (bool, int, float, str)):
            raise ValueError(
                f"params[{name!r}] must be a number, text or boolean, not {type(item).__name__}:"
                " a list is a sweep axis (use sweep()) and None is not a value (leave the key out)"
            )
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError(f"params[{name!r}] must be a finite number, not {item!r}")
    return ExecuteBacktestBodyParams.from_dict(dict(value))


# ---------------------------------------------------------------- catalog


def get_account(session: AuthenticatedSession) -> Account | None:
    """Read the authenticated account's tier and limits."""
    from qtsurfer.api.client._generated.api.account import get_account

    return _parsed_call(session, lambda c: get_account.sync_detailed(client=c))


def get_account_usage(session: AuthenticatedSession) -> AccountUsage | None:
    """Read the authenticated account's current resource and storage usage."""
    from qtsurfer.api.client._generated.api.account import get_account_usage

    return _parsed_call(session, lambda c: get_account_usage.sync_detailed(client=c))


def get_exchange_listings(
    session: AuthenticatedSession,
    exchange_id: str,
    *,
    segment: ListExchangeListingsSegment | None = None,
    kind: str | None = None,
    symbol: str | None = None,
    since_ms: int | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> ExchangeListingPage | None:
    """Read listing events newest first, subject to the delay of the session's plan."""
    from qtsurfer.api.client.api.exchange import list_exchange_listings

    parsed = _parsed_call(
        session,
        lambda c: list_exchange_listings.sync_detailed(
            exchange_id,
            client=c,
            segment=segment if segment is not None else UNSET,
            kind=kind if kind is not None else UNSET,
            symbol=symbol if symbol is not None else UNSET,
            since_ms=since_ms if since_ms is not None else UNSET,
            cursor=cursor if cursor is not None else UNSET,
            limit=limit if limit is not None else UNSET,
        ),
    )
    return parsed if isinstance(parsed, ExchangeListingPage) else None


def get_next_exchange_listings(
    session: AuthenticatedSession, exchange_id: str, page: ExchangeListingPage
) -> ExchangeListingPage | None:
    """Read the next page from the same exchange, preserving its original filters."""
    query = _continuation_query(page)
    if query is None:
        return None
    return get_exchange_listings(
        session,
        exchange_id,
        segment=ListExchangeListingsSegment(query["segment"]) if "segment" in query else None,
        kind=query.get("kind"),
        symbol=query.get("symbol"),
        since_ms=int(query["sinceMs"]) if "sinceMs" in query else None,
        cursor=query["cursor"],
        limit=int(query["limit"]) if "limit" in query else None,
    )


@dataclass(frozen=True)
class LiveRunSnapshot:
    """A run snapshot or an unchanged response, with the current ETag when supplied."""

    run: LiveRunDetail | None
    etag: str | None
    not_modified: bool


@dataclass(frozen=True)
class LivePaperSummarySnapshot:
    """A paper summary or an unchanged response, with the current ETag when supplied."""

    summary: LivePaperSummary | None
    etag: str | None
    not_modified: bool


def get_live_run(session: AuthenticatedSession, run_id: str) -> LiveRunDetail | None:
    """Read an owned run directly by ID, including completed runs."""
    return get_live_run_snapshot(session, run_id).run


def get_live_run_snapshot(
    session: AuthenticatedSession, run_id: str, *, if_none_match: str | None = None
) -> LiveRunSnapshot:
    """Read a run and its ETag, or report that the cached snapshot is unchanged."""
    from qtsurfer.api.client.api.live_execution import get_live_run as endpoint

    response = session.call(
        lambda c: endpoint.sync_detailed(
            run_id, client=c, if_none_match=if_none_match if if_none_match is not None else UNSET
        )
    )
    etag = response.headers.get("ETag")
    if response.status_code == 304:
        return LiveRunSnapshot(None, etag, not_modified=True)
    parsed = _parsed_response(response)
    return LiveRunSnapshot(
        parsed if isinstance(parsed, LiveRunDetail) else None, etag, not_modified=False
    )


def get_live_run_deliveries(
    session: AuthenticatedSession,
    run_id: str,
    *,
    status: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> SignalDeliveryPage | None:
    """Page through deliveries received by the run across all its subscriptions."""
    from qtsurfer.api.client.api.live_execution import list_live_run_deliveries as endpoint

    parsed = _parsed_call(
        session,
        lambda c: endpoint.sync_detailed(
            run_id,
            client=c,
            status=status if status is not None else UNSET,
            cursor=cursor if cursor is not None else UNSET,
            limit=limit if limit is not None else UNSET,
        ),
    )
    return parsed if isinstance(parsed, SignalDeliveryPage) else None


def get_live_run_instruments(
    session: AuthenticatedSession,
    run_id: str,
    *,
    cursor: str | None = None,
    limit: int | None = None,
) -> LiveInstrumentPage | None:
    """Page through current and past instruments, with current ones first."""
    from qtsurfer.api.client.api.live_execution import list_live_run_instruments as endpoint

    parsed = _parsed_call(
        session,
        lambda c: endpoint.sync_detailed(
            run_id,
            client=c,
            cursor=cursor if cursor is not None else UNSET,
            limit=limit if limit is not None else UNSET,
        ),
    )
    return parsed if isinstance(parsed, LiveInstrumentPage) else None


def get_live_run_trades(
    session: AuthenticatedSession,
    run_id: str,
    *,
    instrument: str | None = None,
    instrument_id: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> LiveTradePage | None:
    """Page through closed paper trades, newest first."""
    from qtsurfer.api.client.api.live_execution import list_live_run_trades as endpoint

    parsed = _parsed_call(
        session,
        lambda c: endpoint.sync_detailed(
            run_id,
            client=c,
            instrument=instrument if instrument is not None else UNSET,
            instrument_id=instrument_id if instrument_id is not None else UNSET,
            cursor=cursor if cursor is not None else UNSET,
            limit=limit if limit is not None else UNSET,
        ),
    )
    return parsed if isinstance(parsed, LiveTradePage) else None


def _continuation_query(
    page: (
        BacktestList
        | ExchangeListingPage
        | SignalDeliveryPage
        | LiveInstrumentPage
        | LiveTradePage
        | LiveSignalPage
    ),
) -> dict[str, str] | None:
    next_link = getattr(page.field_links, "next_", None)
    href = getattr(next_link, "href", None)
    if not href:
        return None
    query = {name: values[0] for name, values in parse_qs(urlparse(href).query).items()}
    if not query.get("cursor"):
        raise ValueError("Continuation link has no cursor")
    return query


def get_next_live_run_deliveries(
    session: AuthenticatedSession, run_id: str, page: SignalDeliveryPage
) -> SignalDeliveryPage | None:
    """Follow a delivery page's next link with the same status filter."""
    query = _continuation_query(page)
    if query is None:
        return None
    return get_live_run_deliveries(
        session,
        run_id,
        cursor=query["cursor"],
        status=query.get("status"),
        limit=int(query["limit"]) if "limit" in query else None,
    )


def get_next_live_run_instruments(
    session: AuthenticatedSession, run_id: str, page: LiveInstrumentPage
) -> LiveInstrumentPage | None:
    """Follow an instrument page's next link."""
    query = _continuation_query(page)
    if query is None:
        return None
    return get_live_run_instruments(
        session,
        run_id,
        cursor=query["cursor"],
        limit=int(query["limit"]) if "limit" in query else None,
    )


def get_next_live_run_trades(
    session: AuthenticatedSession, run_id: str, page: LiveTradePage
) -> LiveTradePage | None:
    """Follow a trade page's next link with the same instrument filter."""
    query = _continuation_query(page)
    if query is None:
        return None
    return get_live_run_trades(
        session,
        run_id,
        cursor=query["cursor"],
        instrument=query.get("instrument"),
        instrument_id=query.get("instrumentId"),
        limit=int(query["limit"]) if "limit" in query else None,
    )


def get_live_run_paper(session: AuthenticatedSession, run_id: str) -> LivePaper | None:
    """Read the latest simulated account balances, positions, and KPIs for a paper run."""
    from qtsurfer.api.client._generated.api.live_execution import get_live_run_paper

    return cast(
        LivePaper | None,
        _parsed_call(session, lambda c: get_live_run_paper.sync_detailed(run_id, client=c)),
    )


def get_live_run_paper_summary(
    session: AuthenticatedSession,
    run_id: str,
    *,
    windows: Sequence[str] | None = None,
    if_none_match: str | None = None,
) -> LivePaperSummarySnapshot:
    """Read per-currency totals and optional rolling windows ending at the run's as-of time."""
    from qtsurfer.api.client.api.live_execution import get_live_run_paper_summary as endpoint

    response = session.call(
        lambda c: endpoint.sync_detailed(
            run_id,
            client=c,
            windows=",".join(windows) if windows is not None else UNSET,
            if_none_match=if_none_match if if_none_match is not None else UNSET,
        )
    )
    etag = response.headers.get("ETag")
    if response.status_code == 304:
        return LivePaperSummarySnapshot(None, etag, not_modified=True)
    parsed = _parsed_response(response)
    return LivePaperSummarySnapshot(
        parsed if isinstance(parsed, LivePaperSummary) else None, etag, not_modified=False
    )


def get_live_run_paper_equity(
    session: AuthenticatedSession,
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
    """Read one oldest-first page of simulated paper equity history."""
    from qtsurfer.api.client._generated.api.live_execution import get_live_run_paper_equity

    return cast(
        LivePaperEquityCurve | None,
        _parsed_call(
            session,
            lambda c: get_live_run_paper_equity.sync_detailed(
                run_id,
                client=c,
                currency=currency if currency is not None else UNSET,
                instrument=instrument if instrument is not None else UNSET,
                measure=measure if measure is not None else UNSET,
                since_ms=since_ms if since_ms is not None else UNSET,
                out_mode=out_mode if out_mode is not None else UNSET,
                resample=resample if resample is not None else UNSET,
                differential=differential if differential is not None else UNSET,
                cursor=cursor if cursor is not None else UNSET,
                limit=limit if limit is not None else UNSET,
            ),
        ),
    )


def get_live_run_paper_equity_curves(
    session: AuthenticatedSession,
    run_id: str,
    instruments: Sequence[str],
    *,
    measure: GetLiveRunPaperEquityMeasure | None = None,
    since_ms: int | None = None,
    out_mode: EquityCurveOutMode | None = None,
    resample: int | None = None,
    differential: bool | None = None,
) -> LivePaperEquityCurves | None:
    """Read an unpaged batch of curves, in instrument order and with shared shape options."""
    from qtsurfer.api.client.api.live_execution import get_live_run_paper_equity as endpoint

    parsed = _parsed_call(
        session,
        lambda c: endpoint.sync_detailed(
            run_id,
            client=c,
            instruments=",".join(instruments),
            measure=measure if measure is not None else UNSET,
            since_ms=since_ms if since_ms is not None else UNSET,
            out_mode=out_mode if out_mode is not None else UNSET,
            resample=resample if resample is not None else UNSET,
            differential=differential if differential is not None else UNSET,
            limit=UNSET,
        ),
    )
    return parsed if isinstance(parsed, LivePaperEquityCurves) else None


def get_next_live_run_paper_equity(
    session: AuthenticatedSession, run_id: str, page: LivePaperEquityCurve
) -> LivePaperEquityCurve | None:
    """Follow a paper-equity page's next link while retaining its query filters."""
    links = page.field_links
    next_link = getattr(links, "next_", None)
    href = getattr(next_link, "href", None)
    if not href:
        return None
    query = parse_qs(urlparse(href).query)
    cursor = query.get("cursor", [None])[0]
    if not cursor:
        raise ValueError("Paper equity continuation link has no cursor")
    since_ms = query.get("sinceMs", [None])[0]
    measure = query.get("measure", [None])[0]
    out_mode = query.get("outMode", [None])[0]
    resample = query.get("resample", [None])[0]
    differential = query.get("differential", [None])[0]
    limit = query.get("limit", [None])[0]
    return get_live_run_paper_equity(
        session,
        run_id,
        currency=query.get("currency", [None])[0],
        instrument=query.get("instrument", [None])[0],
        measure=GetLiveRunPaperEquityMeasure(measure) if measure else None,
        since_ms=int(since_ms) if since_ms is not None else None,
        out_mode=EquityCurveOutMode(out_mode) if out_mode else None,
        resample=int(resample) if resample else None,
        differential=differential.lower() == "true" if differential else None,
        cursor=cursor,
        limit=int(limit) if limit else None,
    )


def send_live_command(
    session: AuthenticatedSession,
    run_id: str,
    command: str,
    *,
    properties: Mapping[str, Any] | None = None,
) -> LiveCommandResult | None:
    """Send a transient command to an owned running strategy without restarting it."""
    from qtsurfer.api.client._generated.api.live_execution import send_live_command

    request_properties = None
    if properties is not None:
        request_properties = SendLiveCommandRequestProperties.from_dict(dict(properties))
    body = SendLiveCommandRequest(command=command)
    if request_properties is not None:
        body.properties = request_properties
    return cast(
        LiveCommandResult | None,
        _parsed_call(
            session, lambda c: send_live_command.sync_detailed(run_id, client=c, body=body)
        ),
    )


def start_live(
    session: AuthenticatedSession, strategy_id: str, request: StartLiveRequest
) -> LiveRunWithStream | None:
    """Start a live run and return its stream-aware response, including sandbox duration."""
    from qtsurfer.api.client._generated.api.live_execution import start_live

    return cast(
        LiveRunWithStream | None,
        _parsed_call(
            session, lambda c: start_live.sync_detailed(strategy_id, client=c, body=request)
        ),
    )


def attach_live_source(
    session: AuthenticatedSession, run_id: str, request: AttachLiveSourceRequest
) -> LiveAttachmentAccepted | None:
    """Attach another market-data source to a live run."""
    from qtsurfer.api.client._generated.api.live_execution import attach_live_source

    return cast(
        LiveAttachmentAccepted | None,
        _parsed_call(
            session,
            lambda c: attach_live_source.sync_detailed(run_id, client=c, body=request),
        ),
    )


def detach_live_source(
    session: AuthenticatedSession, run_id: str, attachment_id: str
) -> LiveAttachmentAccepted | None:
    """Detach a source while leaving the live run active."""
    from qtsurfer.api.client._generated.api.live_execution import detach_live_source

    return cast(
        LiveAttachmentAccepted | None,
        _parsed_call(
            session,
            lambda c: detach_live_source.sync_detailed(run_id, attachment_id, client=c),
        ),
    )


def get_live(session: AuthenticatedSession, strategy_id: str) -> LiveRunWithStream | None:
    from qtsurfer.api.client._generated.api.live_execution import get_live

    return cast(
        LiveRunWithStream | None,
        _parsed_call(session, lambda c: get_live.sync_detailed(strategy_id, client=c)),
    )


def stop_live(session: AuthenticatedSession, strategy_id: str) -> LiveRun | None:
    from qtsurfer.api.client._generated.api.live_execution import stop_live

    return cast(
        LiveRun | None,
        _parsed_call(session, lambda c: stop_live.sync_detailed(strategy_id, client=c)),
    )


def list_live(
    session: AuthenticatedSession, *, cursor: str | None = None, limit: int | None = None
) -> LiveListResponse | None:
    from qtsurfer.api.client._generated.api.live_execution import list_live

    return cast(
        LiveListResponse | None,
        _parsed_call(
            session,
            lambda c: list_live.sync_detailed(
                client=c,
                cursor=cursor if cursor is not None else UNSET,
                limit=limit if limit is not None else UNSET,
            ),
        ),
    )


def list_public_live(
    session: AuthenticatedSession, *, cursor: str | None = None, limit: int | None = None
) -> PublicLiveListResponse | None:
    """List publicly visible live runs."""
    from qtsurfer.api.client._generated.api.live_execution import list_public_live

    return cast(
        PublicLiveListResponse | None,
        _parsed_call(
            session,
            lambda c: list_public_live.sync_detailed(
                client=c,
                cursor=cursor if cursor is not None else UNSET,
                limit=limit if limit is not None else UNSET,
            ),
        ),
    )


def update_live(session: AuthenticatedSession, run_id: str, request: UpdateLiveRequest):
    from qtsurfer.api.client._generated.api.live_execution import update_live

    return _parsed_call(
        session, lambda c: update_live.sync_detailed(run_id, client=c, body=request)
    )


def update_live_params(
    session: AuthenticatedSession, run_id: str, request: Mapping[str, Any] | UpdateLiveParamsRequest
) -> LiveParamsUpdateResult | None:
    """Update parameters; waiting runs omit the effective time."""
    from qtsurfer.api.client._generated.api.live_execution import update_live_params

    body = (
        request
        if isinstance(request, UpdateLiveParamsRequest)
        else UpdateLiveParamsRequest(params=UpdateLiveParamsRequestParams.from_dict(dict(request)))
    )
    result = _parsed_call(
        session, lambda c: update_live_params.sync_detailed(run_id, client=c, body=body)
    )
    return cast(LiveParamsUpdateResult | None, result)


def get_live_signals(
    session: AuthenticatedSession,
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
    from qtsurfer.api.client._generated.api.live_execution import get_live_run_signals

    response = session.call(
        lambda c: get_live_run_signals.sync_detailed(
            run_id,
            client=c,
            since_ms=since_ms if since_ms is not None else UNSET,
            instrument=instrument if instrument is not None else UNSET,
            type_=signal_type if signal_type is not None else UNSET,
            instrument_id=instrument_id if instrument_id is not None else UNSET,
            kind=kind if kind is not None else UNSET,
            order=GetLiveRunSignalsOrder(order) if order is not None else UNSET,
            cursor=cursor if cursor is not None else UNSET,
            limit=limit if limit is not None else UNSET,
        )
    )
    if response.status_code == 410:
        error = response.parsed
        available_since_ms = None
        error_message = getattr(error, "message", None)
        if error_message:
            import re

            match = re.search(r"availableSinceMs\D+(\d+)", error_message)
            if match:
                available_since_ms = int(match.group(1))
        raise QTSLiveSignalCursorExpiredError(
            error_message or "Live signal cursor expired; restart without cursor.",
            available_since_ms=available_since_ms,
        )
    parsed = _parsed_response(response)
    return parsed if isinstance(parsed, LiveSignalPage) else None


def get_next_live_signals(
    session: AuthenticatedSession, run_id: str, page: LiveSignalPage
) -> LiveSignalPage | None:
    query = _continuation_query(page)
    if query is None:
        return None
    return get_live_signals(
        session,
        run_id,
        since_ms=int(query["sinceMs"]) if "sinceMs" in query else None,
        instrument=query.get("instrument"),
        signal_type=query.get("type"),
        instrument_id=query.get("instrumentId"),
        kind=query.get("kind"),
        order=query.get("order"),
        cursor=query["cursor"],
        limit=int(query["limit"]) if "limit" in query else None,
    )


def list_exchanges(session: AuthenticatedSession):
    """List the exchanges the platform serves."""
    from qtsurfer.api.client._generated.api.exchange import list_exchanges

    return _parsed_call(session, lambda c: list_exchanges.sync_detailed(client=c))


def list_instruments(
    session: AuthenticatedSession, exchange_id: str, segment: str | None = None
) -> InstrumentListResponse | PoolListResponse | None:
    """Read a CEX instrument or DEX pool envelope; ``meta.venue_type`` identifies it.

    Omit ``segment`` for the exchange's default; otherwise use one of its discovered
    segments. Missing market fields are ``UNSET`` rather than ``None``.
    """
    from qtsurfer.api.client._generated.api.exchange import (
        list_instruments,
        list_segment_instruments,
    )

    if segment:
        return cast(
            InstrumentListResponse | PoolListResponse | None,
            _parsed_call(
                session,
                lambda c: list_segment_instruments.sync_detailed(exchange_id, segment, client=c),
            ),
        )
    return cast(
        InstrumentListResponse | PoolListResponse | None,
        _parsed_call(session, lambda c: list_instruments.sync_detailed(exchange_id, client=c)),
    )


# -------------------------------------------------------------- strategies


def compile_strategy(session: AuthenticatedSession, source: str):
    """Compile and register a Java strategy; returns ``CompileStrategyResponse200``."""
    # POST /strategy takes raw text; the generated client has no typed
    # text/plain endpoint, so hit it via the session's httpx client.
    resp = session.call(
        lambda c: c.get_httpx_client().post(
            f"{session.base_url}/strategy",
            content=source.encode(),
            headers={"Content-Type": "text/plain"},
        )
    )
    if resp.status_code != 200:
        if resp.status_code == 403:
            try:
                error = InsufficientScopeError.from_dict(resp.json())
            except (KeyError, TypeError, ValueError):
                pass
            else:
                raise QTSInsufficientScopeError(error.message, required=error.required)
        raise QTSCompileError(
            f"compile failed: HTTP {resp.status_code}: {resp.text[:300]}",
            status=resp.status_code,
            retry_after=resp.headers.get("Retry-After"),
        )
    return CompileStrategyResponse200.from_dict(resp.json())


def validate_strategy(session: AuthenticatedSession, strategy_id: str):
    """Ask the platform to check a registered strategy can actually run."""
    from qtsurfer.api.client._generated.api.strategy import validate_strategy

    return _parsed_call(session, lambda c: validate_strategy.sync_detailed(strategy_id, client=c))


def get_strategy(session: AuthenticatedSession, strategy_id: str):
    """Read a strategy's recorded state (incl. validation verdict)."""
    from qtsurfer.api.client._generated.api.strategy import get_strategy

    return _parsed_call(session, lambda c: get_strategy.sync_detailed(strategy_id, client=c))


def list_strategies(session: AuthenticatedSession, *, include_deleted: bool = False):
    """List registered strategies, optionally including deleted entries."""
    from qtsurfer.api.client._generated.api.strategy import list_strategies

    return _parsed_call(
        session,
        lambda c: list_strategies.sync_detailed(client=c, include_deleted=include_deleted),
    )


def delete_strategy(session: AuthenticatedSession, strategy_id: str):
    """Release a registered strategy."""
    from qtsurfer.api.client._generated.api.strategy import delete_strategy

    return _parsed_call(session, lambda c: delete_strategy.sync_detailed(strategy_id, client=c))


def get_strategy_code(session: AuthenticatedSession, strategy_id: str) -> str:
    """Read back the exact source registered for a strategy."""
    from qtsurfer.api.client._generated.api.strategy import get_strategy_code

    resp = _parsed_call(session, lambda c: get_strategy_code.sync_detailed(strategy_id, client=c))
    return str(resp.code) if resp is not None else ""


# ---------------------------------------------------------------- backtest


def get_backtests(
    session: AuthenticatedSession,
    *,
    kind: str | BacktestKind | None = None,
    strategy_id: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> BacktestList | None:
    """Page the caller's backtests, sweeps and sweep groups, newest first."""
    from qtsurfer.api.client.api.backtesting import list_backtests

    parsed = _parsed_call(
        session,
        lambda client: list_backtests.sync_detailed(
            client=client,
            kind=BacktestKind(kind) if kind is not None else UNSET,
            strategy_id=strategy_id if strategy_id is not None else UNSET,
            limit=limit if limit is not None else UNSET,
            cursor=cursor if cursor is not None else UNSET,
        ),
    )
    return parsed if isinstance(parsed, BacktestList) else None


def get_next_backtests(session: AuthenticatedSession, page: BacktestList) -> BacktestList | None:
    """Read the next page, preserving the link's filters and page size."""
    query = _continuation_query(page)
    if query is None:
        return None
    return get_backtests(
        session,
        kind=query.get("kind"),
        strategy_id=query.get("strategyId"),
        limit=int(query["limit"]) if "limit" in query else None,
        cursor=query["cursor"],
    )


def prepare(
    session: AuthenticatedSession,
    *,
    exchange_id: str,
    type_: str | DataSourceType = "ticker",
    instrument: str | None = None,
    dataset_id: str | None = None,
    dataset_version_id: str | None = None,
    from_: str,
    to: str,
    cadence: str | None = None,
):
    """Enqueue a prepare task; returns the ``AcceptedJob`` with ``job_id``.

    Pass ``dataset_id`` instead of ``instrument`` for ``exchangeId=user``.
    """
    from qtsurfer.api.client._generated.api.backtesting import prepare_backtest

    body_kwargs: dict[str, Any] = {}
    if instrument:
        body_kwargs["instrument"] = instrument
    if dataset_id:
        body_kwargs["dataset_id"] = dataset_id
    if dataset_version_id:
        body_kwargs["dataset_version_id"] = dataset_version_id
    if cadence:
        body_kwargs["cadence"] = cadence
    body = PrepareRequest(from_=from_, to=to, **body_kwargs)
    ds = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda c: prepare_backtest.sync_detailed(exchange_id, ds, client=c, body=body),
    )


def get_prepare_status(session: AuthenticatedSession, *, exchange_id: str, type_: str, job_id: str):
    """Poll a prepare job; returns ``PrepareJobState``."""
    from qtsurfer.api.client._generated.api.backtesting import get_prepare_status

    ds = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda c: get_prepare_status.sync_detailed(exchange_id, ds, job_id, client=c),
    )


def execute(
    session: AuthenticatedSession,
    *,
    exchange_id: str,
    type_: str,
    prepare_job_id: str,
    strategy_id: str,
    store_signals: bool = False,
    base_config: SweepBaseConfig | None = None,
    params: Mapping[str, int | float | str | bool] | None = None,
    offset: str | None = None,
    attach_delay: str | None = None,
    attach_context: Mapping[str, str | int | float | bool] | None = None,
):
    """Run a compiled strategy, optionally attaching it late or selecting an execution emulator.

    ``params`` is one parameter vector for this run: a flat map of strategy property name to a
    number, text or boolean, applied without recompiling. Leave a property out to keep its
    default. A list is not accepted (``ValueError``); a range or list belongs to :func:`sweep`.
    It is part of the job: two vectors over one prepare are two jobs. An unknown property name
    fails the job on the server rather than running at the defaults.

    ``attach_context`` is a flat map of string, number or boolean values the strategy reads in
    ``onAttach``, as it reads a notice's data live. Changing the map creates another job.
    """
    from qtsurfer.api.client._generated.api.backtesting import execute_backtest

    body = ExecuteBacktestBody(
        prepare_job_id=prepare_job_id,
        strategy_id=strategy_id,
        store_signals=store_signals,
        base_config=base_config if base_config is not None else UNSET,
        params=_execute_params(params),
        offset=offset if offset is not None else UNSET,
        attach_delay=attach_delay if attach_delay is not None else UNSET,
        attach_context=_attach_context(attach_context),
    )
    ds = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda c: execute_backtest.sync_detailed(exchange_id, ds, client=c, body=body),
    )


def get_backtest_result(
    session: AuthenticatedSession, *, exchange_id: str, type_: str, job_id: str
):
    """Read an execution's result state/metrics.

    Returns a raw ``httpx.Response`` (JSON) rather than the generated
    ``sync``/``sync_detailed`` value. The generated parser calls
    ``ResultMap.from_dict`` even while a job is still ``202``-running — the
    partial ``results`` body lacks fields (e.g. ``strategyId``) and the
    parser raises ``KeyError``. Raw httpx keeps the ``202``/``200`` +
    ``state.status`` decision in the caller's poll loop, where it belongs.
    """
    from qtsurfer.api.client._generated.api.backtesting import get_backtest_result  # noqa: F401

    httpx_client = session.client.get_httpx_client()
    ds_enum = DataSourceType(type_)
    ds = str(ds_enum.value) if hasattr(ds_enum, "value") else str(ds_enum)
    url = f"{session.base_url}/backtest/{exchange_id}/{ds}/execute/{job_id}"
    resp = session.call(lambda c: httpx_client.get(url))
    return resp


def cancel_backtest(session: AuthenticatedSession, *, exchange_id: str, type_: str, job_id: str):
    """Request cancellation of a running execution."""
    from qtsurfer.api.client._generated.api.backtesting import cancel_backtest

    ds = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda c: cancel_backtest.sync_detailed(exchange_id, ds, job_id, client=c),
    )


# ------------------------------------------------------------------- sweep


def sweep(
    session: AuthenticatedSession,
    *,
    exchange_id: str,
    type_: str,
    request_id: str,
    strategy_id: str,
    params: dict[str, Any],
    sampler: str = "grid",
    objective: str = "sharpe",
    samples: int | None = None,
    seed: int | None = None,
    walk_forward: dict[str, Any] | None = None,
    store_signals: bool = False,
    base_config: SweepBaseConfig | None = None,
    offset: str | None = None,
    offsets: Sequence[str] | None = None,
    attach_delay: str | None = None,
    attach_context: Mapping[str, str | int | float | bool] | None = None,
):
    """Submit a parameter sweep, optionally ranking vectors by their worst attach offset.

    ``attach_context`` is one flat map of string, number or boolean values that every strategy reads
    in ``onAttach``. It is part of the sweep: the same grid with another map is another sweep.
    """
    from qtsurfer.api.client._generated.api.backtesting import execute_sweep

    spec_kwargs: dict[str, Any] = {}
    if samples is not None:
        spec_kwargs["samples"] = samples
    if seed is not None:
        spec_kwargs["seed"] = seed
    spec = SweepSpecRequest(
        params=SweepSpecRequestParams.from_dict(params),
        sampler=SweepSpecRequestSampler(sampler),
        objective=SweepSpecRequestObjective(objective),
        **spec_kwargs,
    )
    body_kwargs: dict[str, Any] = {}
    if walk_forward is not None:
        body_kwargs["walk_forward"] = WalkForwardRequest.from_dict(walk_forward)
    body = ExecuteSweepRequest(
        strategy_id=strategy_id,
        sweep=spec,
        store_signals=store_signals,
        base_config=base_config if base_config is not None else UNSET,
        offset=offset if offset is not None else UNSET,
        offsets=list(offsets) if offsets is not None else UNSET,
        attach_delay=attach_delay if attach_delay is not None else UNSET,
        attach_context=_attach_context(attach_context),
        **body_kwargs,
    )
    ds = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda c: execute_sweep.sync_detailed(exchange_id, ds, request_id, client=c, body=body),
    )


def validate_sweep(
    session: AuthenticatedSession,
    *,
    exchange_id: str,
    type_: str,
    request_id: str,
    body: ExecuteSweepRequest,
) -> SweepValidation | None:
    """Check a prepared sweep request without submitting or consuming quota."""
    from qtsurfer.api.client.api.backtesting import validate_sweep as endpoint

    source_type = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda client: endpoint.sync_detailed(
            exchange_id, source_type, request_id, client=client, body=body
        ),
    )


def get_sweep_result(
    session: AuthenticatedSession,
    *,
    exchange_id: str,
    type_: str,
    request_id: str,
    sweep_id: str,
    offset: str | None = None,
    rank: str | None = None,
    **params: Any,
):
    """Read sweep progress and rankings, or the leaderboard at a single simulated offset.

    For a robust multi-offset result, send comma-separated ``rank`` metrics in priority order
    to sort across offsets and read each vector's ``across_offsets`` metrics.
    """
    from qtsurfer.api.client._generated.api.backtesting import get_sweep_result

    ds = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda c: get_sweep_result.sync_detailed(
            exchange_id,
            ds,
            request_id,
            sweep_id,
            client=c,
            offset=offset if offset is not None else UNSET,
            rank=rank if rank is not None else UNSET,
            **params,
        ),
    )


def get_sweep_sensitivity(
    session: AuthenticatedSession,
    *,
    exchange_id: str,
    type_: str,
    request_id: str,
    sweep_id: str,
    offset: str | None = None,
):
    """Aggregate parameter sensitivity across each vector's worst offset, or at one offset."""
    from qtsurfer.api.client._generated.api.backtesting import get_sweep_sensitivity

    ds = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda c: get_sweep_sensitivity.sync_detailed(
            exchange_id,
            ds,
            request_id,
            sweep_id,
            client=c,
            offset=offset if offset is not None else UNSET,
        ),
    )


def get_sweep_run_equity_curve(
    session: AuthenticatedSession,
    *,
    exchange_id: str,
    type_: str,
    request_id: str,
    sweep_id: str,
    run_ix: int,
    **params: Any,
):
    """Read one sweep trial's (retained) equity curve."""
    from qtsurfer.api.client._generated.api.backtesting import get_sweep_run_equity_curve

    ds = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda c: get_sweep_run_equity_curve.sync_detailed(
            exchange_id, ds, request_id, sweep_id, run_ix, client=c, **params
        ),
    )


def cancel_sweep(
    session: AuthenticatedSession,
    *,
    exchange_id: str,
    type_: str,
    request_id: str,
    sweep_id: str,
):
    """Cancel a running sweep or read the terminal status of a finished sweep."""
    from qtsurfer.api.client._generated.api.backtesting import cancel_sweep

    ds = DataSourceType(type_)
    return _parsed_call(
        session,
        lambda c: cancel_sweep.sync_detailed(exchange_id, ds, request_id, sweep_id, client=c),
    )


def sweep_group(
    session: AuthenticatedSession,
    *,
    type_: str,
    strategy_id: str,
    params: dict[str, Any],
    sampler: str = "grid",
    objective: str = "sharpe",
    samples: int | None = None,
    seed: int | None = None,
    collection_id: str | None = None,
    exclude_dataset_ids: Sequence[str] | None = None,
    dataset_ids: Sequence[str] | None = None,
    base_config: SweepBaseConfig | None = None,
    offset: str | None = None,
    offsets: Sequence[str] | None = None,
    attach_delay: str | None = None,
) -> ExecuteSweepGroupAccepted | None:
    """Sweep one grid over several of your datasets and rank each vector across all of them.

    Name the datasets in exactly one of two ways: ``collection_id`` (optionally with
    ``exclude_dataset_ids``) or ``dataset_ids``. Nothing is prepared first; every dataset runs
    over the whole span of its current version. Set ``offset`` for a single attach or
    ``offsets`` for several attaches on every dataset. ``attach_delay`` applies to each.
    The accepted response carries the frozen dataset list and the ``group_id``.
    """
    from qtsurfer.api.client._generated.api.backtesting import execute_sweep_group

    spec_kwargs: dict[str, Any] = {}
    if samples is not None:
        spec_kwargs["samples"] = samples
    if seed is not None:
        spec_kwargs["seed"] = seed
    spec = SweepSpecRequest(
        params=SweepSpecRequestParams.from_dict(params),
        sampler=SweepSpecRequestSampler(sampler),
        objective=SweepSpecRequestObjective(objective),
        **spec_kwargs,
    )
    body = ExecuteSweepGroupRequest(
        strategy_id=strategy_id,
        sweep=spec,
        base_config=base_config if base_config is not None else UNSET,
        collection_id=collection_id if collection_id is not None else UNSET,
        exclude_dataset_ids=(
            list(exclude_dataset_ids) if exclude_dataset_ids is not None else UNSET
        ),
        dataset_ids=list(dataset_ids) if dataset_ids is not None else UNSET,
        offset=offset if offset is not None else UNSET,
        offsets=list(offsets) if offsets is not None else UNSET,
        attach_delay=attach_delay if attach_delay is not None else UNSET,
    )
    ds = DataSourceType(type_)
    return cast(
        ExecuteSweepGroupAccepted | None,
        _parsed_call(session, lambda c: execute_sweep_group.sync_detailed(ds, client=c, body=body)),
    )


def validate_sweep_group(
    session: AuthenticatedSession, *, type_: str, body: ExecuteSweepGroupRequest
) -> SweepGroupValidation | None:
    """Preview a group's datasets, total runs and out-of-range offsets without queuing it."""
    from qtsurfer.api.client.api.backtesting import validate_sweep_group as endpoint

    source_type = DataSourceType(type_)
    parsed = _parsed_call(
        session,
        lambda client: endpoint.sync_detailed(source_type, client=client, body=body),
    )
    return parsed if isinstance(parsed, SweepGroupValidation) else None


def get_sweep_group_result(
    session: AuthenticatedSession,
    *,
    type_: str,
    group_id: str,
    rank: str | None = None,
    offset: str | None = None,
) -> ExecuteSweepGroupResult | None:
    """Read a group's progress and leaderboard, optionally at one attach offset.

    Supply ``rank`` as comma-separated ``winRate``, ``profitRatio`` and ``totalPnlPct``
    metrics in priority order. ``total`` remains an alias for ``totalPnlPct``.
    """
    from qtsurfer.api.client.api.backtesting import get_sweep_group_result as endpoint

    ds = DataSourceType(type_)
    if rank is not None:
        for metric in rank.split(","):
            if metric != "totalPnlPct":
                GetSweepGroupResultRank(metric)
    parsed = _parsed_call(
        session,
        lambda client: endpoint.sync_detailed(
            ds,
            group_id,
            client=client,
            rank=rank if rank is not None else UNSET,
            offset=offset if offset is not None else UNSET,
        ),
    )
    if not isinstance(parsed, ExecuteSweepGroupResult):
        return None
    # Keep the original enum values usable by callers while accepting new composite ranks.
    try:
        parsed.rank = GetSweepGroupResultRank(parsed.rank)
    except ValueError:
        pass
    return parsed


def cancel_sweep_group(
    session: AuthenticatedSession, *, type_: str, group_id: str
) -> CancelSweepGroupResponse200 | None:
    """Request cancellation of a group and of the sweep of every dataset in it."""
    from qtsurfer.api.client._generated.api.backtesting import cancel_sweep_group as endpoint

    ds = DataSourceType(type_)
    return cast(
        CancelSweepGroupResponse200 | None,
        _parsed_call(session, lambda c: endpoint.sync_detailed(ds, group_id, client=c)),
    )


# ---------------------------------------------------------------- dataset


def create_dataset(
    session: AuthenticatedSession,
    *,
    name: str,
    instrument: str,
    collection_id: str | None = None,
) -> DatasetCreated | None:
    """Create a dataset + an upload session; returns ``DatasetCreated`` with a presigned URL."""
    from qtsurfer.api.client._generated.api.dataset import create_dataset

    body = CreateDatasetBody(
        name=name,
        instrument=instrument,
        collection_id=UNSET if collection_id is None else collection_id,
    )
    result = _parsed_call(session, lambda c: create_dataset.sync_detailed(client=c, body=body))
    return cast(DatasetCreated | None, result)


def list_datasets(
    session: AuthenticatedSession,
    *,
    include_deleted: bool = False,
    collection_id: str | None = None,
) -> ListDatasetsResponse200 | None:
    """List datasets, optionally including deleted entries or filtering by collection."""
    from qtsurfer.api.client._generated.api.dataset import list_datasets

    result = _parsed_call(
        session,
        lambda c: list_datasets.sync_detailed(
            client=c,
            include_deleted=include_deleted,
            collection_id=UNSET if collection_id is None else collection_id,
        ),
    )
    return cast(ListDatasetsResponse200 | None, result)


def get_dataset(session: AuthenticatedSession, dataset_id: str):
    """Get one dataset by id."""
    from qtsurfer.api.client._generated.api.dataset import get_dataset

    return _parsed_call(session, lambda c: get_dataset.sync_detailed(dataset_id, client=c))


def delete_dataset(session: AuthenticatedSession, dataset_id: str):
    """Delete a dataset (soft delete)."""
    from qtsurfer.api.client._generated.api.dataset import delete_dataset

    return _parsed_call(session, lambda c: delete_dataset.sync_detailed(dataset_id, client=c))


def create_collection(
    session: AuthenticatedSession, *, name: str, description: str | None = None
) -> Collection | None:
    from qtsurfer.api.client.api.dataset import create_collection

    body = CollectionCreateRequest(
        name=name, description=UNSET if description is None else description
    )
    return cast(
        Collection | None,
        _parsed_call(session, lambda c: create_collection.sync_detailed(client=c, body=body)),
    )


def get_collections(session: AuthenticatedSession) -> CollectionList | None:
    from qtsurfer.api.client.api.dataset import list_collections

    return cast(
        CollectionList | None,
        _parsed_call(session, lambda c: list_collections.sync_detailed(client=c)),
    )


def get_collection(session: AuthenticatedSession, collection_id: str) -> Collection | None:
    from qtsurfer.api.client.api.dataset import get_collection

    return cast(
        Collection | None,
        _parsed_call(session, lambda c: get_collection.sync_detailed(collection_id, client=c)),
    )


def update_collection(
    session: AuthenticatedSession,
    collection_id: str,
    *,
    name: str | Unset = UNSET,
    description: str | None | Unset = UNSET,
) -> Collection | None:
    from qtsurfer.api.client.api.dataset import update_collection

    body = CollectionUpdateRequest(name=name, description=description)
    return cast(
        Collection | None,
        _parsed_call(
            session, lambda c: update_collection.sync_detailed(collection_id, client=c, body=body)
        ),
    )


def delete_collection(
    session: AuthenticatedSession, collection_id: str
) -> CollectionDeleted | None:
    from qtsurfer.api.client.api.dataset import delete_collection

    return cast(
        CollectionDeleted | None,
        _parsed_call(session, lambda c: delete_collection.sync_detailed(collection_id, client=c)),
    )


def move_dataset(
    session: AuthenticatedSession, dataset_id: str, *, collection_id: str | None
) -> DatasetWithLinks | None:
    from qtsurfer.api.client.api.dataset import move_dataset

    body = DatasetMoveRequest(collection_id=collection_id)
    return cast(
        DatasetWithLinks | None,
        _parsed_call(
            session, lambda c: move_dataset.sync_detailed(dataset_id, client=c, body=body)
        ),
    )


def open_dataset_upload(session: AuthenticatedSession, dataset_id: str):
    """Open or recover an upload session for the dataset's next version.

    Repeating this while a session is still open returns that same session, so it
    is safe to retry after a lost response.
    """
    from qtsurfer.api.client._generated.api.dataset import open_dataset_upload

    return _parsed_call(session, lambda c: open_dataset_upload.sync_detailed(dataset_id, client=c))


def upload_dataset_file(
    upload: DatasetCreated | DatasetUploadSession, source: Path | BinaryIO
) -> None:
    """Stream ``source`` to a presigned upload URL without API credentials.

    ``source`` may be a :class:`pathlib.Path` or an already-open binary file.
    The SDK closes only files it opens itself. A successful PUT only places the
    bytes in storage; call :func:`finalize_dataset_upload` afterwards to queue ingest.
    """
    if isinstance(source, Path):
        try:
            with source.open("rb") as file:
                _put_dataset_upload(upload, file)
        except OSError as exc:
            raise QTSUploadError("dataset upload source could not be read", cause=exc) from exc
        return

    _put_dataset_upload(upload, source)


def _put_dataset_upload(upload: DatasetCreated | DatasetUploadSession, source: BinaryIO) -> None:
    """Perform the credential-free presigned PUT without exposing its URL in errors."""
    if source.seekable():
        _put_rewindable_upload(upload.upload.url, source)
        return

    # A non-seekable stream cannot be replayed if its request body is consumed before a
    # transport error. Spool it to memory/disk so the one allowed backup attempt is safe.
    try:
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b") as buffered:
            shutil.copyfileobj(source, buffered)
            buffered.seek(0)
            _put_rewindable_upload(upload.upload.url, cast(BinaryIO, buffered))
    except OSError as exc:
        raise QTSUploadError("dataset upload source could not be read", cause=exc) from exc


def _put_rewindable_upload(url: str, source: BinaryIO) -> None:
    start = source.tell()
    try:
        response = httpx.put(url, content=source)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        backup_url = _storage_backup_url(url)
        if backup_url is None:
            raise QTSUploadError("dataset upload transport failed") from None
        try:
            source.seek(start)
            response = httpx.put(backup_url, content=source)
        except httpx.HTTPError:
            # Presigned URLs are credentials; never include them in SDK errors.
            raise QTSUploadError("dataset upload transport failed") from None
    except httpx.HTTPError:
        # httpx exceptions retain the request URL, which is itself a credential.
        raise QTSUploadError("dataset upload transport failed") from None
    except OSError as exc:
        raise QTSUploadError("dataset upload source could not be read", cause=exc) from exc
    if not response.is_success:
        raise QTSUploadError(
            f"dataset upload failed: HTTP {response.status_code}", status=response.status_code
        )


def _storage_backup_url(url: str) -> str | None:
    """Switch the first storage DNS label while preserving signed URL parts."""
    parsed = urlsplit(url)
    if parsed.hostname is None:
        return None
    primary_label, separator, suffix = parsed.hostname.partition(".")
    if primary_label != "storage" or not separator:
        return None
    backup_host = f"storage2.{suffix}"
    backup_netloc = parsed.netloc.replace(parsed.hostname, backup_host, 1)
    return urlunsplit(parsed._replace(netloc=backup_netloc))


def finalize_dataset_upload(session: AuthenticatedSession, *, dataset_id: str, upload_id: str):
    """Finalize an uploaded file and trigger ingest."""
    from qtsurfer.api.client._generated.api.dataset import finalize_dataset_upload

    return _parsed_call(
        session,
        lambda c: finalize_dataset_upload.sync_detailed(dataset_id, upload_id, client=c),
    )


def get_dataset_upload(session: AuthenticatedSession, *, dataset_id: str, upload_id: str):
    """Poll an upload / ingest state."""
    from qtsurfer.api.client._generated.api.dataset import get_dataset_upload

    return _parsed_call(
        session,
        lambda c: get_dataset_upload.sync_detailed(dataset_id, upload_id, client=c),
    )
