"""Polymarket mapped into the canonical Market/Event vocabulary.

The point of this adapter is that `rulebook/` and `strategy/` do not change to
support a second venue. These tests pin the mapping, and above all they pin the
two decisions that stop it inventing arbitrage: rounding away from an edge, and
refusing to promise exclusivity the venue did not.
"""

from __future__ import annotations

from core.models import Venue
from venues.polymarket.grammar import event_legs, group_by_event, to_event, to_market


def raw(**kw):
    base = dict(conditionId="0xabc", question="Will X happen?",
                groupItemTitle="X", outcomes='["Yes", "No"]',
                outcomePrices='["0.40", "0.60"]', bestBid=0.40, bestAsk=0.42,
                enableOrderBook=True, closed=False, active=True, negRisk=True,
                volumeNum=1234.0, events=[{"slug": "some-event", "title": "Some Event"}])
    return {**base, **kw}


def test_a_polymarket_market_becomes_a_canonical_binary_contract():
    m = to_market(raw())
    assert m is not None
    assert m.venue is Venue.POLYMARKET_US
    assert m.ticker == "0xabc"
    assert m.event_ticker == "some-event"


def test_prices_round_away_from_arbitrage():
    """Ticks run to 0.001 and the canonical Market holds integer cents.

    Rounding must only ever HIDE an edge: a basket bought at the ask gets
    dearer, one sold at the bid gets cheaper. So bids floor and asks ceil.
    """
    m = to_market(raw(bestBid=0.4049, bestAsk=0.4051))
    assert m.yes_bid == 40      # floored, not 40.49 rounded to 40 by luck
    assert m.yes_ask == 41      # ceiled off 40.51


def test_a_sub_cent_spread_never_inverts():
    m = to_market(raw(bestBid=0.5004, bestAsk=0.5006))
    assert m.yes_bid == 50 and m.yes_ask == 51
    assert m.yes_ask >= m.yes_bid


def test_list_fields_arrive_as_json_strings():
    """Gamma encodes `outcomes` as a string, not a list."""
    assert to_market(raw(outcomes='["Yes", "No"]')) is not None
    assert to_market(raw(outcomes=["Yes", "No"])) is not None


def test_a_market_without_a_book_is_not_a_market_here():
    assert to_market(raw(enableOrderBook=False)) is None
    assert to_market(raw(closed=True)) is None
    assert to_market(raw(active=False)) is None


def test_a_non_binary_outcome_pair_is_refused_rather_than_guessed():
    assert to_market(raw(outcomes='["Up", "Down"]')) is None


def test_a_missing_quote_is_refused():
    assert to_market(raw(bestBid=None)) is None
    assert to_market(raw(bestAsk=None)) is None


def test_depth_is_reported_as_zero_because_gamma_does_not_publish_it():
    """Honest zero. Every depth gate downstream then refuses to size, which is
    correct for a venue whose top of book size we cannot see."""
    m = to_market(raw())
    assert m.yes_bid_size == 0.0 and m.yes_ask_size == 0.0


# --------------------------------------------------------------------------- #
# Exclusivity: the flag that decides whether a basket test is even legal.
# --------------------------------------------------------------------------- #
def test_a_group_is_exclusive_only_when_every_leg_says_so():
    assert to_event([raw(), raw()]).mutually_exclusive is True
    assert to_event([raw(), raw(negRisk=False)]).mutually_exclusive is False


def test_exclusivity_is_passed_through_not_upgraded_to_exhaustive():
    """negRisk means AT MOST ONE leg resolves YES, exactly like Kalshi's flag.

    It promises nothing about at least one, so buying every leg below $1 is not
    arbitrage on this evidence and `exhaustive_verified` must stay false.
    """
    ev = to_event([raw(), raw()])
    assert ev.mutually_exclusive is True
    assert ev.exhaustive_verified is False


def test_event_legs_returns_the_complete_group():
    ev, legs = event_legs({"slug": "e", "title": "E", "negRisk": True,
                           "markets": [raw(conditionId="a"), raw(conditionId="b")]})
    assert ev.mutually_exclusive is True
    assert [m.ticker for m in legs] == ["a", "b"]
    assert all(m.event_ticker == "e" for m in legs)


def test_event_legs_refuses_a_group_with_no_markets():
    ev, legs = event_legs({"slug": "e", "markets": []})
    assert ev is None and legs == []


def test_grouping_drops_markets_with_no_event():
    got = group_by_event([raw(), raw(events=[]), raw(events=None)])
    assert list(got) == ["some-event"] and len(got["some-event"]) == 1


def test_a_leg_is_filed_under_the_group_it_arrived_in():
    """A nested market can carry its own `events` array naming a DIFFERENT slug.

    Letting that win files the leg under another basket, which corrupts
    membership exactly as badly as omitting it.
    """
    ev, legs = event_legs({"slug": "real-group", "title": "Real", "negRisk": True,
                           "markets": [raw(conditionId="a",
                                           events=[{"slug": "stale-other-group"}])]})
    assert [m.event_ticker for m in legs] == ["real-group"]
