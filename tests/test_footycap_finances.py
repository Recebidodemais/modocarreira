import unittest
from pathlib import Path

from footycap_finances import (
    build_snapshot,
    finance_response,
    load_snapshot,
    normalize_club_record,
)


ROOT = Path(__file__).resolve().parents[1]


class FootyCapFinanceTests(unittest.TestCase):
    def test_sourced_financial_values_keep_currency_confidence_and_citations(self) -> None:
        record = normalize_club_record(
            {
                "id": "test-club",
                "name": "Test Club",
                "leagueId": "brasileirao",
                "country": "Brazil",
                "revenue": {
                    "total": {
                        "value": 10_000_000,
                        "currency": "BRL",
                        "confidence": "reported",
                        "source": "Audited report",
                        "url": "https://example.com/report",
                        "asOf": "2025-12-31",
                    },
                    "football": None,
                },
                "spend": {
                    "wages": {
                        "value": 2_000_000,
                        "currency": "USD",
                        "confidence": "estimated",
                        "source": "Published squad estimate",
                        "url": "https://example.com/wages",
                        "asOf": "2026-09-13",
                    }
                },
                "debt": {"netDebt": {"value": None, "currency": "BRL"}},
            }
        )
        snapshot = build_snapshot(
            {
                "publisher": "Footy Cap",
                "url": "https://footycap.com/data-feed/",
                "generated": "2026-12-18",
                "license": (
                    "Free to reuse with a visible link to https://footycap.com. "
                    "Underlying figures belong to the cited sources."
                ),
                "clubs": [],
            },
            [record],
        )

        revenue = snapshot["clubs"][0]["metrics"]["total_revenue"]
        wages = snapshot["clubs"][0]["metrics"]["squad_wages"]
        net_debt = snapshot["clubs"][0]["metrics"]["net_debt"]
        self.assertEqual(revenue["currency"], "BRL")
        self.assertEqual(revenue["confidence"], "reported")
        self.assertEqual(revenue["source_url"], "https://example.com/report")
        self.assertEqual(wages["currency"], "USD")
        self.assertEqual(wages["confidence"], "estimated")
        self.assertIsNone(net_debt["value"])

    def test_snapshot_matches_clubs_and_never_uses_debt_as_cash(self) -> None:
        snapshot = load_snapshot(ROOT / "data" / "footycap_finances.json")
        finances = finance_response(snapshot, "flamengo", "Flamengo")

        self.assertTrue(finances["available"])
        self.assertEqual(finances["metrics"]["total_revenue"]["value"], 2_089_000_000)
        self.assertEqual(finances["metrics"]["squad_wages"]["currency"], "USD")
        self.assertIsNone(finances["cash"])
        self.assertIsNone(finances["budget"])

    def test_uncovered_clubs_remain_without_financial_estimates(self) -> None:
        snapshot = load_snapshot(ROOT / "data" / "footycap_finances.json")
        finances = finance_response(snapshot, "volta-redonda", "Volta Redonda")

        self.assertFalse(finances["available"])
        self.assertEqual(finances["metrics"], {})
        self.assertIn("Séries B/C", finances["reason"])
        self.assertIsNone(finances["cash"])


if __name__ == "__main__":
    unittest.main()
