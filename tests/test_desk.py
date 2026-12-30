"""Offline tests: python3 -m unittest discover tests"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import daily  # noqa: E402
import news  # noqa: E402
import plan  # noqa: E402
import scan  # noqa: E402
import setup  # noqa: E402
import vault  # noqa: E402

with open(os.path.join(ROOT, "themes/catalog.json")) as f:
    CAT = {t["id"]: t for t in json.load(f)["themes"]}
BASE = dict(style="balanced", horizon="over_10y")


def build(**kw):
    return setup.build(dict(BASE, **kw), "2026-01-05", CAT)


def bars(closes, end=dt.date(2026, 1, 5)):
    days = [(end - dt.timedelta(days=len(closes) - 1 - i)).isoformat() for i in range(len(closes))]
    ts = [int(dt.datetime.fromisoformat(d + "T21:00:00+00:00").timestamp()) for d in days]
    return dict(d=days, ts=ts, o=closes, h=[c * 1.01 for c in closes], l=[c * .99 for c in closes], c=closes,
                v=[1e6] * len(closes), partial=False, name="Test Co", price=closes[-1], time=ts[-1])


class Catalog(unittest.TestCase):
    def test_every_theme_is_complete(self):
        for t in CAT.values():
            setup.check_theme(t)
            for k in ("moves", "risks", "etfs", "examples", "scout_questions", "history"):
                self.assertTrue(t.get(k), f"{t['id']} has no {k}")


class Quiz(unittest.TestCase):
    def test_every_style_builds_a_mix_that_can_reach_100(self):
        for s in setup.STYLES:
            files, _ = build(style=s)
            t = [b["target"] for b in files["framework"]["buckets"].values()]
            self.assertLessEqual(sum(x[0] for x in t), 100)
            self.assertGreaterEqual(sum(x[1] for x in t), 100)

    def test_every_theme_can_be_chosen(self):
        files, _ = build(themes=list(CAT))
        self.assertEqual(set(files["framework"]["themes"]), set(CAT))

    def test_no_themes_is_fine(self):
        files, _ = build()
        self.assertEqual(set(files["profile"]["scout"].values()), {"off"})
        self.assertEqual(set(files["watchlist"]["tickers"]), {"VOO", "SPY"})

    def test_scout_rotates_or_follows_the_user(self):
        files, _ = build(themes=["space", "gold"])
        self.assertEqual(list(files["profile"]["scout"].values()), ["space", "gold", "space", "gold", "space"])
        files, _ = build(themes=["space"], scout={"mon": "gold", "fri": "off"})
        self.assertEqual((files["profile"]["scout"]["mon"], files["profile"]["scout"]["fri"]), ("gold", "off"))

    def test_custom_theme(self):
        mine = dict(id="water", name="Water", what="Pipes and pumps.", examples=[dict(ticker="xyl", bucket="large")])
        files, _ = build(themes=["water"], custom_themes=[mine])
        self.assertEqual(files["watchlist"]["tickers"]["XYL"]["theme"], "water")

    def test_bad_answers_are_refused(self):
        for bad in (dict(style="yolo"), dict(themes=["nope"]), dict(account_size=-1), dict(account_size=True),
                    dict(custom_mix={"core": [90, 100], "large": [20, 30]}), dict(custom_mix={"core": [70, 60]}),
                    dict(scout={"sunday": "gold"}), dict(scout={"mon": "nope"}),
                    dict(positions=[dict(ticker="A", shares=0, total_cost=1)])):
            with self.assertRaises(setup.SetupError, msg=str(bad)):
                build(**bad)

    def test_warnings(self):
        text = " ".join(build(style="aggressive", horizon="under_3y", emergency_fund=False, experience="new", allow_options=True)[1])
        for word in ("3 years", "emergency", "Options"):
            self.assertIn(word, text)

    def test_same_ticker_twice_becomes_two_lots(self):
        p = dict(ticker="VOO", shares=1, total_cost=500)
        pos = build(positions=[p, p])[0]["portfolio"]["positions"]
        self.assertEqual((len(pos), pos[0]["shares"], len(pos[0]["lots"])), (1, 2, 2))
        self.assertEqual(len({x["id"] for x in pos[0]["lots"]}), 2)


class Check(unittest.TestCase):
    def metrics(self, closes):
        return scan.analyze("AAA", bars(closes), None)

    def test_trigger_that_fired_between_checks_is_reported(self):
        m = self.metrics([100.0] * 290 + [100, 111, 112, 104, 103])   # Jan 1 to Jan 5
        rec = dict(ticker="AAA", stance="watch", set="2025-12-20", buy_above=110)
        al = daily.rec_check([rec], {"AAA": m}, [], "2026-01-05", "2025-12-31")[0]["alerts"]
        self.assertTrue(any("2026-01-02" in a[1] for a in al), al)
        m2 = self.metrics([100.0] * 290 + [100, 111, 112, 113, 114])   # still above: one line, not two
        al2 = daily.rec_check([rec], {"AAA": m2}, [], "2026-01-05", "2025-12-31")[0]["alerts"]
        self.assertEqual(len([a for a in al2 if a[0] == "action"]), 1, al2)
        al3 = daily.rec_check([dict(rec, take_profit_above=114)], {"AAA": m2}, [], "2026-01-05", "2025-12-31")[0]["alerts"]
        self.assertTrue(any("take-profit" in a[1] for a in al3), al3)   # today's other alerts survive
        for since, was_set in ((None, "2025-12-20"), ("2026-01-04", "2025-12-20"), ("2025-12-31", "2026-01-04")):
            al = daily.rec_check([dict(rec, set=was_set)], {"AAA": m}, [], "2026-01-05", since)[0]["alerts"]
            self.assertFalse([a for a in al if a[0] == "action"], (since, was_set))

    def test_same_day_catalysts_become_one_alert(self):
        m = self.metrics([100.0] * 60)
        c = [dict(date="2026-01-07", what=w) for w in ("old", "older", "newest")]
        al = daily.rec_check([dict(ticker="AAA", catalysts=c)], {"AAA": m}, [], "2026-01-05")[0]["alerts"]
        self.assertEqual([a[1] for a in al], ["catalyst in 2d (2026-01-07): newest (+2 more)"])

    def test_options_and_themes_count(self):
        fw = build(themes=["space"])[0]["framework"]
        pf = dict(cash=1000, positions=[dict(ticker="RKLB", shares=10, lots=[dict(cost=900, shares=10)])], options=[
            dict(underlying="RKLB", expiry="2026-02-20", strike=120, type="call", contracts=-1, mark=1.5),
            dict(underlying="RKLB", expiry="2025-12-19", strike=90, type="call", contracts=-1, mark=1.0)])
        pc = daily.portfolio_check(pf, fw, {"RKLB": dict(bucket="small", theme="space")}, {"RKLB": dict(price=100)}, "2026-01-05")
        self.assertEqual(pc["nav"], 1000 + 1000 - 150)
        self.assertTrue(any("has expired" in f[1] for f in pc["flags"]))
        self.assertTrue(any("Theme 'Space'" in f[1] and f[0] == "high" for f in pc["flags"]))

    def test_groups_put_the_users_themes_first(self):
        fw = dict(themes=dict(b="Zinc", a="Art"))
        self.assertEqual(sorted(["Other", "Core index", "Art", "Zinc"], key=lambda g: vault.group_rank(g, fw)), ["Zinc", "Art", "Core index", "Other"])


class News(unittest.TestCase):
    def test_filings(self):
        forms = [("NT 10-Q", ""), ("8-K", "4.02,9.01"), ("8-K", "7.01"), ("424B5", ""), ("4", ""), ("497K", ""), ("40-F", ""), ("8-K", "2.02")]
        data = dict(cik="0000012345", name="Test Co", filings=dict(recent=dict(
            form=[f[0] for f in forms], items=[f[1] for f in forms], accessionNumber=[f"0001-26-{i}" for i in range(8)],
            acceptanceDateTime=["2026-01-05T16:10:00.000Z"] * 7 + ["2025-12-01T16:10:00.000Z"], primaryDocument=["d.htm"] * 8)))
        got = news.parse_sec(data, "AAA", dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
        self.assertEqual([(x["form"], x["important"]) for x in got], [("NT 10-Q", True), ("8-K", True), ("8-K", False), ("424B5", True), ("4", False)])
        self.assertEqual(got[0]["link"], "https://www.sec.gov/Archives/edgar/data/12345/0001260/d.htm")

    def test_insider_filings_become_one_line(self):
        def fake(*_):
            row = lambda i, form: dict(id=f"sec:{i}", ticker="AAA", kind="filing", source="SEC EDGAR", form=form, title=form, summary="",
                                       link=f"x{i}", time="2026-01-05T10:00:00+00:00", items=[], tags=[], important=form == "10-Q", new=True)
            return [row(1, "4"), row(2, "10-Q"), row(3, "4"), row(4, "144")], []
        real, daily.feeds.collect = daily.feeds.collect, fake
        try:
            items, _ = daily.news(["AAA"], [], [], {}, None)
        finally:
            daily.feeds.collect = real
        self.assertEqual([x["title"] for x in items], ["3 insider filings (Form 4 or 144), newest 2026-01-05", "10-Q"])

    def test_no_contact_skips_filings_with_a_note(self):
        notes = []
        self.assertEqual(news.filings(["AAPL"], None, "", notes), [])
        self.assertIn("sec_user_agent", notes[0])


class Plan(unittest.TestCase):
    def test_holidays(self):
        d = lambda s: dt.date.fromisoformat(s)
        for closed in ("2026-04-03", "2026-07-03", "2026-11-26", "2027-06-18", "2028-01-17", "2027-12-24"):
            self.assertFalse(plan.is_trading_day(d(closed)), closed)
        self.assertTrue(plan.is_trading_day(d("2027-12-31")))   # Jan 1, 2028 is a Saturday: not moved
        self.assertEqual(plan.next_trading_day(d("2026-12-31")), d("2027-01-04"))


class Repo(unittest.TestCase):
    def test_nothing_personal_is_tracked(self):
        r = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
        files = r.stdout.split("\n") if r.returncode == 0 else []
        private = re.compile(r"^(trader|plans|reports|news|notes|research)/|^Home\.md$|custom\.json$|^answers")
        self.assertEqual([f for f in files if private.search(f)], [])


if __name__ == "__main__":
    unittest.main()
