"""Tests for the IPO watcher (parsing 96ut.com tables and planning today's actions)."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ipo_watch.parse import Ipo, merge, parse_index, parse_schedule, parse_underwriters, resolve_date, upcoming
from ipo_watch.plan import Settings, actions_for, my_brokers_for, recommend
from ipo_watch.render import render_actions, render_board

FX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 10)


def _load():
    i = parse_index((FX / "96ut_index.html").read_text(encoding="utf-8"), TODAY)
    s = parse_schedule((FX / "96ut_schedule.html").read_text(encoding="utf-8"), TODAY)
    u = parse_underwriters((FX / "96ut_hikiuke.html").read_text(encoding="utf-8"))
    return i, s, u


def test_resolve_date_uses_weekday_and_year_boundary():
    assert resolve_date("12/07 (月)", date(2026, 12, 20)) == date(2026, 12, 7)
    # 1月上場のBBが12月にある: 12月の基準日から見た 1/5(火) は翌年
    assert resolve_date("1/5 (火)", date(2026, 12, 20)) == date(2027, 1, 5)
    # 1月の基準日から見た 12/28(月) は前年
    assert resolve_date("12/28 (月)", date(2027, 1, 4)) == date(2026, 12, 28)
    assert resolve_date("-", TODAY) is None


def test_parse_index():
    i, _, _ = _load()
    u = i["2026059"]
    assert u.name == "ユニテックフーズ" and u.code == "711A" and u.market == "東S"
    assert u.listing_date == date(2026, 12, 22)
    assert (u.range_low, u.range_high, u.offer_price, u.forecast) == (1180, 1250, 1250, 1298)
    assert (u.rating, u.score) == ("C", 5)
    assert u.expected_profit_yen == (1298 - 1250) * 100


def test_parse_schedule():
    _, s, _ = _load()
    u = s["2026059"]
    assert u["bb_start"] == date(2026, 12, 7) and u["bb_end"] == date(2026, 12, 10)
    assert u["price_decided"] == date(2026, 12, 11)
    assert u["purchase_start"] == date(2026, 12, 14) and u["purchase_end"] == date(2026, 12, 17)


def test_parse_underwriters_including_others_column():
    _, _, u = _load()
    assert u["2026059"] == {"SBI": "幹事", "野村": "主幹事", "東海": "幹事"}
    h = u["2026058"]
    assert h["フィリップ証券"] == "主幹事" and h["カブコム"] == "委託" and h["東洋証券"] == "幹事"


def test_merge_and_upcoming():
    ipos = merge(*_load())
    assert all(isinstance(x, Ipo) for x in ipos)
    assert [x.listing_date for x in ipos] == sorted(x.listing_date for x in ipos)
    assert {x.article_id for x in upcoming(ipos, date(2026, 12, 21))} == {"2026059", "2026058", "2026057"}


def _ipo(**kw):
    base = dict(article_id="1", name="テスト", code="9999", listing_date=date(2026, 12, 22),
                bb_start=date(2026, 12, 7), bb_end=date(2026, 12, 10), price_decided=date(2026, 12, 11),
                purchase_end=date(2026, 12, 17), offer_price=1000.0, forecast=1300.0, rating="B", score=6,
                brokers={"SBI": "幹事", "野村": "主幹事", "楽天": "委託"})
    base.update(kw)
    return Ipo(**base)


def test_recommend_by_score_or_forecast():
    s = Settings()
    assert recommend(_ipo(), s)[0]
    assert recommend(_ipo(score=3, rating="D", forecast=1200.0), s)[0]  # +20%
    assert not recommend(_ipo(score=3, rating="D", forecast=1010.0), s)[0]


def test_brokers_filtered_and_lead_first():
    s = Settings(my_brokers=["SBI", "野村"])
    assert my_brokers_for(_ipo(), s) == ["野村", "SBI"]
    assert my_brokers_for(_ipo(), Settings()) == ["野村", "SBI", "楽天"]


def test_actions_by_date():
    s = Settings()
    kinds = lambda d: [a.kind for a in actions_for([_ipo()], d, s)]  # noqa: E731
    assert kinds(date(2026, 12, 7)) == ["bb_start"]
    assert kinds(date(2026, 12, 9)) == ["bb_eve"]
    assert kinds(date(2026, 12, 10)) == ["bb_last"]
    assert kinds(date(2026, 12, 11)) == ["lottery"]
    assert kinds(date(2026, 12, 17)) == ["purchase_last"]
    assert kinds(date(2026, 12, 21)) == ["listing_eve"]
    assert kinds(date(2026, 12, 15)) == []


def test_not_recommended_only_notifies_always_apply_brokers():
    bad = _ipo(score=3, rating="D", forecast=900.0)
    assert actions_for([bad], date(2026, 12, 10), Settings()) == []
    acts = actions_for([bad], date(2026, 12, 10), Settings(always_apply_brokers=["SBI"]))
    assert [(a.kind, a.brokers) for a in acts] == [("bb_last", ["SBI"])]


def test_new_ipo_notice():
    acts = actions_for([_ipo()], date(2026, 12, 1), Settings(), new_ids={"1"})
    assert [a.kind for a in acts] == ["new"]


def test_render():
    s = Settings()
    acts = actions_for([_ipo()], date(2026, 12, 10), s)
    md = render_actions(acts)
    assert "今日が抽選申込（BB）の締切" in md and "**野村（主幹事）**" in md and "+30,000円" in md
    board = render_board([_ipo()], date(2026, 12, 10), [], lambda i: recommend(i, s))
    assert "✅ 申込" in board and "12/22(火)" in board
    assert render_actions([]) == ""


def test_low_rated_always_apply_warns_at_purchase():
    bad = _ipo(score=3, rating="D", forecast=900.0)
    acts = actions_for([bad], date(2026, 12, 17), Settings(always_apply_brokers=["SBI"]))
    md = render_actions(acts)
    assert "購入申込の締切" in md and "当選しても購入するか要判断" in md


def test_repo_config_loads():
    import tomllib
    cfg = tomllib.loads((Path(__file__).resolve().parents[1] / "ipo_watch" / "config.toml").read_text(encoding="utf-8"))
    assert set(cfg["always_apply_brokers"]) <= set(cfg["my_brokers"]) or not cfg["my_brokers"]
