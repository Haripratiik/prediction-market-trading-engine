"""Read only Polymarket market data.

SCOPE, AND WHY IT STOPS WHERE IT DOES
--------------------------------------
This client reads public market metadata and top of book prices. It does not
authenticate, hold a wallet, sign, or place orders, and it never will: from a
US connection Polymarket geoblocks TRADING (`/api/geoblock` returns
`{"blocked": true, "country": "US"}`) while `gamma-api.polymarket.com` serves
metadata and prices with HTTP 200. That asymmetry is exactly enough for a
research engine measuring whether prices are coherent, and not enough to trade,
which is an accurate description of what this project is.

Nothing here attempts to reach a geoblocked surface.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterator

GAMMA_BASE = "https://gamma-api.polymarket.com"
# MEASURED, not documented: gamma silently caps a page at 100 rows whatever
# `limit` asks for, and rejects a deep offset with HTTP 422 rather than an
# empty page. Requesting 500 therefore skipped four rows in five while looking
# like it worked.
PAGE = 100
MAX_OFFSET = 2_000
USER_AGENT = "prediction-market-trading-engine/research (read-only)"


class PolymarketError(RuntimeError):
    pass


def _get(path: str, params: dict[str, Any], *, timeout: float = 30.0) -> Any:
    url = f"{GAMMA_BASE}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise PolymarketError(f"HTTP {exc.code} for {path}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise PolymarketError(f"{type(exc).__name__} for {path}") from exc


def iter_markets(*, max_markets: int = 5_000, closed: bool = False,
                 pause_s: float = 0.25) -> Iterator[dict[str, Any]]:
    """Walk open markets newest first.

    `pause_s` is deliberate. This is somebody else's free public endpoint and
    the engine has no business hammering it.
    """
    seen = 0
    for offset in range(0, min(max_markets, MAX_OFFSET + PAGE), PAGE):
        try:
            rows = _get("/markets", {"limit": PAGE, "offset": offset,
                                     "closed": str(bool(closed)).lower(),
                                     "order": "volumeNum", "ascending": "false"})
        except PolymarketError:
            return                    # past the paging ceiling, not a failure
        if not isinstance(rows, list) or not rows:
            return
        for r in rows:
            yield r
            seen += 1
            if seen >= max_markets:
                return
        time.sleep(pause_s)


def iter_events(*, max_events: int = 2_000, closed: bool = False,
                pause_s: float = 0.25) -> Iterator[dict[str, Any]]:
    """Walk events, each carrying its COMPLETE market list.

    `/markets` returns a flat, volume ordered page, so a basket assembled from
    it holds whichever legs happened to land in the window. That is the same
    incomplete basket failure that produced fake 80 cent weather edges: a
    partition with a hole looks cheap precisely because it is not whole.
    `/events` returns every leg of a group together, which is the only shape a
    basket test can trust.

    Note `order` differs from `/markets`: this endpoint wants `volume`, and
    rejects `volumeNum` with HTTP 422.
    """
    seen = 0
    for offset in range(0, min(max_events, MAX_OFFSET + PAGE), PAGE):
        try:
            rows = _get("/events", {"limit": PAGE, "offset": offset,
                                    "closed": str(bool(closed)).lower(),
                                    "order": "volume", "ascending": "false"})
        except PolymarketError:
            return
        if not isinstance(rows, list) or not rows:
            return
        for r in rows:
            yield r
            seen += 1
            if seen >= max_events:
                return
        time.sleep(pause_s)
