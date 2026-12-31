"""Unit tests for the high-level SDK workflows.

The auth/session layer is mocked via `pytest-httpx` so these run offline.
They verify the SDK routes calls through `AuthenticatedSession.call`
(refresh-on-401) and builds correct requests — not real network behaviour
(see tests/integration for live checks).
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import httpx
import pytest
from pytest_httpx import HTTPXMock
from qtsurfer.api.client._generated.types import UNSET

from qtsurfer_sdk import (
    BacktestKind,
    EquityCurveOutMode,
    ExecuteSweepGroupRequest,
    ExecuteSweepGroupResultStatus,
    ExecuteSweepRequest,
    GetLiveRunPaperEquityMeasure,
    GetSweepGroupResultRank,
    ListExchangeListingsSegment,
    QTSError,
    QTSInsufficientScopeError,
    QTSUploadError,
    auth,
    get_plans,
    get_plans_snapshot,
)
from qtsurfer_sdk import _workflows as wf

BASE = "https://api.example/v1"

PAPER_RUN_INFO = {
    "apiVersion": "1.0.0",
    "contractVersion": "1.0.0",
    "configHash": "sha256:" + "0" * 64,
}


@pytest.fixture
def token(httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url=f"{BASE}/auth/token",
        json={
            "access_token": "jwt-token",
            "token_type": "Bearer",
            "expires_in": 3600,
            "scopes": {},
            "tier": "free",
        },
    )
    s = auth("test-apikey", base_url=BASE)
    return s


def test_auth_mints_jwt(token):
    assert token.token is not None
    assert token.token.access_token == "jwt-token"


def test_list_exchanges_returns_list(token, httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url=f"{BASE}/exchanges",
        json=[
            {
                "id": "binance",
                "name": "Binance",
                "description": "Binance exchange",
                "venueType": "cex",
                "segments": ["spot"],
                "liveSegments": ["spot"],
            }
        ],
        headers={"content-type": "application/json"},
    )
    ex = wf.list_exchanges(token)
    assert len(ex) == 1
    assert ex[0].id == "binance"


def test_live_list_methods_use_distinct_endpoints_and_return_typed_pages(token, httpx_mock):
    httpx_mock.add_response(url=f"{BASE}/live", json={"runs": []})
    httpx_mock.add_response(url=f"{BASE}/live/public", json={"runs": []})

    owned = token.list_live()
    public = token.list_public_live()

    assert owned.runs == []
    assert public.runs == []
    live_paths = [
        request.url.path
        for request in httpx_mock.get_requests()
        if request.url.path.startswith("/v1/live")
    ]
    assert live_paths == [
        "/v1/live",
        "/v1/live/public",
    ]


def test_start_live_passes_sandbox_override_and_duration(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/strategy/strategy-1/live",
        method="POST",
        status_code=201,
        json={
            "strategyId": "strategy-1",
            "runId": "run-1",
            "visibility": "private",
            "stage": "SANDBOX",
            "state": "STARTING",
            "desired": "RUNNING",
            "sources": [],
            "params": {},
            "paramsVersion": 0,
            "relay": False,
            "startedAtMs": 1_728_000_000_000,
            "sandboxMinutes": 60,
        },
    )

    from qtsurfer.api.client.models import StartLiveRequest

    run = token.start_live(
        "strategy-1", StartLiveRequest(sources=[], sandbox=True, sandbox_minutes=60)
    )

    assert run.run_id == "run-1"
    assert run.sandbox_minutes == 60
    request = httpx_mock.get_request(url=f"{BASE}/strategy/strategy-1/live", method="POST")
    assert request is not None
    assert json.loads(request.read()) == {
        "sources": [],
        "sandbox": True,
        "sandboxMinutes": 60,
        "storeSignals": False,
        "relay": False,
        "stream": False,
        "visibility": "private",
    }


def test_attach_and_detach_live_source_use_typed_accepted_responses(token, httpx_mock):
    from qtsurfer.api.client.models import (
        AttachLiveSourceRequest,
        LiveAttachmentAcceptedState,
        LiveSourceRequest,
        LiveSourceRequestType,
        LiveSourceRequestVenueType,
    )

    httpx_mock.add_response(
        url=f"{BASE}/live/run-1/attachments",
        method="POST",
        status_code=202,
        json={
            "attachmentId": "attachment-1",
            "state": "ATTACHING",
            "effectiveAtMs": 1_728_000_000_000,
        },
    )
    httpx_mock.add_response(
        url=f"{BASE}/live/run-1/attachments/attachment-1",
        method="DELETE",
        status_code=202,
        json={
            "attachmentId": "attachment-1",
            "state": "DETACHING",
            "effectiveAtMs": 1_728_000_001_000,
        },
    )

    source = LiveSourceRequest(
        venue_type=LiveSourceRequestVenueType.CEX,
        exchange="binance",
        segment="spot",
        type_=LiveSourceRequestType.TICKER,
        instruments=["ETH/USDT"],
    )
    attached = token.attach_live_source(
        "run-1", AttachLiveSourceRequest(source=source, warm_from=300, ref="alert-1")
    )
    detached = token.detach_live_source("run-1", "attachment-1")

    assert attached.attachment_id == "attachment-1"
    assert attached.state is LiveAttachmentAcceptedState.ATTACHING
    assert detached.state is LiveAttachmentAcceptedState.DETACHING
    requests = httpx_mock.get_requests()
    assert json.loads(requests[-2].read()) == {
        "source": {
            "venueType": "cex",
            "exchange": "binance",
            "segment": "spot",
            "type": "ticker",
            "instruments": ["ETH/USDT"],
        },
        "warmFrom": 300,
        "ref": "alert-1",
        "resolveInstrument": True,
    }
    assert requests[-1].method == "DELETE"


@pytest.mark.parametrize(
    ("method", "path", "status", "http_method"),
    [
        ("get_dataset", "/datasets/missing", 404, "GET"),
        ("get_strategy", "/strategy/missing", 404, "GET"),
        ("get_live", "/strategy/missing/live", 404, "GET"),
        ("update_live_params", "/live/missing/params", 409, "PUT"),
    ],
)
def test_workflow_http_errors_raise_qts_error(token, httpx_mock, method, path, status, http_method):
    httpx_mock.add_response(
        url=f"{BASE}{path}",
        method=http_method,
        status_code=status,
        json={"code": status, "message": "Request failed"},
    )

    with pytest.raises(QTSError, match="Request failed") as exc_info:
        if method == "update_live_params":
            token.update_live_params("missing", {"x": "1"})
        else:
            getattr(token, method)("missing")

    assert exc_info.value.status == status


def test_workflow_scope_error_preserves_required_scope(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/datasets/missing",
        status_code=403,
        json={
            "code": "insufficient_scope",
            "message": "This operation requires datasets:read.",
            "required": "datasets:read",
        },
    )

    with pytest.raises(QTSInsufficientScopeError) as exc_info:
        token.get_dataset("missing")

    assert exc_info.value.status == 403
    assert exc_info.value.code.value == "insufficient_scope"
    assert exc_info.value.required == "datasets:read"


def test_workflow_error_preserves_retryable_flag(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/backtest/binance/ticker/execute",
        method="POST",
        status_code=429,
        headers={"Retry-After": "5"},
        json={"code": "RATE_LIMITED", "message": "Try again later", "retryable": True},
    )

    with pytest.raises(QTSError, match="Try again later") as exc_info:
        token.execute(
            exchange_id="binance",
            type_="ticker",
            prepare_job_id="prepare-1",
            strategy_id="strategy-1",
        )

    assert exc_info.value.retryable is True
    assert exc_info.value.retry_after == "5"


def _submit_prepare(session):
    return session.prepare(
        exchange_id="binance",
        type_="ticker",
        instrument="BTC/USDT",
        from_="2026-08-01",
        to="2026-08-02",
    )


def _submit_execute(session):
    return session.execute(
        exchange_id="binance", type_="ticker", prepare_job_id="prepare-1", strategy_id="strategy-1"
    )


def _submit_sweep(session):
    return session.sweep(
        exchange_id="binance",
        type_="ticker",
        request_id="prepare-1",
        strategy_id="strategy-1",
        params={"cycle.seconds": {"values": [10, 20]}},
    )


def _submit_sweep_group(session):
    return session.sweep_group(
        type_="ticker",
        strategy_id="strategy-1",
        params={"cycle.seconds": {"values": [10, 20]}},
        dataset_ids=["ds-1", "ds-2"],
    )


SUBMITS = [
    ("/backtest/binance/ticker/prepare", _submit_prepare),
    ("/backtest/binance/ticker/execute", _submit_execute),
    ("/backtest/binance/ticker/executeSweep/prepare-1", _submit_sweep),
    ("/backtest/user/ticker/executeSweepGroup", _submit_sweep_group),
]

# What a gateway in front of the API sends: no JSON error, with or without Retry-After.
GATEWAY_429 = [
    pytest.param({"content": b""}, id="empty"),
    pytest.param(
        {"content": b"<html>Too Many Requests</html>", "headers": {"content-type": "text/html"}},
        id="html",
    ),
    pytest.param({"json": {"error": "Too Many Requests"}}, id="json-without-code"),
]


@pytest.mark.parametrize(("path", "submit"), SUBMITS)
@pytest.mark.parametrize("retry_after", [None, "7"])
@pytest.mark.parametrize("body", GATEWAY_429)
def test_submit_rate_limited_by_a_gateway_raises_qts_error(
    token, httpx_mock, path, submit, body, retry_after
):
    headers = {**body.get("headers", {}), **({"Retry-After": retry_after} if retry_after else {})}
    httpx_mock.add_response(
        url=f"{BASE}{path}",
        method="POST",
        status_code=429,
        **{**body, "headers": headers},
    )

    with pytest.raises(QTSError) as exc_info:
        submit(token)

    assert exc_info.value.status == 429
    assert exc_info.value.retry_after == retry_after
    assert exc_info.value.retryable is None
    assert str(exc_info.value) == "HTTP 429"
    assert exc_info.value.__cause__ is not None


def test_submit_error_body_the_parser_cannot_read_keeps_the_status_for_other_codes(
    token, httpx_mock
):
    httpx_mock.add_response(
        url=f"{BASE}/backtest/binance/ticker/execute",
        method="POST",
        status_code=404,
        content=b"not found",
    )

    with pytest.raises(QTSError) as exc_info:
        _submit_execute(token)

    assert exc_info.value.status == 404
    assert exc_info.value.retry_after is None


def test_unreadable_success_body_is_still_an_error_not_a_swallowed_one(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/backtest/binance/ticker/execute",
        method="POST",
        status_code=202,
        json={},
    )

    with pytest.raises(KeyError):
        _submit_execute(token)


@pytest.mark.parametrize("retry_after", [None, "3"])
@pytest.mark.parametrize("content", [b"", b"slow down"])
def test_poll_rate_limited_raises_qts_error_with_retry_after(
    token, httpx_mock, retry_after, content
):
    headers = {"Retry-After": retry_after} if retry_after else {}
    httpx_mock.add_response(
        url=f"{BASE}/backtest/binance/ticker/prepare/prepare-1",
        status_code=429,
        content=content,
        headers=headers,
    )

    with pytest.raises(QTSError) as exc_info:
        token.get_prepare_status(exchange_id="binance", type_="ticker", job_id="prepare-1")

    assert exc_info.value.status == 429
    assert exc_info.value.retry_after == retry_after


def test_group_poll_rate_limited_raises_qts_error_with_retry_after(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/backtest/user/ticker/executeSweepGroup/group-1",
        status_code=429,
        headers={"Retry-After": "2"},
        json={"error": "Too Many Requests"},
    )

    with pytest.raises(QTSError) as exc_info:
        token.get_sweep_group_result(type_="ticker", group_id="group-1")

    assert exc_info.value.status == 429
    assert exc_info.value.retry_after == "2"


def test_poll_goes_on_after_a_rate_limited_read(token, httpx_mock):
    url = f"{BASE}/backtest/binance/ticker/prepare/prepare-1"
    httpx_mock.add_response(url=url, status_code=429, headers={"Retry-After": "1"})
    httpx_mock.add_response(
        url=url, json={"contextId": "ctx", "status": "Completed", "size": 0, "completed": 24}
    )

    with pytest.raises(QTSError):
        token.get_prepare_status(exchange_id="binance", type_="ticker", job_id="prepare-1")
    status = token.get_prepare_status(exchange_id="binance", type_="ticker", job_id="prepare-1")

    assert status.status == "Completed"


def test_get_backtest_result_hands_back_a_rate_limited_response(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/backtest/binance/ticker/execute/job-1",
        status_code=429,
        headers={"Retry-After": "4"},
    )

    response = token.get_backtest_result(exchange_id="binance", type_="ticker", job_id="job-1")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "4"


def test_a_failed_read_does_not_turn_a_later_local_error_into_its_status(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/backtest/user/ticker/executeSweepGroup/group-1",
        status_code=429,
        headers={"Retry-After": "2"},
    )
    with pytest.raises(QTSError):
        token.get_sweep_group_result(type_="ticker", group_id="group-1")

    with pytest.raises(ValueError, match="GetSweepGroupResultRank"):
        token.get_sweep_group_result(type_="ticker", group_id="group-1", rank="bogus")

    assert (
        len(httpx_mock.get_requests(url=f"{BASE}/backtest/user/ticker/executeSweepGroup/group-1"))
        == 1
    )


def test_compile_strategy_rate_limit_carries_retry_after(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/strategy",
        method="POST",
        status_code=429,
        headers={"Retry-After": "4"},
        content=b"slow down",
    )

    with pytest.raises(QTSError) as exc_info:
        token.compile_strategy("public class Strategy {}")

    assert exc_info.value.status == 429
    assert exc_info.value.retry_after == "4"


def test_plan_required_error_preserves_optional_upgrade_url(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/strategy/strategy-1/validate",
        method="POST",
        status_code=402,
        json={
            "code": 402,
            "message": "The strategy requires Pro indicators.",
            "retryable": False,
            "upgradeUrl": "https://www.qtsurfer.com/pricing",
        },
    )

    with pytest.raises(QTSError, match="requires Pro indicators") as exc_info:
        token.validate_strategy("strategy-1")

    assert exc_info.value.status == 402
    assert exc_info.value.retryable is False
    assert exc_info.value.upgrade_url == "https://www.qtsurfer.com/pricing"


def test_live_paper_equity_command_and_deleted_catalogues(token, httpx_mock):
    equity_url = f"{BASE}/live/run-1/paper/equity"
    equity_query = (
        "currency=USDT&instrument=BTC%2FUSDT&measure=totalPnl&sinceMs=0"
        "&outMode=SHORT&differential=true&limit=4"
    )
    next_equity_query = (
        "currency=USDT&instrument=BTC%2FUSDT&measure=totalPnl&sinceMs=0"
        "&outMode=SHORT&differential=true&limit=4&cursor=next"
    )
    httpx_mock.add_response(
        url=f"{BASE}/live/run-1/paper",
        json={
            "runId": "run-1",
            "stage": "LIVE",
            "runInfo": PAPER_RUN_INFO,
            "accounts": [],
        },
    )
    httpx_mock.add_response(
        url=f"{equity_url}?{equity_query}",
        json={
            "meta": {
                "inputPointCount": 0,
                "outputPointCount": 0,
                "resampled": False,
                "differential": True,
                "outMode": "SHORT",
            },
            "measure": "totalPnl",
            "gaps": [],
            "timestamps": [],
            "equities": [],
            "currency": "USDT",
            "instrument": "BTC/USDT",
            "_links": {"next": {"href": f"{equity_url}?{next_equity_query}"}},
        },
    )
    httpx_mock.add_response(
        url=f"{equity_url}?{next_equity_query}",
        json={
            "meta": {
                "inputPointCount": 0,
                "outputPointCount": 0,
                "resampled": False,
                "differential": True,
                "outMode": "SHORT",
            },
            "measure": "totalPnl",
            "gaps": [],
            "timestamps": [],
            "equities": [],
            "currency": "USDT",
            "instrument": "BTC/USDT",
        },
    )
    httpx_mock.add_response(
        url=f"{BASE}/live/run-1/commands",
        method="POST",
        status_code=202,
        json={"runId": "run-1", "commandId": "cmd-1", "effectiveAtMs": 123},
    )
    httpx_mock.add_response(url=f"{BASE}/strategies?includeDeleted=true", json={"strategies": []})
    httpx_mock.add_response(url=f"{BASE}/datasets?includeDeleted=true", json={"datasets": []})

    assert token.get_live_run_paper("run-1").run_id == "run-1"
    equity = token.get_live_run_paper_equity(
        "run-1",
        currency="USDT",
        instrument="BTC/USDT",
        measure=GetLiveRunPaperEquityMeasure.TOTALPNL,
        since_ms=0,
        out_mode=EquityCurveOutMode.SHORT,
        differential=True,
        limit=4,
    )
    next_equity = token.get_next_live_run_paper_equity("run-1", equity)
    assert next_equity.equities == []
    assert next_equity.instrument == "BTC/USDT"
    command = token.send_live_command("run-1", "rebalance", properties={"targetWeight": 0.25})
    assert command.command_id == "cmd-1"
    assert token.list_strategies(include_deleted=True).strategies == []
    assert token.list_datasets(include_deleted=True).datasets == []

    requests = httpx_mock.get_requests()
    command_request = next(
        request for request in requests if request.url.path.endswith("/commands")
    )
    assert command_request.read() == b'{"command":"rebalance","properties":{"targetWeight":0.25}}'
    continued = next(request for request in requests if request.url.params.get("cursor") == "next")
    assert continued.url.params["currency"] == "USDT"
    assert continued.url.params["instrument"] == "BTC/USDT"
    assert continued.url.params["measure"] == "totalPnl"
    assert continued.url.params["sinceMs"] == "0"
    assert continued.url.params["outMode"] == "SHORT"
    assert continued.url.params["differential"] == "true"
    assert continued.url.params["limit"] == "4"


def test_live_signal_continuation_preserves_filters(token, httpx_mock):
    signals_url = f"{BASE}/live/run-1/signals"
    filters = (
        "sinceMs=123&instrument=ETH%2FUSDT&type=paper"
        "&instrumentId=pool-a%2Cpool-b&kind=fill%2Ctrade&order=desc"
    )
    initial_query = f"{filters}&limit=4"
    next_query = f"{filters}&cursor=next&limit=4"
    httpx_mock.add_response(
        url=f"{signals_url}?{initial_query}",
        json={"signals": [], "_links": {"next": {"href": f"{signals_url}?{next_query}"}}},
    )
    httpx_mock.add_response(url=f"{signals_url}?{next_query}", json={"signals": []})

    page = token.get_live_signals(
        "run-1",
        since_ms=123,
        instrument="ETH/USDT",
        signal_type="paper",
        instrument_id="pool-a,pool-b",
        kind="fill,trade",
        order="desc",
        limit=4,
    )
    assert token.get_next_live_signals("run-1", page).signals == []


def test_live_run_snapshot_keeps_etag_and_accepts_empty_304(token, httpx_mock):
    url = f"{BASE}/live/run-1"
    snapshot = {
        "strategyId": "strategy-1",
        "runId": "run-1",
        "visibility": "private",
        "stage": "LIVE",
        "state": "WAITING",
        "desired": "RUNNING",
        "sources": [],
        "params": {},
        "paramsVersion": 1,
        "relay": False,
        "startedAtMs": 1,
        "updatedAtMs": 2,
    }
    httpx_mock.add_response(url=url, headers={"ETag": '"2"'}, json=snapshot)
    httpx_mock.add_response(url=url, status_code=304, headers={"ETag": '"2"'})

    first = token.get_live_run_snapshot("run-1")
    assert first.run.run_id == "run-1"
    assert first.etag == '"2"'
    assert not first.not_modified

    unchanged = token.get_live_run_snapshot("run-1", if_none_match=first.etag)
    assert unchanged.run is None
    assert unchanged.etag == '"2"'
    assert unchanged.not_modified
    assert httpx_mock.get_requests()[-1].headers["If-None-Match"] == '"2"'


@pytest.mark.parametrize(
    ("route", "query", "extra"),
    [
        ("deliveries", "status=ATTACHED", {"status": "ATTACHED"}),
        ("instruments", "", {}),
        ("trades", "instrumentId=pool-a", {"instrument_id": "pool-a"}),
    ],
)
def test_live_run_pages_keep_their_filter_on_continuation(token, httpx_mock, route, query, extra):
    url = f"{BASE}/live/run-1/{route}"
    prefix = f"{query}&" if query else ""
    first = f"{url}?{prefix}limit=2"
    next_ = f"{url}?{prefix}cursor=next&limit=2"
    httpx_mock.add_response(url=first, json={route: [], "_links": {"next": {"href": next_}}})
    httpx_mock.add_response(url=next_, json={route: []})

    page = getattr(token, f"get_live_run_{route}")("run-1", limit=2, **extra)
    next_page = getattr(token, f"get_next_live_run_{route}")("run-1", page)
    assert getattr(next_page, route) == []
    assert getattr(token, f"get_next_live_run_{route}")("run-1", next_page) is None


def test_list_exchanges_refreshes_and_retries_401(token, httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url=f"{BASE}/auth/token",
        json={
            "access_token": "jwt-refreshed",
            "token_type": "Bearer",
            "expires_in": 3600,
            "scopes": {},
            "tier": "free",
        },
    )
    httpx_mock.add_response(url=f"{BASE}/exchanges", status_code=401)
    httpx_mock.add_response(
        url=f"{BASE}/exchanges",
        json=[
            {
                "id": "binance",
                "name": "Binance",
                "description": "Binance exchange",
                "venueType": "cex",
                "segments": ["spot"],
                "liveSegments": ["spot"],
            }
        ],
        headers={"content-type": "application/json"},
    )

    exchanges = wf.list_exchanges(token)

    assert exchanges is not None
    assert exchanges[0].id == "binance"
    requests = [
        request for request in httpx_mock.get_requests() if request.url.path == "/v1/exchanges"
    ]
    assert len(requests) == 2
    assert requests[-1].headers["Authorization"] == "Bearer jwt-refreshed"


def test_compile_strategy_refreshes_and_returns_typed_model(token, httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url=f"{BASE}/auth/token",
        json={
            "access_token": "jwt-refreshed",
            "token_type": "Bearer",
            "expires_in": 3600,
            "scopes": {},
            "tier": "free",
        },
    )
    httpx_mock.add_response(url=f"{BASE}/strategy", method="POST", status_code=401)
    httpx_mock.add_response(
        url=f"{BASE}/strategy",
        method="POST",
        json={"strategyId": "strategy-1", "declaredProperties": [], "requires": ["indicators.pro"]},
    )

    compiled = wf.compile_strategy(token, "public class Strategy {}")

    assert compiled.strategy_id == "strategy-1"
    assert [requirement.value for requirement in compiled.requires] == ["indicators.pro"]
    requests = [
        request for request in httpx_mock.get_requests() if request.url.path == "/v1/strategy"
    ]
    assert len(requests) == 2
    assert requests[-1].headers["Authorization"] == "Bearer jwt-refreshed"


def test_compile_strategy_scope_error_is_typed(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/strategy",
        method="POST",
        status_code=403,
        json={
            "code": "insufficient_scope",
            "message": "This operation requires strategies:write.",
            "required": "strategies:write",
        },
    )

    with pytest.raises(QTSInsufficientScopeError) as exc_info:
        token.compile_strategy("public class Strategy {}")

    assert exc_info.value.required == "strategies:write"


def test_prepare_passes_dataset_version_id(token, httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url=f"{BASE}/backtest/user/ticker/prepare",
        method="POST",
        status_code=202,
        json={"jobId": "prepare-1", "cadence": "1m"},
    )

    accepted = wf.prepare(
        token,
        exchange_id="user",
        dataset_id="dataset-1",
        dataset_version_id="version-1",
        from_="2026-08-01",
        to="2026-08-02",
    )

    assert accepted is not None
    assert accepted.job_id == "prepare-1"
    assert accepted.cadence == "1m"
    request = httpx_mock.get_request(url=f"{BASE}/backtest/user/ticker/prepare", method="POST")
    assert request is not None
    payload = json.loads(request.read())
    assert payload["datasetId"] == "dataset-1"
    assert payload["datasetVersionId"] == "version-1"


def test_prepare_sends_the_cadence_asked_for_and_reads_the_effective_one(token, httpx_mock):
    url = f"{BASE}/backtest/binance/kline/prepare"
    httpx_mock.add_response(
        url=url, method="POST", status_code=202, json={"jobId": "p-1", "cadence": "5m"}
    )
    httpx_mock.add_response(
        url=url, method="POST", status_code=202, json={"jobId": "p-2", "cadence": "3m"}
    )
    common = {
        "exchange_id": "binance",
        "type_": "kline",
        "instrument": "BTC/USDT",
        "from_": "2026-03-14T10:00:00Z",
        "to": "2026-03-14T16:00:00Z",
    }

    asked = token.prepare(**common, cadence="5m")
    default = token.prepare(**common)

    first, second = httpx_mock.get_requests(url=url, method="POST")
    assert json.loads(first.read())["cadence"] == "5m"
    assert "cadence" not in json.loads(second.read())
    assert asked.cadence == "5m"
    assert default.cadence == "3m"


def test_sweep_serializes_plain_python_arguments(token, httpx_mock: HTTPXMock):
    url = f"{BASE}/backtest/binance/ticker/executeSweep/prepare-1"
    httpx_mock.add_response(
        url=url,
        method="POST",
        status_code=202,
        json={
            "sweepId": "sweep-1",
            "requestId": "prepare-1",
            "totalRuns": 2,
            "gridSize": 2,
            "shards": 1,
            "seed": 42,
            "queued": True,
        },
    )

    accepted = wf.sweep(
        token,
        exchange_id="binance",
        type_="ticker",
        request_id="prepare-1",
        strategy_id="strategy-1",
        params={"cycle.seconds": {"values": [10, 20]}},
    )

    assert accepted is not None
    assert accepted.sweep_id == "sweep-1"
    request = httpx_mock.get_request(url=url, method="POST")
    assert request is not None
    payload = request.read().decode()
    assert '"params":{"cycle.seconds":{"values":[10,20]}}' in payload
    assert '"sampler":"grid"' in payload
    assert '"objective":"sharpe"' in payload
    assert '"samples"' not in payload
    assert '"seed"' not in payload
    assert '"walkForward"' not in payload


def test_get_backtest_result_returns_raw_response_for_running_state(token, httpx_mock: HTTPXMock):
    url = f"{BASE}/backtest/binance/ticker/execute/job-1"
    httpx_mock.add_response(
        url=url,
        status_code=202,
        json={"state": {"status": "Running"}, "results": {"totalTrades": 0}},
    )

    response = wf.get_backtest_result(
        token,
        exchange_id="binance",
        type_="ticker",
        job_id="job-1",
    )

    assert response.status_code == 202
    assert response.json()["state"]["status"] == "Running"


def test_open_dataset_upload_returns_typed_session(token, httpx_mock: HTTPXMock):
    url = f"{BASE}/datasets/dataset-1/uploads"
    httpx_mock.add_response(
        url=url,
        method="POST",
        status_code=201,
        json={
            "uploadId": "upload-2",
            "upload": {"url": "https://uploads.example/upload-2", "expiresInMinutes": 15},
        },
    )

    upload = token.open_dataset_upload("dataset-1")

    assert upload is not None
    assert upload.upload_id == "upload-2"
    assert upload.upload.url == "https://uploads.example/upload-2"


def test_upload_dataset_file_puts_exact_bytes_without_authorization(
    tmp_path: Path, httpx_mock: HTTPXMock
):
    from qtsurfer.api.client._generated.models import DatasetUploadSession, DatasetUploadTarget

    source = tmp_path / "ticks.csv"
    source.write_bytes(b"timestamp,close\n1700000000,100.5\n")
    httpx_mock.add_response(url="https://uploads.example/upload-2", method="PUT", status_code=200)
    upload = DatasetUploadSession(
        upload_id="upload-2",
        upload=DatasetUploadTarget(url="https://uploads.example/upload-2", expires_in_minutes=15),
    )

    wf.upload_dataset_file(upload, source)

    request = httpx_mock.get_request(url="https://uploads.example/upload-2", method="PUT")
    assert request is not None
    assert request.content == source.read_bytes()
    assert "Authorization" not in request.headers
    assert "X-API-Key" not in request.headers


def test_upload_dataset_file_rejects_non_success_response(httpx_mock: HTTPXMock):
    from qtsurfer.api.client._generated.models import DatasetUploadSession, DatasetUploadTarget

    httpx_mock.add_response(url="https://uploads.example/upload-2", method="PUT", status_code=403)
    upload = DatasetUploadSession(
        upload_id="upload-2",
        upload=DatasetUploadTarget(url="https://uploads.example/upload-2", expires_in_minutes=15),
    )

    with pytest.raises(QTSUploadError, match="HTTP 403") as exc:
        wf.upload_dataset_file(upload, io.BytesIO(b"csv"))

    assert exc.value.status == 403
    assert "uploads.example" not in str(exc.value)


def test_upload_dataset_file_hides_presigned_url_on_transport_failure(httpx_mock: HTTPXMock):
    from qtsurfer.api.client._generated.models import DatasetUploadSession, DatasetUploadTarget

    url = "https://uploads.example/secret-signature"
    httpx_mock.add_exception(httpx.ConnectError(f"connection failed for {url}"), url=url)
    upload = DatasetUploadSession(
        upload_id="upload-2",
        upload=DatasetUploadTarget(url=url, expires_in_minutes=15),
    )

    with pytest.raises(QTSUploadError, match="transport failed") as exc:
        wf.upload_dataset_file(upload, io.BytesIO(b"csv"))

    assert "secret-signature" not in str(exc.value)
    assert exc.value.__cause__ is None


@pytest.mark.parametrize("suffix", ["qtsurfer.net", "qtsurfer.com"])
def test_upload_dataset_file_retries_storage_backup_after_connection_failure(
    httpx_mock: HTTPXMock, suffix: str
):
    from qtsurfer.api.client._generated.models import DatasetUploadSession, DatasetUploadTarget

    primary = f"https://storage.{suffix}/uploads/upload-2/raw.csv?X-Amz-Signature=secret"
    backup = f"https://storage2.{suffix}/uploads/upload-2/raw.csv?X-Amz-Signature=secret"
    httpx_mock.add_exception(httpx.ConnectError("storage unavailable"), url=primary, method="PUT")
    httpx_mock.add_response(url=backup, method="PUT", status_code=200)
    upload = DatasetUploadSession(
        upload_id="upload-2",
        upload=DatasetUploadTarget(url=primary, expires_in_minutes=15),
    )

    wf.upload_dataset_file(upload, io.BytesIO(b"csv"))

    requests = httpx_mock.get_requests()
    assert [request.url.host for request in requests] == [f"storage.{suffix}", f"storage2.{suffix}"]
    assert requests[1].url.path == requests[0].url.path
    assert requests[1].url.query == requests[0].url.query
    assert requests[1].content == b"csv"
    assert "Authorization" not in requests[1].headers


def test_upload_dataset_file_does_not_retry_storage_http_error(httpx_mock: HTTPXMock):
    from qtsurfer.api.client._generated.models import DatasetUploadSession, DatasetUploadTarget

    url = "https://storage.qtsurfer.net/uploads/upload-2/raw.csv?X-Amz-Signature=secret"
    httpx_mock.add_response(url=url, method="PUT", status_code=503)
    upload = DatasetUploadSession(
        upload_id="upload-2",
        upload=DatasetUploadTarget(url=url, expires_in_minutes=15),
    )

    with pytest.raises(QTSUploadError, match="HTTP 503"):
        wf.upload_dataset_file(upload, io.BytesIO(b"csv"))

    assert len(httpx_mock.get_requests()) == 1


def test_upload_dataset_file_reports_missing_path(tmp_path: Path):
    from qtsurfer.api.client._generated.models import DatasetUploadSession, DatasetUploadTarget

    upload = DatasetUploadSession(
        upload_id="upload-2",
        upload=DatasetUploadTarget(url="https://uploads.example/upload-2", expires_in_minutes=15),
    )

    with pytest.raises(QTSUploadError, match="source could not be read"):
        wf.upload_dataset_file(upload, tmp_path / "missing.csv")


def test_waiting_live_param_update_omits_effective_time(token, httpx_mock):
    from qtsurfer.api.client import types

    httpx_mock.add_response(
        url=f"{BASE}/live/run-1/params",
        method="PUT",
        json={"runId": "run-1", "paramsVersion": 2},
    )

    result = token.update_live_params("run-1", {"emaFast": 12})

    assert result.params_version == 2
    assert isinstance(result.effective_at_ms, types.Unset)


def test_move_dataset_to_root_sends_explicit_null(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/datasets/ds-1",
        method="PATCH",
        status_code=404,
        json={"code": 404, "message": "Dataset not found"},
    )

    with pytest.raises(QTSError) as error:
        token.move_dataset("ds-1", collection_id=None)

    assert error.value.status == 404
    assert json.loads(httpx_mock.get_requests()[-1].read()) == {"collectionId": None}


def test_exchange_listing_continuation_preserves_url_encoded_filters(token, httpx_mock):
    path = f"{BASE}/listings/binance"
    filters = "segment=spot&kind=trading&symbol=BTCUSDT&sinceMs=100&limit=5"
    page = {"events": [], "delaySeconds": 60, "visibleUntilMs": 1000}
    httpx_mock.add_response(
        url=f"{path}?{filters}",
        json={**page, "_links": {"next": {"href": f"/v1/listings/binance?{filters}&cursor=abc"}}},
    )
    httpx_mock.add_response(url=f"{path}?{filters}&cursor=abc", json=page)

    first = token.get_exchange_listings(
        "binance",
        segment=ListExchangeListingsSegment.SPOT,
        kind="trading",
        symbol="BTCUSDT",
        since_ms=100,
        limit=5,
    )
    assert first.delay_seconds == 60
    next_page = token.get_next_exchange_listings("binance", first)
    assert next_page.events == []
    assert token.get_next_exchange_listings("binance", next_page) is None


def test_paper_summary_handles_etag_and_multi_equity_omits_default_limit(token, httpx_mock):
    summary_url = f"{BASE}/live/run-1/paper/summary?windows=1h%2C24h"
    httpx_mock.add_response(
        url=summary_url,
        json={
            "runId": "run-1",
            "stage": "LIVE",
            "runInfo": PAPER_RUN_INFO,
            "accountMode": "instrument",
            "totals": [],
        },
        headers={"ETag": '"paper-1"'},
    )
    httpx_mock.add_response(
        url=summary_url, match_headers={"If-None-Match": '"paper-1"'}, status_code=304
    )
    httpx_mock.add_response(
        url=f"{BASE}/live/run-1/paper/equity?instruments=ETH%2FUSDT%2CBTC%2FUSDT",
        json={"curves": []},
    )

    first = token.get_live_run_paper_summary("run-1", windows=["1h", "24h"])
    assert first.summary.totals == []
    assert first.etag == '"paper-1"'
    assert not first.not_modified
    cached = token.get_live_run_paper_summary(
        "run-1", windows=["1h", "24h"], if_none_match=first.etag
    )
    assert cached.not_modified and cached.summary is None
    assert token.get_live_run_paper_equity_curves("run-1", ["ETH/USDT", "BTC/USDT"]).curves == []


def test_sweep_sends_late_attach_options_and_decodes_grid_size(token, httpx_mock):
    url = f"{BASE}/backtest/binance/ticker/executeSweep/prepare-1"
    httpx_mock.add_response(
        url=url,
        method="POST",
        status_code=202,
        json={
            "sweepId": "sweep-1",
            "requestId": "prepare-1",
            "totalRuns": 4,
            "gridSize": 2,
            "shards": 1,
            "seed": 42,
            "queued": True,
            "offsets": ["1m", "2m"],
        },
    )
    accepted = token.sweep(
        exchange_id="binance",
        type_="ticker",
        request_id="prepare-1",
        strategy_id="strategy-1",
        params={"cycle.seconds": {"values": [10, 20]}},
        offsets=["2m", "1m"],
        attach_delay="5s",
    )
    assert accepted.grid_size == 2 and accepted.total_runs == 4
    request = httpx_mock.get_request(url=url, method="POST")
    body = json.loads(request.read())
    assert body["offsets"] == ["2m", "1m"]
    assert body["attachDelay"] == "5s"
    assert "offset" not in body


def _group_accepted(**extra):
    return {
        "groupId": "group-1",
        "queued": True,
        "datasets": [
            {
                "datasetId": "ds-1",
                "versionId": "dsv-1",
                "name": "BTC 1m",
                "instrument": "BTC/USDT",
                "from": "2026-03-01T00:00:00Z",
                "to": "2026-03-07T00:00:00Z",
                "requestId": "request-1",
                "sweepId": "sweep-1",
            },
            {
                "datasetId": "ds-2",
                "versionId": "dsv-2",
                "name": "ETH 1m",
                "instrument": "ETH/USDT",
                "from": "2026-03-01T00:00:00Z",
                "to": "2026-03-07T00:00:00Z",
                "requestId": "request-2",
                "sweepId": "sweep-2",
            },
        ],
        "gridSize": 2,
        "totalRuns": 4,
        "seed": 42,
        **extra,
    }


def test_execute_sends_attach_context_and_leaves_it_out_when_absent(token, httpx_mock):
    url = f"{BASE}/backtest/binance/ticker/execute"
    httpx_mock.add_response(url=url, method="POST", status_code=202, json={"jobId": "job-1"})
    httpx_mock.add_response(url=url, method="POST", status_code=202, json={"jobId": "job-2"})

    with_context = token.execute(
        exchange_id="binance",
        type_="ticker",
        prepare_job_id="prepare-1",
        strategy_id="strategy-1",
        attach_context={"risk.score": 72, "risk.enabled": True},
    )
    without_context = token.execute(
        exchange_id="binance",
        type_="ticker",
        prepare_job_id="prepare-1",
        strategy_id="strategy-1",
    )

    first, second = httpx_mock.get_requests(url=url, method="POST")
    assert json.loads(first.read())["attachContext"] == {"risk.score": 72, "risk.enabled": True}
    assert "attachContext" not in json.loads(second.read())
    assert with_context.job_id == "job-1"
    assert without_context.job_id == "job-2"


def test_execute_sends_params_and_leaves_them_out_when_absent(token, httpx_mock):
    url = f"{BASE}/backtest/binance/ticker/execute"
    for job_id in ("job-1", "job-2", "job-3"):
        httpx_mock.add_response(url=url, method="POST", status_code=202, json={"jobId": job_id})
    common = {
        "exchange_id": "binance",
        "type_": "ticker",
        "prepare_job_id": "prepare-1",
        "strategy_id": "strategy-1",
    }

    with_params = token.execute(
        **common,
        params={"ema.fast.period": 9, "risk.pct": 0.5, "useStop": True, "mode": "aggressive"},
    )
    without_params = token.execute(**common)
    empty_params = token.execute(**common, params={})

    first, second, third = httpx_mock.get_requests(url=url, method="POST")
    sent = json.loads(first.read())["params"]
    assert sent == {"ema.fast.period": 9, "risk.pct": 0.5, "useStop": True, "mode": "aggressive"}
    assert type(sent["ema.fast.period"]) is int and sent["useStop"] is True
    assert "params" not in json.loads(second.read())
    assert "params" not in json.loads(third.read())
    assert [with_params.job_id, without_params.job_id, empty_params.job_id] == [
        "job-1",
        "job-2",
        "job-3",
    ]


def test_execute_params_travel_with_the_other_optional_fields(token, httpx_mock):
    url = f"{BASE}/backtest/binance/ticker/execute"
    httpx_mock.add_response(url=url, method="POST", status_code=202, json={"jobId": "job-1"})

    token.execute(
        exchange_id="binance",
        type_="ticker",
        prepare_job_id="prepare-1",
        strategy_id="strategy-1",
        params={"ema.fast.period": 9},
        offset="10m",
        attach_context={"risk.score": "72"},
    )

    body = json.loads(httpx_mock.get_request(url=url, method="POST").read())
    assert body["params"] == {"ema.fast.period": 9}
    assert body["offset"] == "10m"
    assert body["attachContext"] == {"risk.score": "72"}


@pytest.mark.parametrize(
    "value",
    [
        [9, 21],
        (9, 21),
        {"values": [9, 21]},
        {9, 21},
        None,
        float("nan"),
        float("inf"),
    ],
    ids=["list", "tuple", "mapping", "set", "none", "nan", "inf"],
)
def test_execute_rejects_a_params_value_that_is_not_a_scalar_before_any_request(
    token, httpx_mock, value
):
    with pytest.raises(ValueError, match=r"params\['ema.fast.period'\]"):
        token.execute(
            exchange_id="binance",
            type_="ticker",
            prepare_job_id="prepare-1",
            strategy_id="strategy-1",
            params={"ema.fast.period": value},
        )

    assert httpx_mock.get_requests(url=f"{BASE}/backtest/binance/ticker/execute") == []


def test_sweep_sends_attach_context_and_leaves_it_out_when_absent(token, httpx_mock):
    url = f"{BASE}/backtest/binance/ticker/executeSweep/prepare-1"
    body = {
        "sweepId": "sweep-1",
        "requestId": "prepare-1",
        "totalRuns": 2,
        "gridSize": 2,
        "shards": 1,
        "seed": 42,
        "queued": True,
    }
    httpx_mock.add_response(
        url=url,
        method="POST",
        status_code=202,
        json={**body, "attachContext": {"risk.score": "72", "risk.tier": "high"}},
    )
    httpx_mock.add_response(url=url, method="POST", status_code=202, json=body)
    common = {
        "exchange_id": "binance",
        "type_": "ticker",
        "request_id": "prepare-1",
        "strategy_id": "strategy-1",
        "params": {"maxRisk": {"values": [40, 90]}},
    }

    accepted = token.sweep(**common, attach_context={"risk.score": "72", "risk.tier": "high"})
    plain = token.sweep(**common)

    first, second = httpx_mock.get_requests(url=url, method="POST")
    assert json.loads(first.read())["attachContext"] == {"risk.score": "72", "risk.tier": "high"}
    assert "attachContext" not in json.loads(second.read())
    assert accepted.attach_context["risk.tier"] == "high"
    assert plain.attach_context is UNSET


def test_backtest_history_continuation_preserves_filters(token, httpx_mock):
    url = f"{BASE}/backtests"
    filters = {"kind": "sweep", "strategyId": "strategy-1", "limit": 1}
    httpx_mock.add_response(
        url=httpx.URL(url, params=filters),
        json={
            "backtests": [],
            "_links": {
                "next": {
                    "href": "/v1/backtests?kind=sweep&strategyId=strategy-1&limit=1&cursor=next"
                }
            },
        },
    )
    httpx_mock.add_response(
        url=httpx.URL(url, params={**filters, "cursor": "next"}), json={"backtests": []}
    )

    page = token.get_backtests(kind=BacktestKind.SWEEP, strategy_id="strategy-1", limit=1)
    following = token.get_next_backtests(page)

    assert following.backtests == []
    assert token.get_next_backtests(following) is None


def test_validate_sweep_group_sends_the_group_body_without_submitting(token, httpx_mock):
    url = f"{BASE}/backtest/user/ticker/executeSweepGroup/validate"
    httpx_mock.add_response(
        url=url,
        method="POST",
        json={
            "totalRuns": 8,
            "gridSize": 2,
            "datasets": [],
            "offsets": ["1m", "9d"],
            "outOfRange": [{"datasetId": "ds-2", "offset": "9d", "reason": "After the data ends"}],
        },
    )
    body = {
        "strategyId": "strategy-1",
        "datasetIds": ["ds-1", "ds-2"],
        "offsets": ["9d", "1m"],
        "sweep": {
            "params": {"rsiPeriod": {"values": [7, 28]}},
            "sampler": "grid",
            "objective": "sharpe",
        },
    }

    preview = token.validate_sweep_group(
        type_="ticker", body=ExecuteSweepGroupRequest.from_dict(body)
    )

    assert preview.total_runs == 8
    assert preview.offsets == ["1m", "9d"]
    assert preview.out_of_range[0].dataset_id == "ds-2"
    assert preview.out_of_range[0].offset == "9d"
    assert json.loads(httpx_mock.get_request(url=url, method="POST").read()) == body


def test_sweep_group_over_a_collection_with_exclusions(token, httpx_mock):
    url = f"{BASE}/backtest/user/ticker/executeSweepGroup"
    httpx_mock.add_response(
        url=url, method="POST", status_code=202, json=_group_accepted(offset="7m")
    )

    accepted = token.sweep_group(
        type_="ticker",
        strategy_id="strategy-1",
        params={"rsiPeriod": {"from": 7, "to": 28, "step": 1}},
        seed=42,
        collection_id="collection-1",
        exclude_dataset_ids=["ds-3"],
        offset="7m",
        attach_delay="5s",
    )

    assert accepted.group_id == "group-1"
    assert accepted.queued is True
    assert [dataset.dataset_id for dataset in accepted.datasets] == ["ds-1", "ds-2"]
    assert accepted.datasets[0].sweep_id == "sweep-1"
    assert accepted.grid_size == 2 and accepted.total_runs == 4 and accepted.seed == 42
    request = httpx_mock.get_request(url=url, method="POST")
    body = json.loads(request.read())
    assert body["strategyId"] == "strategy-1"
    assert body["sweep"]["params"] == {"rsiPeriod": {"from": 7, "to": 28, "step": 1}}
    assert body["sweep"]["sampler"] == "grid"
    assert body["sweep"]["objective"] == "sharpe"
    assert body["sweep"]["seed"] == 42
    assert body["collectionId"] == "collection-1"
    assert body["excludeDatasetIds"] == ["ds-3"]
    assert body["offset"] == "7m"
    assert body["attachDelay"] == "5s"
    assert "datasetIds" not in body
    for field in ("offsets", "walkForward", "attachContext"):
        assert field not in body


def test_sweep_group_over_explicit_datasets(token, httpx_mock):
    url = f"{BASE}/backtest/user/kline/executeSweepGroup"
    httpx_mock.add_response(url=url, method="POST", status_code=202, json=_group_accepted())

    token.sweep_group(
        type_="kline",
        strategy_id="strategy-1",
        params={"lookback": {"values": [10, 20]}},
        sampler="random",
        objective="sortino",
        samples=8,
        dataset_ids=["ds-2", "ds-1"],
        offsets=["1m", "5m"],
    )

    body = json.loads(httpx_mock.get_request(url=url, method="POST").read())
    assert body["datasetIds"] == ["ds-2", "ds-1"]
    assert body["offsets"] == ["1m", "5m"]
    assert body["sweep"]["sampler"] == "random"
    assert body["sweep"]["objective"] == "sortino"
    assert body["sweep"]["samples"] == 8
    assert "collectionId" not in body
    assert "excludeDatasetIds" not in body
    assert "offset" not in body
    assert "attachDelay" not in body


def test_sweep_group_rejection_raises_qts_error(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/backtest/user/ticker/executeSweepGroup",
        method="POST",
        status_code=400,
        json={"code": 400, "message": "ds-9 is deleted", "retryable": False},
    )

    with pytest.raises(QTSError, match="ds-9 is deleted") as exc_info:
        token.sweep_group(
            type_="ticker",
            strategy_id="strategy-1",
            params={"lookback": {"values": [10, 20]}},
            dataset_ids=["ds-1", "ds-9"],
        )

    assert exc_info.value.status == 400
    assert exc_info.value.retryable is False


def _group_result(status, **extra):
    return {
        "groupId": "group-1",
        "status": status,
        "rank": "winRate",
        "datasets": [
            {
                "datasetId": "ds-1",
                "versionId": "dsv-1",
                "name": "BTC 1m",
                "instrument": "BTC/USDT",
                "from": "2026-03-01T00:00:00Z",
                "to": "2026-03-07T00:00:00Z",
                "requestId": "request-1",
                "sweepId": "sweep-1",
                "status": "COMPLETED",
            }
        ],
        "progress": {
            "datasetsDone": 1,
            "datasets": 1,
            "runsDone": 2,
            "runsCompleted": 2,
            "runsFailed": 0,
            "runsCancelled": 0,
            "runs": 2,
        },
        "leaderboardSize": 2,
        "truncated": False,
        "leaderboard": [
            {
                "rank": 1,
                "gridIx": 1,
                "params": {"lookback": 20},
                "datasets": 1,
                "entries": 1,
                "wins": 1,
                "winRate": 1,
                "totalPnlPct": 1.9,
                "aborted": False,
                "byDataset": [
                    {
                        "datasetId": "ds-1",
                        "trades": 58,
                        "entered": True,
                        "pnlPct": 1.9,
                        "pnl": 190.0,
                        "aborted": False,
                    }
                ],
            },
            {
                "rank": 2,
                "gridIx": 0,
                "params": {"lookback": 10},
                "datasets": 1,
                "entries": 0,
                "wins": 0,
                "totalPnlPct": 0.0,
                "aborted": False,
                "byDataset": [
                    {
                        "datasetId": "ds-1",
                        "trades": 0,
                        "entered": False,
                        "pnlPct": 0.0,
                        "pnl": 0.0,
                        "aborted": False,
                    }
                ],
            },
        ],
        **extra,
    }


def test_get_sweep_group_result_polls_to_a_terminal_status_and_reads_run_info(token, httpx_mock):
    url = f"{BASE}/backtest/user/ticker/executeSweepGroup/group-1"
    run_info = {
        "engineVersions": ["1.2.3"],
        "apiVersion": "1.0.0",
        "contractVersion": "1.0.0",
        "emulator": {"kind": "classic"},
        "economy": {"funding": 100.0, "feeLeg": "RECEIVED", "entryPct": 100.0},
        "configHash": "sha256:" + "0" * 64,
    }
    httpx_mock.add_response(url=url, json=_group_result("RUNNING"))
    httpx_mock.add_response(url=url, json=_group_result("COMPLETED", runInfo=run_info))

    running = token.get_sweep_group_result(type_="ticker", group_id="group-1")
    done = token.get_sweep_group_result(type_="ticker", group_id="group-1")

    assert running.status is ExecuteSweepGroupResultStatus.RUNNING
    assert done.status is ExecuteSweepGroupResultStatus.COMPLETED
    assert done.progress.datasets_done == 1 and done.progress.runs == 2
    assert done.run_info.engine_versions == ["1.2.3"]
    assert done.run_info.emulator.kind == "classic"
    assert done.run_info.economy.entry_pct == 100.0
    assert running.run_info is UNSET
    best, never_entered = done.leaderboard
    assert best.win_rate == 1 and best.by_dataset[0].entered is True
    assert never_entered.entries == 0
    assert never_entered.win_rate is UNSET and never_entered.profit_ratio is UNSET
    assert never_entered.by_dataset[0].entered is False
    assert all(request.url.query == b"" for request in httpx_mock.get_requests(url=url))


@pytest.mark.parametrize("rank", ["total", GetSweepGroupResultRank.PROFITRATIO])
def test_get_sweep_group_result_sends_the_requested_rank(token, httpx_mock, rank):
    expected = GetSweepGroupResultRank(rank).value
    httpx_mock.add_response(
        url=f"{BASE}/backtest/user/ticker/executeSweepGroup/group-1?rank={expected}",
        json=_group_result("PARTIAL", rank=expected, failed=[{"datasetId": "ds-2", "reason": "x"}]),
    )

    result = token.get_sweep_group_result(type_="ticker", group_id="group-1", rank=rank)

    assert result.status is ExecuteSweepGroupResultStatus.PARTIAL
    assert result.rank.value == expected
    assert result.failed[0].dataset_id == "ds-2"


def test_get_sweep_group_result_sends_composite_rank_and_selected_offset(token, httpx_mock):
    url = f"{BASE}/backtest/user/ticker/executeSweepGroup/group-1"
    rank = "winRate,totalPnlPct"
    httpx_mock.add_response(
        url=httpx.URL(url, params={"rank": rank, "offset": "1m"}),
        json={**_group_result("COMPLETED", rank=rank), "offset": "1m"},
    )

    result = token.get_sweep_group_result(
        type_="ticker", group_id="group-1", rank=rank, offset="1m"
    )

    assert result.rank == rank
    assert result.offset == "1m"


def test_get_sweep_group_result_unknown_group_raises_qts_error(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/backtest/user/ticker/executeSweepGroup/missing",
        status_code=404,
        json={"code": 404, "message": "Group not found", "retryable": False},
    )

    with pytest.raises(QTSError, match="Group not found") as exc_info:
        token.get_sweep_group_result(type_="ticker", group_id="missing")

    assert exc_info.value.status == 404


def test_cancel_sweep_group_sends_delete(token, httpx_mock):
    url = f"{BASE}/backtest/user/ticker/executeSweepGroup/group-1"
    httpx_mock.add_response(
        url=url, method="DELETE", json={"status": "cancelling", "groupId": "group-1"}
    )

    cancelled = token.cancel_sweep_group(type_="ticker", group_id="group-1")

    assert cancelled.group_id == "group-1"
    assert cancelled.status.value == "cancelling"


def test_get_sweep_result_exposes_attach_context_and_run_info(token, httpx_mock):
    httpx_mock.add_response(
        url=re.compile(
            rf"{re.escape(BASE)}/backtest/binance/ticker/executeSweep/prepare-1/sweep-1.*"
        ),
        json={
            "sweepId": "sweep-1",
            "status": "COMPLETED",
            "objective": "sharpe",
            "order": "ranked",
            "progress": {
                "done": 2,
                "total": 2,
                "aborted": 0,
                "shardCount": 1,
                "pendingShards": 0,
                "failedShards": 0,
                "retrying": 0,
                "notStarted": 0,
            },
            "leaderboardSize": 0,
            "truncated": False,
            "leaderboard": [],
            "state": {"contextId": "sweep-1", "status": "Completed", "size": 2, "completed": 2},
            "attachContext": {"risk.score": "72"},
            "runInfo": {
                "engineVersions": ["1.2.3"],
                "apiVersion": "1.0.0",
                "contractVersion": "1.0.0",
                "emulator": {"kind": "classic"},
                "economy": {"feeLeg": "RECEIVED"},
                "configHash": "sha256:" + "0" * 64,
            },
        },
    )

    result = token.get_sweep_result(
        exchange_id="binance",
        type_="ticker",
        request_id="prepare-1",
        sweep_id="sweep-1",
        rank="winRate,totalPnlPct",
    )

    assert httpx_mock.get_requests()[-1].url.params["rank"] == "winRate,totalPnlPct"
    assert result.attach_context["risk.score"] == "72"
    assert result.run_info.engine_versions == ["1.2.3"]
    assert result.run_info.config_hash.startswith("sha256:")


def test_live_paper_exposes_run_info_and_effective_economy(token, httpx_mock):
    httpx_mock.add_response(
        url=f"{BASE}/live/run-1/paper",
        json={
            "runId": "run-1",
            "stage": "LIVE",
            "runInfo": {
                **PAPER_RUN_INFO,
                "engineVersions": ["1.2.3"],
                "firstDataAt": 1_728_000_000,
            },
            "unfunded": [{"instrument": "ETH/EUR", "currency": "EUR", "sinceMs": 1200}],
            "accounts": [
                {
                    "currency": "USDT",
                    "initialFunding": 1000.0,
                    "equity": 1000.0,
                    "realisedPnl": 0.0,
                    "trades": 0,
                    "gaps": 1,
                    "lostPositions": [
                        {"instrument": "BTC/USDT", "base": 0.1, "cost": 50.0, "lostAtMs": 1234}
                    ],
                    "openPositions": [],
                    "effective": {
                        "emulator": {"kind": "classic"},
                        "economy": {"feeLeg": "RECEIVED", "entryPct": 50.0},
                    },
                }
            ],
        },
    )

    paper = token.get_live_run_paper("run-1")

    assert paper.run_info.config_hash == PAPER_RUN_INFO["configHash"]
    assert paper.run_info.engine_versions == ["1.2.3"]
    assert paper.run_info.first_data_at == 1_728_000_000
    assert paper.unfunded[0].currency == "EUR"
    assert paper.accounts[0].lost_positions[0].instrument == "BTC/USDT"
    effective = paper.accounts[0].effective
    assert effective.emulator.kind == "classic"
    assert effective.economy.entry_pct == 50.0


def test_get_plans_uses_public_endpoint(httpx_mock):
    url = f"{BASE}/plans"
    httpx_mock.add_response(url=url, json={"plans": []})
    result = get_plans(base_url=BASE)
    assert result is not None
    assert result.plans == []
    request = httpx_mock.get_request(url=url)
    assert request is not None
    assert "Authorization" not in request.headers


def test_get_plans_snapshot_reuses_the_server_etag(httpx_mock):
    url = f"{BASE}/plans"
    etag = '"plans-v1"'
    httpx_mock.add_response(url=url, headers={"ETag": etag}, json={"plans": []})
    httpx_mock.add_response(
        url=url, match_headers={"If-None-Match": etag}, headers={"ETag": etag}, status_code=304
    )

    first = get_plans_snapshot(base_url=BASE)
    assert first.catalogue is not None
    assert first.etag == etag
    assert not first.not_modified

    cached = get_plans_snapshot(base_url=BASE, if_none_match=first.etag)
    assert cached.catalogue is None
    assert cached.etag == etag
    assert cached.not_modified


def test_validate_sweep_returns_diagnostics_and_field_errors(token, httpx_mock):
    url = f"{BASE}/backtest/binance/ticker/executeSweep/prepare-1/validate"
    httpx_mock.add_response(
        url=url,
        method="POST",
        json={"totalRuns": 2, "gridSize": 1, "shards": 1, "outOfRange": []},
    )
    httpx_mock.add_response(
        url=url,
        method="POST",
        status_code=400,
        json={
            "code": 400,
            "message": "invalid value",
            "reason": "VALUE_OUT_OF_RANGE",
            "field": "baseConfig.feeRate",
        },
    )
    body = ExecuteSweepRequest.from_dict(
        {
            "strategyId": "strategy-1",
            "sweep": {"params": {"lookback": {"values": [20]}}},
            "offsets": ["1m", "5m"],
        }
    )
    args = {"exchange_id": "binance", "type_": "ticker", "request_id": "prepare-1", "body": body}

    check = token.validate_sweep(**args)
    assert check is not None
    assert (check.total_runs, check.grid_size, check.shards) == (2, 1, 1)
    assert check.out_of_range == []
    first = httpx_mock.get_request(url=url, method="POST")
    assert first is not None
    assert json.loads(first.read())["offsets"] == ["1m", "5m"]

    with pytest.raises(QTSError) as exc:
        token.validate_sweep(**args)
    assert exc.value.status == 400
    assert exc.value.field == "baseConfig.feeRate"
    assert exc.value.reason == "VALUE_OUT_OF_RANGE"
