"""Tests for the 優待クロス watcher (96ut.com calendar/list/stock pages, planning, rendering)."""
import json
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from yuutai_watch.parse import (
    dividends_for, last_year_dividend, parse_calendar, parse_list, parse_stock, yen_in,
)
from yuutai_watch.plan import Settings, active, events_for, make_pick, perk_kind, prefilter, rank

ALLOW = Settings(allow_codes=["9416", "3097"])  # 種類の絞り込みを外して、自社券の銘柄でも計算を試す
from yuutai_watch.render import render_board, render_events

FX = Path(__file__).parent / "fixtures"


def _cal():
    return parse_calendar((FX / "96ut_yuutai_calendar_2026.html").read_text(encoding="utf-8"), 2026)


def _list():
    return parse_list((FX / "96ut_yuutai_list.html").read_text(encoding="utf-8"))


def _dec(rds):
    return next(r for r in rds if r.record == date(2026, 12, 31))


def test_parse_calendar():
    rds = _cal()
    assert len(rds) == 25
    jan = rds[0]
    # 1/20 権利の SBI 売建開始は前年 12/24
    assert (jan.record, jan.sbi_start, jan.last_day) == (date(2026, 1, 20), date(2025, 12, 24), date(2026, 1, 16))
    dec = _dec(rds)
    assert (dec.count, dec.sbi_start, dec.rakuten_start, dec.last_day, dec.gyaku_days) == (
        226, date(2026, 12, 9), date(2026, 12, 17), date(2026, 12, 28), 5)
    assert dec.term == "12月末" and jan.term == "1月20"


def test_parse_list_inventory_and_regulation():
    by = {c.code: c for c in _list()}
    v = by["9416"]
    assert (v.name, v.perk, v.rating, v.unit) == ("ビジョン", "自社サービス利用券", "A", 100)
    assert (v.need_yen, v.yield_pct) == (112600, 10.69)
    assert v.sbi == "短期・◎余裕" and v.rakuten == "3,400" and v.sbi_ok and v.rakuten_ok
    assert v.ir_url == "https://www.vision-net.co.jp/ir/benefit.html"
    assert list(v.links) == ["公式", "96ut", "Yahoo"]
    assert round(v.perk_value_yen) == 12037
    f = by["2211"]  # 不二家: SBI 売り切れ・楽天 0 株・新規売停止
    assert not f.sbi_ok and not f.rakuten_ok and "新規売停止" in f.regulation
    assert by["1431"].sbi is None and by["1431"].yield_pct == 1.71


def test_parse_stock_holding_rule():
    m = parse_stock((FX / "96ut_stock_3097.html").read_text(encoding="utf-8"))
    assert m.holding_required and m.long_term == "6ヶ月保有要件" and "連続クロス" in m.comment
    k = parse_stock((FX / "96ut_stock_4967.html").read_text(encoding="utf-8"))
    assert not k.holding_required and "3年以上" in k.long_term


def test_perk_kind_and_settings():
    assert perk_kind("QUOカード、割引券") == "金券"
    assert perk_kind("カタログギフト・施設利用券") == "選べる"
    assert perk_kind("自社製品詰合せ") == "食品・製品"
    assert perk_kind("優待食事券") == "対象外" and perk_kind("自社サービス利用券") == "対象外"
    assert perk_kind("株主優待ポイント https://saibugas.premium-yutaiclub.jp/") == "選べる"
    assert perk_kind("Vポイント: 5,000円相当") == "金券"
    s = Settings()
    assert s.accepts("金券", "東S", "1111") and s.accepts("食品・製品", "東P", "1111")
    assert not s.accepts("食品・製品", "東S", "1111")  # 食品・製品は大手（東P）だけ
    assert not s.accepts("対象外", "東P", "1111")
    assert Settings(allow_codes=["1111"]).accepts("対象外", "東G", "1111")
    assert not Settings(deny_codes=["1111"]).accepts("金券", "東P", "1111")


def test_prefilter_and_rank():
    # 既定: 小林製薬（自社製品詰合せ・東P）だけ。食事券・自社サービス券・在庫なしは落ちる
    assert {c.code for c in prefilter(_list(), Settings(min_yield_pct=1.0, show_other_kinds=False))} == {"4967"}
    # 既定では種類が合わなくても残す（自社券でも、普段使う会社なら中身を見たい）
    assert {c.code for c in prefilter(_list(), Settings(min_yield_pct=1.0))} == {"3097", "4967", "9416"}
    s = ALLOW
    cands = prefilter(_list(), s)
    assert {c.code for c in cands} == {"3097", "4967", "9416"}
    assert {c.code for c in prefilter(_list(), Settings(brokers=["楽天"], max_need_yen=200_000, allow_codes=["9416"]))} == {"9416"}
    dec = _dec(_cal())
    stock = {"3097": parse_stock((FX / "96ut_stock_3097.html").read_text(encoding="utf-8"))}
    picks = [make_pick(c, dec, s, stock.get(c.code), 30.0 if c.code == "9416" else None) for c in cands]
    ok, held = rank(picks, s)
    assert [p.c.code for p in held] == ["3097"]
    assert ok[0].c.code == "9416"
    p = ok[0]
    assert p.lending_yen == round(1091 * 100 * 0.039 * 5 / 365)  # 買付代金は現在値 × 株数
    assert p.tax_yen == round(30 * 100 * 0.20315)
    assert p.value_yen == round(112600 * 10.69 / 100)  # 銘柄ページなし → 年の回数不明で年間分のまま
    assert p.net_yen == p.value_yen - p.lending_yen - p.tax_yen
    assert p.capital_yen == 1091 * 100 * 1.3 and p.shares == 100


def _stock(code):
    return parse_stock((FX / f"96ut_stock_{code}.html").read_text(encoding="utf-8"))


def test_perk_contents_per_record_and_tiers():
    v = _stock("9416")
    assert v.times == 2
    assert v.perk_for(12, 100) == ("自社サービスご利用券: 3,000円分×2枚", False)
    assert [n for n, _ in v.tiers_for(12)] == [100, 300, 1000]
    assert [n for n, _ in v.tiers_for(6)] == [100, 200, 1000]
    k = _stock("4967")
    text, held = k.perk_for(12, 100)
    assert "5,000円相当" in text and not held  # 3年以上保有の追加ギフトは300株からなので入らない
    assert _stock("3097").perk_for(12, 100)[1] is True


def test_yen_in():
    assert yen_in("3,000円分×2枚") == 6000
    assert yen_in("3,000円分×3枚 ＋ 10,000円分×2枚") == 29000
    assert yen_in("（1）5,000円相当の自社製品") == 5000
    assert yen_in("自社製品詰め合わせ") is None
    assert yen_in("A～Cより選択: A：6,000円分 B：3,000円分 C：3,000円相当") == 6000  # 選択式は一番高いもの
    assert yen_in("15%割引 ※購入上限金額：30,000円（税込）") is None
    assert yen_in("3,000円以上のお買い上げで500円割引") == 500


def test_value_per_record_and_best_tier():
    s = ALLOW
    dec = _dec(_cal())
    c = next(c for c in _list() if c.code == "9416")
    p = make_pick(c, dec, s, _stock("9416"), 30.0)
    assert p.value_yen == 6000  # 額面「3,000円分×2枚」と 96ut の年間換算 12,037円 ÷ 年2回 の小さい方
    assert p.perk_text.endswith("3,000円分×2枚")
    b = p.best
    assert b.shares == 1000 and b.value_yen == 29000  # 1回分 × (29,000 / 6,000)
    assert b.cost_yen == (p.lending_yen + p.tax_yen) * 10 and b.net_yen > p.net_yen
    k = next(c for c in _list() if c.code == "4967")
    kp = make_pick(k, dec, Settings(), _stock("4967"), 60.0)
    assert kp.best is None and kp.kind == "食品・製品" and kp.excluded == ""  # 単元より上の段階がない
    vp = make_pick(c, dec, Settings(show_other_kinds=False), _stock("9416"), 30.0)
    assert vp.excluded == "100株でもらえるのは対象外の優待"
    vo = make_pick(c, dec, Settings(), _stock("9416"), 30.0)
    assert vo.excluded == "" and not vo.preferred and vo.kind == "対象外"  # 「その他の種類」の表に出る  # 自社サービス券は既定では外す


def test_minimum_shares_above_unit():
    """優待が500株からの銘柄は、500株を基準に費用・資金・配当税を計算する."""
    from yuutai_watch.parse import Candidate
    html = ('<div class="AXSNhG_IncentiveDetail__detailBox"><p class="AXSNhG_IncentiveDetail__text">QUOカード</p>'
            '<table><tr><th scope="row">500株以上</th><td>10,000円分</td></tr></table></div>'
            '<div>優待回数：<span>年1回</span></div>')
    info = parse_stock(html)
    assert info.min_shares(1) == 500 and info.times == 1
    c = Candidate("3662", "エイチーム", "QUOカード", "東P", "貸借", 843.0, 100, 415500.0, 4.78, "B", "",
                  "短期・◎余裕", "5,000")
    assert c.est_shares == 500
    rd = next(r for r in _cal() if r.record == date(2026, 1, 31))
    p = make_pick(c, rd, Settings(), info, 10.0)
    assert p.shares == 500 and p.kind == "金券" and p.excluded == ""
    assert p.perk_text == "QUOカード: 10,000円分"
    assert p.amount_yen == 843 * 500 and p.tax_yen == round(10 * 500 * 0.20315)
    assert p.value_yen == 10000  # 額面 10,000円と 96ut 換算（年1回 19,861円）の小さい方
    p.perk_text = ""  # 額面が読めないときは 96ut の換算 ÷ 年の回数
    nodesc = make_pick(c, rd, Settings(), None, 10.0)
    assert nodesc.value_yen == round(415500 * 4.78 / 100)


def test_discount_only_perk_has_no_value_and_unit_floor():
    from yuutai_watch.parse import Candidate
    html = ('<div class="AXSNhG_IncentiveDetail__detailBox"><p class="AXSNhG_IncentiveDetail__text">割引</p>'
            '<table><tr><th scope="row">1株以上</th><td>オーダー製品20%OFFクーポン券：1枚</td></tr></table></div>')
    c = Candidate("1518", "三井松島", "割引券", "東P", "貸借", 2970.0, 100, 2970.0, 400.0, "B", "", "短期・◎余裕", None)
    rd = next(r for r in _cal() if r.record == date(2026, 3, 31))
    p = make_pick(c, rd, Settings(), parse_stock(html), None)
    assert p.shares == 100 and p.value_yen is None  # 「1株以上」でも単元未満ではクロスしない。割引券は価値を出さない


def test_holding_rule_written_inside_rows():
    row = lambda txt: (  # noqa: E731
        '<div class="AXSNhG_IncentiveDetail__detailBox"><p class="AXSNhG_IncentiveDetail__text">QUOカード</p>'
        '<table><tr><th scope="row">100株以上</th><td>' + txt + '</td></tr></table></div>')
    held = parse_stock(row("継続保有1年以上 QUOカード1,000円分"))
    assert held.perk_for(12, 100)[1] is True
    varies = parse_stock(row("継続保有期間 1年未満：500円 継続保有期間 1年以上：1,000円"))
    text, h = varies.perk_for(12, 100)
    assert not h and text.startswith("⚠保有期間") and varies.tiers_for(12) == []
    assert parse_stock(row("QUOカード1,000円分")).perk_for(12, 100) == ("QUOカード: QUOカード1,000円分", False)


def test_stock_info_roundtrip():
    v = _stock("9416")
    from yuutai_watch.parse import StockInfo
    assert StockInfo.from_dict(v.to_dict()) == v


def test_events_and_active_window():
    rds, s = _cal(), Settings()
    kinds = lambda t: sorted((e.kind, e.rd.record.month) for e in events_for(rds, t, s))  # noqa: E731
    assert ("sbi_open", 12) in kinds(date(2026, 12, 9))
    assert ("rakuten_open", 12) in kinds(date(2026, 12, 17))
    assert ("preview", 12) in kinds(date(2026, 12, 6))
    assert ("last_eve", 12) in kinds(date(2026, 12, 25))  # 12/28(月) の前営業日は 12/25(金)
    assert ("last_day", 12) in kinds(date(2026, 12, 28))
    assert ("close", 12) in kinds(date(2026, 12, 29))
    assert kinds(date(2026, 12, 2)) == []
    assert [r.record for r in active(rds, date(2026, 12, 20), s)] == [date(2026, 12, 31)]
    assert active(rds, date(2026, 12, 30), s) == []


def test_dividend_lookup():
    ts = lambda d: str(int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()))  # noqa: E731
    js = {"chart": {"result": [{"events": {"dividends": {
        ts(date(2025, 12, 29)): {"amount": 60.0}, ts(date(2025, 6, 27)): {"amount": 44.0}}}}]}}
    divs = dividends_for(js)
    assert last_year_dividend(divs, date(2026, 12, 31)) == 60.0
    assert last_year_dividend(divs, date(2026, 6, 30)) == 44.0
    assert last_year_dividend(divs, date(2026, 3, 31)) is None
    assert dividends_for({}) == []


def test_render():
    rds, s = _cal(), ALLOW
    dec = _dec(rds)
    picks = {dec.record: rank([make_pick(c, dec, s, None, None) for c in prefilter(_list(), s)], s)}
    note = render_events(events_for(rds, date(2026, 12, 28), s), picks)
    assert "権利付最終日" in note and "9416" in note and "12/28(月)" in note
    board = render_board([dec], date(2026, 12, 20), picks)
    assert "| 12/31(木) | 226 |" in board and "ビジョン" in board
    assert render_events([], picks) == ""


def test_script_dry_run_from_files(tmp_path):
    (tmp_path / "calendar_2026.html").write_text((FX / "96ut_yuutai_calendar_2026.html").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "list_2026-12-31.html").write_text((FX / "96ut_yuutai_list.html").read_text(encoding="utf-8"), encoding="utf-8")
    for c in ("3097", "4967", "9416"):
        (tmp_path / f"stock_{c}.html").write_text((FX / f"96ut_stock_{c}.html").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "div_9416.json").write_text(json.dumps({"chart": {"result": [{"events": {}}]}}), encoding="utf-8")
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "yuutai_watch.py"), "--dry-run", "--today", "2026-12-28",
         "--from-dir", str(tmp_path)],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "今日が権利付最終日" in out and "4967" in out and "【食品・製品】" in out
    assert "その他の種類" in out and "9416" in out  # 自社サービス券は「その他」の表に中身つきで出る
    assert "[公式](https://www.vision-net.co.jp/ir/benefit.html)" in out
