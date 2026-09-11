"""Kalshi's symbol grammar: what a ticker, a suffix or a title actually SAYS.

WHY THIS FILE EXISTS, AND WHY IT IS THE SEAM
---------------------------------------------
`rulebook/` holds venue-neutral LOGIC: a basket sums to $1, a ladder is
monotone, a board of markets on one game admits a single consistent
distribution. None of that argument is Kalshi specific. What IS Kalshi specific
is reading a number, a side, a period or a scoreline out of a symbol, and that
knowledge used to live in three places at once. `rulebook.jointarb` read game
board suffixes, `rulebook.crossevent` read weather titles, `rulebook.links` read
strike codes, and each decided independently what a digit meant.

Duplicated grammar does not stay consistent, and the drift is silent. The
failure that forced this module out: `26AUG261610PITSD` is a GAME CODE, and a
parser that looks at digits without knowing WHICH PART of a ticker it is reading
turns it into a scoring threshold of 261610. Only one of the three parsers had
ever heard of a game code.

The counterpart is `venues/polymarket/grammar.py`, which says the equivalent
things in Polymarket's vocabulary. Between them, porting the rulebook to a new
venue is a mapping problem rather than a rewrite.

WHAT BELONGS HERE, AND WHAT DOES NOT
-------------------------------------
Here: how a symbol encodes a number. Anything whose answer would change on
another venue.

Not here: what to DO with that number. The joint LP, the hedging basket, the
link graph and the human sign-off gate all stay in `rulebook/`, because they are
the same argument wherever the quotes come from.

REFUSING TO PARSE IS A RESULT
------------------------------
Every function here returns None on a symbol it does not recognise, and callers
treat that as "leave this market out" rather than guessing. A mis-read leg does
not cost a trade, it INVENTS an arbitrage that is not there, and an invented
arbitrage looks like a certainty and gets sized like one. That is the failure
mode this project keeps running into, and every guard below is a scar from it.

TICKER ANATOMY
--------------
    SERIES-EVENTSUFFIX-STRIKECODE        KXNCAAFTOTAL-25AUG23MICHOSU-T45.5
    SERIES-GAMECODE-OUTCOME              KXLALIGASCORE-26AUG26RMARSO-RMA2RSO1
    SERIES-GAMECODE                      KXMLBERA-26AUG261610PITSD

The third shape is the trap: it carries no trailing outcome at all, so a naive
`ticker.split("-")[-1]` hands back the game code and every digit in it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

__all__ = [
    "INF",
    "PERIOD_MARKERS",
    "LadderDirection",
    "Strike",
    "StrikeKind",
    "board_grid",
    "is_full_game",
    "ladder_direction",
    "parse_bucket",
    "parse_leg",
    "parse_strike",
    "parse_threshold",
    "required_grid",
]


# --------------------------------------------------------------------------- #
# Strike codes.  The ladder detector's foundation.
# --------------------------------------------------------------------------- #
class StrikeKind(StrEnum):
    THRESHOLD = "T"     # cumulative one-sided condition; ladder is MONOTONE
    BUCKET = "B"        # a between-range; the ticker carries the MIDPOINT
    OTHER = "?"         # a code we do not recognise, never laddered


# Kalshi market tickers are `<event_ticker>-<strike_code>`, e.g.
#   KXNCAAFTOTAL-25AUG23MICHOSU-T45.5   threshold at 45.5
#   KXHIGHNY-26AUG26-B84.5              bucket whose MIDPOINT is 84.5
#   KXFED-27APR-T4.25                   threshold at 4.25
#   KXNCAAFSPREAD-25SEP06ALAWIS-T-3.5   NEGATIVE threshold: the value carries
#                                       its own '-', which is why this is a
#                                       regex and not `ticker.rsplit("-")`.
# The letter prefix is mandatory, which is what keeps an event suffix like
# `-26AUG26` (leading digit) from being mistaken for a strike.
_STRIKE_RE: Final[re.Pattern[str]] = re.compile(
    r"-(?P<code>[A-Z]{1,2})(?P<value>-?\d+(?:\.\d+)?)$"
)
_STRIKE_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?P<code>[A-Z]{1,2})(?P<value>-?\d+(?:\.\d+)?)$"
)

_KIND_BY_CODE: Final[dict[str, StrikeKind]] = {
    "T": StrikeKind.THRESHOLD,
    "B": StrikeKind.BUCKET,
}

_NUM = r"-?[\d,]+(?:\.\d+)?"
_TITLE_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    rf"\bbetween\s+\$?({_NUM})\s+and\s+\$?({_NUM})", re.IGNORECASE
)
_TITLE_OR_MORE_RE: Final[re.Pattern[str]] = re.compile(
    rf"\$?({_NUM})\s*(?:%|percent)?\s+or\s+"
    r"(?:more|above|higher|greater|less|below|lower|fewer)\b",
    re.IGNORECASE,
)
_TITLE_COMPARATIVE_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:above|over|below|under|more\s+than|less\s+than|greater\s+than|"
    rf"fewer\s+than|at\s+least|at\s+most|exceeds?)\s+\$?({_NUM})",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Strike:
    """One rung of a ladder: the market plus the number that orders it."""

    ticker: str
    kind: StrikeKind
    value: float
    code: str = ""          # raw suffix as it appeared, e.g. "T45.5"
    from_title: bool = False


def _to_float(raw: str) -> float | None:
    try:
        return float(raw.replace(",", ""))
    except ValueError:
        return None


def parse_strike(
    ticker: str, *, event_ticker: str = "", title: str = ""
) -> Strike | None:
    """Extract the ordering number from a Kalshi market ticker, or its title.

    The event-ticker prefix is preferred when known, because Kalshi guarantees
    `market_ticker == event_ticker + "-" + strike_code`; the trailing regex is
    the fallback for snapshots that did not carry the event.
    """
    suffix = ""
    if event_ticker and ticker.startswith(event_ticker + "-"):
        suffix = ticker[len(event_ticker) + 1:]
        m = _STRIKE_SUFFIX_RE.match(suffix)
    else:
        m = _STRIKE_RE.search(ticker)
    if m is not None:
        value = _to_float(m.group("value"))
        if value is not None:
            code = m.group("code")
            return Strike(
                ticker=ticker,
                kind=_KIND_BY_CODE.get(code, StrikeKind.OTHER),
                value=value,
                code=code + m.group("value"),
            )
    return _parse_strike_from_title(ticker, title)


def _parse_strike_from_title(ticker: str, title: str) -> Strike | None:
    """Fallback for tickers with no strike code.  Ranges become MIDPOINTS, which
    is the same convention Kalshi's own `B` codes use."""
    if not title:
        return None
    rng = _TITLE_RANGE_RE.search(title)
    if rng is not None:
        lo, hi = _to_float(rng.group(1)), _to_float(rng.group(2))
        if lo is not None and hi is not None:
            return Strike(ticker, StrikeKind.BUCKET, (lo + hi) / 2.0,
                          code="", from_title=True)
    for pattern in (_TITLE_OR_MORE_RE, _TITLE_COMPARATIVE_RE):
        hit = pattern.search(title)
        if hit is not None:
            value = _to_float(hit.group(1))
            if value is not None:
                return Strike(ticker, StrikeKind.THRESHOLD, value,
                              code="", from_title=True)
    return None


# --------------------------------------------------------------------------- #
# Ladder direction.  Which way the prose points.
# --------------------------------------------------------------------------- #
class LadderDirection(StrEnum):
    ABOVE = "above"     # P DECREASES with the strike: P(>40) >= P(>45)
    BELOW = "below"     # P INCREASES with the strike: P(<40) <= P(<45)


# Order matters: the negated comparatives must be tested BEFORE the plain ones,
# because "no more than 45" is an UPPER bound and contains the substring
# "more than".  Getting this backwards inverts every L2 link on the ladder and
# turns a hedge into a doubled directional bet.
_DIRECTION_PATTERNS: Final[tuple[tuple[re.Pattern[str], LadderDirection], ...]] = (
    (re.compile(r"\bno[t]?\s+(?:more|higher|greater)\s+than\b", re.I), LadderDirection.BELOW),
    (re.compile(r"\bno[t]?\s+(?:less|fewer|lower)\s+than\b", re.I), LadderDirection.ABOVE),
    (re.compile(r"\b(?:above|over|greater\s+than|more\s+than|at\s+least|"
                r"higher\s+than|exceeds?|exceeding)\b", re.I), LadderDirection.ABOVE),
    (re.compile(r"\bor\s+(?:more|above|higher|greater)\b", re.I), LadderDirection.ABOVE),
    (re.compile(r"\b(?:below|under|less\s+than|fewer\s+than|at\s+most|"
                r"lower\s+than)\b", re.I), LadderDirection.BELOW),
    (re.compile(r"\bor\s+(?:less|below|lower|fewer)\b", re.I), LadderDirection.BELOW),
    (re.compile(r"(?:>=|≥|>)"), LadderDirection.ABOVE),
    (re.compile(r"(?:<=|≤|<)"), LadderDirection.BELOW),
)


def _direction_of_title(title: str) -> LadderDirection | None:
    for pattern, direction in _DIRECTION_PATTERNS:
        if pattern.search(title or ""):
            return direction
    return None


def ladder_direction(titles: Iterable[str]) -> LadderDirection | None:
    """The unanimous direction stated by the titles, or None.

    DELIBERATELY NOT INFERRED FROM PRICES.  If the direction were read off the
    observed ordering, every ladder would be "correctly ordered" by construction
    and the sleeve's entire signal would vanish.  A ladder whose titles do not
    state a direction is simply not laddered here.
    """
    found = {d for d in (_direction_of_title(t) for t in titles) if d is not None}
    if len(found) == 1:
        return found.pop()
    return None


# --------------------------------------------------------------------------- #
# Game boards.  Kalshi's convention on these series is uniform: the trailing
# number k means "more than k - 0.5", i.e. ">= k".
# --------------------------------------------------------------------------- #
#: Series segments that restrict a market to PART of the game.  These must never
#: be scored against the full-time state space: `KXLALIGA1HTOTAL` ends in
#: "TOTAL" but "over 1.5 goals in the first half" is a different question from
#: "over 1.5 goals in the match".  Matching on `endswith` alone pulled first and
#: second half markets into the full-time board and manufactured violations of
#: 14 to 24 cents, which is what a mis-parsed leg always looks like: far too
#: large to be real.
PERIOD_MARKERS: tuple[str, ...] = ("1H", "2H", "F3", "F5", "F7", "1P", "2P", "3P")


def is_full_game(series: str) -> bool:
    """Does this series price the WHOLE game, rather than a period of it?"""
    s = series.upper()
    body = s
    for prefix in ("KX",):
        if body.startswith(prefix):
            body = body[len(prefix):]
    return not any(mark in body for mark in PERIOD_MARKERS)


def parse_leg(series: str, suffix: str, home: str, away: str
              ) -> Callable[[int, int], bool] | None:
    """Map one market suffix onto the set of scorelines it pays on.

    Returns None when the suffix is not understood, which is treated as "leave
    this market out" rather than guessed at. A mis-parsed leg would invent an
    arbitrage that is not there, which is the failure mode this whole project
    keeps running into.
    """
    s = series.upper()
    up = suffix.upper()

    # A period-restricted market lives on a different state space entirely.
    if not is_full_game(s):
        return None

    if s.endswith("SCORE"):
        # RMA1RSO0 -> home scored 1, away scored 0
        m = re.fullmatch(rf"{home}(\d+){away}(\d+)", up)
        if not m:
            return None
        h, a = int(m.group(1)), int(m.group(2))
        return lambda x, y, h=h, a=a: x == h and y == a

    if s.endswith("BTTS"):
        # Validate the suffix rather than accepting anything. Every other
        # branch here checks its own, and this one did not, so a BTTS ticker
        # carrying a game code as its suffix parsed happily and then let its
        # digits size the score grid: `board_grid` returned 261610 for a board
        # holding `KXLALIGABTTS-26AUG261610PITSD`. The guard written to stop a
        # game code being read as a threshold had a hole in the one branch that
        # never looked. Measured across the recorded universe, all 527 BTTS
        # markets use the literal suffix `BTTS`, so requiring it costs nothing.
        if up != "BTTS":
            return None
        return lambda x, y: x >= 1 and y >= 1

    if s.endswith("GAME"):
        if up == home:
            return lambda x, y: x > y
        if up == away:
            return lambda x, y: y > x
        if up in ("TIE", "DRAW"):
            return lambda x, y: x == y
        return None

    if s.endswith("TEAMTOTAL"):
        m = re.fullmatch(r"([A-Z]+)(\d+)", up)
        if not m:
            return None
        team, k = m.group(1), int(m.group(2))
        if team == home:
            return lambda x, y, k=k: x >= k
        if team == away:
            return lambda x, y, k=k: y >= k
        return None

    if s.endswith("SPREAD"):
        m = re.fullmatch(r"([A-Z]+)(\d+)", up)
        if not m:
            return None
        team, k = m.group(1), int(m.group(2))
        if team == home:
            return lambda x, y, k=k: x - y >= k
        if team == away:
            return lambda x, y, k=k: y - x >= k
        return None

    if s.endswith("TOTAL"):
        if not up.isdigit():
            return None
        k = int(up)
        return lambda x, y, k=k: x + y >= k

    return None


def required_grid(suffixes: Iterable[str]) -> int:
    """Largest threshold any market on this board refers to.

    The state space has to FIT THE SPORT. A grid of 0-9 per side is soccer; a
    WNBA total of "over 160.5 points" cannot be represented on it at all, and
    the LP then reports a 76 cent violation that is entirely an artifact of the
    board not fitting the grid. Sizing from the quoted thresholds removes the
    assumption: a basketball board asks for a grid that a caller can refuse.

    CALLERS MUST PASS OUTCOME SUFFIXES ONLY, see `board_grid`. Kalshi tickers
    are `SERIES-GAMECODE-SUFFIX`, but a few carry no outcome suffix at all, so
    a naive `ticker.split("-")[-1]` yields the GAME CODE: the digits of
    `26AUG261610PITSD` run together into a threshold of 261610. That
    direction is safe (a larger grid only gives the LP more freedom, so it can
    never manufacture a violation) but it silently costs coverage.
    """
    biggest = 0
    for suf in suffixes:
        for m in re.finditer(r"(\d+)", suf.upper()):
            biggest = max(biggest, int(m.group(1)))
    return biggest


def board_grid(markets: Iterable[tuple[str, str]], home: str, away: str) -> int:
    """Grid size needed by the legs that actually PARSE, ignoring the rest.

    `markets` is (series, suffix) pairs. A leg that `parse_leg` refuses, a
    first-half market, a tennis match, an unrecognised suffix, never enters
    the LP, so its digits must not size the grid either.
    """
    return required_grid(
        suf for series, suf in markets
        if parse_leg(series, suf, home, away) is not None
    )


# --------------------------------------------------------------------------- #
# Weather titles.  Titles, not tickers: ticker suffixes on these series encode
# the same number three different ways (B82.5, T82, T83.99); the prose says what
# it means.
# --------------------------------------------------------------------------- #
#: A bucket with no upper edge, used for the ">89 deg" tail.
INF = 10_000

_RANGE = re.compile(r"be\s+(-?\d+)\s*-\s*(-?\d+)\s*.?\s*(?:deg|$|on)", re.I)
_BELOW = re.compile(r"be\s*<\s*(-?\d+)", re.I)
_ABOVE = re.compile(r"be\s*>\s*(-?\d+)", re.I)
_HOURLY = re.compile(r"above\s+(-?\d+)(?:\.(\d+))?\s*.?\s*(?:deg|on)", re.I)


def parse_bucket(title: str) -> tuple[int, int] | None:
    """`(lo, hi)` in whole degrees, inclusive, or None if not a bucket title."""
    m = _RANGE.search(title)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _BELOW.search(title)
    if m:
        return -INF, int(m.group(1)) - 1          # "<82" -> max is 81 or less
    m = _ABOVE.search(title)
    if m:
        return int(m.group(1)) + 1, INF           # ">89" -> max is 90 or more
    return None


def parse_threshold(title: str) -> int | None:
    """Smallest whole degree that satisfies "above 83.99 deg", i.e. 84."""
    m = _HOURLY.search(title)
    if not m:
        return None
    whole = int(m.group(1))
    # Readings are whole degrees, so "above 83.99" and "above 83" both mean 84.
    return whole + 1
