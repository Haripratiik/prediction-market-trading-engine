# 17. Do the Same Real-World Events Price Differently on Kalshi and Polymarket?

Written 2026-09-10, the day read-only Polymarket access landed (`venues/polymarket/client.py`,
`venues/polymarket/grammar.py`). This is the question the project exists for. File 11 answered it
from the literature and from cost arithmetic and concluded "probably not, and you could not reach it
anyway". File 16 established that both venues' market data is free and unauthenticated. This file
answers it by **matching the two order books directly**, which nothing in this repository had done.

Every claim is tagged:

- **[M]** MEASURED, computed by me this session, from a live API call or from `data/pm.db`. The
  query or the request is described inline.
- **[C]** CITED, someone else's published number, with link.
- **[I]** INFERRED, my reasoning on top of [M] or [C]. Weakest tier. Treated as such.

Scripts are in the session scratchpad: `fetch_both.py`, `textnorm.py`, `candidates.py`, `verify.py`,
`adjudicate.py`, `analyze.py`, `analyze2.py`, `analyze3.py`, `economics.py`, `band.py`,
`persistence.py`.

---

## 0. The answer, up front

**[M] Yes, the two venues price the same events differently. The median disagreement on a verified
matched pair is 1.12 cents, and on the deepest matched market in the whole universe it has stood at
4.7 cents for a week without moving. And the total money extractable from every disagreement on both
venues simultaneously, sized to the actual depth at the touch and held to settlement, is $592.93 on
$41,012 of capital tied up for 1.67 years. That is 0.86% a year, before Polymarket's taker fee and
before any funding cost at all.**

**[I] The gap is real, it is stable, and it is smaller than the pipe it would have to travel
through.** Every deduction below is a measurement, not an assumption, and none of them is the one
that kills it. They all are.

---

## 1. The first thing that had to be fixed, before any number meant anything

**[M] `data/pm.db` stops at 2026-08-27T22:34 UTC. Today is 2026-09-10.** Pricing a live Polymarket
quote against a fourteen-day-old Kalshi quote does not measure venue disagreement. It measures the
news that arrived in between.

So both sides were pulled live, and the size of the error that would have been made is measured
rather than waved at. **[M] Kalshi: `GET /events?with_nested_markets=true&status=open`,
unauthenticated, 13,609 events and 121,827 active markets, fetched 2026-09-10T23:21:17Z. Polymarket:
`gamma-api.polymarket.com/events`, unauthenticated, 2,100 events, fetched 2026-09-10T23:20:48Z. The
two snapshots are 29 seconds apart.**

**[M] On the 181 verified pairs whose Kalshi ticker also exists in the local database, here is what
the staleness would have done:**

| Kalshi quote used | median touch gap | mean | p95 | pairs showing a positive gap |
|---|---:|---:|---:|---:|
| live (29s apart) | -0.40c | -1.17c | +2.50c | 50 of 181 |
| **local DB, 14 days old** | **+0.00c** | **+1.05c** | **+14.00c** | **88 of 181** |

**[M] The Kalshi mid moved a median of 1.50c and a mean of 3.30c over those fourteen days.** That
movement, read as a cross-venue gap, turns a mean of -1.17c into +1.05c and nearly doubles the count
of apparent opportunities.

**[I] This is the whole failure mode of this project in one table.** Nothing about the stale
computation looks wrong from the inside. It uses a real Kalshi book and a real Polymarket book, both
correctly parsed, and it produces a clean distribution with a fat right tail. It is simply measuring
time.

---

## 2. Matching: 20,669 candidates, 529 survivors

### 2.1 The prior, and why it is bleak

**[C]** research/06 section 3.1: a title-collision scan across all 12,000 open Kalshi events found
**one** genuine cross-listed duplicate (`KXOSCARVIS-27` against `KXOSCARMAH-27`) and **nine** false
positives from shared templates. **[I] A 90% false-positive rate, within a single venue, where the
title grammar is at least consistent.** Across two venues that write titles in completely different
houses, the prior should be worse.

### 2.2 The funnel

Candidates are generated permissively (IDF-weighted token Jaccard over the two venues' full claim
text, top 6 Kalshi candidates per Polymarket leg, floor 0.28) and then attacked. Each pair is
recorded against the **first** gate it fails, so the reasons are mutually exclusive and the arithmetic
closes.

**[M]**

```
Kalshi active markets                               121,827
Polymarket tradeable YES/NO markets                  13,605
candidate pairs generated                            20,669

  passed every gate cleanly                              44
  failed a gate                                      20,625
    rejected: a named DATE differs                      891
    rejected: a named MONTH differs                     806
    rejected: a numeric THRESHOLD differs             7,356
    rejected: a COMPARATOR differs (">25" vs "25+")     344
    rejected: "by X" against "on X"                   2,799
    rejected: rank vocabulary differs ("top 3"/"win")   489
    rejected: the leg SUBJECT differs                 3,102
    rejected: the two claims do not use the same words 4,676
    rejected: deadlines over 180 days apart              13
    rejected: deadlines 2-180 days apart               127
    rejected: no usable deadline on one venue            22

  of the gate failures, near enough to be worth reading:
    vocabulary differs by at most two tokens              552
    words agree, deadlines 2-180 days apart               127
                                                    -------
reached human review  (44 + 552 + 127)                   723
never reached a human                                 19,946

  rejected: different real-world event                   54
  rejected: deadlines over 180 days apart                45
  rejected: different resolution WINDOW                   26
  rejected: same underlying, different settlement trigger 23
  rejected: one claim is a subset of the other            20
  rejected: different resolution SOURCE                   10
  rejected: no usable deadline                             7
  rejected: Kalshi's subject prefix fits >1 Polymarket leg  4
  rejected: different subject                              2
  rejected: not one-to-one after adjudication              2
  rejected: one venue's wording does not state the criterion 1
                                                    -------
VERIFIED PAIRS                                          529
verified families (Kalshi series x Polymarket event)     60
with a two-sided quote on BOTH venues                   320
```

**[M] 19,946 of 20,669 candidates, 96.5%, never reach a human. Of the 723 that do, 136 are rejected
on a reading of the settlement language and 58 on a mechanical check the review re-applies.**

Verified pairs by Kalshi category **[M]**: Elections 243, Sports 185, Entertainment 74, Politics 19,
Economics 8.

### 2.3 The rejections that only a reading could make

These are the ones that matter, because their **titles match word for word**.

**[M] US Senate races, 22 series, all rejected.** `SENATEME`: *"If a representative of the Republican
party is sworn in as a Senator of Maine for the term beginning in 2027"*, settlement source
congress.gov. Polymarket's Maine Senate market: *"the winner of the 2026 midterm Maine U.S. Senate
election, inclusive of any run-offs"*, resolving when AP, Fox and NBC all call the race. **[I] One is
an election on 3 November 2026; the other is a swearing-in on 4 January 2027. A death, a resignation
or a contested certification separates the payouts. This is not a hedge.** The same clause rejects
`KXPRESPARTY` (Kalshi pays on who is *inaugurated* on 20 January 2029, source whitehouse.gov;
Polymarket on who is *elected* on 7 November 2028).

**[M] `KXBTCVSGOLD` against `will-bitcoin-outperform-gold-in-2026`.** Identical titles. Kalshi's
series settlement sources are CoinGecko, CF Benchmarks, Bloomberg and nine others. Polymarket
resolves off TradingView's `BINANCE:BTCUSDT` against `OANDA:XAU/USD`, *"the change value displayed at
the top of the graph for the 12M candle dated 01 Jan '26"*. **[I] On a contract that pays out on which
of two percentage changes is larger, a different index is a different question.**

**[M] `KXCODINGMODEL` against `which-company-has-best-ai-model-end-of-2026`.** Kalshi: *"the
top-ranked model on LiveBench.ai ranked by Coding Average"*. Polymarket: *"the highest arena rank
based off the Chatbot Arena LLM Leaderboard... with the style control off"*. Two leaderboards, two
metrics.

**[M] `KXALBUMRELEASE` against `which-artists-will-release-new-albums-in-2026`.** Kalshi: *"releases a
new album in 2026"*. Polymarket: *"between market creation and December 31, 2026"*. An album released
in the first half of 2026 resolves them differently. The neighbouring **song** market says *"between
January 1 and December 31"* and **is** accepted, which is what makes this a real difference rather
than boilerplate.

**[M] `KXTRUMPSAYMONTH` against `will-trump-acquire-greenland-before-2027`.** Kalshi: will Trump *say*
the word "Greenland". Polymarket: will the United States *acquire* Greenland. Every noun matches.

**[M] `KXHURPATHHAWAII`**: Kalshi's window is *"the 2026 hurricane season"*, Polymarket's is *"between
market creation and December 31"*. **[M] `KXTRUMPPARDONS`**: Kalshi covers the whole second term to
21 January 2029, Polymarket runs 17 November 2025 to 31 December 2026. **[M] `KXBRPRES1R`**: Kalshi is
the *first round* of the Brazilian presidential election, Polymarket's is the election *"including
any potential second round"*. **[M] `KXCYCLINGJERSEY`**: Kalshi's green jersey is the points
classification, Polymarket's is the overall winner. **[M] `KXSTRMRSOTY`**: Kalshi's is the *Streamer
Awards*, Polymarket's is the *Esports Awards*, two different ceremonies.

### 2.4 The rejection that is purely mechanical, and worth naming

**[M] Kalshi lists a Ligue 1 team as "Paris". Polymarket's Ligue 1 event contains both "Paris
Saint-Germain" and "Paris FC", which are different clubs.** Kalshi lists "Milan"; Polymarket's Serie A
event contains "Inter Milan" and "AC Milan". A prefix that fits two legs identifies neither, so a
leg-level gate rejects any pair whose Kalshi subject is a subset of more than one Polymarket subject
in the same event. **[M] It fired on 4 pairs.** **[I] Without it the matcher would have silently
chosen whichever club happened to survive the other gates, and reported the resulting price
difference as an arbitrage between Paris Saint-Germain and Paris FC.**

### 2.5 Four faults this matcher had before it worked, all of which flattered the result

Recorded because they are the deliverable as much as the numbers are.

**[M] 1. Rarity is not meaning.** The first vocabulary gate kept only tokens appearing in under 250 of
121,827 Kalshi markets, on the theory that rare tokens carry the claim. False: "nomination" appears in
359 Kalshi markets and "election" in 9,580, so any useful rarity threshold skips exactly the words
separating *"win the Democratic nomination"* from *"win the Presidential election"*. **The gate passed
35 pairs of that shape, all false, showing a 0.6c gap** (Kalshi had Warnock's nomination at 0.8c bid
and Polymarket had Warnock winning the presidency at 0.1c bid, because they are different claims).

**[M] 2. A spelling variant rejected the true twin at the same moment.** Kalshi writes "nominee",
Polymarket writes "nomination". The rank gate's `\bnominat` matched one and not the other, so it
rejected the 40 genuine `KXPRESNOMD` pairs while the false ones sailed through. **[I] The matcher was
printing the wrong twin for the right leg, at an apparent edge, and both faults pushed the same
way.**

**[M] 3. A date read as a threshold cost the entire FOMC overlap.** Kalshi puts the settlement date in
the event sub-title, "On Sep 16, 2026". A number scan read the 16 as a threshold, so Kalshi's "Cut
25bps" carried `{16, 25}` and Polymarket's "25 bps decrease" carried `{25}`, and the threshold gate
rejected the flagship market on both venues. Dates are now masked before thresholds are read and
compared separately as dates.

**[M] 4. The deadline gate ran first and compared the wrong quantity.** Kalshi's US House markets
expire when the new Congress is seated; Polymarket's expire on election night, 62 days earlier, for
one identical claim. Running the deadline first discarded the whole US midterm overlap and labelled
the loss "different resolution date", which was false. The deadline now runs **last**, after the words
agree, and splits into a hard 180-day rejection and a 2-to-180-day flag for reading.

**[M] A fifth, smaller one: the tokeniser split on accented characters,** turning "Federacao" into
`federa` + `o` and "Sao Paulo" into `s` + `o` + `paulo`, which quietly corrupted every Brazilian
election title on the Kalshi side into tokens no Polymarket title could match.

**[I] Every one of these five pushed toward more apparent edge or toward hiding a real match, and
none of them announced itself. The only reason they were caught is that the survivors were read.**

### 2.6 What the matcher still misses, stated plainly

**[M] Polymarket's single-game sports markets are not YES/NO contracts.** 4,414 of 18,019 tradeable
Polymarket markets have outcomes like `("Bills","Texans")` or `("Over","Under")`, where `bestBid`
refers to the first named outcome. `venues/polymarket/grammar.to_market` refuses to interpret those
and so does this matcher. **[I] That excludes essentially the entire NFL/NBA/MLB moneyline overlap,
which is where file 11 measured 85% of Kalshi's traded notional. This file therefore says nothing
about game moneylines, and that is the largest hole in it.**

**[M] The FOMC partition matches leg for leg only on the exact brackets.** Kalshi's "Cut 25bps" and
Polymarket's "25 bps decrease" match. Kalshi's "Cut >25bps" and Polymarket's "50+ bps decrease" are
the same set *only on the assumption that the Fed moves in 25bp increments*, so the comparator gate
rejects them. **[I] Conservative, and I would rather lose the leg than assume the grid.**

**[M] Kalshi and Polymarket both run a daily-high-temperature market on Miami for 10 September 2026,
and four of the brackets are identical (86-87, 88-89, 90-91, 92-93).** They do not match because
Kalshi settles off **The Weather Company** at CLIMIA and Polymarket off **NOAA** at Miami Intl Airport.
**[I] On a two-degree bracket, a one-degree difference between two thermometers is the whole contract.
Found by hand, rejected on source.**

**[M] `KXHIGHINFLATION` against `how-high-will-inflation-get-in-2026` is a genuine match the matcher
missed**: Kalshi *"any CPI YoY report is above 4.5% for 2026"*, Polymarket *"the CPI increased by
greater than the listed percent over the 12 month period ending with any month in 2026"*. It died on
the vocabulary gate because one venue says "CPI" and the other says "inflation", which I declined to
fold automatically. **[I] So the verified count of 529 is a floor, not a census.**

---

## 3. The gap, measured on the touch we could actually trade

All prices in decimal dollars, never rounded to integer cents. `venues/polymarket/grammar.py`'s own
docstring records that its integer-cent rounding costs up to a cent per leg, so the arithmetic here
stays in decimals.

Direction A: buy YES on Kalshi at its ask, sell YES on Polymarket at its bid. Direction B: the
reverse. The gap is the better of the two.

**[M] n = 320 verified pairs with a genuine two-sided quote on both venues.**

| measure | median | mean | p75 | p90 | p95 | p99 | max |
|---|---:|---:|---:|---:|---:|---:|---:|
| absolute mid-to-mid disagreement | **1.12c** | 1.69c | 2.20c | 4.00c | 4.95c | 12.00c | 14.50c |
| touch gap, gross | -0.15c | -0.83c | +0.30c | +1.90c | +2.90c | +4.00c | +10.90c |
| touch gap, net of Kalshi's taker fee | -1.30c | -2.04c | -0.80c | +0.50c | +1.00c | +2.20c | +8.90c |
| touch gap, net and after 4% carry | -5.78c | -7.68c | -3.45c | -2.13c | -1.47c | +0.03c | +1.93c |

**[M] 45.0% of verified pairs disagree by one Kalshi tick or less; 72.5% by two ticks or less.**

**[M] Counts: 104 of 320 pairs show a positive gross touch gap. 39 survive Kalshi's taker fee. 4
survive the funding cost of holding both legs to settlement. 1 of those has at least 100 contracts
available on both venues.**

**[M] Spreads on the verified set are identical: Kalshi median 1.00c, Polymarket median 1.00c.** File
16 measured Polymarket at one third of Kalshi's spread in the liquid bucket; on the matched set they
are level, because the matched set is Kalshi's liquid end meeting Polymarket's.

---

## 4. Four ways to explain the gap away, each measured

### 4.1 Is one venue systematically dearer? Not once you count properly

**[M] Leg level: Polymarket's mid is higher on 132 pairs, Kalshi's on 179, 9 tied. Sign test
z = -2.67.** That looks like a venue effect. It is not.

**[M] Split by price level:**

| mid | n | median signed gap | PM higher | Kalshi higher | z |
|---|---:|---:|---:|---:|---:|
| 0.00-0.05 | 158 | -0.30c | 51 | 104 | **-4.26** |
| 0.05-0.15 | 71 | -0.05c | 31 | 37 | -0.73 |
| 0.15-0.35 | 43 | +1.00c | 24 | 18 | +0.93 |
| 0.35-0.65 | 30 | +1.23c | 17 | 12 | +0.93 |
| 0.65-1.01 | 18 | +0.13c | 9 | 8 | +0.24 |

**[M] The entire effect lives below 5 cents, and 92 of those 158 pairs have Kalshi bidding the 1c
floor.** Kalshi's tick is one cent and its lowest possible bid is 1c, so a longshot worth two tenths
of a cent is quoted 1/2 on Kalshi and 0.002/0.003 on Polymarket. **[I] Kalshi's mid is mechanically
higher on deep longshots. It is the grid, not the crowd.**

**[M] Excluding everything under 5c: n=162, median +0.08c, Polymarket higher on 81, Kalshi on 75.** A
coin flip.

**[M] And the leg-level test is inflated anyway, because the 320 two-sided legs sit in 59 of the
60 verified families, and legs inside one family are legs of one basket.** Taking the family median as the unit: **Polymarket higher in 22
families, Kalshi in 36, z = -1.84, bootstrap 95% CI on the mean family gap [-0.59c, +0.21c], which
includes zero.** **[I] There is no systematic venue premium. This is the same multiple-comparison
discipline that killed the Kalshi calibration result in the memory notes, applied to ourselves.**

### 4.2 Is it thin quotes? Partly, and measurably

**[M] Median absolute mid gap against 24h volume on the *quieter* of the two venues:**

| min 24h volume | n | median mid gap | pairs with a positive net touch |
|---|---:|---:|---:|
| no trades on one side | 160 | 1.30c | 11 |
| 1-100 | 50 | 1.50c | 14 |
| 100-1,000 | 53 | 1.05c | 8 |
| over 1,000 | 57 | **0.90c** | 6 |

**[I] The disagreement shrinks as the markets get busier, and the apparent opportunities concentrate
where one side has not traded at all. That is not an edge, it is the absence of a market, and file 09
measured the same thing within Kalshi.**

### 4.3 Is there anything actually there to trade? Almost nothing

Gamma publishes no top-of-book size, so depth was fetched from `clob.polymarket.com/book` for every
verified pair, and paired against Kalshi's `yes_bid_size_fp` / `yes_ask_size_fp` on the side being
crossed.

**[M] Tradeable notional at the touch, taking the smaller of the two venues, n=320:**

```
median   $3       p75  $26      p90  $197     p99  $4,965    max  $8,732
at least $10 on both sides : 116 pairs
at least $100              :  47
at least $1,000            :   9
at least $5,000            :   3
```

**[M] The median verified cross-venue pair has three dollars behind it.**

### 4.4 Carry, computed on the right capital

A locked pair is: buy YES on venue A at its ask, buy NO on venue B at one minus its YES bid. The
outlay is `ask_A + 1 - bid_B`, and exactly one leg pays $1.00 at settlement. So gross profit and
capital are two views of one number: `gross = 1 - outlay`.

**[M] An earlier version of this analysis charged funding on $2.00 of collateral per contract, one
dollar per venue. That is wrong by roughly a factor of two and it was wrong in the direction that
suited the conclusion.** Corrected, and the result is now stated as an annualised return on capital,
which needs no assumption about a funding rate at all.

**[M] Taking every pair with a positive net gap and any size on both venues, simultaneously:**

| Polymarket taker theta | pairs | profit | capital | holding period | **annualised** |
|---|---:|---:|---:|---:|---:|
| 0.00 (zero-fee case) | 36 | $592.93 | $41,012 | 1.67 y | **0.86%/yr** |
| **[C]** 0.04 (Politics / Finance) | 30 | $391.85 | $37,723 | 1.79 y | **0.58%/yr** |
| **[C]** 0.05 (Sports) | 28 | $341.83 | $37,402 | 1.80 y | **0.51%/yr** |

Polymarket's category thetas are **[C]** from file 16 section 1.2, citing Polymarket's published fee
schedule.

**[M] Restricting to pairs with at least 1,000 contracts available on both venues: 9 pairs, $546.36
on $36,565, 1.76 years, 0.84% per year.** Size does not improve it, because the deep pairs are the
long-dated ones.

**[M] The single largest opportunity in the whole matched universe** is `KXPRESNOMR-28-JDV` against
Polymarket's `republican-presidential-nominee-2028`, J.D. Vance. Re-verified live, book by book:

```
Kalshi      yes 0.4500 / 0.4600     58,070 at the bid, 83,537 at the ask
Polymarket        0.502 / 0.503     17,395 at the bid,  5,752 at the ask
```

Buy 17,395 on Kalshi at 0.46, sell 17,395 into Polymarket at 0.502. Gross 4.2c a contract, $730.59.
Kalshi's taker fee at 0.46 is `ceil(0.07 x 0.46 x 0.54)` = 2c, which is **48% of the gross gap**, so
net is $382.68 on $16,664 of capital held for 2.16 years. **[M] 1.06% per year.**

---

## 5. The gap is not a dislocation. It has been there all week

**[I] A snapshot cannot distinguish a fleeting dislocation from a structural difference, and the two
mean opposite things.** Kalshi publishes hourly candlesticks and Polymarket an hourly price series,
both unauthenticated, so this is answerable.

**[M] Polymarket price minus Kalshi mid, hourly, 2026-09-04 to 2026-09-10:**

| pair | n hours | median | mean | stdev | min | max | hours gap open |
|---|---:|---:|---:|---:|---:|---:|---:|
| J.D. Vance, 2028 R nomination | 166 | +4.75c | +4.72c | **0.08c** | +4.55c | +4.85c | **166 of 166** |
| AOC, 2028 D nomination | 165 | +3.25c | +2.81c | 0.73c | +1.70c | +4.20c | 165 of 165 |
| Real Madrid, LaLiga 2026-27 | 162 | -4.00c | -3.50c | 2.03c | -6.00c | +0.00c | 162 of 162 |
| Pope Leo XIV, TIME Person of the Year | 116 | -4.00c | -4.00c | 0.69c | -5.00c | -3.00c | 116 of 116 |
| FOMC **September** 2026, +25bp | 167 | -1.00c | -0.76c | 1.15c | -4.00c | +2.00c | 28 of 167 |
| FOMC **October** 2026, +25bp | 140 | +2.00c | +1.84c | 1.39c | -1.00c | +4.00c | 122 of 140 |
| FOMC **December** 2026, +25bp | 122 | +2.00c | +2.23c | 0.93c | +0.00c | +5.00c | 115 of 122 |

**[M] The Vance gap sat at 4.72 cents for 166 consecutive hours with a standard deviation of eight
hundredths of a cent.** **[I] Nothing that survives a week at constant width is a latency race. "We
are too slow" is not the explanation, and neither is "the data is stale". The explanation has to be
that closing it is not worth doing.**

**[M] And the FOMC rows show why, cleanly.** The September meeting, six days away, is the deepest
matched market on either venue, and the two venues agree: median -1.00c, the gap open in 17% of hours.
The October meeting sits 2c apart in 87% of hours. The December meeting sits 2c apart in 94% of hours.
**[I] The disagreement is a function of horizon, which is exactly what it should be if the thing
holding the gap open is the cost of carrying the position to settlement.**

---

## 6. The no-arbitrage band, which is the whole answer

If closing the gap is not worth doing, the cost of closing it is computable. Per contract of a locked
pair held to settlement:

```
band = Kalshi taker fee + Polymarket taker fee + funding on the outlay
```

**[M] Band width across the 320 verified pairs, and how many gaps escape their own band:**

| funding rate | median band | p90 band | max band | pairs whose gross gap exceeds it | total dollars above the band |
|---|---:|---:|---:|---:|---:|
| 0% | 1.17c | 2.90c | 3.00c | 32 of 320 | $391.85 |
| 2% | 2.75c | 5.33c | 7.14c | 8 of 320 | **$10.01** |
| 4% | 3.86c | 9.65c | 11.28c | 4 of 320 | **$6.56** |

**[M] At a 4% funding rate, four of 320 verified pairs have a gap wider than their own cost of
capture, and they are worth $6.56 in total.**

Worked on the biggest one. Vance: gross 4.2c. Kalshi taker fee 2.0c. Polymarket taker fee at theta
0.04 and p=0.502 is 1.0c. Funding on $0.958 of outlay for 2.16 years at 4% is 8.3c. **Band 11.3c
against an observed gap of 4.7c.** **[I] The gap sits comfortably inside the band, which is precisely
why it can persist for a week without anyone closing it, and why it persists more the further out the
settlement.**

---

## 7. Honest read

**[M] Candidate pairs: 20,669. Surviving automatic gates and human adjudication: 529, in 60 families.
With a two-sided quote on both venues: 320. Median disagreement: 1.12 cents. Pairs with a positive
touch gap after Kalshi's fee: 39. After funding: 4. With $100 of depth on both sides after funding:
0. Total extractable, everything taken at once: $592.93 gross of funding on $41,012 for 1.67 years,
or 0.86% a year; $6.56 above the pairs' own no-arbitrage bands at a 4% funding rate.**

**[I] So the answer to the question the project exists for is: the two venues disagree, the
disagreement is stable rather than fleeting, and it is an artefact of the pipe rather than an
opportunity in it.** Three things hold it open, all measured: Kalshi's taker fee is roughly half the
gross gap on the one deep pair; the matched markets are overwhelmingly long-dated, so funding eats
what the fee leaves; and the median matched pair has three dollars of depth behind it.

**[I] This is the same shape as every other result in this repository.** File 09 found $44.08 of
theoretical Dutch-book value over nine hours, $42.25 of it one WNBA observation. **[C]** Cheng, Yang
and Zou found Polymarket combinatorial arbitrage *"constrained to an average executable size of just
14.8 shares"* ([arXiv:2605.00864](https://arxiv.org/abs/2605.00864)). The memory notes record S2
capping at $473 a month and S3 at zero. **This file adds: cross-venue, $6.56.** Different mechanism,
different venue pair, same order of magnitude, which is nothing.

**[I] What would change the answer, ranked:**

1. **The game moneylines, which this file could not read.** Polymarket lists them as named-team
   two-outcome markets rather than YES/NO, and `grammar.py` rightly refuses to guess which token
   `bestBid` describes. Resolving the outcome ordering is a small, concrete piece of work, and it
   opens the category that carries 85% of Kalshi's traded notional. **Until that is done, this file's
   conclusion covers elections, league and tournament titles and awards, and says nothing
   about single-game markets.**
2. **Short-dated markets.** Every deduction above is dominated by tenor. The 0-60 day bucket has 57
   pairs and 3 positive touches; a matched universe built from daily and weekly markets would face a
   band of under one cent instead of four. That is where a real gap would have to live.
3. **Maker rather than taker.** Kalshi's fee is half the gross gap on the deepest pair and Kalshi
   charges makers zero. Resting both legs turns an 11.3c band into roughly 9.3c. It does not close
   it, and it reintroduces the legging risk that a taker does not have.

**[I] None of those is a reason to expect a different answer. They are the reasons the current answer
is provisional.**

**And the binding constraint has not moved.** **[M] Polymarket's trading surface is geoblocked from a
US connection** (`GET /api/geoblock` returns `{"blocked":true,"country":"US"}`, file 16 section 2.2)
and Polymarket US gates its API behind KYC. **[I] So even the $6.56 is not addressable. This file is a
measurement of the world, which is what the project is for, and not a plan.**

---

## Sources

**Primary, all fetched unauthenticated 2026-09-10**

- Kalshi: `GET api.elections.kalshi.com/trade-api/v2/events?with_nested_markets=true&status=open`;
  `/markets/{ticker}`; `/markets/{ticker}/orderbook`;
  `/series/{s}/markets/{t}/candlesticks?period_interval=60`
- Polymarket: `GET gamma-api.polymarket.com/events`; `gamma-api.polymarket.com/markets?condition_ids=`;
  `clob.polymarket.com/book?token_id=`; `clob.polymarket.com/prices-history`
- `data/pm.db`, opened read-only as `file:...?mode=ro`, for the staleness comparison only

**In-repo**

- research/06 section 3.1: the 1-real / 9-false title collision result
- research/09: the within-Kalshi Dutch-book and adverse-selection results
- research/11 sections 2.2, 3.1-3.3: the cross-venue cost stack and the overlap census
- research/16 sections 1.2, 2.1, 2.2, 3.1: fee models, access, spread comparison
- `venues/polymarket/grammar.py`: the YES/NO restriction and the integer-cent rounding note

**External**

- Cheng, Yang, Zou (Apr 2026), *Arbitrage Analysis in Polymarket NBA Markets*,
  [arXiv:2605.00864](https://arxiv.org/abs/2605.00864)
