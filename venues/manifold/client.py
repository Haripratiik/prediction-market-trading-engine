"""Read only Manifold market data.

SCOPE, AND WHY IT STOPS WHERE IT DOES
--------------------------------------
Manifold's `v0` API serves market metadata and prices to anyone, with no key,
no account and no signing. This client reads. It does not authenticate, hold a
balance, or place a bet, and it never will: everything downstream of here is
measurement, and betting on Manifold would in any case be denominated in mana,
which is play money (see `grammar.py`).

TWO ENDPOINTS, AND WHY BOTH ARE NEEDED
---------------------------------------
`/markets` is a flat list and `/market/<id>` is one full record. That looks like
the usual list-then-drill-down convenience, but here it is not optional.
MEASURED over 400 list rows: `probability` and `pool` are present on all 225
BINARY rows and on NONE of the 153 MULTIPLE_CHOICE, 9 MULTI_NUMERIC or 5 DATE
rows, and `answers` and `shouldAnswersSumToOne` appear on no list row at all.

So the list endpoint cannot tell you the legs of a group, or whether the group
is a partition. Any multi outcome mapping costs one extra HTTP call per market.
That is a real cost and it is why `fetch_market` exists as a first class call
rather than a helper.

PAGING IS A CURSOR, NOT AN OFFSET
----------------------------------
`&before=<id>` takes the id of the last row you saw and returns the next page in
descending creation order. There is no `offset`, so pages cannot be requested
out of order or in parallel. Verified over 4 pages: 400 rows, 400 distinct ids,
no overlap.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from typing import Any

API_BASE = "https://api.manifold.markets/v0"
# MEASURED: `limit` is honoured exactly up to 1000 and 1500 is refused with HTTP
# 400, so unlike Polymarket's gamma there is no silent truncation to walk into.
# 100 is still the page size used here: the server belongs to somebody else, and
# a small page keeps each response cheap and each retry cheaper.
PAGE = 100
USER_AGENT = "prediction-market-trading-engine/research (read-only)"


class ManifoldError(RuntimeError):
    pass


def _get(path: str, params: dict[str, Any] | None = None,
         *, timeout: float = 30.0) -> Any:
    url = f"{API_BASE}{path}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise ManifoldError(f"HTTP {exc.code} for {path}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ManifoldError(f"{type(exc).__name__} for {path}") from exc


def iter_markets(*, max_markets: int = 5_000,
                 pause_s: float = 0.25) -> Iterator[dict[str, Any]]:
    """Walk the market list newest first.

    `pause_s` is deliberate. This is a free public endpoint run by a small team
    and the engine has no business hammering it.

    Yields the raw list rows untouched. They are thin by design: see the module
    docstring for what they omit, and `fetch_market` for how to get it.
    """
    seen = 0
    before: str | None = None
    while seen < max_markets:
        params: dict[str, Any] = {"limit": min(PAGE, max_markets - seen)}
        if before is not None:
            params["before"] = before
        rows = _get("/markets", params)
        if not isinstance(rows, list) or not rows:
            return
        for r in rows:
            yield r
            seen += 1
            if seen >= max_markets:
                return
        last = str(rows[-1].get("id") or "")
        # A cursor that does not advance would loop forever. An offset based
        # pager fails safe by running off the end; a cursor based one does not.
        if not last or last == before:
            return
        before = last
        time.sleep(pause_s)


def fetch_market(market_id: str, *, timeout: float = 30.0) -> dict[str, Any]:
    """One market in full, including `answers` and `shouldAnswersSumToOne`.

    Required, not optional, for anything with more than one outcome. Raises
    rather than returning None on a bad id, because a silently empty group is
    the shape that produces a basket with a hole in it.
    """
    got = _get(f"/market/{urllib.parse.quote(str(market_id))}", timeout=timeout)
    if not isinstance(got, dict):
        raise ManifoldError(f"unexpected payload for market {market_id!r}")
    return got
