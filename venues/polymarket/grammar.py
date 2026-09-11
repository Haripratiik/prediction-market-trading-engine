"""Polymarket expressed in this project's canonical vocabulary.

WHY THIS FILE IS SMALL, AND WHY THAT IS THE POINT
--------------------------------------------------
`core.models.Market` and `core.models.Event` were written against Kalshi but
their SHAPE is not Kalshi specific: a binary contract carrying a two sided
quote, grouped by an identifier, with a flag saying whether at most one leg in
the group can resolve YES. Polymarket says the same three things under
different names, so porting the rulebook is a mapping problem rather than a
rewrite. Nothing in `rulebook/` or `strategy/` changes.

    group            event_ticker        <- eventSlug
    exclusivity      mutually_exclusive  <- negRisk
    two sided quote  yes_bid / yes_ask   <- bestBid / bestAsk

WHAT DOES NOT PORT, STATED PLAINLY
-----------------------------------
Kalshi encodes the SUBJECT of a claim in the ticker suffix, which is why
`rulebook.jointarb` can read `RMA1RSO0` as "home 1, away 0" and build an
indicator over a score grid. Polymarket puts the subject in `groupItemTitle`
as free text ("Adanech Abiebie"). Structural tests that need only basket
membership and exclusivity port immediately. Tests that need to know WHAT a leg
claims do not, and pretending otherwise would invent arbitrage out of a
mis-read title.

PRICES ARE ROUNDED AWAY FROM ARBITRAGE
---------------------------------------
Polymarket quotes in dollars with a tick as fine as 0.001, and the canonical
`Market` holds integer cents. Rounding is therefore lossy, so it is done in the
direction that can only ever HIDE an opportunity: bids down, asks up. A basket
bought at the ask gets more expensive and one sold at the bid gets cheaper, so
a violation surviving this rounding is not an artifact of it.

MEASURED COST OF THAT SAFETY, AND IT IS NOT SMALL
--------------------------------------------------
Safe against FALSE positives is not the same as harmless. The loss runs to a
cent per leg and it compounds across the basket, and Polymarket groups reach
128 legs. Measured over 179 live exclusive groups: 12 had bids summing above
$1.00 in exact decimals and ZERO still did after this rounding, worst case
distortion $0.2730 on a 59 leg group. A research path that needs the true sum
must do its arithmetic in decimals rather than through this type. The
structural fix is to stop representing a price as an integer cent at all, which
belongs in `core.models`, not here.
"""

from __future__ import annotations

import json
import math
from typing import Any, Iterable

from core.models import Event, Market, Venue


def _prices(raw: Any) -> list[str]:
    """Polymarket returns list valued fields as JSON encoded STRINGS."""
    if isinstance(raw, str):
        try:
            return list(json.loads(raw))
        except (ValueError, TypeError):
            return []
    return list(raw or [])


def to_market(raw: dict[str, Any]) -> Market | None:
    """One Polymarket market as a canonical binary contract.

    Returns None for anything not currently tradeable as a two sided book,
    because a market with no order book cannot be rested into and a closed one
    is not an opportunity.
    """
    if not raw.get("enableOrderBook") or raw.get("closed") or not raw.get("active"):
        return None
    outcomes = [str(o).strip().lower() for o in _prices(raw.get("outcomes"))]
    if outcomes[:2] != ["yes", "no"]:
        return None                       # not a YES/NO contract, do not guess

    bid, ask = raw.get("bestBid"), raw.get("bestAsk")
    if bid is None or ask is None:
        return None
    # Away from arbitrage: bids down, asks up.
    yes_bid = max(0, math.floor(float(bid) * 100))
    yes_ask = min(100, math.ceil(float(ask) * 100))
    if yes_ask < yes_bid:
        return None

    events = raw.get("events") or []
    slug = str((events[0] or {}).get("slug", "")) if events else ""
    return Market(
        venue=Venue.POLYMARKET_US,
        ticker=str(raw.get("conditionId") or raw.get("id") or ""),
        event_ticker=slug,
        series_ticker=slug,
        title=str(raw.get("groupItemTitle") or raw.get("question") or ""),
        status="active",
        yes_bid=yes_bid,
        yes_ask=yes_ask,
        # Gamma publishes no top of book SIZE. Leaving these at zero is honest:
        # every depth gate downstream then refuses to size, which is the correct
        # behaviour for a venue whose depth we cannot see.
        yes_bid_size=0.0,
        yes_ask_size=0.0,
        volume=float(raw.get("volumeNum") or 0.0),
        open_interest=float(raw.get("openInterest") or 0.0),
        rules_primary=str(raw.get("description") or "")[:2000],
    )


def to_event(raws: Iterable[dict[str, Any]]) -> Event | None:
    """The group these markets belong to.

    `negRisk` is Polymarket's own exclusivity flag and carries exactly the
    meaning Kalshi's `mutually_exclusive` does: AT MOST ONE leg resolves YES.
    Like Kalshi it promises nothing about exhaustiveness, so it is passed
    through rather than upgraded, and `check_mece` still has to decide.
    """
    raws = list(raws)
    if not raws:
        return None
    events = raws[0].get("events") or []
    ev = events[0] if events else {}
    slug = str(ev.get("slug", ""))
    if not slug:
        return None
    return Event(
        venue=Venue.POLYMARKET_US,
        event_ticker=slug,
        series_ticker=slug,
        title=str(ev.get("title") or ""),
        # A group is exclusive only if EVERY leg is flagged negRisk. One
        # unflagged leg means the venue is not promising exclusivity.
        mutually_exclusive=bool(raws) and all(bool(r.get("negRisk")) for r in raws),
    )


def group_by_event(raws: Iterable[dict[str, Any]]
                   ) -> dict[str, list[dict[str, Any]]]:
    """Bucket raw markets by their event slug, dropping ungrouped ones."""
    out: dict[str, list[dict[str, Any]]] = {}
    for r in raws:
        events = r.get("events") or []
        slug = str((events[0] or {}).get("slug", "")) if events else ""
        if slug:
            out.setdefault(slug, []).append(r)
    return out


def event_legs(raw_event: dict[str, Any]) -> tuple[Event | None, list[Market]]:
    """An `/events` row as a canonical Event plus its complete leg list."""
    slug = str(raw_event.get("slug", ""))
    raws = raw_event.get("markets") or []
    if not slug or not raws:
        return None, []
    exclusive = bool(raw_event.get("negRisk")) and all(
        bool(m.get("negRisk")) for m in raws)
    ev = Event(
        venue=Venue.POLYMARKET_US,
        event_ticker=slug,
        series_ticker=slug,
        title=str(raw_event.get("title") or ""),
        mutually_exclusive=exclusive,
    )
    legs = []
    for m in raws:
        m = dict(m)
        # The ENCLOSING event is authoritative. A nested market may carry its
        # own `events` array, and `setdefault` would leave that in place, so a
        # leg returned under one group could be filed under another. Basket
        # membership decided by the wrong key is the same corruption as a
        # basket with a hole in it.
        m["events"] = [{"slug": slug, "title": raw_event.get("title")}]
        got = to_market(m)
        if got is not None:
            legs.append(got)
    return ev, legs
