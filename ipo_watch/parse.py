"""96ut.com の IPO ページ（一覧・スケジュール・引受証券会社）を読む.

3 つのページは同じ IPO を `kabu.96ut.com/article/ipo/<ID>/` へのリンクで指しているので、
その ID で突き合わせる。日付は年が書かれていない（例: "12/07 (月)"）ので、曜日と
基準日から年を決める。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from html.parser import HTMLParser

ARTICLE_RE = re.compile(r"/article/ipo/(\d+)/")
DATE_RE = re.compile(r"(\d{1,2})/(\d{1,2})\s*(?:\(([月火水木金土日])\))?")
RATING_RE = re.compile(r"([SABCD])\s*\((\d+)\)")
WEEKDAYS = "月火水木金土日"

# 引受証券会社ページの列見出し → 表示名
BROKER_COLUMNS = ["SBI", "松井", "楽天", "マネ", "野村", "大和", "日興", "みずほ", "三菱", "カブコム", "東海", "岡三"]
ROLE = {"◎": "主幹事", "○": "幹事", "△": "委託"}


@dataclass
class Cell:
    text: str
    hrefs: list[str]
    alts: list[str] = field(default_factory=list)  # 中の <img alt="...">（評価の星など）


class _TableParser(HTMLParser):
    """<tr> ごとにセル（文字と、中のリンク）を集める。入れ子の表は考えない."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[Cell]] = []
        self._row: list[Cell] | None = None
        self._cell: list[str] | None = None
        self._hrefs: list[str] = []
        self._alts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell, self._hrefs, self._alts = [], [], []
        elif tag == "br" and self._cell is not None:
            self._cell.append("\n")
        elif tag == "a" and self._cell is not None:
            href = dict(attrs).get("href")
            if href:
                self._hrefs.append(href)
        elif tag == "img" and self._cell is not None:
            alt = dict(attrs).get("alt")
            if alt:
                self._alts.append(alt)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._row is not None and self._cell is not None:
            text = "".join(self._cell)
            text = "\n".join(" ".join(line.split()) for line in text.split("\n")).strip()
            self._row.append(Cell(text, self._hrefs, self._alts))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _rows(html: str) -> list[list[Cell]]:
    p = _TableParser()
    p.feed(html)
    return p.rows


def _article_id(cells: list[Cell]) -> str | None:
    for c in cells:
        for h in c.hrefs:
            m = ARTICLE_RE.search(h)
            if m:
                return m.group(1)
    return None


def resolve_date(text: str, ref: date) -> date | None:
    """"12/07 (月)" を、曜日が合い基準日に最も近い年の日付にする."""
    m = DATE_RE.search(text or "")
    if not m:
        return None
    month, day, wd = int(m.group(1)), int(m.group(2)), m.group(3)
    best: date | None = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if wd and WEEKDAYS[d.weekday()] != wd:
            continue
        if best is None or abs((d - ref).days) < abs((best - ref).days):
            best = d
    return best


def _all_dates(text: str, ref: date) -> list[date]:
    out = []
    for part in DATE_RE.finditer(text or ""):
        d = resolve_date(part.group(0), ref)
        if d:
            out.append(d)
    return out


def _num(text: str) -> float | None:
    t = (text or "").replace(",", "").strip()
    try:
        return float(t)
    except ValueError:
        return None


@dataclass
class Ipo:
    article_id: str
    name: str
    code: str = ""
    market: str = ""
    listing_date: date | None = None
    assumed_price: float | None = None
    range_low: float | None = None
    range_high: float | None = None
    offer_price: float | None = None
    first_price: float | None = None
    forecast: float | None = None
    rating: str = ""
    score: int | None = None
    status: str = ""
    range_decided: date | None = None
    bb_start: date | None = None
    bb_end: date | None = None
    price_decided: date | None = None
    purchase_start: date | None = None
    purchase_end: date | None = None
    brokers: dict[str, str] = field(default_factory=dict)  # 証券会社 → 主幹事/幹事/委託

    @property
    def base_price(self) -> float | None:
        """利益の目安に使う買値: 公募価格が決まっていればそれ、なければ仮条件の上限・想定価格."""
        return self.offer_price or self.range_high or self.assumed_price

    @property
    def expected_gain_pct(self) -> float | None:
        if self.forecast is None or not self.base_price:
            return None
        return (self.forecast / self.base_price - 1) * 100

    @property
    def expected_profit_yen(self) -> float | None:
        """100株を買値で買い、初値予想で売ったときの損益（円）."""
        if self.forecast is None or not self.base_price:
            return None
        return (self.forecast - self.base_price) * 100

    @property
    def lead(self) -> str:
        return "・".join(b for b, r in self.brokers.items() if r == "主幹事")


def parse_index(html: str, ref: date) -> dict[str, Ipo]:
    """一覧: 上場日・コード・銘柄名・市場・想定価格・仮条件・評価・公募・初値・予想・状態."""
    out: dict[str, Ipo] = {}
    for cells in _rows(html):
        aid = _article_id(cells)
        if not aid or len(cells) < 12:
            continue
        rng = cells[5].text.replace(",", "").split("-")
        r = RATING_RE.search(cells[6].text)
        out[aid] = Ipo(
            article_id=aid,
            name=cells[2].text,
            code=cells[1].text,
            market=cells[3].text,
            listing_date=resolve_date(cells[0].text, ref),
            assumed_price=_num(cells[4].text),
            range_low=_num(rng[0]) if len(rng) == 2 else None,
            range_high=_num(rng[1]) if len(rng) == 2 else None,
            offer_price=_num(cells[7].text),
            first_price=_num(cells[8].text),
            forecast=_num(cells[9].text),
            rating=r.group(1) if r else "",
            score=int(r.group(2)) if r else None,
            status=cells[11].text,
        )
    return out


def parse_schedule(html: str, ref: date) -> dict[str, dict]:
    """スケジュール: 仮条件決定日・BB期間・公募価格決定日・購入申込期間."""
    out: dict[str, dict] = {}
    for cells in _rows(html):
        aid = _article_id(cells)
        if not aid or len(cells) < 8:
            continue
        listing = resolve_date(cells[0].text, ref) or ref
        bb = _all_dates(cells[4].text, listing)
        buy = _all_dates(cells[6].text, listing)
        out[aid] = {
            "name": cells[2].text,
            "code": cells[1].text,
            "listing_date": resolve_date(cells[0].text, ref),
            "range_decided": resolve_date(cells[3].text, listing),
            "bb_start": bb[0] if bb else None,
            "bb_end": bb[-1] if bb else None,
            "price_decided": resolve_date(cells[5].text, listing),
            "purchase_start": buy[0] if buy else None,
            "purchase_end": buy[-1] if buy else None,
            "status": cells[7].text,
        }
    return out


def parse_underwriters(html: str) -> dict[str, dict[str, str]]:
    """引受証券会社: 主要12社の列（◎主幹事 ○幹事 △委託）と「その他」の列."""
    out: dict[str, dict[str, str]] = {}
    for cells in _rows(html):
        aid = _article_id(cells)
        if not aid or len(cells) < 1 + len(BROKER_COLUMNS):
            continue
        brokers: dict[str, str] = {}
        for name, c in zip(BROKER_COLUMNS, cells[1:1 + len(BROKER_COLUMNS)]):
            mark = c.text.strip()[:1]
            if mark in ROLE:
                brokers[name] = ROLE[mark]
        if len(cells) > 1 + len(BROKER_COLUMNS):
            other = cells[1 + len(BROKER_COLUMNS)].text
            for m in re.finditer(r"([◎○△])\s*([^◎○△\n]+)", other):
                brokers[m.group(2).strip()] = ROLE[m.group(1)]
        out[aid] = brokers
    return out


def merge(index: dict[str, Ipo], schedule: dict[str, dict], underwriters: dict[str, dict[str, str]]) -> list[Ipo]:
    """一覧を軸に、スケジュールと引受証券会社を足す。一覧に無くスケジュールにだけある IPO も残す."""
    ipos = dict(index)
    for aid, s in schedule.items():
        ipo = ipos.get(aid) or Ipo(article_id=aid, name=s["name"], code=s["code"])
        for k in ("range_decided", "bb_start", "bb_end", "price_decided", "purchase_start", "purchase_end"):
            setattr(ipo, k, s[k])
        if ipo.listing_date is None:
            ipo.listing_date = s["listing_date"]
        if not ipo.status:
            ipo.status = s["status"]
        ipos[aid] = ipo
    for aid, b in underwriters.items():
        if aid in ipos:
            ipos[aid].brokers = b
    return sorted(ipos.values(), key=lambda x: (x.listing_date or date.max, x.article_id))


def upcoming(ipos: list[Ipo], today: date, days_back: int = 1) -> list[Ipo]:
    """まだ上場していない（または昨日上場した）IPO."""
    cutoff = today - timedelta(days=days_back)
    return [i for i in ipos if i.listing_date and i.listing_date >= cutoff]
