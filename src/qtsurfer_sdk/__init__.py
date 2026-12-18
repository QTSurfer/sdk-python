"""QTSurfer Python SDK.

Public surface::

    from qtsurfer_sdk import auth, AuthenticatedSession, TokenStore, InMemoryTokenStore
    from qtsurfer_sdk import QTSAuthError, QTSError

The :func:`auth` helper is the recommended entry point: one call exchanges
a long-lived API key for a short-lived JWT and returns an
:class:`AuthenticatedSession` that transparently refreshes the JWT on 401.
"""

from qtsurfer.api.client.models import (
    AuthTokenErrorCode,
    AuthTokenRejectedError,
    Collection,
    CollectionDeleted,
    CollectionList,
    DatasetCreated,
    DatasetWithLinks,
    EquityCurveOutMode,
    ErrorNextCall,
    ExchangeListingEvent,
    ExchangeListingPage,
    ExecutionEmulator,
    GetLiveRunPaperEquityMeasure,
    InstrumentCatalogueResponse,
    InstrumentListResponse,
    InsufficientScopeErrorCode,
    KeyScopes,
    ListDatasetsResponse200,
    ListExchangeListingsSegment,
    LiveInstrumentPage,
    LivePaperConfigAccounts,
    LivePaperEquityCurve,
    LivePaperEquityCurves,
    LivePaperSummary,
    LiveParamsUpdateResult,
    LiveRunDetail,
    LiveSignalPage,
    LiveTradePage,
    PoolDetail,
    PoolListResponse,
    SignalDeliveryPage,
    SweepBaseConfig,
)

from qtsurfer_sdk._errors import (
    QTSAuthError,
    QTSCanceledError,
    QTSCompileError,
    QTSDownloadError,
    QTSError,
    QTSExecutionError,
    QTSInsufficientScopeError,
    QTSLiveSignalCursorExpiredError,
    QTSPreparationError,
    QTSTimeoutError,
    QTSUploadError,
)
from qtsurfer_sdk._session import APIKEY_ENV_VAR, AuthenticatedSession, auth
from qtsurfer_sdk._tokens import InMemoryTokenStore, TokenStore
from qtsurfer_sdk._workflows import LivePaperSummarySnapshot, LiveRunSnapshot

__all__ = [
    "APIKEY_ENV_VAR",
    "AuthenticatedSession",
    "AuthTokenErrorCode",
    "AuthTokenRejectedError",
    "Collection",
    "CollectionDeleted",
    "CollectionList",
    "DatasetCreated",
    "DatasetWithLinks",
    "EquityCurveOutMode",
    "ErrorNextCall",
    "ExchangeListingEvent",
    "ExchangeListingPage",
    "ExecutionEmulator",
    "GetLiveRunPaperEquityMeasure",
    "InstrumentCatalogueResponse",
    "InstrumentListResponse",
    "InsufficientScopeErrorCode",
    "InMemoryTokenStore",
    "KeyScopes",
    "ListDatasetsResponse200",
    "ListExchangeListingsSegment",
    "LiveInstrumentPage",
    "LivePaperConfigAccounts",
    "LiveParamsUpdateResult",
    "LivePaperEquityCurve",
    "LivePaperEquityCurves",
    "LivePaperSummary",
    "LivePaperSummarySnapshot",
    "LiveRunDetail",
    "LiveRunSnapshot",
    "LiveSignalPage",
    "LiveTradePage",
    "PoolDetail",
    "PoolListResponse",
    "QTSAuthError",
    "QTSCanceledError",
    "QTSCompileError",
    "QTSDownloadError",
    "QTSError",
    "QTSExecutionError",
    "QTSInsufficientScopeError",
    "QTSLiveSignalCursorExpiredError",
    "QTSPreparationError",
    "QTSTimeoutError",
    "QTSUploadError",
    "SignalDeliveryPage",
    "SweepBaseConfig",
    "TokenStore",
    "auth",
]
