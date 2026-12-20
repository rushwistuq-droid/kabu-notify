"""96ut.com の株主優待ページ（日程カレンダー・優待リスト・銘柄ページ）を読む.

- calendar.php: 権利日ごとの SBI(15営業日)・楽天(14日)の売建開始日、権利付最終日、逆日歩日数
- list.php:     権利日ごとの銘柄。必要資金・優待利回り・信用規制・各社の一般信用売建の在庫
- stock/yutai.php?code=XXXX: 継続保有（長期保有）条件
"""
from __future__ import annotations

import calendar as _cal
import re
import urllib.parse
from dataclasses import dataclass
from datetime import date

from ipo_watch.parse import _rows, resolve_date

CODE_RE = re.compile(r"^\d[0-9A-Z]{3}$")
NUM_RE = re.compile(r"-?[\d,]+(?:\.\d+)?")
SBI_RE = re.compile(r"SBI\((短期|無期限)・([^)]*)\)")
RAKUTEN_RE = re.compile(r"楽天\(([^)]*)\)")
RATING = {"5": "S", "4": "A", "3": "B", "2": "C", "1": "D"}


def _num(text: str | None) -> float | None:
    m = NUM_RE.search(text or "")
    return float(m.group().replace(",", "")) if m else None


@dataclass
class RecordDate:
    record: date            # 権利確定日
    count: int              # 優待銘柄数
    sbi_start: date | None  # SBI 一般信用(短期・15営業日) の新規売建ができる最初の日
    rakuten_start: date | None  # 楽天 一般信用(短期・14日) の新規売建ができる最初の日
    last_day: date          # 権利付最終日
    gyaku_days: int         # 逆日歩・貸株料がかかる日数（権利付最終日に建てた場合）
    term_label: str = ""    # ページのリンクにある list.php の term（例: 12月末）

    @property
    def term(self) -> str:
        """list.php の term パラメータ（例: 12月末, 3月20）."""
        if self.term_label:
            return self.term_label
        last = _cal.monthrange(self.record.year, self.record.month)[1]
        return f"{self.record.month}月末" if self.record.day == last else f"{self.record.month}月{self.record.day}"


def parse_calendar(html: str, year: int) -> list[RecordDate]:
    out = []
    for r in _rows(html):
        if len(r) != 6:
            continue
        rec = resolve_date(r[0].text, date(year, 6, 30))
        if not rec or rec.year != year:
            # 見出し行など。表の年はページの year で固定（1月権利の売建開始は前年12月）
            m = re.match(r"(\d{1,2})/(\d{1,2})", r[0].text)
            if not m:
                continue
            rec = date(year, int(m.group(1)), int(m.group(2)))
        last = resolve_date(r[4].text, rec)
        if not last:
            continue
        out.append(RecordDate(
            record=rec,
            count=int(_num(r[1].text) or 0),
            sbi_start=resolve_date(r[2].text, rec),
            rakuten_start=resolve_date(r[3].text, rec),
            last_day=last,
            gyaku_days=int(_num(r[5].text) or 1),
            term_label=next((urllib.parse.parse_qs(urllib.parse.urlsplit(h).query).get("term", [""])[0]
                             for h in r[0].hrefs if "term=" in h), ""),
        ))
    return out


@dataclass
class Candidate:
    code: str
    name: str
    perk: str               # 優待内容（例: QUOカード、自社製品）
    market: str
    taishaku: str           # 貸借 / 制度
    price: float | None
    unit: int
    need_yen: float | None  # 必要資金（単元 × 株価）
    yield_pct: float | None  # 96ut の優待利回り（優待価値 ÷ 必要資金）
    rating: str             # 96ut の優待評価 S〜D
    regulation: str         # 信用規制の注記（なければ空）
    sbi: str | None         # 例: "短期・◎余裕" / None=扱いなし
    rakuten: str | None     # 例: "19,900"（残り株数）/ None=扱いなし
    ir_url: str = ""        # 会社公式の株主優待ページ（96ut の一覧のリンク）

    @property
    def links(self) -> dict[str, str]:
        """優待の中身を確かめるページ."""
        out = {}
        if self.ir_url:
            out["公式"] = self.ir_url
        out["96ut"] = f"https://96ut.com/stock/yutai.php?code={self.code}"
        out["Yahoo"] = f"https://finance.yahoo.co.jp/quote/{self.code}.T/incentive"
        return out

    @property
    def sbi_ok(self) -> bool:
        return bool(self.sbi) and "×" not in self.sbi

    @property
    def rakuten_ok(self) -> bool:
        if not self.rakuten:
            return False
        n = _num(self.rakuten)
        return n is None or n >= self.unit

    @property
    def est_shares(self) -> int:
        """96ut の必要資金は「優待がもらえる最低株数 × 株価」なので、そこから最低株数を推定する."""
        if not self.price or not self.need_yen:
            return self.unit
        return max(self.unit, round(self.need_yen / self.price / self.unit) * self.unit)

    @property
    def perk_value_yen(self) -> float | None:
        if self.need_yen is None or self.yield_pct is None:
            return None
        return self.need_yen * self.yield_pct / 100


def parse_list(html: str) -> list[Candidate]:
    rows = _rows(html)
    out: list[Candidate] = []
    for i, r in enumerate(rows):
        if len(r) != 11 or not CODE_RE.match(r[0].text.strip()):
            continue
        detail = " ".join(rows[i + 1][0].text.split()) if i + 1 < len(rows) and len(rows[i + 1]) == 1 else ""
        name_cell = r[3].text
        m = re.match(r"(.*?)\s*\[(.*)\]\s*$", " ".join(name_cell.split()))
        name, perk = (m.group(1), m.group(2)) if m else (name_cell.strip(), "")
        reg = re.search(r"信用規制：(.*?)(?=一般信用売建：|$)", detail)
        sbi = SBI_RE.search(detail)
        rak = RAKUTEN_RE.search(detail)
        out.append(Candidate(
            code=r[0].text.strip(),
            name=name,
            perk=perk,
            market=r[1].text.strip(),
            taishaku=r[2].text.strip(),
            price=_num(r[4].text),
            unit=int(_num(r[5].text) or 100),
            need_yen=_num(r[8].text),
            yield_pct=_num(r[10].text),
            rating=next((RATING[a] for a in r[3].alts if a in RATING), ""),
            regulation=reg.group(1).strip() if reg else "",
            sbi=f"{sbi.group(1)}・{sbi.group(2)}" if sbi else None,
            rakuten=rak.group(1) if rak else None,
            ir_url=next((h for h in r[3].hrefs if h.startswith("http") and "96ut.com" not in h), ""),
        ))
    return out


HOLDING_RE = re.compile(r"継続保有|以上保有|保有期間|[0-9０-９一二三半]+\s*(?:年|ヶ月|か月|カ月)以上")
MONTH_RE = re.compile(r"(\d{1,2})月")
SHARES_RE = re.compile(r"([\d,]+)\s*株")


def _plain(html: str) -> str:
    t = re.sub(r"<br\s*/?>", " ", html)
    t = re.sub(r"<[^>]+>", "", t)
    return " ".join(t.replace("&amp;", "&").split())


@dataclass
class PerkBox:
    """銘柄ページの優待内容の1ブロック（見出し・条件・株数ごとの内容）."""
    title: str
    cond: str
    months: list[int]                 # 条件に書かれた権利月（空なら全権利月）
    rows: list[tuple[int, str]]       # (株数, 内容)
    holding: bool                     # 継続保有などの条件つき
    varies: bool = False              # 保有期間で内容が変わる（クロスでは最短期間の内容しか取れない）


@dataclass
class StockInfo:
    times: int | None       # 年何回の優待か（96ut の利回りは年間の合計）
    boxes: list[PerkBox]
    long_term: str          # 96ut の「長期条件等」
    comment: str            # 96ut の「長期認定コメント」（例: 連続クロスで要件を満たせる）

    def perk_for(self, month: int, unit: int) -> tuple[str, bool]:
        """(その権利月に単元株でもらえるもの, 継続保有の条件なしでは何ももらえないか)."""
        got, held = [], []
        for b in self.boxes:
            if b.months and month not in b.months:
                continue
            fit = [r for r in b.rows if r[0] <= unit]
            if not fit:
                continue
            text = max(fit)[1]
            label = f"{b.title}: {text}" if b.title else text
            if b.varies:
                label = "⚠保有期間で内容が変わる（クロスは最短期間の分）: " + label
            (held if b.holding else got).append(label)
        if got:
            return " / ".join(got), False
        if held:
            return "（継続保有が条件）" + " / ".join(held), True
        return "", False

    def face_value(self, month: int, shares: int) -> float | None:
        """その株数で継続保有の条件なしにもらえるものの額面の合計（割引券・保有期間で変わるものは数えない）."""
        total, found = 0.0, False
        for b in self.boxes:
            if b.holding or b.varies or (b.months and month not in b.months):
                continue
            fit = [r for r in b.rows if r[0] <= shares]
            if not fit:
                continue
            text = max(fit)[1]
            if re.search(r"割引|[%％]", text + b.title) and not re.search(r"円分|円相当", text):
                continue
            v = yen_in(text)
            if v:
                total += v
                found = True
        return total if found else None

    def min_shares(self, month: int) -> int | None:
        """その権利月に何かもらえる最低株数（継続保有の条件つきも含む）."""
        ns = [n for b in self.boxes if not b.months or month in b.months for n, _ in b.rows]
        return min(ns) if ns else None

    def tiers_for(self, month: int) -> list[tuple[int, str]]:
        """その権利月に、継続保有の条件なしでもらえるものを株数の段階ごとに（株数, 内容）."""
        boxes = [b for b in self.boxes if not b.holding and (not b.months or month in b.months)]
        if any(b.varies for b in boxes):
            return []  # 保有期間で変わる内容は、株数ごとの比較ができない
        levels = sorted({n for b in boxes for n, _ in b.rows})
        out = []
        for n in levels:
            parts = [max(r for r in b.rows if r[0] <= n)[1] for b in boxes if any(r[0] <= n for r in b.rows)]
            out.append((n, " / ".join(parts)))
        return out

    @property
    def holding_required(self) -> bool:  # 互換: どの権利月でも条件なしでは取れない
        return bool(self.boxes) and all(b.holding for b in self.boxes)

    def to_dict(self) -> dict:
        return {"times": self.times, "long_term": self.long_term, "comment": self.comment,
                "boxes": [[b.title, b.cond, b.months, [list(r) for r in b.rows], b.holding, b.varies]
                          for b in self.boxes]}

    @classmethod
    def from_dict(cls, d: dict) -> "StockInfo":
        boxes = [PerkBox(b[0], b[1], list(b[2]), [(int(n), x) for n, x in b[3]], bool(b[4]), bool(b[5:] and b[5]))
                 for b in d.get("boxes", [])]
        return cls(d.get("times"), boxes, d.get("long_term", ""), d.get("comment", ""))


YEN_RE = re.compile(r"([\d,]+)\s*円(?:分|相当)?(?:\s*[×xX]\s*(\d+)\s*(?:枚|冊|個|回))?")


CHOICE_RE = re.compile(r"選択|選べ|いずれか|または|から1|コース|[A-EＡ-Ｅ①-⑤]\s*[：:]")


def yen_in(text: str) -> float | None:
    """内容の文の金額（例: "3,000円分×3枚 ＋ 10,000円分×2枚" → 29,000）。金額が無ければ None.

    「A：6,000円分 B：3,000円分」のような選択式は、合計ではなく一番高い選択肢の額にする.
    """
    text = re.sub(r"(?:購入)?上限(?:金額)?[：:]?\s*[\d,]+\s*円|[\d,]+\s*円(?:以上|まで|未満)", "", text or "")
    amounts = []
    for amt, cnt in YEN_RE.findall(text):
        v = float(amt.replace(",", "") or 0)
        if v > 0:
            amounts.append(v * (int(cnt) if cnt else 1))
    if not amounts:
        return None
    return max(amounts) if CHOICE_RE.search(text) else sum(amounts)


def _field(text: str, label: str) -> str:
    m = re.search(label + r"：\s*([^\n]*)", text)
    v = m.group(1).strip() if m else ""
    return "" if v in ("---", "-") else v


def parse_stock(html: str) -> StockInfo:
    boxes = []
    for chunk in html.split('IncentiveDetail__detailBox"')[1:]:
        chunk = chunk.split("IncentiveDetail__detailBox")[0].split('class="txtRight"')[0]
        h = re.search(r"<h3[^>]*>(.*?)</h3>", chunk.split("<table")[0], re.S)
        cond = " ".join(_plain(x) for x in re.findall(r'IncentiveDetail__text">(.*?)</p>', chunk, re.S))
        rows = []
        for th, td in re.findall(r"<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>", chunk, re.S):
            m = SHARES_RE.search(_plain(th))
            if m:
                rows.append((int(m.group(1).replace(",", "")), _plain(td)))
        title = _plain(h.group(1)) if h else ""
        if not title:  # 見出しがなければ説明の最初の部分（権利月の注記は除く）
            title = re.sub(r"[【＜<][^】＞>]*[】＞>]", "", cond).split("（")[0].strip()[:30]
        months = sorted({int(x) for x in MONTH_RE.findall(re.sub(r"\d+月(?:上旬|中旬|下旬)", "", cond))
                         if 1 <= int(x) <= 12})
        if not rows:
            continue  # 表のないブロック（広告など）
        if not h and boxes and not re.sub(r"[【＜<][^】＞>]*[】＞>]", "", cond).strip():
            title = boxes[-1].title  # 「【12月末】」だけのブロックは直前の見出しを引き継ぐ
        row_text = " ".join(t for _, t in rows)
        holding = bool(HOLDING_RE.search(cond))
        varies = False
        if HOLDING_RE.search(row_text):
            if "未満" in row_text:
                varies = True   # 例: 「継続保有1年未満：…、1年以上：…」
            else:
                holding = True  # 例: 「継続保有1年以上 QUOカード…」
        boxes.append(PerkBox(title, cond, months, rows, holding, varies))
    text = re.sub(r"<[^>]+>", "\n", html)
    t = re.search(r"優待回数：\s*\n*\s*年(\d+)回", text)
    return StockInfo(int(t.group(1)) if t else None, boxes, _field(text, "長期条件等"), _field(text, "長期認定コメント"))


def dividends_for(chart_json: dict) -> list[tuple[date, float]]:
    """Yahoo Finance chart API の events.dividends → [(権利落ち日, 1株配当)]."""
    try:
        ev = chart_json["chart"]["result"][0].get("events", {}).get("dividends", {})
    except (KeyError, IndexError, TypeError):
        return []
    from datetime import datetime, timezone
    return sorted((datetime.fromtimestamp(int(k), timezone.utc).date(), float(v["amount"])) for k, v in ev.items())


def last_year_dividend(divs: list[tuple[date, float]], record: date) -> float | None:
    """前年の同じ権利日の配当（権利落ち日が前年の権利日の前後3週間にあるもの）."""
    try:
        prev = record.replace(year=record.year - 1)
    except ValueError:  # 2/29
        prev = record.replace(year=record.year - 1, day=28)
    hits = [a for d, a in divs if abs((d - prev).days) <= 21]
    return hits[-1] if hits else None
