"""通知コメントと Issue 本文（Markdown）を作る."""
from __future__ import annotations

from datetime import date

from yuutai_watch.parse import RecordDate
from yuutai_watch.plan import Event, Pick

WD = "月火水木金土日"
TITLES = {
    "last_day": "🔴 今日が権利付最終日（寄付前に「現物買い」と「一般信用売り」を同じ株数で成行注文）",
    "last_eve": "🟠 明日が権利付最終日",
    "sbi_open": "🟢 SBI 一般信用(短期)の売建が今日から可能",
    "rakuten_open": "🟢 楽天 一般信用(短期)の売建が今日から可能",
    "preview": "🔵 まもなく売建開始",
    "close": "⚪ 権利を取ったら現渡しで決済（売りと買いを相殺。手数料なし）",
}
ORDER = list(TITLES)


def d(x: date | None) -> str:
    return f"{x.month}/{x.day}({WD[x.weekday()]})" if x else "-"


def yen(v: float | None) -> str:
    return "-" if v is None else f"{v:,.0f}"


def rd_line(rd: RecordDate) -> str:
    return (f"権利日 {d(rd.record)}・権利付最終日 **{d(rd.last_day)}**・SBI開始 {d(rd.sbi_start)}・"
            f"楽天開始 {d(rd.rakuten_start)}・貸株料の日数 {rd.gyaku_days}日")


def picks_table(picks: list[Pick], limit: int = 20) -> str:
    if not picks:
        return "（条件に合う在庫ありの候補なし）\n"
    lines = [
        "| コード | 銘柄 | もらえる優待（最低株数・1回分） | 最低限の必要資金 | 優待価値 | 最低限の費用 | 手取り目安 | 株数を増やすと | SBI | 楽天 | 注意 |",
        "|---|---|---|--:|--:|---|--:|---|---|---|---|",
    ]
    for p in picks[:limit]:
        c = p.c
        notes = []
        if c.regulation:
            notes.append(c.regulation)
        if p.value_yen is None and p.perk_text.startswith("⚠"):
            notes.append("手取りは保有期間の条件を確認して自分で判断")
        elif p.info is None or not p.info.times:
            notes.append("年の回数不明（価値は年間分のまま）")
        if p.dividend is None:
            notes.append("配当不明（税差0で計算）")
        if p.info and p.info.long_term:
            notes.append(f"長期: {p.info.long_term}")
        times = f"・年{p.info.times}回" if p.info and p.info.times else ""
        links = " ".join(f"[{k}]({u})" for k, u in c.links.items())
        perk = p.perk_text or c.perk
        cost = (f"{yen(p.cost_yen)}円（貸株料{yen(p.lending_yen)}＋配当税{yen(p.tax_yen)}）"
                f"<br>開始日に建てると {yen(p.cost_early_yen)}円")
        capital = f"{yen(p.capital_yen)}<br><sub>買付{yen(p.amount_yen)}＋保証金30%</sub>"
        if p.best:
            b = p.best
            more = (f"{b.shares:,}株: {b.text}<br>価値{yen(b.value_yen)}・費用{yen(b.cost_yen)}・"
                    f"手取り**{yen(b.net_yen)}**・資金{yen(b.capital_yen)}")
        elif p.perk_text and p.value_yen is not None:
            more = "この株数が最も効率的（増やすと費用だけ増える）"
        else:
            more = "-"
        lines.append(
            f"| {c.code} | {c.name} {c.rating}<br>【{p.kind}】<br>{links} | "
            f"{perk}（{p.shares:,}株{times}） | {capital} | {yen(p.value_yen)} | {cost} | "
            f"**{yen(p.net_yen)}** | {more} | {c.sbi or '×'} | {c.rakuten or '×'} | {' / '.join(notes)} |"
        )
    if len(picks) > limit:
        lines.append(f"\nほか {len(picks) - limit} 銘柄")
    return "\n".join(lines) + "\n"


def split_tables(ok: list[Pick]) -> str:
    """受け取りたい種類の表と、それ以外（自社券・割引券など）の表."""
    pref = [p for p in ok if p.preferred]
    other = [p for p in ok if not p.preferred]
    out = picks_table(pref)
    if other:
        out += ("\n#### その他の種類（自社の優待券・割引券・食事券など。普段使う会社ならお得）\n\n"
                + picks_table(other))
    return out


def held_line(held: list[Pick]) -> str:
    if not held:
        return ""
    groups: dict[str, list[str]] = {}
    for p in held:
        extra = f"（{p.info.comment}）" if p.excluded == "継続保有の条件" and p.info and p.info.comment else ""
        groups.setdefault(p.excluded, []).append(f"{p.c.code} {p.c.name}{extra}")
    lines = [f"\n外した銘柄（{why}）: " + "、".join(items) for why, items in groups.items()]
    return "\n".join(lines) + "\n"


NOTES = (
    "\n<sub>優待価値は銘柄ページの額面（「3,000円分」「5,000円相当」）。書かれていなければ 96ut.com の年間の換算 ÷ 年の回数。"
    "最低限の必要資金 = 優待がもらえる最低株数の買付代金 ＋ 信用売りの保証金30%（口座の保証金は最低30万円）。最低限の費用 = 貸株料（権利付最終日に建てた場合。年率は config.toml）＋ 配当の税差（前年同期の配当 × 株数 × 20.315%、"
    "Yahoo Finance）。優待の詳しい中身は各銘柄の［公式］（会社の優待ページ）・［96ut］・［Yahoo］で確認できる。株数を増やすと費用は比例して増えるが、優待は段階的にしか増えない（増えない銘柄も多い）。売買手数料は SBI・楽天とも無料の前提。在庫は前日夜時点で、注文前に証券会社の画面で確認すること。</sub>\n"
)


def render_events(events: list[Event], picks: dict[date, tuple[list[Pick], list[Pick]]]) -> str:
    if not events:
        return ""
    out = []
    for e in sorted(events, key=lambda e: (ORDER.index(e.kind), e.rd.record)):
        out.append(f"### {TITLES[e.kind]}\n\n{rd_line(e.rd)}\n")
        ok, held = picks.get(e.rd.record, ([], []))
        if e.kind == "close":
            out.append("SBI・楽天とも「現渡し（品渡し）」で、売りと買いを同じ株数で相殺する。翌日以降に残すと貸株料が増える。\n")
            continue
        if e.kind == "sbi_open":
            ok = [p for p in ok if p.c.sbi_ok]
        if e.kind == "rakuten_open":
            ok = [p for p in ok if p.c.rakuten_ok]
        out.append(split_tables(ok) + held_line(held))
    return "\n".join(out) + NOTES


def render_board(rds: list[RecordDate], today: date, picks: dict[date, tuple[list[Pick], list[Pick]]]) -> str:
    lines = [
        f"更新: {d(today)}（毎朝5〜8時に自動更新。やることがある日はコメントで通知）\n",
        "## 今後の権利日\n",
        "| 権利日 | 優待銘柄数 | SBI 売建開始(15営業日) | 楽天 売建開始(14日) | 権利付最終日 | 貸株料の日数 |",
        "|---|--:|---|---|---|--:|",
    ]
    for rd in rds:
        lines.append(f"| {d(rd.record)} | {rd.count} | {d(rd.sbi_start)} | {d(rd.rakuten_start)} | {d(rd.last_day)} | {rd.gyaku_days} |")
    for rec, (ok, held) in sorted(picks.items()):
        lines.append(f"\n## {d(rec)} 権利のクロス候補（在庫あり）\n")
        lines.append(split_tables(ok) + held_line(held))
    if not picks:
        lines.append("\n（いま売建期間中の権利日はなし。開始の3日前から候補を表示）\n")
    return "\n".join(lines) + NOTES
