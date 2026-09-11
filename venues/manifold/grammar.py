"""Manifold expressed in this project's canonical vocabulary.

`core.models.Market` and `core.models.Event` are Kalshi flavoured in their
NAMES but not in their SHAPE: a claim that resolves YES or NO, grouped by an
identifier, with a flag saying whether at most one leg in the group can resolve
YES. Manifold says the first two of those three things, so the structural half
of the mapping is as small as the Polymarket one:

    group            event_ticker        <- the parent market id
    exclusivity      mutually_exclusive  <- shouldAnswersSumToOne
    leg              ticker              <- the answer id (BINARY: the market id)

The third thing, the quote, has no counterpart at all, and that is the whole
substance of this file.

THERE IS NO ORDER BOOK, SO THIS ADAPTER PUBLISHES NO QUOTE
-----------------------------------------------------------
Manifold is an automated market maker. `cpmm-1` and `cpmm-multi-1` are constant
product pools. There is no bid, no ask and no resting size, only a single
`probability` per outcome. So `yes_bid` and `yes_ask` are left as None here and
the price travels separately, in `AmmQuote`, under a name that cannot be
mistaken for a book.

The tempting shortcut is `yes_bid = yes_ask = probability`. It is wrong twice
over, and the second way is worse than it looks.

1. `Market.has_bid` is documented in `core/models.py` to mean SOMEBODY IS
   BIDDING, and it is read by `rulebook.exhaustiveness` and by
   `execution.structures` to decide whether a leg can be rested into. On a cpmm
   nobody is bidding. The counterparty is a curve.

2. Set bid equal to ask and `has_two_sided_quote` is still False, because it
   requires `yes_ask > yes_bid`. So `mid` stays None and the sleeves skip the
   leg, but `has_bid` and `has_ask` both go True, which is exactly the pair
   `check_mece` reads. On a sum to one group that hands it `sum(YES bid)` of
   1.000, above the 0.80 exhaustiveness floor, with `restable` True and
   `mutually_exclusive` True. Every such market would be promoted to
   NEEDS_HUMAN, forever, and a reviewer would be staring at an identity rather
   than an opportunity. The fake quote does not merely add noise, it
   manufactures a signal out of arithmetic that could not have come out any
   other way.

There is a third reason to distrust the number even where a book is not the
question: on a cpmm, `probability` is the marginal price of an infinitesimal
trade. Any size you can actually fill moves along the curve and pays more. This
file does not compute that cost, but it does expose the pool so a caller can.

WHY NO BASKET ARBITRAGE CAN EXIST ON A SUM TO ONE GROUP
--------------------------------------------------------
This is the finding, and it retires a whole family of scans before they run.

MEASURED, 120 `cpmm-multi-1` markets pulled at detail level:

    shouldAnswersSumToOne = True    n = 83   max |sum(prob) - 1| = 2.4e-15
    shouldAnswersSumToOne = False   n = 37   sum(prob) ranged 0.4997 .. 65.08

The first row is not a market that happens to be well priced. 2.4e-15 is double
precision rounding noise: the pool arithmetic normalises the answers, so the
sum is 1 by construction and no trade can move it off 1. The S2 short basket
and S3 linked value sleeves both look for a sum that has drifted away from its
constraint. Here the constraint is enforced by the mechanism rather than by
traders, so the drift they hunt is identically zero. There is no edge to find,
and a scan reporting one has a bug.

The second row is not the opposite finding. Those answers are INDEPENDENT
binary claims that share a page, so their probabilities have no reason to sum
to anything, and 65.08 across a 99 answer market is not a mispricing. Reading
it as a partition is the same error as reading a Kalshi threshold ladder as a
bracket set.

So: exclusive groups cannot be arbitraged because the sum is pinned, and non
exclusive ones cannot be because there is no sum to pin. Either way Manifold is
a structure and calibration source for this engine, not a venue.

TWO MORE THINGS THE PRICES ARE NOT
-----------------------------------
MEASURED, 60 of 60 markets sampled at detail level carried `token: "MANA"`.
Mana is play money and is not redeemable. A price with no money behind it is a
poll with extra steps, so `AmmQuote` carries the denomination and says so.
`token` is absent from list rows entirely, so a list row cannot tell you what
its own numbers are denominated in.

And resolution is the creator's own judgement call, not a settlement source.
`textDescription` is therefore carried into `rules_primary` as a description
and never as binding terms.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from core.models import Event, Market, Venue

# `cpmm-1` is one binary pool, `cpmm-multi-1` is one pool per answer. A
# mechanism of `none` is a POLL: it carries `options` with VOTE COUNTS, no pool
# and no money. Vote shares look enough like probabilities to be mapped by
# accident, which is the only reason this constant is spelled out.
BINARY_MECHANISM = "cpmm-1"
MULTI_MECHANISM = "cpmm-multi-1"

# The status written onto every canonical Market from this venue. Nothing in
# the engine branches on `Market.status`, so this is for the human who finds a
# row with a NULL bid and needs to know in one glance that it is not missing
# data.
AMM_STATUS = "amm-no-book"


# --------------------------------------------------------------------------- #
# The price, kept deliberately outside Market.
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AmmQuote:
    """What Manifold publishes instead of a quote.

    This is a separate type rather than a field on `Market` because `Market`
    has nowhere honest to put it. Anything that wants a Manifold price has to
    name this class to get one, and the name says what the number is.
    """

    ticker: str
    prob: float
    pool_yes: float = 0.0
    pool_no: float = 0.0
    total_liquidity: float = 0.0
    token: str = ""

    @property
    def is_play_money(self) -> bool:
        """Mana is not redeemable. 60 of 60 sampled markets were denominated in
        it, and an empty token means a list row that never said."""
        return self.token.upper() == "MANA"

    @property
    def marginal_cents(self) -> int:
        """The probability on the cent grid, for DISPLAY and comparison only.

        Not a price anyone will fill. It is the cost of an infinitesimal trade,
        so any real size pays worse, and there is no counterparty resting at it.
        Do not feed it to `yes_bid`, `yes_ask` or anything that sizes.
        """
        return max(1, min(99, int(round(self.prob * 100))))


# --------------------------------------------------------------------------- #
# Field level coercion.  Manifold is JSON typed, so these are short.
# --------------------------------------------------------------------------- #
def _num(raw: Any, default: float = 0.0) -> float:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _prob(raw: Any) -> float | None:
    """A probability, or None when the payload did not carry one.

    Zero and one are refused. Both sit outside the 1..99 cent grid and outside
    `core.math.contracts.fee`'s 0 < p < 1 domain, and on a live cpmm neither is
    reachable anyway. Live BINARY rows measured in [0.01, 0.99].
    """
    if raw is None or isinstance(raw, bool):
        return None
    try:
        p = float(raw)
    except (TypeError, ValueError):
        return None
    if not 0.0 < p < 1.0:
        return None
    return p


def _close_us(raw: Any) -> int | None:
    """`closeTime` is epoch MILLIseconds, not the seconds most APIs use, and it
    is absent on some markets (4 of 400 measured, plus every POLL)."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(float(raw)) * 1_000
    except (TypeError, ValueError):
        return None


def _pool(raw: Any) -> tuple[float, float]:
    if not isinstance(raw, dict):
        return 0.0, 0.0
    return _num(raw.get("YES")), _num(raw.get("NO"))


def _rules(raw: dict[str, Any]) -> tuple[str, str]:
    """Description plus its hash. See the module docstring: on Manifold this is
    prose written by whoever will also decide the outcome, not a settlement
    rule, and it is present only on detail responses."""
    text = str(raw.get("textDescription") or "")[:2000]
    return text, hashlib.sha256(text.encode()).hexdigest()[:32] if text else ""


def _is_live(raw: dict[str, Any]) -> bool:
    """A resolved market is a record, not an opportunity."""
    return not bool(raw.get("isResolved"))


# --------------------------------------------------------------------------- #
# Legs
# --------------------------------------------------------------------------- #
def to_market(raw: dict[str, Any]) -> Market | None:
    """One BINARY Manifold market as a canonical single leg.

    Returns None for anything that is not a live `cpmm-1` pool with a usable
    probability, including POLL, which has no pool at all.
    """
    if raw.get("mechanism") != BINARY_MECHANISM or not _is_live(raw):
        return None
    if _prob(raw.get("probability")) is None:
        return None
    market_id = str(raw.get("id") or "")
    if not market_id:
        return None
    rules, rules_hash = _rules(raw)
    return Market(
        venue=Venue.MANIFOLD,
        ticker=market_id,
        # A binary market is its own group. The id appears twice on purpose:
        # a group of one is the honest shape, not a missing parent.
        event_ticker=market_id,
        series_ticker=market_id,
        title=str(raw.get("question") or ""),
        status=AMM_STATUS,
        # The point of the whole module. See the docstring before changing.
        yes_bid=None,
        yes_ask=None,
        # Not "we cannot see the depth", which is Polymarket's situation. There
        # is no resting depth on either side to see.
        yes_bid_size=0.0,
        yes_ask_size=0.0,
        volume=_num(raw.get("volume")),
        volume_24h=_num(raw.get("volume24Hours")),
        # Manifold publishes no open interest. `totalLiquidity` is the creator's
        # subsidy to the pool, a different quantity, so it rides on AmmQuote
        # instead of being relabelled into this field.
        open_interest=0.0,
        close_at_us=_close_us(raw.get("closeTime")),
        rules_primary=rules,
        rules_hash=rules_hash,
    )


def answer_to_market(answer: dict[str, Any],
                     parent: dict[str, Any]) -> Market | None:
    """One MULTIPLE_CHOICE answer as a canonical leg of its parent's group.

    The answer must name its own parent. MEASURED across 717 answers: every one
    carried `contractId`, and every `contractId` equalled its parent's `id`. So
    requiring the match costs nothing and refuses the one thing that would be
    silently corrupting, a leg filed under a group it did not come from. A
    basket assembled from the wrong legs is as wrong as one missing legs, and
    neither announces itself.
    """
    if not isinstance(answer, dict) or _prob(answer.get("probability")) is None:
        return None
    answer_id = str(answer.get("id") or "")
    parent_id = str(parent.get("id") or "")
    if not answer_id or not parent_id:
        return None
    if str(answer.get("contractId") or "") != parent_id:
        return None
    return Market(
        venue=Venue.MANIFOLD,
        ticker=answer_id,
        event_ticker=parent_id,
        series_ticker=parent_id,
        # The answer text is the claim, the parent question is the context.
        # Both are free text: like Polymarket's `groupItemTitle` and unlike a
        # Kalshi ticker suffix, it cannot be parsed into what the leg asserts,
        # so anything needing to know WHAT a leg claims does not port here.
        title=str(answer.get("text") or ""),
        status=AMM_STATUS,
        yes_bid=None,
        yes_ask=None,
        yes_bid_size=0.0,
        yes_ask_size=0.0,
        volume=_num(answer.get("volume")),
        # The parent's `volume24Hours` covers every answer at once. Copying it
        # onto each leg would multiply the venue's real 24 hour volume by the
        # number of legs, so the honest per leg figure is nothing.
        volume_24h=0.0,
        open_interest=0.0,
        close_at_us=_close_us(parent.get("closeTime")),
        rules_primary="",
        rules_hash="",
    )


# --------------------------------------------------------------------------- #
# Groups
# --------------------------------------------------------------------------- #
def to_event(raw: dict[str, Any]) -> Event | None:
    """The group a Manifold market defines.

    `shouldAnswersSumToOne` is the venue's own exclusivity flag and is passed
    through unchanged. It is a stronger promise than Kalshi's
    `mutually_exclusive`, since the pool enforces it rather than the rulebook
    asserting it, but it is not upgraded to `exhaustive_verified` here.

    Two reasons. The recorded human review that field stands for did not
    happen. And it would buy nothing anyway: `exhaustive_verified` exists to
    let the LONG side of a basket trade, and a basket whose legs sum to exactly
    1 by construction has no long side worth taking.

    A BINARY market gets `mutually_exclusive = False`. Manifold publishes no
    flag for one, and a group with a single leg has no exclusivity question to
    answer, so claiming the property would be inventing a promise the venue
    never made.
    """
    market_id = str(raw.get("id") or "")
    if not market_id:
        return None
    mechanism = raw.get("mechanism")
    if mechanism not in (BINARY_MECHANISM, MULTI_MECHANISM):
        return None
    exclusive = (mechanism == MULTI_MECHANISM
                 and bool(raw.get("shouldAnswersSumToOne")))
    return Event(
        venue=Venue.MANIFOLD,
        event_ticker=market_id,
        series_ticker=market_id,
        title=str(raw.get("question") or ""),
        mutually_exclusive=exclusive,
    )


def event_legs(raw: dict[str, Any]) -> tuple[Event | None, list[Market]]:
    """A market detail payload as a canonical Event plus its complete legs.

    This takes a DETAIL response. A list row cannot be used: measured over 400
    rows, `answers` and `shouldAnswersSumToOne` appear on none of them, so a
    group built from the list endpoint would be a partition with every leg
    missing and no flag to say the legs were meant to be there.

    `cpmm-multi-1` also backs MULTI_NUMERIC and DATE, whose answers are range
    buckets rather than named outcomes. They are mapped, because dropping them
    would be a silent hole rather than a decision, and their bucket labels are
    free text under the same caveat as any other answer text.
    """
    ev = to_event(raw)
    if ev is None or not _is_live(raw):
        return None, []
    if raw.get("mechanism") == BINARY_MECHANISM:
        leg = to_market(raw)
        return (ev, [leg]) if leg is not None else (None, [])
    answers = raw.get("answers")
    if not isinstance(answers, list) or not answers:
        # A multi market with no answers is not an empty group, it is a payload
        # we did not understand. Returning the Event without legs would hand
        # downstream code a basket with a hole in it.
        return None, []
    legs = [m for a in answers if (m := answer_to_market(a, raw)) is not None]
    return (ev, legs) if legs else (None, [])


def amm_quotes(raw: dict[str, Any]) -> list[AmmQuote]:
    """The prices for a market detail payload, keyed by canonical ticker.

    Separate from `event_legs` on purpose. A caller that wants structure gets
    structure with no prices attached, and a caller that wants prices has to
    ask for a type whose docstring explains what they are not.
    """
    token = str(raw.get("token") or "")
    mechanism = raw.get("mechanism")
    if mechanism == BINARY_MECHANISM:
        p = _prob(raw.get("probability"))
        market_id = str(raw.get("id") or "")
        if p is None or not market_id:
            return []
        yes, no = _pool(raw.get("pool"))
        return [AmmQuote(ticker=market_id, prob=p, pool_yes=yes, pool_no=no,
                         total_liquidity=_num(raw.get("totalLiquidity")),
                         token=token)]
    if mechanism != MULTI_MECHANISM:
        return []
    out: list[AmmQuote] = []
    for a in raw.get("answers") or []:
        if not isinstance(a, dict):
            continue
        p = _prob(a.get("probability"))
        answer_id = str(a.get("id") or "")
        if p is None or not answer_id:
            continue
        yes, no = _pool(a.get("pool"))
        out.append(AmmQuote(ticker=answer_id, prob=p, pool_yes=yes, pool_no=no,
                            total_liquidity=_num(a.get("totalLiquidity")),
                            token=token))
    return out


def prob_sum(raw: dict[str, Any]) -> float:
    """Sum of the group's answer probabilities.

    Exists to be asserted against, not to be traded on. For a group flagged
    `shouldAnswersSumToOne` this returns 1 to within float noise every time,
    which is the measurement in the module docstring and the reason the basket
    sleeves have no work to do on this venue.
    """
    return sum(q.prob for q in amm_quotes(raw))


def group_by_event(raws: Iterable[dict[str, Any]]
                   ) -> dict[str, list[dict[str, Any]]]:
    """Bucket raw list rows by the group id they belong to.

    Every Manifold market is its own group, so this is one bucket per row. It
    exists because the Polymarket adapter offers the same call and a caller
    should not need to know which venue it is holding.
    """
    out: dict[str, list[dict[str, Any]]] = {}
    for r in raws:
        market_id = str(r.get("id") or "")
        if market_id:
            out.setdefault(market_id, []).append(r)
    return out
