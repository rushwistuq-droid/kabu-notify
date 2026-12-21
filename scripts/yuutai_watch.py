#!/usr/bin/env python3
"""株主優待クロスの日程と候補を通知する（毎朝 GitHub Actions で実行）.

- 96ut.com の日程カレンダーから、権利日ごとの SBI・楽天の売建開始日と権利付最終日を読む
- 売建期間中の権利日は、優待リスト（在庫・利回り・信用規制）と銘柄ページ（継続保有条件）、
  Yahoo Finance の配当を読んで、手取り目安の大きい順に候補を並べる
- GitHub Issue「優待クロス カレンダー（自動更新）」の本文を上書きし、
  今日やること（売建開始・権利付最終日の前日と当日・現渡し）があればコメントで知らせる

手元で試す:  python scripts/yuutai_watch.py --dry-run
日付を指定:  python scripts/yuutai_watch.py --dry-run --today 2026-12-28
保存したHTMLで: python scripts/yuutai_watch.py --dry-run --from-dir DIR
   (DIR に calendar_<年>.html, list_<権利日 YYYY-MM-DD>.html, stock_<コード>.html, div_<コード>.json)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from yuutai_watch.parse import (  # noqa: E402
    StockInfo, dividends_for, last_year_dividend, parse_calendar, parse_list, parse_stock,
)
from yuutai_watch.plan import Settings, active, events_for, make_pick, prefilter, rank, upcoming  # noqa: E402
from yuutai_watch.render import render_board, render_events  # noqa: E402

CONFIG = ROOT / "yuutai_watch" / "config.toml"
STATE = ROOT / "yuutai_watch" / "state.json"
LABEL, TITLE = "yuutai-watch", "優待クロス カレンダー（自動更新）"
STOCK_TTL_DAYS = 60   # 継続保有条件はめったに変わらないので、60日は読み直さない
MAX_STOCK_FETCH = 120  # 1回に読む銘柄ページの上限（残りは翌日。3月は候補が多い）


def load_settings() -> tuple[Settings, str]:
    cfg = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    keys = ("brokers", "min_yield_pct", "max_need_yen", "min_net_yen", "lending_rate", "lead_days",
            "kinds", "food_markets", "show_other_kinds", "allow_codes", "deny_codes")
    s = Settings(**{k: cfg[k] for k in keys if k in cfg})
    return s, str(cfg.get("mention", "")).strip()


class Source:
    """ネット（96ut.com・Yahoo Finance）か、保存したファイルから読む."""

    def __init__(self, from_dir: str | None):
        self.dir = Path(from_dir) if from_dir else None
        self.calls = 0

    def _net(self, fn, *a):
        from yuutai_watch import fetch
        if self.calls:
            fetch.pause()
        self.calls += 1
        return getattr(fetch, fn)(*a)

    def _file(self, name: str) -> str | None:
        p = self.dir / name
        return p.read_text(encoding="utf-8") if p.exists() else None

    def calendar(self, year: int) -> str | None:
        if self.dir:
            return self._file(f"calendar_{year}.html")
        try:
            return self._net("calendar", year)
        except Exception as e:  # 翌年分がまだ無いなど
            print(f"[yuutai] calendar {year}: {e}", file=sys.stderr)
            return None

    def candidates(self, rd) -> str | None:
        if self.dir:
            return self._file(f"list_{rd.record.isoformat()}.html")
        return self._net("candidates", rd.term, rd.gyaku_days)

    def stock(self, code: str) -> str | None:
        if self.dir:
            return self._file(f"stock_{code}.html")
        return self._net("stock", code)

    def dividends(self, code: str) -> dict | None:
        if self.dir:
            t = self._file(f"div_{code}.json")
            return json.loads(t) if t else None
        try:
            return self._net("dividends", code)
        except Exception as e:
            print(f"[yuutai] dividends {code}: {e}", file=sys.stderr)
            return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="GitHub に書かず、標準出力に出す")
    ap.add_argument("--today", help="YYYY-MM-DD（省略時は日本時間の今日）")
    ap.add_argument("--skip-if-done", action="store_true",
                    help="今日すでに通知済み（state.json の updated が今日）なら何もしない（予備の定期実行用）")
    ap.add_argument("--from-dir", help="保存した HTML/JSON を読む（ネットに出ない）")
    args = ap.parse_args()
    if args.skip_if_done and not args.dry_run and STATE.exists():
        _today = date.fromisoformat(args.today) if args.today else datetime.now(ZoneInfo("Asia/Tokyo")).date()
        if json.loads(STATE.read_text(encoding="utf-8")).get("updated") == _today.isoformat():
            print("[yuutai] 今日はもう実行済みなので何もしない")
            return 0

    today = date.fromisoformat(args.today) if args.today else datetime.now(ZoneInfo("Asia/Tokyo")).date()
    s, mention = load_settings()
    src = Source(args.from_dir)
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    stock_cache: dict[str, dict] = state.get("stock", {})

    rds = []
    years = [today.year] + ([today.year + 1] if today.month >= 11 else [])
    for y in years:
        html = src.calendar(y)
        if html:
            rds += parse_calendar(html, y)
    if not rds:
        print("[yuutai] 日程を1件も読めなかった（サイトの作りが変わった可能性）", file=sys.stderr)
        return 1

    picks = {}
    fetched_stock = 0
    for rd in active(rds, today, s):
        html = src.candidates(rd)
        if not html:
            continue
        cands = prefilter(parse_list(html), s)
        built = []
        for c in cands:
            cached = stock_cache.get(c.code)
            fresh = (cached and "boxes" in cached
                     and date.fromisoformat(cached["fetched"]) > today - timedelta(days=STOCK_TTL_DAYS))
            if not fresh and fetched_stock < MAX_STOCK_FETCH:
                page = src.stock(c.code)
                fetched_stock += 1
                if page:
                    cached = {"fetched": today.isoformat(), **parse_stock(page).to_dict()}
                    stock_cache[c.code] = cached
            info = StockInfo.from_dict(cached) if cached and "boxes" in cached else None
            dj = src.dividends(c.code)
            div = last_year_dividend(dividends_for(dj), rd.record) if dj else None
            built.append(make_pick(c, rd, s, info, div))
        picks[rd.record] = rank(built, s)

    # 候補が1件もない権利日は、やることがないので知らせない
    events = [e for e in events_for(rds, today, s) if picks.get(e.rd.record, ([], []))[0]]
    note = render_events(events, picks)
    board = render_board(upcoming(rds, today), today, picks)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write((f"## 優待クロス: 今日やること\n\n{note}\n" if note else "") + "## 優待クロス: 予定\n\n" + board)

    if args.dry_run:
        print(f"# 今日やること（{today}）\n")
        print(note or "（なし）\n")
        print("# 予定と候補\n")
        print(board)
        return 0

    from ipo_watch.github import comment, ensure_issue
    repo = os.environ["GITHUB_REPOSITORY"]
    num = ensure_issue(repo, board, LABEL, TITLE)
    if note:
        head = f"@{mention} " if mention else ""
        comment(repo, num, f"{head}**{today.month}/{today.day} の優待クロスのやること**\n\n{note}")
    STATE.write_text(json.dumps({"stock": stock_cache, "updated": today.isoformat()},
                                ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"[yuutai] issue #{num} updated, events={len(events)}, record_dates={len(picks)}, requests={src.calls}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
