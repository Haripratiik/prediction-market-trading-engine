# 18. Making the Engine Venue Agnostic: What Was Actually Coupled, and Where the Seam Belongs

Written 2026-09-10, prompted by a direct question: is this a general prediction market research
engine, or is it hardcoded to Kalshi? The honest answer turned out to be "both, in different
layers", and locating the seam precisely mattered more than the refactor itself.

Claims are tagged as elsewhere in this directory: **[M]** measured by me this session, **[C]** cited,
**[I]** inferred on top of those.

---

## 1. The audit, before any code changed

**[M] What was already agnostic.** Counted by grep across the tree:

- No file in `rulebook/` or `strategy/` imports `venues.kalshi`. That layering held.
- `execution/` is written against interfaces: `VenueOrderClient` Protocol in `executor.py`,
  `FillSource` Protocol and `FillFeed` ABC in `fillfeed.py`.
- `core/math/contracts.py` already prices three venues with real numbers, including Polymarket's
  maker rebate at `-0.0125`.
- `core.models.Venue` already enumerates KALSHI, POLYMARKET_US, FORECASTEX, MANIFOLD.

**[M] What was coupled.** The venue specific knowledge sat in two places, and only one of them was
obvious:

| Where | What | Severity |
|---|---|---|
| `recorder/*.py` (4 files) | `from venues.kalshi.client import KalshiClient` | concrete import, no Protocol |
| `rulebook/jointarb.py` | `endswith("SCORE"/"GAME"/"TOTAL"/...)`, `PERIOD_MARKERS`, score regex | symbol grammar |
| `rulebook/crossevent.py` | 4 regexes against Kalshi's English market titles | symbol grammar |
| `rulebook/links.py` | `parse_strike`, `_parse_strike_from_title`, 19 grammar sites | symbol grammar |
| `strategy/weather.py` | 46 literal `KX*` series names | symbol grammar |

**[I] The symbol grammar is the real coupling, and it is easy to under-rate.** "The engine is
agnostic apart from parsing" sounds like an I/O detail at the edge. It is not. Statistical
arbitrage is the problem of recognising which markets are logically bound to each other, and that
recognition IS the parsing. The LP in `jointarb` is the easy half, and it was already general.

---

## 2. The finding that made the fix cheap

**[M] `core.models.Market` and `Event` are already venue neutral in shape.** A `Market` is a binary
contract with a two sided quote and a group identifier. An `Event` is a group with an exclusivity
flag. Only the field NAMES are Kalshi flavoured. Every venue examined says the same three things:

| | Kalshi | Polymarket | Manifold |
|---|---|---|---|
| group | `event_ticker` | `eventSlug` | market `id` |
| exclusivity | `mutually_exclusive` | `negRisk` | `shouldAnswersSumToOne` |
| two sided quote | `yes_bid` / `yes_ask` | `bestBid` / `bestAsk` | none, it is an AMM |

**[I] So the fix is not a rewrite of the rulebook.** It is an adapter per venue that produces the
canonical types, after which the existing checks run unchanged. That is the whole design.

---

## 3. Read access, verified live

**[M] Polymarket gamma is readable from a US connection.** `GET gamma-api.polymarket.com/markets`
and `/events` both return HTTP 200 with metadata and top of book prices. Only TRADING is geoblocked
(`/api/geoblock` returns `{"blocked": true, "country": "US"}`). For an engine that measures whether
prices are coherent rather than one that trades, read access is the entire requirement. Nothing in
`venues/polymarket/client.py` touches a geoblocked surface, and it holds no wallet and signs nothing.

**[M] Two undocumented paging limits, both found the hard way.** `/markets` silently caps a page at
100 rows whatever `limit` asks for, so requesting 500 skipped four rows in five while appearing to
work. Offsets past roughly 2,000 return HTTP 422 rather than an empty page. `/events` rejects
`order=volumeNum` with 422 and wants `order=volume` instead.

**[M] `/events` is the endpoint a basket test must use.** `/markets` returns a flat volume ordered
page, so a group assembled from it contains whichever legs landed in the window. `/events` returns
every leg of a group together. The largest live group observed was
`democratic-presidential-nominee-2028` at 128 legs, all flagged `negRisk`.

---

## 4. First measurement on the second venue

**[M] First pass, later corrected.** 1,200 events fetched, 358 exclusive groups tested, 1,578 legs,
mean 4.4 legs per group. Sum of bids never exceeded $1.00. See the correction directly below: that
result was an artifact of price rounding inside this repository, not a property of the venue.

**[M] CORRECTION, and it reversed the headline.** That zero was produced by my own rounding, not by
the market. `core.models.Market` types a price as an integer cent (`Cents = Annotated[int,
Field(ge=1, le=99)]`, `core/models.py:85`), so the adapter floors each bid. The loss is up to a cent
per leg and it compounds, and these groups run to 128 legs. Re-measured over 179 live exclusive
groups in exact decimals: **12 groups had bids summing above $1.00**, and all 12 disappear after
rounding. Worst distortion was $0.2730 on a 59 leg group.

**[M] The repository's Polymarket fee constant is also wrong.** `core/math/contracts.py:59` carries a
single `("polymarket_us", False): 0.06`. The venue publishes a fee schedule PER CATEGORY on each
market: `sports_fees_v2` 0.03, `politics_fees` 0.04, `tech_fees` 0.04, `culture_fees` 0.05,
`crypto_fees_v2` 0.07, all with `takerOnly: true` and `rebateRate: 0.25`, and 383 of 1,739 markets
sampled carry no schedule at all. Most of the 12 violations are sports, so the repo constant charged
them double.

**[M] Re-priced with each market's own published rate, none of the 12 survives.** Gross edges run
+0.0010 to +0.0150. The closest to real is `bundesliga-2027-champion` at **-0.0014 net**, fourteen
hundredths of a cent short. Selling every leg incurs a fee per leg, so a 36 leg group spends 2.68
cents to collect 1.30. This is the same shape as the Kalshi verdict: violations exist at the noise
floor and the fee schedule sits just above them.

**[I] Why the sell side is the sound test and the buy side is not.** `negRisk` means AT MOST ONE leg
resolves YES, exactly like Kalshi's flag. It promises nothing about at least one. So:

- **Selling** any subset is riskless whenever its bids sum above $1: at most one leg ever pays, so
  liability is capped at $1 regardless of which legs are in the subset. A missing or unbid leg only
  shrinks the proceeds, which makes an incomplete basket conservative rather than dangerous.
- **Buying** every leg below $1 requires EXHAUSTIVENESS, which the flag does not give. My first pass
  reported 62 hits worth up to $0.98 by ignoring this and by assembling baskets from a partial page.
  Both errors flattered the result, which by now is the expected direction.

---

## 5. What still does not port, stated plainly

**[M] Kalshi is the only venue of the three with machine parseable claim structure.** It encodes the
subject of a claim in the ticker suffix, which is why `jointarb` can read `RMA1RSO0` as "home 1,
away 0" and build an indicator over a score grid. Polymarket puts the subject in `groupItemTitle` as
free text. Manifold puts it in `answers[].text`. So:

- **Structural tests port immediately.** Anything needing only basket membership, exclusivity and a
  quote: the MECE sum to $1 check runs on Polymarket today with no change to `rulebook/`.
- **Semantic tests do not port for free.** `jointarb` and `crossevent` need to know WHAT a leg
  claims. On a free text venue that means parsing English, and a mis-read title invents arbitrage
  that is not there. This is the failure mode the whole repository keeps rediscovering, so the
  adapters return None rather than guess.

**[M] Manifold cannot contain basket arbitrage at all, and this was measured rather than assumed.**
Across 120 `cpmm-multi-1` markets fetched at detail level, groups flagged `shouldAnswersSumToOne`
(83 of them) had a maximum `|sum - 1|` of **2.4e-15**, which is double precision noise. Independently
re-checked on a fresh sample of 9: **5.55e-16**. The pool normalises the answers, so the drift S2 and
S3 hunt is identically zero. The 37 groups flagged False ranged 0.4997 to 65.08, but those are
independent binaries sharing a page, so there is no partition to violate there either. Neither
direction admits an edge.

**[I] Manifold earns its place as the third adapter by being the awkward one.** It has no order book
at all, only a marginal probability, so it is the venue that tests whether the abstraction is honest.
The adapter leaves `yes_bid` and `yes_ask` as None and carries the price in a separate `AmmQuote`
type. The shortcut of setting `yes_bid = yes_ask = probability` fails in an instructive way: it
leaves `has_two_sided_quote` False, so the sleeves skip the leg and it looks harmless, but it flips
`has_bid` and `has_ask` to True, and those are exactly the two `check_mece` reads. It would then be
handed `sum(bid) = 1.000` on every sum to one group, clearing the 0.80 exhaustiveness floor and
returning NEEDS_HUMAN forever, turning an identity into a permanent review queue.

---

## 6. Recommendation

The seam is: `rulebook/` holds venue neutral LOGIC, `venues/<name>/grammar.py` holds that venue's
SYMBOL CONVENTIONS, and `core/models.py` is the vocabulary they meet in. Work still outstanding is
the consolidation of the three duplicated Kalshi parsers into `venues/kalshi/grammar.py`, and a
`MarketDataSource` Protocol so `recorder/` stops importing `KalshiClient` concretely the way
`execution/` already avoids doing.
