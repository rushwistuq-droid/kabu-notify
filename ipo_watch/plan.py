"""今日やること（IPO の申込・購入・売却）を日付から決める.

IPO の流れ（ふつうのネット証券）:
  1. BB期間（ブックビルディング＝抽選の申込）: 証券会社ごとに申し込む
  2. 公募価格決定日: その日か翌日に抽選結果が出る
  3. 購入申込期間: 当選したら購入の意思表示をする（しないと権利が無くなる証券会社がある）
  4. 上場日: 初値で売るなら、前日までに成行の売り注文を入れておく
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from .parse import Ipo


@dataclass
class Settings:
    my_brokers: list[str] = field(default_factory=list)  # 空なら全社
    min_score: int = 6                 # 評価の点数がこれ以上なら「申込」
    min_gain_pct: float = 10.0         # 初値予想が買値をこれ以上上回るなら「申込」
    always_apply_brokers: list[str] = field(default_factory=list)  # ポイント目的で全部申し込む証券会社


@dataclass
class Action:
    kind: str          # bb_start / bb_eve / bb_last / lottery / purchase_last / listing_eve / new
    ipo: Ipo
    brokers: list[str]
    recommend: bool
    reason: str


def recommend(ipo: Ipo, s: Settings) -> tuple[bool, str]:
    """申し込む価値があるか（評価の点数か、初値予想の上昇率で判断）."""
    reasons = []
    if ipo.score is not None and ipo.score >= s.min_score:
        reasons.append(f"評価 {ipo.rating}({ipo.score})")
    g = ipo.expected_gain_pct
    if g is not None and g >= s.min_gain_pct:
        reasons.append(f"初値予想 {g:+.0f}%")
    if reasons:
        return True, "・".join(reasons)
    parts = []
    if ipo.score is not None:
        parts.append(f"評価 {ipo.rating}({ipo.score})")
    if g is not None:
        parts.append(f"初値予想 {g:+.0f}%")
    return False, "・".join(parts) or "評価・予想なし"


def my_brokers_for(ipo: Ipo, s: Settings) -> list[str]:
    """この IPO を扱う証券会社のうち、自分が口座を持っているもの（主幹事を先頭に）."""
    names = [b for b in ipo.brokers if not s.my_brokers or b in s.my_brokers]
    return sorted(names, key=lambda b: (ipo.brokers[b] != "主幹事", ipo.brokers[b] == "委託"))


def actions_for(ipos: list[Ipo], today: date, s: Settings, new_ids: set[str] = frozenset()) -> list[Action]:
    out: list[Action] = []
    tomorrow = today + timedelta(days=1)
    for ipo in ipos:
        brokers = my_brokers_for(ipo, s)
        rec, why = recommend(ipo, s)
        apply_brokers = brokers if rec else [b for b in brokers if b in s.always_apply_brokers]

        def add(kind: str, bs: list[str], r: bool = rec) -> None:
            out.append(Action(kind, ipo, bs, r, why))

        if ipo.article_id in new_ids:
            add("new", brokers)
        if not apply_brokers:
            continue  # 申し込まない IPO は、この先の通知もしない(通知を増やしすぎない)
        if ipo.bb_start == today:
            add("bb_start", apply_brokers)
        if ipo.bb_end == tomorrow:
            add("bb_eve", apply_brokers)
        if ipo.bb_end == today:
            add("bb_last", apply_brokers)
        if ipo.price_decided in (today, today - timedelta(days=1)):
            add("lottery", apply_brokers)
        if ipo.purchase_end == today:
            add("purchase_last", apply_brokers)
        if ipo.listing_date == tomorrow:
            add("listing_eve", apply_brokers)
    return out
