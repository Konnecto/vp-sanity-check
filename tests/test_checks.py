"""Logic tests on hand-made reports; no Mongo needed.  Run: python3 -m unittest -v"""
import unittest
from datetime import date

from vp_sanity import config
from vp_sanity.ai import Card, compute_ai, resolve_cards, round_half_up
from vp_sanity.checks import CaseData, relevance_input, run_checks
from vp_sanity.cli import billed_clients, client_for, default_period, previous_period

CLIENT = "Acme"


def report(period="2026-11-01", index=10.0, table=None, per_client=None, per_query=None, gaps=None, shares=None):
    table = table or [
        {"affiliate": "pubA", "soft_affiliation_share": 0.3, "is_affiliate": True},
        {"affiliate": "pubB", "soft_affiliation_share": 0.2, "is_affiliate": True},
        {"affiliate": "wikipedia", "soft_affiliation_share": 0.5, "is_affiliate": False},
    ]
    per_client = per_client if per_client is not None else {"pubA": 0.1, "pubB": 0.1}
    return {
        "_id": "r1",
        "period_label": period,
        "client_name": CLIENT,
        "soft_affiliation_index": index,
        "soft_affiliation_table": table,
        "competitor_affiliation_per_affiliate": [
            {"affiliate": name, "competitor": CLIENT, "soft_affiliation_share": share} for name, share in per_client.items()
        ],
        "url_competitor_clickless_affiliations_per_query": per_query
        if per_query is not None
        else [
            {"query": f"q{i}", "results": [{"competitor": CLIENT, "attributed_sessions": 1.0}, {"competitor": "Other", "attributed_sessions": 2.0}]}
            for i in range(20)
        ],
        "citation_gap_analysis": gaps if gaps is not None else [],
        "competitor_affiliation_share_by_period": [
            {"periodLabel": period, "items": [{"name": n, "value": v} for n, v in (shares or {CLIENT: 30, "Big": 70}).items()]}
        ],
    }


def cards(conv=1000.0, last_click=100.0):
    return [Card("pubA", None, conv, last_click, False), Card("pubB", None, conv, last_click, False)]


def checks_of(flags):
    return {flag.check for flag in flags}


class AiFormulaTest(unittest.TestCase):
    def test_matches_backstage_formula(self):
        ai = compute_ai(report(), cards(), CLIENT)
        # TOTAL 2000 x INDEX 10 x 0.3 x 0.1 = 600, and 2000 x 10 x 0.2 x 0.1 = 400; wikipedia is not a publisher.
        self.assertEqual({row.affiliate: row.ai for row in ai.publisher_rows}, {"pubA": 600, "pubB": 400})
        self.assertEqual(ai.sum_ai, 1000)

    def test_hidden_card_drops_row_and_total(self):
        ai = compute_ai(report(), [Card("pubA", None, 1000, 0, False), Card("pubB", None, 1000, 0, True)], CLIENT)
        self.assertEqual(ai.total, 1000)
        self.assertEqual([row.affiliate for row in ai.publisher_rows], ["pubA"])

    def test_round_half_up(self):
        self.assertEqual(round_half_up(742.49999999999), 743)
        self.assertEqual(round_half_up(2.5), 3)

    def test_card_resolution_order_and_mongo_truthiness(self):
        docs = [
            {
                "affiliate": "pubA",
                "auto_qa_fixed_metrics": {"monthly_conversions": 0},  # 0 is false in $cond, so it falls through
                "fixed_metrics": {"monthly_conversions": 500},
                "performance_metrics": {"monthly_conversions": 999},
                "consumer_behavior": {"competitor_conversion_share": [{"name": "acme", "value": 25}]},
            }
        ]
        card = resolve_cards(docs, CLIENT)[0]
        self.assertEqual(card.resolved_monthly_conversions, 500)
        self.assertEqual(card.client_monthly_conversions, 125)


class ChecksTest(unittest.TestCase):
    def run_case(self, current, previous=None, now_cards=None, before_cards=None):
        ai_now = compute_ai(current, now_cards or cards(), CLIENT)
        ai_before = compute_ai(previous, before_cards or cards(), CLIENT) if previous else None
        return run_checks(CaseData(CLIENT, current, ai_now, previous, ai_before))

    def test_healthy_case_has_no_flags(self):
        table = [
            {"affiliate": "pubA", "soft_affiliation_share": 0.25, "is_affiliate": True},
            {"affiliate": "pubB", "soft_affiliation_share": 0.25, "is_affiliate": True},
            {"affiliate": "wikipedia", "soft_affiliation_share": 0.5, "is_affiliate": False},
        ]
        shares = {CLIENT: 40, "Big": 60}
        flags = self.run_case(report(table=table, shares=shares), report(period="2026-10-01", table=table, shares=shares))
        self.assertEqual(flags, [])

    def test_ai_drop_names_the_share_terms(self):
        before = report(period="2026-10-01", per_client={"pubA": 0.5, "pubB": 0.5})
        flags = self.run_case(report(), before)
        ai_flags = [flag for flag in flags if flag.check == config.AI_CHANGE]
        self.assertEqual(len(ai_flags), 1)
        self.assertIn("5,000 -> 1,000", ai_flags[0].value)
        self.assertIn("SHARES -80%", ai_flags[0].details)

    def test_small_absolute_change_is_not_flagged(self):
        before = report(period="2026-10-01", per_client={"pubA": 0.15, "pubB": 0.15})  # 1,500 -> 1,000
        self.assertNotIn(config.AI_CHANGE, checks_of(self.run_case(report(), before)))

    def test_publisher_concentration(self):
        current = report(per_client={"pubA": 0.1, "pubB": 0.0})
        self.assertIn(config.CONCENTRATION_PUBLISHER, checks_of(self.run_case(current)))

    def test_query_concentration_and_fragility(self):
        per_query = [
            {"query": "cheap brands", "results": [{"competitor": CLIENT, "attributed_sessions": 1.5}]},
            {"query": "other", "results": [{"competitor": "Other", "attributed_sessions": 4}]},
        ]
        found = checks_of(self.run_case(report(per_query=per_query)))
        self.assertTrue({config.CONCENTRATION_QUERY, config.MIN_QUERIES, config.MIN_SESSIONS} <= found)

    def test_zero_vs_last_click(self):
        def zero_flags(found):
            return sorted(flag.value.split(":")[0] for flag in found if flag.check == config.ZERO_VS_LAST_CLICK)

        # Same ratio for both publishers and fewer than 3 ratios: nothing, however high the ratio.
        self.assertEqual(zero_flags(self.run_case(report(), now_cards=cards(last_click=1))), [])
        # 0 last-click is always flagged.
        no_clicks = [Card("pubA", None, 1000, 0, False), Card("pubB", None, 1000, 100, False)]
        self.assertEqual(zero_flags(self.run_case(report(), now_cards=no_clicks)), ["pubA"])
        # Ratios 1, 1, 1, 10: only the one far above the median (1x) is flagged.
        table = [{"affiliate": f"pub{i}", "soft_affiliation_share": 0.25, "is_affiliate": True} for i in "ABCD"]
        current = report(table=table, per_client={f"pub{i}": 0.1 for i in "ABCD"})
        mixed = [Card(f"pub{i}", None, 100, lc, False) for i, lc in zip("ABCD", [10, 10, 10, 1])]
        self.assertEqual(zero_flags(self.run_case(current, now_cards=mixed)), ["pubD"])

    def test_brands_billed_together(self):
        # pubA: 0.1 for Acme + 0.05 for Sister, added before rounding: 2000 x 10 x 0.3 x 0.15 = 900.
        current = report()
        current["competitor_affiliation_per_affiliate"].append({"affiliate": "pubA", "competitor": "Sister", "soft_affiliation_share": 0.05})
        ai = compute_ai(current, cards(), [CLIENT, "Sister"])
        self.assertEqual({row.affiliate: row.ai for row in ai.publisher_rows}, {"pubA": 900, "pubB": 400})
        docs = [{"affiliate": "pubA", "fixed_metrics": {"monthly_conversions": 100, "competitor_conversion_share": [{"name": CLIENT, "value": 10}, {"name": "Sister", "value": 5}]}}]
        self.assertEqual(resolve_cards(docs, [CLIENT, "Sister"])[0].client_monthly_conversions, 15)

    def test_client_from_dashboard_name(self):
        use_case = {"competitors": [
            {"name": "Gilt", "domains": [{"domain_label": "gilt"}]},
            {"name": "Rue La La", "domains": [{"domain_label": "ruelala"}]},
            {"name": "Yoox", "domains": [{"domain_label": "yoox"}]},
        ]}
        self.assertEqual(client_for("Rue La La & Gilt", use_case, "Gilt"), ("Rue La La & Gilt", ["Rue La La", "Gilt", "gilt", "ruelala"]))
        self.assertEqual(client_for("Adobe - Design (US) [For CS only]", {"competitors": [{"name": "Adobe", "domains": [{"domain_label": "adobe"}]}]}, "Adobe"), ("Adobe", ["Adobe", "adobe"]))
        self.assertEqual(client_for("Something else", use_case, "Gilt"), ("Gilt", ["Gilt", "gilt"]))

    def test_billed_clients_one_payload_per_brand(self):
        competitors = [
            {"name": "Gilt", "domains": [{"domain_label": "gilt"}]},
            {"name": "Rue La La", "domains": [{"domain_label": "ruelala"}]},
        ]
        multi = {
            "competitors": competitors,
            "multi_client_brands": True,
            "multi_client_normalization": [{"competitor_name": "Gilt"}, {"competitor_name": "Rue La La"}],
        }
        # Separate Partnerize campaigns: each brand billed on its own, never added together.
        self.assertEqual(billed_clients(multi, "Gilt"), [("Gilt", ["Gilt", "gilt"]), ("Rue La La", ["Rue La La", "ruelala"])])
        self.assertEqual(billed_clients({"competitors": competitors}, "Gilt"), [("Gilt", ["Gilt", "gilt"])])
        # config.BILLED_CLIENTS: only Rue La La's AI is checked for the Rue La La & Gilt use case.
        self.assertEqual(billed_clients(multi, "Gilt", "68e7a2b4fda4f53e4a3d018c"), [("Rue La La", ["Rue La La", "ruelala"])])

    def test_relevance_input_lists_every_site(self):
        table = [
            {"affiliate": f"site{i}", "soft_affiliation_share": 1 / (i + 1), "is_affiliate": i % 2 == 0, "articles": [f"https://site{i}.com/a"]}
            for i in range(120)
        ]
        per_query = [{"query": "q", "results": [{"url": "https://site119.com/a", "competitor": CLIENT, "attributed_sessions": 0.01}]}]
        entry = relevance_input(CaseData(CLIENT, report(table=table, per_query=per_query), None, None, None), {})
        self.assertEqual(len(entry["sites"]), 120)
        last = entry["sites"][-1]
        self.assertEqual((last["rank"], last["site"]), (120, "site119"))
        self.assertEqual(last["articles"], [{"url": "https://site119.com/a", "sessions": 0.01, "queries": ["q"]}])

    def test_top_up(self):
        current = report()
        current["soft_affiliation_table"][0]["top_up"] = True
        self.assertIn(config.TOP_UP, checks_of(self.run_case(current)))

    def test_repeat_articles(self):
        gaps = [{"article": f"https://www.site.com/a{i}/"} for i in range(10)]
        before = report(period="2026-10-01", gaps=[{"article": f"https://site.com/a{i}"} for i in range(8)])
        self.assertIn(config.REPEAT_ARTICLES, checks_of(self.run_case(report(gaps=gaps), before)))

    def test_market_share(self):
        found = checks_of(self.run_case(report(shares={CLIENT: 5, "Big": 88}), report(period="2026-10-01", shares={CLIENT: 30})))
        self.assertTrue({config.MARKET_SHARE_DOMINANT, config.MARKET_SHARE_CLIENT_SWING} <= found)

    def test_non_publisher_share(self):
        before_table = [
            {"affiliate": "pubA", "soft_affiliation_share": 0.9, "is_affiliate": True},
            {"affiliate": "wikipedia", "soft_affiliation_share": 0.1, "is_affiliate": False},
        ]
        # Publishers 90% -> 50% of credit: 40 pp.
        found = checks_of(self.run_case(report(), report(period="2026-10-01", table=before_table)))
        self.assertIn(config.NON_PUBLISHER_SHARE, found)


class NonPublisherThresholdTest(unittest.TestCase):
    def test_ten_points_is_below_threshold(self):
        table_now = [
            {"affiliate": "pubA", "soft_affiliation_share": 0.5, "is_affiliate": True},
            {"affiliate": "wikipedia", "soft_affiliation_share": 0.5, "is_affiliate": False},
        ]
        table_before = [
            {"affiliate": "pubA", "soft_affiliation_share": 0.6, "is_affiliate": True},
            {"affiliate": "wikipedia", "soft_affiliation_share": 0.4, "is_affiliate": False},
        ]
        now, before = report(table=table_now, per_client={"pubA": 0.1}), report(period="2026-10-01", table=table_before, per_client={"pubA": 0.1})
        flags = run_checks(CaseData(CLIENT, now, None, before, None))
        self.assertNotIn(config.NON_PUBLISHER_SHARE, checks_of(flags))


class PeriodTest(unittest.TestCase):
    def test_periods(self):
        self.assertEqual(previous_period("2026-01-01"), "2025-12-01")
        self.assertEqual(default_period(date(2026, 12, 11)), "2026-11-01")


if __name__ == "__main__":
    unittest.main()


class StagingOnlyTest(unittest.TestCase):
    def test_production_databases_are_refused(self):
        from vp_sanity.db import is_production_database

        self.assertTrue(is_production_database("titan_production"))
        self.assertFalse(is_production_database("titan_staging"))
        self.assertFalse(is_production_database("titan_sales"))


class ReportTest(unittest.TestCase):
    def build(self, flags, use_cases, previous=None, existing=None):
        import json, tempfile
        from pathlib import Path
        from vp_sanity.report import build_workbooks

        with tempfile.TemporaryDirectory() as tmp:
            books = build_workbooks(flags, use_cases, "2026-11-01", Path(tmp), previous, existing, id_base=500)
            batches = {book["priority_folder"]: json.loads(Path(book["batch_file"]).read_text()) for book in books}
        return books, batches

    @staticmethod
    def tab_values(batch, sheet_id):
        cells = next(r["updateCells"] for r in batch if "updateCells" in r and r["updateCells"]["start"]["sheetId"] == sheet_id)
        return [[list(c["userEnteredValue"].values())[0] for c in row["values"]] for row in cells["rows"]]

    def test_one_workbook_per_priority_with_a_tab_per_use_case(self):
        flags = [
            {"use_case_id": "a1", "check": config.TOP_UP, "value": "1 row", "threshold": "any", "details": "x", "source": "script"},
            {"use_case_id": "a1", "check": config.AI_CHANGE, "value": "1 -> 2", "threshold": "t", "details": "y", "source": "script"},
        ]
        use_cases = [
            {"use_case_id": "a1", "dashboard": "Adobe", "priority": "0"},
            {"use_case_id": "b2", "dashboard": "Adobe (US) [For CS only]", "priority": "0"},
            {"use_case_id": "c3", "dashboard": "Saatva", "priority": "1"},
        ]
        books, batches = self.build(flags, use_cases, existing=[0])
        self.assertEqual([b["workbook_title"] for b in books], ["Nov 2026 - P0 sanity checks", "Nov 2026 - P1 sanity checks"])
        p0 = books[0]
        self.assertEqual([t["tab_title"] for t in p0["tabs"]], ["Adobe", "Adobe (US) (For CS only)"])
        added = [r["addSheet"]["properties"]["title"] for r in batches["P0"] if "addSheet" in r]
        self.assertEqual(added, ["Adobe", "Adobe (US) (For CS only)", "Summary"])
        self.assertEqual(batches["P0"][-1], {"deleteSheet": {"sheetId": 0}})
        rows = self.tab_values(batches["P0"], p0["tabs"][0]["sheet_id"])
        self.assertEqual([row[0] for row in rows[1:]], ["AI commission change", "Top-up rows"])  # money first
        self.assertEqual({row[6] for row in rows[1:]}, {"TO DO"})
        self.assertEqual(self.tab_values(batches["P0"], p0["tabs"][1]["sheet_id"])[1][0], "No flags")
        summary = self.tab_values(batches["P0"], p0["summary_sheet_id"])
        self.assertTrue(summary[1][0].startswith('=HYPERLINK("#gid='))
        self.assertIn("COUNTIF('Adobe'!G2:G1000, \"TO DO\")", summary[1][3])

    def test_rerun_keeps_status_and_comments(self):
        from vp_sanity.report import HEADER

        published = {"Adobe": [HEADER, ["Zero-click vs last-click", "petapixel: 457 AI / 18 last-click = 25.4x", "", "", "", "Automated", "APPROVED", "known review site"]]}
        flags = [
            {"use_case_id": "a1", "check": config.ZERO_VS_LAST_CLICK, "value": "petapixel: 470 AI / 18 last-click = 26.1x", "threshold": "t", "details": "d", "source": "script"},
            {"use_case_id": "a1", "check": config.TOP_UP, "value": "1 row", "threshold": "any", "details": "x", "source": "script"},
        ]
        books, batches = self.build(flags, [{"use_case_id": "a1", "dashboard": "Adobe", "priority": "0"}], previous=published)
        rows = {row[0]: row for row in self.tab_values(batches["P0"], books[0]["tabs"][0]["sheet_id"])}
        self.assertEqual(rows["Zero-click vs last-click"][6:], ["APPROVED", "known review site"])
        self.assertEqual(rows["Top-up rows"][6:], ["TO DO", ""])

    def test_ai_bot_has_its_own_workbook(self):
        import tempfile
        from pathlib import Path
        from vp_sanity.report import build_workbooks

        flags = [{"use_case_id": "a1", "check": config.AI_CHANGE, "value": "1 -> 2", "threshold": "t", "details": "y", "source": "script"}]
        with tempfile.TemporaryDirectory() as tmp:
            books = build_workbooks(flags, [{"use_case_id": "a1", "dashboard": "Adobe", "priority": "1"}], "2026-11-01", Path(tmp), bot=config.BOT_AI)
        self.assertEqual(books[0]["workbook_title"], "Nov 2026 - P1 AI commission checks")


class BotSplitTest(unittest.TestCase):
    def test_every_check_belongs_to_exactly_one_bot(self):
        ai, sanity = (set(config.BOTS[bot]["checks"]) for bot in (config.BOT_AI, config.BOT_SANITY))
        self.assertEqual(ai & sanity, {config.DATA_MISSING})
        self.assertEqual(ai, {config.AI_CHANGE, config.CONCENTRATION_PUBLISHER, config.MIN_SESSIONS, config.ZERO_VS_LAST_CLICK, config.DATA_MISSING})
        from vp_sanity.report import CHECK_LABELS

        self.assertEqual(ai | sanity, set(CHECK_LABELS))

    def test_check_lists_match_the_bots(self):
        from vp_sanity.checks import AI_CLIENT_CHECKS, AUTOMATED_CHECKS, REPORT_CHECKS, SANITY_CLIENT_CHECKS

        self.assertEqual(len(AUTOMATED_CHECKS), len(set(AUTOMATED_CHECKS)))
        self.assertEqual(
            [check.__name__ for check in AI_CLIENT_CHECKS],
            ["check_ai_change", "check_concentration_publisher", "check_minimum_sessions", "check_zero_vs_last_click"],
        )
        self.assertNotIn("check_ai_change", [check.__name__ for check in REPORT_CHECKS + SANITY_CLIENT_CHECKS])


class GapHomepageTest(unittest.TestCase):
    def test_homepages_are_flagged_articles_are_not(self):
        from vp_sanity.checks import is_homepage

        for url in ["https://www.cbsnews.com/", "https://www.cbsnews.com", "cbsnews.com", "https://www.apple.com/en-us/",
                    "https://www.nike.com/GB/index.html", "https://www.expedia.co.uk/?googsrc=ai-uk"]:
            self.assertTrue(is_homepage(url), url)
        for url in ["https://www.cbsnews.com/news/best-luggage/", "https://en.wikipedia.org/wiki/Suitcase", "", None,
                    "https://www.away.com/uk/suitcases"]:
            self.assertFalse(is_homepage(url), url)

    def test_one_flag_per_homepage_row(self):
        report = {"citation_gap_analysis": [
            {"article": "https://www.cbsnews.com/", "publisher": "cbsnews"},
            {"article": "https://www.cbsnews.com/news/best-luggage/", "publisher": "cbsnews"},
            {"article": "https://www.forbes.com/en-us/", "publisher": "forbes"},
        ]}
        flags = [f for f in run_checks(CaseData("Away", report, None)) if f.check == config.GAP_HOMEPAGE]
        self.assertEqual([(f.value, f.article) for f in flags],
                         [("cbsnews homepage (row 1)", "https://www.cbsnews.com/"), ("forbes homepage (row 3)", "https://www.forbes.com/en-us/")])
