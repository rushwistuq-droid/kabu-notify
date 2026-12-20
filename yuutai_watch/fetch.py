"""96ut.com（日程・優待リスト・銘柄ページ）と Yahoo Finance（配当）を読む."""
from __future__ import annotations

import json
import time
import urllib.parse

from ipo_watch.fetch import get

BASE = "https://96ut.com/yuutai/"
PAUSE = 2.0


def calendar(year: int) -> str:
    return get(f"{BASE}calendar.php?year={year}")


def candidates(term: str, gyaku_days: int) -> str:
    """SBI・楽天で一般信用の売りを扱う優待銘柄（制度信用銘柄も含む）."""
    q = urllib.parse.urlencode({
        "term": term, "days": gyaku_days, "rakuten": "on", "sbi": "on", "key_y": "y",
    })
    return get(f"{BASE}list.php?{q}")


def stock(code: str) -> str:
    return get(f"https://96ut.com/stock/yutai.php?code={code}")


def dividends(code: str) -> dict:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.T?range=2y&interval=1d&events=div"
    return json.loads(get(url))


def pause() -> None:
    time.sleep(PAUSE)
