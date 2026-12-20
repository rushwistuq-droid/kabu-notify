"""96ut.com から 3 ページを取る（1日1回・ページの間は数秒あける）."""
from __future__ import annotations

import time
import urllib.request
from datetime import date

BASE = "https://96ut.com/ipo/"
UA = "Mozilla/5.0 (compatible; personal-ipo-watch/1.0)"


def get(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_all(today: date, pause: float = 2.0) -> dict[str, list[str]]:
    """一覧・スケジュール・引受証券会社。12月は翌年のスケジュールも読む（1月上場のBBが12月にある）."""
    pages: dict[str, list[str]] = {"index": [], "schedule": [], "hikiuke": []}
    urls = [("index", BASE + "index.php"), ("schedule", BASE + "schedule.php"), ("hikiuke", BASE + "hikiuke.php")]
    if today.month == 12:
        urls.append(("schedule", f"{BASE}schedule.php?year={today.year + 1}"))
    for i, (kind, url) in enumerate(urls):
        if i:
            time.sleep(pause)
        pages[kind].append(get(url))
    return pages
