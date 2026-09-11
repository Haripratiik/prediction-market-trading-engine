"""What a venue must offer before it can be RECORDED.

The execution side has been written against interfaces for a while:
`execution.executor.VenueOrderClient` names the four methods the executor sends
through, and `execution.fillfeed.FillSource` names the one method ingestion
reads.  Neither module imports `KalshiClient`.

The recording side was the opposite.  Every recorder imported `KalshiClient`
concretely, three of the four reached past the public surface into the private
`_request`, and the Kalshi URL paths plus the CloudFront cache-buster lived in
`recorder/` rather than in the venue package.  That is the coupling this module
removes.

WHY THIS FILE IS IN `venues/` AND NOT `recorder/`
-------------------------------------------------
`VenueOrderClient` sits beside its consumer because it has exactly one, and the
implementers already exist.  Here neither is true.  Four separate recorders read
four overlapping slices, and the reason to name the surface at all is so a
SECOND venue client can be written against it, which means the definition has to
be discoverable from `venues/`.  `VenueError` settles it: `venues.kalshi.client`
raises it and `recorder/*` catches it, so it cannot live in either without one
importing the other.

NOTHING INHERITS FROM THESE
---------------------------
They are `Protocol`s, so conformance is structural.  `KalshiClient` satisfies
every one of them without importing this module and without naming it, and an
in-memory fake satisfies them by having the right methods.  A recorder should
depend on the NARROWEST one that covers what it calls, never on
`MarketDataSource`, which is only the union.

THE SEAM THAT IS STILL OPEN, STATED PLAINLY
-------------------------------------------
`market_rows`, `trade_page` and `candles` return the venue's own JSON rows.  The
protocol standardises WHICH call a recorder makes and where the venue's URL
shapes live; it does NOT standardise the payload.  `Market.from_api`,
`recorder.l1.poll_trades` and `recorder.history.store` all read Kalshi field
names, so a second venue either emits rows in that shape or those three parsers
grow a branch.  Normalising the payloads means a per-venue row model, which is a
change to `core.models` and a separate piece of work.  The three typed methods
(`list_series`, `fetch_universe`, `market_result`) have no such caveat.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any, Protocol

from core.models import Event, Market, Series


class VenueError(RuntimeError):
    """A venue refused a request or could not be reached.

    Recorders catch this to keep a loop alive across one bad response, so it has
    to be raisable by something that is not Kalshi: a test double that can only
    signal failure by raising `KalshiError` has not been decoupled from Kalshi.
    `except` clauses match on real subclasses and ignore `abc` virtual
    registration, so this must be a genuine base class, and `KalshiError`
    derives from it.

    `status` carries the HTTP-ish code when there is one.  It defaults to 0 so
    that `exc.status == 404` is answerable for any source, not only a REST one.
    `recorder.settlements` branches on exactly that to tell "this market is gone"
    apart from "this request failed".
    """

    status: int = 0


class UniverseSource(Protocol):
    """`recorder.main.Recorder`: the slow, broad sweep.

    Both methods return parsed domain objects, so this slice is venue-neutral all
    the way through.
    """

    def list_series(self) -> list[Series]: ...

    def fetch_universe(self, **kwargs: Any) -> tuple[list[Event], list[Market]]: ...


class MarketRowSource(Protocol):
    """A bulk read of named markets, as the venue's own rows.

    Two recorders want the same call for different fields: `recorder.l1` parses
    the quote, `recorder.settlements` reads `status` / `result` /
    `settlement_ts`, which `core.models.Market` does not carry.  Returning rows
    rather than `Market` objects is what lets one call serve both.
    """

    def market_rows(self, tickers: Sequence[str]) -> list[dict[str, Any]]: ...


class QuoteSource(MarketRowSource, Protocol):
    """`recorder.l1.L1Recorder`: top of book plus the public trade tape."""

    def trade_page(
        self, *, cursor: str | None = None, limit: int = 1000
    ) -> tuple[list[dict[str, Any]], str | None]: ...


class CandleSource(Protocol):
    """`recorder.history.HistoryRecorder`: OHLC bars over a closed window.

    The window is the CALLER's, already chunked.  A venue that caps window width
    exposes the cap as a number the recorder can read (`max_window_s`) rather
    than enforcing it silently, because a silent cap turns a long backfill into a
    short one with no error.
    """

    def candles(
        self,
        ticker: str,
        series: str,
        *,
        start_ts: int,
        end_ts: int,
        period_minutes: int = 1,
    ) -> list[dict[str, Any]]: ...


class SettlementFeed(MarketRowSource, Protocol):
    """`recorder.settlements.SettlementRecorder`: how markets resolved.

    Named `Feed` rather than `Source` only to stay distinguishable from
    `core.models.SettlementSource`, which is an event's list of resolution
    authorities and an unrelated idea.

    Two sources on purpose, and the difference is the design of that recorder:
    `market_result` is MARKET data and needs no credentials, so it is the one
    that works in shadow mode; `iter_settlements` is the ACCOUNT's own settled
    positions and is empty in shadow by construction.
    """

    def market_result(self, ticker: str) -> tuple[str, int | None, bool]: ...

    def iter_settlements(self, **params: Any) -> Iterator[dict[str, Any]]: ...


class MarketDataSource(
    UniverseSource, QuoteSource, CandleSource, SettlementFeed, Protocol
):
    """The union of the four slices: everything the recorders can read.

    Here to name the whole surface a full venue client covers, and for the one
    test that asserts `KalshiClient` still covers it.  Do NOT annotate a
    recorder with this.  A recorder that demands the union forces a fake for one
    job to implement eight methods it will never call, and that is the wide
    protocol nothing can satisfy.
    """
