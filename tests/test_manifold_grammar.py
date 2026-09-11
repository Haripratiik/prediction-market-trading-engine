"""Manifold mapped into the canonical Market/Event vocabulary.

Fixture dicts only. Nothing here touches the network, so a Manifold outage or a
schema change on their side cannot turn these green or red by accident. The
shapes are copied from measured live responses.

Most of the file pins one decision: Manifold is an automated market maker, so
this adapter publishes NO quote. The tests that matter are the ones showing
what the convenient alternative would have done to `rulebook.exhaustiveness`.
"""

from __future__ import annotations

import pytest

from core.models import Event, Market, Venue
from rulebook.exhaustiveness import Verdict, check_mece
from venues.manifold.grammar import (
    AMM_STATUS,
    AmmQuote,
    amm_quotes,
    answer_to_market,
    event_legs,
    group_by_event,
    prob_sum,
    to_event,
    to_market,
)


# --------------------------------------------------------------------------- #
# Fixtures, shaped from live responses.
# --------------------------------------------------------------------------- #
def binary(**kw):
    base = dict(id="mkt1", question="Will X happen?", slug="will-x-happen",
                outcomeType="BINARY", mechanism="cpmm-1", probability=0.2358,
                pool={"YES": 180.0, "NO": 55.5}, p=0.5, totalLiquidity=100.0,
                volume=101.0, volume24Hours=90.0, isResolved=False,
                closeTime=1789685940000, token="MANA",
                textDescription="Resolves YES if X happens.")
    return {**base, **kw}


def answer(**kw):
    base = dict(id="a0", index=0, contractId="grp1", text="Answer 0",
                probability=0.25, pool={"YES": 428.2, "NO": 145.9},
                totalLiquidity=250.0, volume=200.0, isOther=False)
    return {**base, **kw}


def multi(probs=(0.25, 0.25, 0.20, 0.20, 0.10), **kw):
    base = dict(id="grp1", question="Which one?", slug="which-one",
                outcomeType="MULTIPLE_CHOICE", mechanism="cpmm-multi-1",
                shouldAnswersSumToOne=True, addAnswersMode="DISABLED",
                isResolved=False, closeTime=1789685940000, token="MANA",
                volume=1000.0, volume24Hours=900.0, totalLiquidity=250.0,
                textDescription="Creator resolves.",
                answers=[answer(id=f"a{i}", index=i, text=f"Answer {i}",
                                probability=p)
                         for i, p in enumerate(probs)])
    return {**base, **kw}


def poll(**kw):
    """A POLL has mechanism `none`, no pool, and `options` carrying VOTE COUNTS
    that look enough like an answer list to be mapped by accident."""
    base = dict(id="poll1", question="Thoughts?", outcomeType="POLL",
                mechanism="none", isResolved=False, volume=0.0,
                options=[{"text": "Yes", "votes": 1}, {"text": "No", "votes": 4}])
    return {**base, **kw}


# --------------------------------------------------------------------------- #
# THE POINT OF THE MODULE: no quote is published, at all.
# --------------------------------------------------------------------------- #
def _legs(raw):
    _, legs = event_legs(raw)
    return legs


@pytest.mark.parametrize("leg", [*_legs(binary()), *_legs(multi())])
def test_no_leg_from_this_venue_ever_carries_a_quote(leg: Market):
    """A cpmm has no bid, no ask and no resting size, so none is invented.

    `Market.has_bid` is documented to mean SOMEBODY IS BIDDING and is read by
    `check_mece` and `execution.structures`. On Manifold nobody is: the
    counterparty is a curve.
    """
    assert leg.yes_bid is None and leg.yes_ask is None
    assert leg.has_bid is False and leg.has_ask is False
    assert leg.has_two_sided_quote is False
    assert leg.mid is None and leg.spread_cents is None
    assert leg.yes_bid_size == 0.0 and leg.yes_ask_size == 0.0


def test_the_fake_two_sided_quote_would_have_manufactured_a_signal():
    """Why `yes_bid = yes_ask = probability` is not a harmless simplification.

    Bid equal to ask leaves `has_two_sided_quote` False, so the sleeves skip
    the leg and the shortcut looks safe. But `has_bid` and `has_ask` both go
    True, and those are the two `check_mece` reads. On a sum to one group it
    then sees sum(YES bid) = 1.000, clearing the 0.80 exhaustiveness floor with
    every leg restable, and promotes the market for human review.

    The 1.000 is not evidence. The pool normalises the answers, so it could not
    have come out any other way, on any such market, ever.
    """
    raw = multi()
    ev = to_event(raw)

    faked = [Market(venue=Venue.MANIFOLD, ticker=q.ticker, event_ticker=raw["id"],
                    yes_bid=q.marginal_cents, yes_ask=q.marginal_cents)
             for q in amm_quotes(raw)]
    naive = check_mece(ev, faked)
    assert naive.verdict is not Verdict.REJECTED
    assert round(naive.sum_bid, 6) == 1.0

    # What the adapter actually produces: nothing to quote, so nothing to weigh.
    honest = check_mece(ev, _legs(raw))
    assert honest.verdict is Verdict.REJECTED
    assert "fewer than 2 quoted legs" in honest.reasons


def test_the_price_lives_on_a_type_that_says_what_it_is():
    q = amm_quotes(binary())
    assert [x.ticker for x in q] == ["mkt1"]
    assert q[0].prob == 0.2358
    assert isinstance(q[0], AmmQuote) and not isinstance(q[0], Market)
    # The pool is exposed so a caller can work out what a real size would cost.
    assert q[0].pool_yes == 180.0 and q[0].pool_no == 55.5


def test_marginal_cents_is_display_only_and_stays_on_the_grid():
    assert AmmQuote("t", 0.2358).marginal_cents == 24
    assert AmmQuote("t", 0.001).marginal_cents == 1      # clamped, not 0
    assert AmmQuote("t", 0.999).marginal_cents == 99     # clamped, not 100


def test_the_denomination_is_carried_because_mana_is_play_money():
    assert amm_quotes(binary())[0].is_play_money is True
    # `token` is absent from list rows entirely, so an empty one is "never said".
    assert amm_quotes(binary(token=None))[0].is_play_money is False


def test_every_leg_reports_the_status_that_explains_its_null_bid():
    assert all(m.status == AMM_STATUS for m in _legs(multi()))


# --------------------------------------------------------------------------- #
# Structure: groups, legs, exclusivity.
# --------------------------------------------------------------------------- #
def test_a_binary_market_becomes_a_single_leg_group():
    ev, legs = event_legs(binary())
    assert ev.venue is Venue.MANIFOLD and ev.event_ticker == "mkt1"
    assert [m.ticker for m in legs] == ["mkt1"]
    assert legs[0].event_ticker == "mkt1"
    assert legs[0].title == "Will X happen?"


def test_each_answer_becomes_one_leg_tickered_by_answer_id():
    ev, legs = event_legs(multi())
    assert ev.event_ticker == "grp1"
    assert [m.ticker for m in legs] == ["a0", "a1", "a2", "a3", "a4"]
    assert all(m.event_ticker == "grp1" for m in legs)
    assert [m.title for m in legs][:2] == ["Answer 0", "Answer 1"]


@pytest.mark.parametrize("raw, expected", [
    (multi(shouldAnswersSumToOne=True), True),
    (multi(shouldAnswersSumToOne=False), False),
    (multi(shouldAnswersSumToOne=None), False),
    # Absent, which is how every list row arrives. Absent is not True.
    ({k: v for k, v in multi().items() if k != "shouldAnswersSumToOne"}, False),
    # A binary group has one leg and so has no exclusivity question to answer.
    # Manifold publishes no flag for one, so none is invented.
    (binary(), False),
])
def test_exclusivity_is_read_from_the_venue_never_inferred(raw, expected):
    assert to_event(raw).mutually_exclusive is expected


def test_a_sum_to_one_group_is_not_upgraded_to_exhaustive():
    """The flag is stronger than Kalshi's, since a pool enforces it rather than
    a rulebook asserting it. It is still not the recorded human review that
    `exhaustive_verified` stands for, and it would buy nothing: a basket whose
    legs sum to exactly 1 by construction has no long side worth taking."""
    ev = to_event(multi())
    assert ev.mutually_exclusive is True
    assert ev.exhaustive_verified is False


def test_a_sum_to_one_group_sums_to_one_by_construction():
    """MEASURED live: 83 such markets, max |sum - 1| = 2.4e-15, which is double
    precision noise. The S2 and S3 sleeves hunt drift away from this constraint,
    and here the mechanism pins it, so the drift is identically zero."""
    assert abs(prob_sum(multi()) - 1.0) < 1e-12
    assert abs(prob_sum(multi(probs=(0.5, 0.3, 0.2))) - 1.0) < 1e-12


def test_answers_that_do_not_sum_to_one_are_not_a_mispricing():
    """Live sums ran 0.4997 to 65.08 across 37 markets flagged False. Those
    answers are independent binary claims sharing a page, so there is no
    partition to violate. Mapped, flagged non exclusive, and left alone."""
    raw = multi(probs=(0.9, 0.8, 0.7), shouldAnswersSumToOne=False)
    ev, legs = event_legs(raw)
    assert ev.mutually_exclusive is False
    assert len(legs) == 3
    assert abs(prob_sum(raw) - 2.4) < 1e-9


# --------------------------------------------------------------------------- #
# Refusals.  Each one is a payload that would otherwise map to something wrong.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw, why", [
    (poll(), "a poll has no pool and its options are votes, not prices"),
    (binary(mechanism="none"), "mechanism none is not a market"),
    (binary(isResolved=True), "a resolved market is a record, not an opportunity"),
    (binary(probability=None), "no price at all"),
    (binary(probability=0.0), "outside the 1..99 grid and the fee domain"),
    (binary(probability=1.0), "outside the 1..99 grid and the fee domain"),
    (binary(probability="not a number"), "unparseable"),
    (binary(id=""), "no identity means no ticker and no group"),
])
def test_payloads_that_must_not_become_markets(raw, why):
    assert to_market(raw) is None, why
    assert event_legs(raw) == (None, []), why


@pytest.mark.parametrize("raw", [
    multi(answers=[]),
    multi(answers=None),
    # A list row: measured over 400 of them, `answers` and
    # `shouldAnswersSumToOne` appear on none.
    {k: v for k, v in multi().items()
     if k not in ("answers", "shouldAnswersSumToOne")},
])
def test_a_multi_market_without_answers_is_refused_not_emptied(raw):
    """Returning the Event with no legs would hand downstream code a partition
    with every leg missing, which is the basket-with-a-hole failure."""
    assert event_legs(raw) == (None, [])


def test_a_single_unusable_answer_is_dropped_without_voiding_the_group():
    ev, legs = event_legs(multi(answers=[answer(id="a0", probability=0.4),
                                         answer(id="a1", probability=None),
                                         answer(id="", probability=0.6)]))
    assert [m.ticker for m in legs] == ["a0"]
    assert ev is not None


def test_an_answer_is_only_ever_filed_under_the_group_it_names():
    """Every answer carries `contractId`, and across 717 measured it always
    equalled its parent's `id`. Requiring the match refuses the one corruption
    that would not announce itself: a leg filed under the wrong basket, which
    is as wrong as a basket missing legs.
    """
    assert answer_to_market(answer(contractId="some-other-market"), multi()) is None
    assert answer_to_market(binary(), multi()) is None       # not an answer at all
    assert answer_to_market(answer(), {"id": ""}) is None


def test_an_answer_belonging_to_the_group_is_kept():
    m = answer_to_market(answer(contractId="grp1"), multi())
    assert m is not None and m.ticker == "a0" and m.event_ticker == "grp1"


# --------------------------------------------------------------------------- #
# Field level mapping.
# --------------------------------------------------------------------------- #
def test_close_time_is_milliseconds_not_seconds():
    """Most APIs in this project use seconds. Manifold uses milliseconds, and
    reading it as seconds puts every close date in the year 58,652."""
    assert to_market(binary()).close_at_us == 1_789_685_940_000_000
    assert to_market(binary(closeTime=None)).close_at_us is None


@pytest.mark.parametrize("field, value, expected", [
    ("volume", 101.0, 101.0),
    ("volume", None, 0.0),
    ("volume", "101.0", 101.0),
])
def test_numeric_fields_survive_a_missing_or_stringly_typed_value(
        field, value, expected):
    assert getattr(to_market(binary(**{field: value})), field) == expected


def test_open_interest_is_zero_because_manifold_publishes_none():
    """`totalLiquidity` is the creator's subsidy to the pool, a different
    quantity. Relabelling it as open interest would put a number downstream
    that means something else."""
    m = to_market(binary(totalLiquidity=100.0))
    assert m.open_interest == 0.0
    assert amm_quotes(binary())[0].total_liquidity == 100.0


def test_twenty_four_hour_volume_is_not_copied_onto_every_leg():
    """The parent's figure covers all answers at once, so copying it down would
    multiply the venue's real 24h volume by the number of legs."""
    _, legs = event_legs(multi())
    assert all(m.volume_24h == 0.0 for m in legs)
    assert to_market(binary()).volume_24h == 90.0     # a binary IS its own leg


def test_the_description_is_carried_but_hashed_as_prose_not_terms():
    """Manifold markets are resolved by whoever wrote the description, so this
    is context and never binding settlement terms."""
    m = to_market(binary())
    assert m.rules_primary == "Resolves YES if X happens."
    assert len(m.rules_hash) == 32
    assert to_market(binary(textDescription=None)).rules_hash == ""


# --------------------------------------------------------------------------- #
# The other cpmm-multi-1 outcome types, and the shared-shape call.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("outcome_type", ["MULTIPLE_CHOICE", "MULTI_NUMERIC", "DATE"])
def test_every_cpmm_multi_outcome_type_maps_through_the_same_path(outcome_type):
    """MULTI_NUMERIC and DATE answers are range buckets rather than named
    outcomes, but the payload shape is identical, so dropping them would be a
    silent hole rather than a decision."""
    ev, legs = event_legs(multi(outcomeType=outcome_type))
    assert ev.mutually_exclusive is True and len(legs) == 5


def test_every_manifold_market_is_its_own_group():
    got = group_by_event([binary(id="a"), multi(id="b"), binary(id="")])
    assert list(got) == ["a", "b"]
    assert all(len(v) == 1 for v in got.values())


def test_the_canonical_types_come_back_unmodified():
    """The whole reason this adapter is small: `rulebook/` and `strategy/` take
    the same Event and Market a Kalshi or Polymarket payload produces."""
    ev, legs = event_legs(multi())
    assert isinstance(ev, Event) and all(isinstance(m, Market) for m in legs)
    assert ev.venue is Venue.MANIFOLD
    assert all(m.venue is Venue.MANIFOLD for m in legs)
    assert {q.ticker for q in amm_quotes(multi())} == {m.ticker for m in legs}
