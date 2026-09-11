"""The recorders depend on an INTERFACE, not on Kalshi.  `venues/base.py`.

The claim under test is narrow and checkable: every recorder can be driven to
completion, writing real rows into a real database, by an in-memory object that
knows nothing about Kalshi.  If that holds, the protocol is load-bearing.  If it
does not, the protocol is an annotation someone wrote on top of a concrete
dependency, and annotations do not survive contact with a second venue.

So these tests are deliberately hostile in three ways:

  * `KalshiClient` is replaced with a class that raises if anything constructs
    it, in all four recorder modules at once.  A recorder that quietly falls back
    to the real client fails here rather than at the first live run.
  * Every fake carries a `_request` that fails the test if it is ever called.
    Three of the four recorders used to reach past the client's public surface
    into that private method with a Kalshi URL in hand, so "does not call
    `_request`" is the specific regression being locked out.
  * The narrow fakes implement ONE protocol each and nothing else.  A protocol
    is only as good as its smallest honest implementation, and a recorder that
    needs the union has not been decoupled from anything.

What these tests do NOT claim is in `venues/base.py` under "the seam that is
still open": `market_rows`, `trade_page` and `candles` hand back the venue's own
rows, and the parsers downstream read Kalshi field names.
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from core.db import Database
from core.models import Event, Market, Series, now_us
from recorder.history import MAX_WINDOW_S, HistoryRecorder
from recorder.l1 import L1Recorder
from recorder.main import Recorder
from recorder.settlements import SettlementRecorder
from venues.base import (
    CandleSource,
    MarketDataSource,
    QuoteSource,
    SettlementFeed,
    UniverseSource,
    VenueError,
)

T0 = 1_700_000_000_000_000


@pytest.fixture()
def db():
    with Database(":memory:") as handle:
        yield handle


# --------------------------------------------------------------------------- #
# A venue that is not Kalshi
# --------------------------------------------------------------------------- #
class NotKalshi:
    """Every method in `MarketDataSource`, answered from memory.

    Nothing here imports `venues.kalshi`, opens a socket, or knows what a URL
    is.  `max_window_s` is deliberately an hour rather than Kalshi's seven days,
    so a recorder that still hardwires the Kalshi cap is visible as a wrong
    number of chunks rather than as an identical result.
    """

    max_window_s = 3_600

    def __init__(
        self,
        *,
        series: tuple[Series, ...] = (),
        events: tuple[Event, ...] = (),
        markets: tuple[Market, ...] = (),
        rows: tuple[dict[str, Any], ...] = (),
        trade_pages: tuple[tuple[list[dict[str, Any]], str | None], ...] = (),
        bars: tuple[dict[str, Any], ...] = (),
        results: dict[str, tuple[str, int | None, bool]] | None = None,
        settlements: tuple[dict[str, Any], ...] = (),
        raise_on: frozenset[str] = frozenset(),
        error: VenueError | None = None,
    ) -> None:
        self._series = list(series)
        self._events = list(events)
        self._markets = list(markets)
        self._rows = list(rows)
        self._trade_pages = list(trade_pages)
        self._bars = list(bars)
        self._results = dict(results or {})
        self._settlements = list(settlements)
        self._raise_on = set(raise_on)
        self._error = error or VenueError("the venue said no")
        self.calls: list[tuple[str, Any]] = []
        self.windows: list[tuple[int, int]] = []

    def _note(self, name: str, detail: Any = None) -> None:
        self.calls.append((name, detail))
        if name in self._raise_on:
            raise self._error

    # -- the trap.  Nothing may reach past the public surface. ---------------
    def _request(self, *a: Any, **k: Any) -> dict[str, Any]:
        raise AssertionError(
            "a recorder called the private _request; that is the concrete "
            f"coupling this protocol exists to remove (args={a!r})"
        )

    # -- UniverseSource ------------------------------------------------------
    def list_series(self) -> list[Series]:
        self._note("list_series")
        return list(self._series)

    def fetch_universe(self, **kwargs: Any) -> tuple[list[Event], list[Market]]:
        self._note("fetch_universe", kwargs)
        return list(self._events), list(self._markets)

    # -- MarketRowSource -----------------------------------------------------
    def market_rows(self, tickers: Any) -> list[dict[str, Any]]:
        wanted = set(tickers)
        self._note("market_rows", list(tickers))
        return [r for r in self._rows if r.get("ticker") in wanted]

    # -- QuoteSource ---------------------------------------------------------
    def trade_page(self, *, cursor: str | None = None,
                   limit: int = 1000) -> tuple[list[dict[str, Any]], str | None]:
        self._note("trade_page", cursor)
        if not self._trade_pages:
            return [], None
        index = 0 if cursor is None else min(int(cursor), len(self._trade_pages) - 1)
        return self._trade_pages[index]

    # -- CandleSource --------------------------------------------------------
    def candles(self, ticker: str, series: str, *, start_ts: int, end_ts: int,
                period_minutes: int = 1) -> list[dict[str, Any]]:
        self._note("candles", ticker)
        self.windows.append((start_ts, end_ts))
        return [b for b in self._bars
                if start_ts <= int(b["end_period_ts"]) < end_ts]

    # -- SettlementFeed ------------------------------------------------------
    def market_result(self, ticker: str) -> tuple[str, int | None, bool]:
        self._note("market_result", ticker)
        return self._results.get(ticker, ("active", None, False))

    def iter_settlements(self, **params: Any) -> Any:
        self._note("iter_settlements", params)
        yield from self._settlements


# Single-protocol doubles.  Each implements exactly one slice, which is the
# operational definition of "the protocol is not wider than the usage".
class UniverseOnly:
    def list_series(self) -> list[Series]:
        return [Series(ticker="KXONLY", title="only")]

    def fetch_universe(self, **kwargs: Any) -> tuple[list[Event], list[Market]]:
        return ([Event(event_ticker="E-1", series_ticker="KXONLY")],
                [Market(ticker="E-1-A", event_ticker="E-1", yes_bid=40, yes_ask=42)])


class QuotesOnly:
    def market_rows(self, tickers: Any) -> list[dict[str, Any]]:
        return [{"ticker": t, "event_ticker": "E-1", "status": "active",
                 "yes_bid_dollars": "0.4000", "yes_ask_dollars": "0.4200"}
                for t in tickers]

    def trade_page(self, *, cursor: str | None = None,
                   limit: int = 1000) -> tuple[list[dict[str, Any]], str | None]:
        return [{"trade_id": "t-1", "ticker": "E-1-A",
                 "created_time": "2026-01-01T00:00:00Z",
                 "yes_price_dollars": "0.4100", "count_fp": "7",
                 "taker_side": "yes"}], None


class CandlesOnly:
    def candles(self, ticker: str, series: str, *, start_ts: int, end_ts: int,
                period_minutes: int = 1) -> list[dict[str, Any]]:
        return [{"end_period_ts": start_ts + 60,
                 "yes_bid": {"close_dollars": "0.4000"},
                 "yes_ask": {"close_dollars": "0.4200"},
                 "price": {"close_dollars": "0.4100"},
                 "volume_fp": "3", "open_interest_fp": "9"}]


class SettlementsOnly:
    def market_rows(self, tickers: Any) -> list[dict[str, Any]]:
        return [{"ticker": t, "status": "finalized", "result": "yes"}
                for t in tickers]

    def market_result(self, ticker: str) -> tuple[str, int | None, bool]:
        return ("finalized", 1, False)

    def iter_settlements(self, **params: Any) -> Any:
        return iter(())


def public_methods(obj: type) -> set[str]:
    return {n for n, v in vars(obj).items()
            if not n.startswith("_") and callable(v)}


def seed_watchlist(db: Database, tickers: tuple[str, ...]) -> None:
    """Enough of a universe for L1 and settlement candidate selection."""
    db.append_markets(
        [Market(ticker=t, event_ticker="E-1", status="active",
                yes_bid=40, yes_ask=42, yes_bid_size=500.0, volume_24h=1_000.0,
                close_at_us=now_us() + 6 * 3_600_000_000)
         for t in tickers],
        observed_at_us=now_us(),
    )


@pytest.fixture()
def no_kalshi(monkeypatch):
    """Make constructing a real client an error, in all four recorders at once.

    This is the load-bearing fixture.  Without it "the fake drove the recorder"
    is compatible with the recorder having also built a real client on the side.
    """
    import recorder.history
    import recorder.l1
    import recorder.main
    import recorder.settlements

    class Forbidden:
        def __init__(self, *a: Any, **k: Any) -> None:
            raise AssertionError("a recorder constructed a real KalshiClient")

    for module in (recorder.history, recorder.l1, recorder.main,
                   recorder.settlements):
        monkeypatch.setattr(module, "KalshiClient", Forbidden)
    return Forbidden


# --------------------------------------------------------------------------- #
# Each recorder, driven end to end by something that is not Kalshi
# --------------------------------------------------------------------------- #
def test_the_universe_recorder_runs_on_an_in_memory_source(db, no_kalshi):
    source = NotKalshi(
        series=(Series(ticker="KXFAKE", title="fake series"),),
        events=(Event(event_ticker="KXFAKE-26JAN01", series_ticker="KXFAKE"),),
        markets=(Market(ticker="KXFAKE-26JAN01-A", event_ticker="KXFAKE-26JAN01",
                        series_ticker="KXFAKE", yes_bid=40, yes_ask=42),),
    )
    rec = Recorder(db, source, max_pages=3)

    assert rec.refresh_series() == 1
    assert rec.cycle() == (1, 1)

    assert db.conn.execute(
        "SELECT COUNT(*) c FROM series_cache").fetchone()["c"] == 1
    assert db.conn.execute(
        "SELECT COUNT(*) c FROM market_snapshots").fetchone()["c"] == 1
    # The recorder's own knob still reaches the source.
    assert ("fetch_universe", {"max_pages": 3}) in source.calls


def test_the_l1_recorder_runs_on_an_in_memory_source(db, no_kalshi):
    seed_watchlist(db, ("KXFAKE-1",))
    source = NotKalshi(
        rows=({"ticker": "KXFAKE-1", "event_ticker": "KXFAKE-26JAN01",
               "status": "active", "yes_bid_dollars": "0.4000",
               "yes_ask_dollars": "0.4200", "yes_bid_size_fp": "500"},),
        trade_pages=(([{"trade_id": "tr-1", "ticker": "KXFAKE-1",
                        "created_time": "2026-01-01T00:00:00Z",
                        "yes_price_dollars": "0.4100", "count_fp": "12",
                        "taker_side": "yes"}], None),),
    )
    rec = L1Recorder(db, source, ["KXFAKE-1"])

    assert rec.poll_quotes() == 1
    assert rec.poll_trades() == 1

    trade = db.conn.execute("SELECT * FROM trades").fetchone()
    assert trade["trade_id"] == "tr-1"
    assert trade["yes_price_cents"] == 41
    assert trade["taker_side"] == "yes"


def test_the_history_recorder_runs_on_an_in_memory_source(db, no_kalshi):
    source = NotKalshi(bars=(
        {"end_period_ts": 1_000_060,
         "yes_bid": {"open_dollars": "0.4000", "close_dollars": "0.4100"},
         "yes_ask": {"open_dollars": "0.4200", "close_dollars": "0.4300"},
         "price": {"close_dollars": "0.4150"},
         "volume_fp": "31", "open_interest_fp": "200"},
    ))
    rec = HistoryRecorder(db, source, sleep_between=0.0)

    written = rec.backfill([("KXFAKE-1", "KXFAKE", 1_000_600)], lookback_days=0.01)

    assert written == 1
    row = db.conn.execute("SELECT * FROM candles").fetchone()
    assert (row["ticker"], row["yes_bid_close"], row["yes_ask_close"]) == (
        "KXFAKE-1", 41, 43)


def test_the_settlement_recorder_runs_on_an_in_memory_source(db, no_kalshi):
    """Both of its paths: the per-ticker poll and the bulk `market_rows` sweep.

    The bulk path is the one that used to call `_request` directly, so it is the
    one where a leftover concrete call would surface.
    """
    seed_watchlist(db, ("KXFAKE-1", "KXFAKE-2"))
    with db.tx() as c:
        c.execute(
            """INSERT INTO decisions
               (decided_at_us, sleeve_id, venue, ticker, category, market_price,
                p_model, raw_edge, shrunk_edge, acted, preregistration_id)
               VALUES (?,?,?,?,'',0.5,0.6,0.1,0.05,1,NULL)""",
            (T0, "S1", "kalshi", "KXFAKE-1"),
        )
    source = NotKalshi(
        results={"KXFAKE-1": ("finalized", 1, False)},
        rows=({"ticker": "KXFAKE-2", "status": "finalized", "result": "no"},),
    )
    rec = SettlementRecorder(db, source, portfolio=False, sleep_between=0.0)

    rec.cycle()
    rec.bulk_cycle(limit=10)

    got = {r["ticker"]: (r["outcome"], r["voided"])
           for r in db.conn.execute("SELECT * FROM settlements")}
    assert got == {"KXFAKE-1": (1, 0), "KXFAKE-2": (0, 0)}


# --------------------------------------------------------------------------- #
# Minimality: one slice per recorder, and no recorder needs the union
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("double", "protocol", "expected"),
    [
        (UniverseOnly, UniverseSource, {"list_series", "fetch_universe"}),
        (QuotesOnly, QuoteSource, {"market_rows", "trade_page"}),
        (CandlesOnly, CandleSource, {"candles"}),
        (SettlementsOnly, SettlementFeed,
         {"market_rows", "market_result", "iter_settlements"}),
    ],
)
def test_a_protocol_names_exactly_what_its_recorder_calls(double, protocol, expected):
    """A protocol wider than the usage is a mirror of the client wearing a hat.

    `CandleSource` being ONE method is the headline: `recorder.history` used to
    be annotated `KalshiClient`, which is 25 public methods, to call one thing.
    """
    assert set(protocol.__protocol_attrs__) == expected
    assert public_methods(double) == expected


def test_every_recorder_is_driven_by_a_double_that_implements_only_its_slice(
    db, no_kalshi
):
    seed_watchlist(db, ("KXONLY-1",))

    assert Recorder(db, UniverseOnly()).cycle() == (1, 1)
    assert L1Recorder(db, QuotesOnly(), ["KXONLY-1"]).poll_quotes() == 1
    assert L1Recorder(db, QuotesOnly(), ["KXONLY-1"]).poll_trades() == 1
    assert HistoryRecorder(db, CandlesOnly(), sleep_between=0.0).backfill(
        [("KXONLY-1", "KXONLY", 1_000_600)], lookback_days=0.01) == 1

    # Fresh ticker: the L1 poll above appended a newer snapshot carrying no
    # 24h volume, and settlement candidates are drawn from markets that traded.
    seed_watchlist(db, ("KXONLY-2",))
    assert SettlementRecorder(
        db, SettlementsOnly(), portfolio=False, sleep_between=0.0
    ).bulk_cycle(limit=10)[1] == 1


def test_no_recorder_is_annotated_with_the_union_protocol():
    """`MarketDataSource` names the whole surface; depending on it would undo
    the point.  A recorder that demanded the union would force a fake for one
    job to implement all seven methods."""
    annotated = {
        Recorder.__init__.__annotations__.get("client"),
        L1Recorder.__init__.__annotations__.get("client"),
        HistoryRecorder.__annotations__.get("client"),
        SettlementRecorder.__init__.__annotations__.get("client"),
    }
    assert MarketDataSource not in annotated
    assert "MarketDataSource" not in {str(a) for a in annotated}
    # ...and the union really is wider than any single slice.
    assert len(MarketDataSource.__protocol_attrs__) == 7


# --------------------------------------------------------------------------- #
# Failure has to be expressible without naming Kalshi
# --------------------------------------------------------------------------- #
def test_a_kalshi_error_is_catchable_as_a_venue_error():
    """`except` matches real subclasses only: `abc` virtual registration does
    NOT work in an except clause, so the base has to be genuine or every
    recorder's error path silently stops catching."""
    from venues.kalshi.client import KalshiError

    assert issubclass(KalshiError, VenueError)
    assert issubclass(KalshiError, RuntimeError)      # nothing downstream breaks
    try:
        raise KalshiError(429, "slow down", "/markets")
    except VenueError as exc:
        assert exc.status == 429
    else:
        pytest.fail("a KalshiError escaped an except VenueError")


def test_a_venue_error_carries_a_status_even_from_a_source_that_is_not_http():
    """`recorder.settlements` branches on `exc.status == 404` to tell "this
    market is gone" from "this request failed".  A source with no HTTP in it
    still answers that question, defaulting to 0."""
    assert VenueError("no idea").status == 0


def test_a_failing_source_is_survived_without_the_recorder_naming_kalshi(
    db, no_kalshi
):
    """One bad response must not end a backfill: the errors counter moves and
    the next target is still fetched."""
    source = NotKalshi(raise_on=frozenset({"candles"}),
                       error=VenueError("upstream is down"))
    rec = HistoryRecorder(db, source, sleep_between=0.0)

    written = rec.backfill(
        [("KXFAKE-1", "KXFAKE", 1_000_600), ("KXFAKE-2", "KXFAKE", 1_000_600)],
        lookback_days=0.01,
    )

    assert written == 0
    assert rec.stats.errors == 2                       # both attempted, neither fatal
    assert rec.stats.markets == 0


def test_a_missing_market_is_still_distinguishable_from_a_broken_request(
    db, no_kalshi
):
    seed_watchlist(db, ("KXGONE",))
    with db.tx() as c:
        c.execute(
            """INSERT INTO decisions
               (decided_at_us, sleeve_id, venue, ticker, category, market_price,
                p_model, raw_edge, shrunk_edge, acted, preregistration_id)
               VALUES (?,?,?,?,'',0.5,0.6,0.1,0.05,1,NULL)""",
            (T0, "S1", "kalshi", "KXGONE"),
        )
    gone = VenueError("no such market")
    gone.status = 404
    source = NotKalshi(raise_on=frozenset({"market_result"}), error=gone)

    SettlementRecorder(db, source, portfolio=False, sleep_between=0.0).cycle()

    assert source.calls                                # it really was polled
    assert db.conn.execute(
        "SELECT COUNT(*) c FROM settlements").fetchone()["c"] == 0


# --------------------------------------------------------------------------- #
# The Kalshi client still covers the whole surface, unchanged in behaviour
# --------------------------------------------------------------------------- #
def test_the_kalshi_client_satisfies_the_union_by_structure_alone():
    """It never imports `venues.base` for the protocols and never inherits from
    them.  If that stops being true the protocols were derived from something
    other than real usage."""
    from venues.kalshi.client import KalshiClient

    for name in MarketDataSource.__protocol_attrs__:
        assert callable(getattr(KalshiClient, name, None)), name
    assert MarketDataSource not in KalshiClient.__mro__


class RecordingClient:
    """A `KalshiClient` with the socket removed, to inspect what it would send."""

    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        from venues.kalshi.client import KalshiClient

        self.sent: list[tuple[str, str, dict[str, Any]]] = []
        self.payload = payload or {}
        self.client = KalshiClient.__new__(KalshiClient)
        self.client._request = self._request          # type: ignore[method-assign]

    def _request(self, method: str, path: str, *, params: Any = None,
                 **kw: Any) -> dict[str, Any]:
        self.sent.append((method, path, dict(params or {})))
        return self.payload


def test_market_rows_sends_the_request_the_recorders_used_to_send_inline():
    """Behaviour preservation.  The call moved into the client; the wire did not
    change.  The cache-buster is the part most easily lost in a move, and losing
    it turns a 5s poll back into a 13s CloudFront replay."""
    rec = RecordingClient({"markets": [{"ticker": "A"}, {"ticker": "B"}]})

    assert rec.client.market_rows(["A", "B"]) == [{"ticker": "A"}, {"ticker": "B"}]

    (method, path, params), = rec.sent
    assert (method, path) == ("GET", "/markets")
    assert params["tickers"] == "A,B"
    assert len(params["_cb"]) == 32

    again = RecordingClient({"markets": []})
    again.client.market_rows(["A"])
    assert again.sent[0][2]["_cb"] != params["_cb"]    # unique per call, not fixed


def test_the_trade_tape_is_not_cache_busted_and_pages_by_cursor():
    """No buster on the tape by design: the caller restarts from the head every
    poll and stops at the first trade it already holds, so staleness is caught by
    the dedupe.  Adding one here would burn a token cost for nothing."""
    rec = RecordingClient({"trades": [{"trade_id": "x"}], "cursor": "next"})

    trades, cursor = rec.client.trade_page(cursor="prev", limit=1000)

    assert (trades, cursor) == ([{"trade_id": "x"}], "next")
    (method, path, params), = rec.sent
    assert (method, path) == ("GET", "/markets/trades")
    assert params == {"limit": 1000, "cursor": "prev"}


def test_an_empty_tape_cursor_reads_as_no_cursor():
    """`recorder.l1.poll_trades` stops on a falsy cursor.  An empty string and a
    missing key have to mean the same thing or the last page loops."""
    rec = RecordingClient({"trades": [], "cursor": ""})
    assert rec.client.trade_page()[1] is None
    assert "cursor" not in rec.sent[0][2]


def test_candles_sends_the_window_and_period_the_caller_asked_for():
    rec = RecordingClient({"candlesticks": [{"end_period_ts": 1}]})

    bars = rec.client.candles("KXA-1", "KXA", start_ts=100, end_ts=200,
                              period_minutes=1)

    assert bars == [{"end_period_ts": 1}]
    (method, path, params), = rec.sent
    assert (method, path) == ("GET", "/series/KXA/markets/KXA-1/candlesticks")
    assert params["start_ts"] == 100 and params["end_ts"] == 200
    assert params["period_interval"] == 1
    assert len(params["_cb"]) == 32


# --------------------------------------------------------------------------- #
# The venue's limits are the venue's, not the recorder's
# --------------------------------------------------------------------------- #
def test_the_backfill_window_comes_from_the_source_not_from_a_kalshi_constant(
    db, no_kalshi
):
    """`MAX_WINDOW_S` is Kalshi's seven-day cap on 1-minute candles.  Baked into
    the recorder it would silently truncate any venue with a tighter cap and
    waste round trips on any venue with a looser one."""
    source = NotKalshi()                               # declares a 1-hour cap
    rec = HistoryRecorder(db, source, sleep_between=0.0)

    assert rec.max_window_s == 3_600
    rec.fetch("KXFAKE-1", "KXFAKE", start_ts=0, end_ts=10_800)
    assert source.windows == [(0, 3_600), (3_600, 7_200), (7_200, 10_800)]


def test_a_source_that_declares_no_cap_falls_back_to_the_shipped_default(db):
    class NoCap(CandlesOnly):
        pass

    assert HistoryRecorder(db, NoCap()).max_window_s == MAX_WINDOW_S


def test_the_kalshi_client_still_declares_the_seven_day_cap():
    """The number did not change when it moved, so a live backfill still walks
    the same chunks it always did."""
    from venues.kalshi.client import KalshiClient

    assert KalshiClient.max_window_s == MAX_WINDOW_S == 7 * 86_400


# --------------------------------------------------------------------------- #
# No recorder reaches past the public surface any more
# --------------------------------------------------------------------------- #
def test_no_recorder_module_calls_the_private_request_method():
    """`NotKalshi._request` already fails any test that calls it, but only along
    the paths those tests exercise.  This covers the modules whole."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "recorder"
    offenders = [
        f"{path.name}:{i}"
        for path in sorted(root.glob("*.py"))
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "._request(" in line
    ]
    assert offenders == []


def test_no_recorder_annotates_its_client_as_a_kalshi_client():
    """The concrete type may still appear in `main()`, which is the composition
    root and has to name a venue.  It may not appear on the recorder itself."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "recorder"
    for path in sorted(root.glob("*.py")):
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith(("client:", "client :")):
                assert "KalshiClient" not in stripped, f"{path.name}: {stripped}"


def test_the_signature_of_every_slice_matches_what_the_kalshi_client_offers():
    """Structural conformance that a type checker would catch and a test suite
    normally would not: a protocol whose parameter names drifted from the
    client's would still pass every behavioural test above, because the fakes
    were written from the protocol."""
    from venues.kalshi.client import KalshiClient

    for name in sorted(MarketDataSource.__protocol_attrs__):
        proto = inspect.signature(getattr(MarketDataSource, name))
        concrete = inspect.signature(getattr(KalshiClient, name))
        if any(p.kind is p.VAR_KEYWORD for p in proto.parameters.values()):
            continue                                   # **kwargs passthrough
        keyword_only = {
            n for n, p in proto.parameters.items() if p.kind is p.KEYWORD_ONLY
        }
        assert keyword_only <= set(concrete.parameters), name
