"""Fetch OpenAlex works into a folder of slim JSON Lines files, ready for the converter.

    PYTHONPATH=src python scripts/realdata/openalex_fetch.py --out RAW_DIR --max-works 1000000

OpenAlex is CC0. The API charges a little per request (a page of 200 works costs USD 0.0001). Without a key,
everyone on one network shares USD 0.10 a day (about 190,000 works); a free key (openalex.org/settings/api,
set as OPENALEX_API_KEY) gives USD 1 a day, enough for about 2 million works. The script stops cleanly when
the budget runs out and picks up where it left off when it runs again with the same --out folder.

A query returns at most 10,000 works by plain paging (anything deeper needs cursor paging, which needs a
key), so the years are cut into month windows, and a window with more than 10,000 works is halved until
each piece fits. Inside a window works arrive in OpenAlex's default order (most cited first, adjusted for
age), and --max-works is shared out evenly across the windows, so a small number keeps the best known
works of every month rather than one corner of the years. One file per window, named
works-<first day>-<last day>.jsonl.gz.

Each work is cut down to the fields the world uses (edgewise.importers.realdata_openalex.normalize_work)
before it is written, which keeps 1M works near 1 GB instead of 8 GB. Standard library only.
"""

from __future__ import annotations

import argparse
import calendar
import gzip
import json
import os
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from edgewise.importers.realdata_openalex import normalize_work

API = "https://api.openalex.org/works"
PAGE = 200
MAX_PLAIN = 10_000  # the most works plain paging returns for one query
SELECT = (
    "id,title,display_name,publication_year,publication_date,type,language,doi,primary_location,"
    "authorships,primary_topic,cited_by_count,referenced_works,abstract_inverted_index,is_retracted"
)
STOP_STATUS = {401, 402, 403, 429}  # budget spent, or refused: stop and keep what is saved


class BudgetStop(RuntimeError):
    """The API refused the request (budget spent or rate limit); the message says what it answered."""


def _context() -> ssl.SSLContext:
    cafile = "/etc/ssl/cert.pem"  # python.org builds on macOS ship without a CA bundle
    return ssl.create_default_context(cafile=cafile if os.path.exists(cafile) else None)


def get_page(url: str, ctx: ssl.SSLContext) -> dict[str, Any]:
    if not url.startswith("https://api.openalex.org/"):
        raise ValueError(f"refusing to fetch {url}")
    last: Exception | None = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "edgewise-realdata/1"})  # noqa: S310
            with urllib.request.urlopen(req, timeout=90, context=ctx) as r:  # noqa: S310
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in STOP_STATUS:
                raise BudgetStop(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}") from e
            last = e
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = e
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"giving up on a page after 4 tries: {last}")


def month_windows(first_year: int, last_year: int) -> list[tuple[date, date]]:
    return [
        (date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]))
        for y in range(first_year, last_year + 1)
        for m in range(1, 13)
    ]


class Fetcher:
    def __init__(self, out: Path, field: str, api_key: str | None) -> None:
        self.out = out
        self.field = field
        self.api_key = api_key
        self.ctx = _context()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.requests = 0
        self.cost = 0.0

    def url(self, start: date, end: date, page: int) -> str:
        flt = (
            f"primary_topic.field.id:{self.field},has_abstract:true,type:article,language:en,is_retracted:false,"
            f"from_publication_date:{start.isoformat()},to_publication_date:{end.isoformat()}"
        )
        params = {"filter": flt, "per-page": str(PAGE), "page": str(page), "select": SELECT}
        if self.api_key:
            params["api_key"] = self.api_key
        return API + "?" + urllib.parse.urlencode(params, safe=":,*|")

    def page(self, start: date, end: date, number: int) -> dict[str, Any]:
        page = get_page(self.url(start, end, number), self.ctx)
        with self.lock:
            self.requests += 1
            self.cost += float((page.get("meta") or {}).get("cost_usd") or 0)
        return page

    def window(self, start: date, end: date, quota: int) -> int:
        """Fetch up to ``quota`` works published between two dates, halving the window when it cannot fit
        in one query. Returns how many works the window's file holds (0 after a stop)."""
        name = self.out / f"works-{start:%Y%m%d}-{end:%Y%m%d}.jsonl.gz"
        if name.exists():
            with gzip.open(name, "rt", encoding="utf-8") as f:
                return sum(1 for _ in f)
        if self.stop.is_set():
            return 0
        try:
            page = self.page(start, end, 1)
            count = int(page["meta"]["count"])
            want = min(quota, count)
            if want > MAX_PLAIN and start < end:
                middle = start + (end - start) // 2
                half = -(-quota // 2)
                return self.window(start, middle, half) + self.window(middle + timedelta(days=1), end, half)
            want = min(want, MAX_PLAIN)
            works: list[dict[str, Any]] = []
            number = 1
            while True:
                results = page.get("results") or []
                works += [w for w in (normalize_work(r) for r in results) if w is not None]
                if len(results) < PAGE or len(works) >= want:
                    break
                number += 1
                page = self.page(start, end, number)
        except BudgetStop as e:
            print(f"{start}..{end}: stopped, {e}", file=sys.stderr)
            self.stop.set()
            return 0
        works = works[:want]
        tmp = name.with_suffix(".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
            for w in works:
                f.write(json.dumps(w, ensure_ascii=False, separators=(",", ":")) + "\n")
        tmp.replace(name)
        print(f"{start}..{end}: {len(works):,} of {count:,}", file=sys.stderr)
        return len(works)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--years", default="2018-2024", help="first-last publication year")
    parser.add_argument("--field", default="17", help="OpenAlex field id (17 = Computer Science)")
    parser.add_argument("--max-works", type=int, required=True, help="total, shared out across the months")
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args(argv)
    lo, _, hi = args.years.partition("-")
    windows = month_windows(int(lo), int(hi or lo))
    quota = -(-args.max_works // len(windows))
    args.out.mkdir(parents=True, exist_ok=True)
    fetcher = Fetcher(args.out, args.field, os.environ.get("OPENALEX_API_KEY") or None)
    with ThreadPoolExecutor(max_workers=args.threads) as pool:
        counts = list(pool.map(lambda w: fetcher.window(w[0], w[1], quota), windows))
    manifest = {
        "source": "OpenAlex works API",
        "license": "CC0 1.0",
        "endpoint": API,
        "filter": f"primary_topic.field.id:{args.field},has_abstract:true,type:article,language:en,"
        "is_retracted:false, one window per month (halved while over 10,000 works)",
        "years": [int(lo), int(hi or lo)],
        "retrieved_at": datetime.now(UTC).strftime("%Y-%m-%d"),
        "works": sum(counts),
        "requests_this_run": fetcher.requests,
        "cost_usd_this_run": round(fetcher.cost, 6),
        "api_key_used": bool(fetcher.api_key),
        "complete": not fetcher.stop.is_set(),
    }
    (args.out / "fetch-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest))
    return 2 if fetcher.stop.is_set() else 0


if __name__ == "__main__":
    sys.exit(main())
