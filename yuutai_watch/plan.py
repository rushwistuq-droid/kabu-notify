"""今日やること（売建開始日・権利付最終日・現渡し）と、クロス候補の選び方."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from yuutai_watch.parse import Candidate, RecordDate, StockInfo

MARGIN = 0.30  # 信用取引の委託保証金率（最低30万円）
TAX = 0.20315  # 配当の源泉税。売り側は配当相当額を全額払い、買い側は税引き後を受け取る


# 優待の種類。自社券・割引券・食事券など、使い道が限られるものは「対象外」
KINDS = [
    ("金券", re.compile(r"QUO|クオ|ギフトカード|商品券|図書カード|おこめ券|おこめギフト|お米券|デジタルギフト|"
                       r"電子マネー|Amazon|アマゾン|えらべるPay|PayPay|ギフトコード|現金|Vポイント|楽天ポイント|dポイント|Ponta")),
    ("選べる", re.compile(r"カタログ|選べる|えらべる|選択|プレミアム優待倶楽部|premium-yutaiclub")),
    ("食品・製品", re.compile(r"お米|ブランド米|ミネラルウォーター|自社製品|自社商品|商品詰|製品詰|食品|飲料|特産品|"
                          r"自社グループ商品|自社グループ製品|詰め合わせ|詰合せ")),
]


def perk_kind(text: str) -> str:
    for name, rx in KINDS:
        if rx.search(text or ""):
            return name
    return "対象外"


@dataclass
class Settings:
    brokers: list[str] = field(default_factory=lambda: ["SBI", "楽天"])
    min_yield_pct: float = 0.3     # 96ut の優待利回り（年間）がこれ以上。最終判断は手取り目安で
    max_need_yen: float = 0        # 必要資金の上限（0 = 上限なし）
    min_net_yen: float = 500       # 優待価値 − 貸株料 − 配当の税差 の目安がこれ以上
    lending_rate: float = 0.039    # 一般信用(短期)の貸株料・年率の目安（証券会社の最新値で要確認）
    lead_days: int = 3             # 売建開始日の何日前に予告するか
    kinds: list[str] = field(default_factory=lambda: ["金券", "選べる", "食品・製品"])  # 受け取る優待の種類
    food_markets: list[str] = field(default_factory=lambda: ["東P"])  # 「食品・製品」はこの市場の会社だけ（大手の目安）
    show_other_kinds: bool = True  # 種類が合わなくても、手取り目安を満たせば「その他」として中身を見せる
    allow_codes: list[str] = field(default_factory=list)  # 種類に関係なく候補にする銘柄
    deny_codes: list[str] = field(default_factory=list)   # 候補にしない銘柄

    def accepts(self, kind: str, market: str, code: str) -> bool:
        if code in self.deny_codes:
            return False
        if code in self.allow_codes:
            return True
        if kind not in self.kinds:
            return False
        return kind != "食品・製品" or not self.food_markets or market in self.food_markets


@dataclass
class Pick:
    c: Candidate
    info: StockInfo | None
    perk_text: str          # その権利日に単元株でもらえるもの（銘柄ページから。読めなければ空）
    holding_required: bool  # 継続保有の条件なしでは何ももらえない
    value_yen: float | None  # 1回分の優待価値（96ut の年間の価値 ÷ 年の回数）
    dividend: float | None  # 前年同じ権利日の1株配当（不明なら None）
    lending_yen: float      # 権利付最終日に建てた場合の貸株料の目安
    lending_early_yen: float  # 売建開始日に建てた場合の貸株料の目安（在庫が早く無くなる銘柄向け）
    tax_yen: float          # 配当にかかる税の差（配当 × 株数 × 20.315%）
    best: "Tier | None" = None  # 単元より多い株数で、手取り目安が単元より大きくなる最良の段階
    kind: str = ""              # 金券 / 選べる / 食品・製品 / 対象外（単元でもらえるものから判定）
    excluded: str = ""          # 候補から外す理由（空なら候補）
    shares: int = 100           # クロスする株数（優待がもらえる最低株数）
    preferred: bool = True      # 受け取りたい種類（金券・選べる・食品・製品）か

    @property
    def capital_yen(self) -> float | None:
        """最低限の必要資金: 現物の買付代金 ＋ 信用売りの保証金（売建代金の30%）。口座の保証金は最低30万円."""
        amount = self.amount_yen
        return None if amount is None else amount * (1 + MARGIN)

    @property
    def amount_yen(self) -> float | None:
        """買付代金（現在値 × 株数。現在値がなければ 96ut の必要資金）."""
        if self.c.price:
            return self.c.price * self.shares
        return self.c.need_yen

    @property
    def cost_yen(self) -> float:
        return self.lending_yen + self.tax_yen

    @property
    def cost_early_yen(self) -> float:
        return self.lending_early_yen + self.tax_yen

    @property
    def net_yen(self) -> float | None:
        return None if self.value_yen is None else self.value_yen - self.cost_yen


@dataclass
class Tier:
    shares: int
    text: str
    value_yen: float
    cost_yen: float
    capital_yen: float

    @property
    def net_yen(self) -> float:
        return self.value_yen - self.cost_yen


def _available(c: Candidate, brokers: list[str]) -> bool:
    return ("SBI" in brokers and c.sbi_ok) or ("楽天" in brokers and c.rakuten_ok)


def prefilter(cands: list[Candidate], s: Settings) -> list[Candidate]:
    """在庫があり、利回り・資金の条件を満たすもの（銘柄ページを読む前の絞り込み）."""
    out = []
    for c in cands:
        if not _available(c, s.brokers):
            continue
        if c.code in s.deny_codes:
            continue
        if not s.show_other_kinds and not s.accepts(perk_kind(c.perk), c.market, c.code):
            continue
        if c.yield_pct is not None and c.yield_pct < s.min_yield_pct:
            continue  # 利回り不明（96ut が換算していない）は銘柄ページの金額で判断する
        if s.max_need_yen and c.need_yen and c.need_yen > s.max_need_yen:
            continue
        out.append(c)
    return out


def make_pick(c: Candidate, rd: RecordDate, s: Settings, info: StockInfo | None, dividend: float | None) -> Pick:
    month = rd.record.month
    shares = max(c.unit, (info.min_shares(month) if info else None) or c.est_shares)
    amount = (c.price * shares) if c.price else (c.need_yen or 0)
    rate = amount * s.lending_rate / 365
    rak_ok = c.rakuten_ok and (_num_or_none(c.rakuten) is None or _num_or_none(c.rakuten) >= shares)
    starts = [d for d, ok in ((rd.sbi_start, c.sbi_ok and "SBI" in s.brokers),
                              (rd.rakuten_start, rak_ok and "楽天" in s.brokers)) if d and ok]
    early_days = (rd.last_day - min(starts)).days + rd.gyaku_days if starts else rd.gyaku_days
    perk, held = info.perk_for(month, shares) if info else ("", False)
    kind = perk_kind(f"{perk or c.perk} {c.ir_url}")  # URL: プレミアム優待倶楽部のポイント優待
    # 1回分の価値: 銘柄ページの額面（「3,000円分」「5,000円相当」）と、96ut の年間の換算 ÷ 年の回数。
    # 両方あれば小さい方（どちらも読み違えることがあるので控えめに）
    face = info.face_value(month, shares) if info and perk and not held and not perk.startswith("⚠") else None
    est = None if c.perk_value_yen is None else c.perk_value_yen / (info.times if info and info.times else 1)
    if face is None and re.search(r"割引|[%％]|OFF", perk):
        est = None  # 割引券だけの優待は 96ut の換算が当てにならない（使う額しだい）
    vals = [v for v in (face, est) if v]
    value = min(vals) if vals else None
    if perk.startswith("⚠保有期間"):
        value = None  # 96ut の換算は長期保有の分を含むことがあるので、手取りは出さない
    preferred = s.accepts(kind, c.market, c.code)
    if held:
        excluded = "継続保有の条件"
    elif not preferred and not s.show_other_kinds:
        excluded = f"{shares}株でもらえるのは{kind}の優待"
    else:
        excluded = ""
    lending = round(rate * max(rd.gyaku_days, 1))
    tax = round((dividend or 0) * shares * TAX)
    best = None
    base_yen = face
    if info and value is not None and base_yen:
        base_net = value - lending - tax
        per_share = amount / shares
        for n, text in info.tiers_for(month):
            ty = info.face_value(month, n)
            if n <= shares or not ty:
                continue
            k = n / shares
            t = Tier(n, text, round(value * ty / base_yen), round((lending + tax) * k), per_share * n * (1 + MARGIN))
            if t.net_yen > base_net and (best is None or t.net_yen > best.net_yen):
                best = t
    return Pick(
        c=c, info=info, perk_text=perk, holding_required=held, best=best, kind=kind, excluded=excluded,
        shares=shares, preferred=preferred,
        value_yen=None if value is None else round(value),
        dividend=dividend,
        lending_yen=lending,
        lending_early_yen=round(rate * max(early_days, 1)),
        tax_yen=tax,
    )


def _num_or_none(text: str | None) -> float | None:
    import re as _re
    m = _re.search(r"[\d,]+", text or "")
    return float(m.group().replace(",", "")) if m else None


def rank(picks: list[Pick], s: Settings) -> tuple[list[Pick], list[Pick]]:
    """(候補, 継続保有条件・種類などで外したもの)。候補は手取り目安の大きい順."""
    ok, held = [], []
    for p in picks:
        if p.excluded:
            held.append(p)
        elif p.net_yen is None or p.net_yen >= s.min_net_yen:
            ok.append(p)
    ok.sort(key=lambda p: -(p.net_yen or 0))
    return ok, held


def _prev_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _next_weekday(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


@dataclass
class Event:
    kind: str  # preview / sbi_open / rakuten_open / last_eve / last_day / close
    rd: RecordDate


def events_for(rds: list[RecordDate], today: date, s: Settings) -> list[Event]:
    out = []
    for rd in rds:
        if rd.count == 0:
            continue
        first = min(d for d in (rd.sbi_start, rd.rakuten_start) if d) if (rd.sbi_start or rd.rakuten_start) else None
        if first and today == first - timedelta(days=s.lead_days):
            out.append(Event("preview", rd))
        if "SBI" in s.brokers and rd.sbi_start == today:
            out.append(Event("sbi_open", rd))
        if "楽天" in s.brokers and rd.rakuten_start == today:
            out.append(Event("rakuten_open", rd))
        if today == _prev_weekday(rd.last_day):
            out.append(Event("last_eve", rd))
        if today == rd.last_day:
            out.append(Event("last_day", rd))
        if today == _next_weekday(rd.last_day):
            out.append(Event("close", rd))
    return out


def active(rds: list[RecordDate], today: date, s: Settings) -> list[RecordDate]:
    """候補を読む必要がある権利日（予告日〜権利付最終日の翌営業日）."""
    out = []
    for rd in rds:
        starts = [d for d in (rd.sbi_start, rd.rakuten_start) if d]
        begin = (min(starts) if starts else rd.last_day) - timedelta(days=s.lead_days)
        if rd.count and begin <= today <= _next_weekday(rd.last_day):
            out.append(rd)
    return out


def upcoming(rds: list[RecordDate], today: date, n: int = 8) -> list[RecordDate]:
    return [rd for rd in sorted(rds, key=lambda r: r.record) if rd.last_day >= today and rd.count][:n]
