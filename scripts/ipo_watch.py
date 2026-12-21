#!/usr/bin/env python3
"""IPO の申込・購入・売却の予定を通知する（毎朝 GitHub Actions で実行）.

- 96ut.com の一覧・スケジュール・引受証券会社を読む
- GitHub Issue「IPO カレンダー（自動更新）」の本文を今後の予定表で上書きする
- 今日やること（BBの開始・締切、抽選結果、購入締切、上場前日）があればコメントで知らせる

手元で試す:  python scripts/ipo_watch.py --dry-run
日付を指定:  python scripts/ipo_watch.py --dry-run --today 2026-12-10
保存したHTMLで: python scripts/ipo_watch.py --dry-run --from-dir path/to/html  (index.html, schedule*.html, hikiuke.html)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ipo_watch.parse import merge, parse_index, parse_schedule, parse_underwriters, upcoming  # noqa: E402
from ipo_watch.plan import Settings, actions_for, recommend  # noqa: E402
from ipo_watch.render import render_actions, render_board  # noqa: E402

CONFIG = ROOT / "ipo_watch" / "config.toml"
STATE = ROOT / "ipo_watch" / "state.json"


def load_settings() -> tuple[Settings, str]:
    cfg = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    s = Settings(
        my_brokers=list(cfg.get("my_brokers", [])),
        min_score=int(cfg.get("min_score", 6)),
        min_gain_pct=float(cfg.get("min_gain_pct", 10.0)),
        always_apply_brokers=list(cfg.get("always_apply_brokers", [])),
    )
    return s, str(cfg.get("mention", "")).strip()


def load_pages(args, today: date) -> dict[str, list[str]]:
    if args.from_dir:
        d = Path(args.from_dir)
        read = lambda p: p.read_text(encoding="utf-8")  # noqa: E731
        return {
            "index": [read(d / "index.html")],
            "schedule": [read(p) for p in sorted(d.glob("schedule*.html"))],
            "hikiuke": [read(d / "hikiuke.html")],
        }
    from ipo_watch.fetch import fetch_all
    return fetch_all(today)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="GitHub に書かず、標準出力に出す")
    ap.add_argument("--today", help="YYYY-MM-DD（省略時は日本時間の今日）")
    ap.add_argument("--skip-if-done", action="store_true",
                    help="今日すでに通知済み（state.json の updated が今日）なら何もしない（予備の定期実行用）")
    ap.add_argument("--from-dir", help="保存した HTML を読む（ネットに出ない）")
    args = ap.parse_args()
    if args.skip_if_done and not args.dry_run and STATE.exists():
        _today = date.fromisoformat(args.today) if args.today else datetime.now(ZoneInfo("Asia/Tokyo")).date()
        if json.loads(STATE.read_text(encoding="utf-8")).get("updated") == _today.isoformat():
            print("[ipo] 今日はもう実行済みなので何もしない")
            return 0

    today = date.fromisoformat(args.today) if args.today else datetime.now(ZoneInfo("Asia/Tokyo")).date()
    settings, mention = load_settings()
    pages = load_pages(args, today)

    index = {}
    for h in pages["index"]:
        index.update(parse_index(h, today))
    schedule = {}
    for h in pages["schedule"]:
        schedule.update(parse_schedule(h, today))
    under = {}
    for h in pages["hikiuke"]:
        under.update(parse_underwriters(h))
    if not index and not schedule:
        print("[ipo] ページから IPO を1件も読めなかった（サイトの作りが変わった可能性）", file=sys.stderr)
        return 1

    ipos = upcoming(merge(index, schedule, under), today)

    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else None
    seen = set(state["seen"]) if state else set()
    # 初回は全部を既知として扱う（過去の分で「新規」通知を連発しない）
    new_ids = {i.article_id for i in ipos} - seen if state is not None else set()

    acts = actions_for(ipos, today, settings, new_ids)
    board = render_board(ipos, today, settings.my_brokers, lambda i: recommend(i, settings))
    note = render_actions(acts)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        Path(summary).write_text((f"## 今日やること\n\n{note}\n" if note else "") + "## 今後の予定\n\n" + board, encoding="utf-8")

    if args.dry_run:
        print(f"# 今日やること（{today}）\n")
        print(note or "（なし）\n")
        print("# 今後の予定\n")
        print(board)
        return 0

    from ipo_watch.github import comment, ensure_issue
    repo = os.environ["GITHUB_REPOSITORY"]
    num = ensure_issue(repo, board)
    if note:
        head = f"@{mention} " if mention else ""
        comment(repo, num, f"{head}**{today.month}/{today.day} の IPO のやること**\n\n{note}")
    STATE.write_text(
        json.dumps({"seen": sorted(seen | {i.article_id for i in ipos}), "updated": today.isoformat()},
                   ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    print(f"[ipo] issue #{num} updated, actions={len(acts)}, upcoming={len(ipos)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
