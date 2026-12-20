"""通知（GitHub Issue）の本文を作る."""
from __future__ import annotations

from datetime import date

from .parse import Ipo
from .plan import Action

TITLES = {
    "bb_last": "⏰ 今日が抽選申込（BB）の締切（締切の時刻は証券会社ごとに違う。午前で終わるところもある）",
    "bb_eve": "🔔 明日が抽選申込（BB）の締切",
    "purchase_last": "⏰ 今日が購入申込の締切（当選した場合）",
    "bb_start": "📝 今日から抽選申込（BB）開始",
    "lottery": "🎲 抽選結果を確認",
    "listing_eve": "📈 明日上場（初値で売るなら今日中に成行の売り注文）",
    "new": "🆕 新しく決まったIPO",
}
ORDER = ["bb_last", "purchase_last", "bb_eve", "bb_start", "lottery", "listing_eve", "new"]
WD = "月火水木金土日"


def _d(d: date | None) -> str:
    return f"{d.month}/{d.day}({WD[d.weekday()]})" if d else "—"


def _yen(v: float | None) -> str:
    return "—" if v is None else f"{v:+,.0f}円"


def _price(i: Ipo) -> str:
    if i.offer_price:
        return f"公募 {i.offer_price:,.0f}"
    if i.range_low and i.range_high:
        return f"仮条件 {i.range_low:,.0f}-{i.range_high:,.0f}"
    if i.assumed_price:
        return f"想定 {i.assumed_price:,.0f}"
    return "—"


def render_actions(actions: list[Action]) -> str:
    """今日やることだけ（通知のコメント用）。何も無ければ空文字."""
    if not actions:
        return ""
    lines: list[str] = []
    for kind in ORDER:
        group = [a for a in actions if a.kind == kind]
        if not group:
            continue
        lines += [f"### {TITLES[kind]}", ""]
        for a in group:
            i = a.ipo
            mark = "✅ 申込" if a.recommend else "－ 見送り候補"
            if kind in ("lottery", "purchase_last", "listing_eve"):
                # ポイント目当てに申し込んだだけの IPO は、当選しても買うかどうかを考える
                mark = "" if a.recommend else "⚠ 評価が低い（当選しても購入するか要判断）"
            lines.append(
                f"- **{i.name}**（{i.code} {i.market}）{mark} — {a.reason} / {_price(i)} / "
                f"予想損益 {_yen(i.expected_profit_yen)}（100株）"
            )
            if a.brokers:
                lines.append(f"  - 証券会社: {', '.join(_broker_label(i, b) for b in a.brokers)}")
            if kind == "new":
                lines.append(f"  - BB {_d(i.bb_start)}〜{_d(i.bb_end)} / 上場 {_d(i.listing_date)}")
        lines.append("")
    return "\n".join(lines)


def _broker_label(i: Ipo, b: str) -> str:
    role = i.brokers.get(b, "")
    return f"**{b}（主幹事）**" if role == "主幹事" else (f"{b}（委託）" if role == "委託" else b)


def render_board(ipos: list[Ipo], today: date, my_brokers: list[str], recommend_fn) -> str:
    """今後の予定の一覧（Issue 本文として毎日上書きする）."""
    lines = [
        f"_最終更新: {today.isoformat()}（毎朝自動更新・出典: 96ut.com）_",
        "",
        "| 上場 | 銘柄 | 評価 | 価格 | 初値予想 | 予想損益(100株) | BB期間 | 購入締切 | 主幹事 | 自分の証券会社 | 判断 |",
        "|---|---|---|---|--:|--:|---|---|---|---|---|",
    ]
    for i in ipos:
        mine = [b for b in i.brokers if not my_brokers or b in my_brokers]
        rec, why = recommend_fn(i)
        lines.append(
            f"| {_d(i.listing_date)} | {i.name}（{i.code}） | {i.rating}({i.score if i.score is not None else '-'}) | "
            f"{_price(i)} | {f'{i.forecast:,.0f}' if i.forecast else '—'} | {_yen(i.expected_profit_yen)} | "
            f"{_d(i.bb_start)}〜{_d(i.bb_end)} | {_d(i.purchase_end)} | {i.lead or '—'} | "
            f"{', '.join(mine) or '—'} | {'✅ 申込' if rec else '－'} |"
        )
    lines += [
        "",
        "- 判断の基準と口座を持っている証券会社は `ipo_watch/config.toml` で変えられる。",
        "- 評価・初値予想は 96ut.com の掲載値。予想は外れることがあり、公募割れもある。",
        "- 通知は「申込」と判断したIPO（と、毎回申し込む証券会社の分）だけ。BB開始・締切前日・締切・抽選結果・購入締切・上場前日に届く。",
        "- 申込・購入・売却の操作は自分で行う（このツールは証券会社にログインしない）。",
    ]
    return "\n".join(lines) + "\n"
