"""Polymarket prediction-market vendor: forward-looking filtering, volume
ranking, formatting, graceful degradation, and router integration.

All API access is mocked, so these run without a network connection.
"""
import copy
import unittest
from datetime import UTC, datetime
from unittest import mock

import pytest
import requests

import tradingagents.dataflows.config as config_module
import tradingagents.default_config as default_config
from tradingagents.dataflows import router
from tradingagents.dataflows.config import set_config
from tradingagents.dataflows.vendors import polymarket


def _market(question, prob, *, volume, end_date, closed=False, wk=None):
    return {
        "question": question,
        "outcomes": '["Yes", "No"]',
        "outcomePrices": f'["{prob}", "{round(1 - prob, 4)}"]',
        "volumeNum": volume,
        "endDate": end_date,
        "closed": closed,
        "oneWeekPriceChange": wk,
    }


# One event with a mix: a high-volume open market, a closed one, a past-dated
# one, and a lower-volume open one. Far-future / far-past dates keep the test
# independent of the real clock.
_SEARCH = {
    "events": [
        {
            "markets": [
                _market("Open big?", 0.76, volume=5_000_000, end_date="2030-12-31T00:00:00Z", wk=-0.045),
                _market("Resolved already?", 1.0, volume=9_000_000, end_date="2030-12-31T00:00:00Z", closed=True),
                _market("Past event?", 0.5, volume=8_000_000, end_date="2020-01-01T00:00:00Z"),
                _market("Open small?", 0.30, volume=1_000, end_date="2030-06-30T00:00:00Z"),
            ]
        }
    ]
}


@pytest.mark.unit
class PolymarketFilterTests(unittest.TestCase):
    def test_closed_and_past_markets_are_excluded(self):
        with mock.patch.object(polymarket, "_request", return_value=_SEARCH):
            out = polymarket.get_prediction_markets("anything", limit=10)
        self.assertIn("Open big?", out)
        self.assertIn("Open small?", out)
        self.assertNotIn("Resolved already?", out)  # closed
        self.assertNotIn("Past event?", out)         # endDate in the past

    def test_ranked_by_volume(self):
        with mock.patch.object(polymarket, "_request", return_value=_SEARCH):
            out = polymarket.get_prediction_markets("anything", limit=10)
        self.assertLess(out.index("Open big?"), out.index("Open small?"))

    def test_limit_caps_results(self):
        with mock.patch.object(polymarket, "_request", return_value=_SEARCH):
            out = polymarket.get_prediction_markets("anything", limit=1)
        self.assertIn("Open big?", out)
        self.assertNotIn("Open small?", out)


@pytest.mark.unit
class PolymarketFormatTests(unittest.TestCase):
    def test_probability_volume_and_weekly_change_render(self):
        with mock.patch.object(polymarket, "_request", return_value=_SEARCH):
            out = polymarket.get_prediction_markets("anything", limit=10)
        self.assertIn("Yes 76%", out)
        self.assertIn("$5,000,000 volume", out)
        self.assertIn("resolves 2030-12-31", out)
        self.assertIn("1-week -4.5pp", out)  # -0.045 -> -4.5pp

    def test_a_long_shot_is_not_shown_as_impossible_or_certain(self):
        search = {"events": [{"markets": [
            _market("Long shot?", 0.003, volume=2_000, end_date="2030-12-31T00:00:00Z"),
            _market("Near certain?", 0.997, volume=1_000, end_date="2030-12-31T00:00:00Z"),
            _market("Tick from zero?", 0.0005, volume=900, end_date="2030-12-31T00:00:00Z"),
            _market("Tick from one?", 0.9995, volume=800, end_date="2030-12-31T00:00:00Z"),
            _market("All but settled?", 0.9999999, volume=700, end_date="2030-12-31T00:00:00Z"),
        ]}]}
        with mock.patch.object(polymarket, "_request", return_value=search):
            out = polymarket.get_prediction_markets("anything", limit=10)
        for odds in ("Yes 0.3%", "Yes 99.7%", "Yes 0.05%", "Yes 99.95%", "Yes 99.99999%"):
            self.assertIn(odds, out)

    def test_weekly_change_omitted_when_absent(self):
        # "Open small?" has wk=None -> no 1-week clause on its line.
        with mock.patch.object(polymarket, "_request", return_value=_SEARCH):
            out = polymarket.get_prediction_markets("anything", limit=10)
        small_line = next(ln for ln in out.splitlines() if "Open small?" in ln)
        self.assertNotIn("1-week", small_line)

    def test_no_matches_reports_clearly(self):
        with mock.patch.object(polymarket, "_request", return_value={"events": []}):
            out = polymarket.get_prediction_markets("obscure ticker", limit=6)
        self.assertIn("No open prediction markets", out)


@pytest.mark.unit
class PolymarketHistoricalTests(unittest.TestCase):
    """Historical runs read point-in-time odds instead of withholding them."""

    @staticmethod
    def _market(question, *, start, end, closed=False, closed_time=None, volume=1_000):
        return {
            "question": question,
            "outcomes": '["Yes", "No"]',
            "clobTokenIds": '["yes-token", "no-token"]',
            "startDate": start,
            "endDate": end,
            "closed": closed,
            "closedTime": closed_time,
            "volumeNum": volume,
        }

    def test_only_markets_open_at_the_analysis_date_are_used(self):
        search = {"events": [{"markets": [
            self._market("Open then?", start="2026-01-01T00:00:00Z",
                         end="2026-12-31T00:00:00Z", volume=5_000),
            self._market("Starts later?", start="2026-07-01T00:00:00Z",
                         end="2026-12-31T00:00:00Z", volume=9_000),
            self._market("Already ended?", start="2025-01-01T00:00:00Z",
                         end="2026-05-01T00:00:00Z", volume=8_000),
            self._market("Closed early?", start="2025-01-01T00:00:00Z",
                         end="2026-12-31T00:00:00Z", closed=True,
                         closed_time="2026-05-15T00:00:00Z", volume=7_000),
        ]}]}
        observed = datetime(2026, 5, 31, 12, tzinfo=UTC)
        with mock.patch.object(polymarket, "_request", return_value=search), \
                mock.patch.object(polymarket, "_price_point", return_value=(0.4, observed)):
            out = polymarket.get_prediction_markets("anything", as_of_date="2026-06-01")
        self.assertIn("Open then?", out)
        self.assertNotIn("Starts later?", out)
        self.assertNotIn("Already ended?", out)
        self.assertNotIn("Closed early?", out)
        self.assertIn("as of 2026-06-01", out)
        self.assertIn("observed 2026-05-31", out)

    def test_weekly_change_is_computed_from_history(self):
        market = self._market("Open then?", start="2026-01-01T00:00:00Z",
                              end="2026-12-31T00:00:00Z")
        search = {"events": [{"markets": [market]}]}

        def price(token, instant):
            return (0.60 if instant >= datetime(2026, 6, 1, tzinfo=UTC) else 0.55,
                    datetime(2026, 5, 31, 12, tzinfo=UTC))

        with mock.patch.object(polymarket, "_request", return_value=search), \
                mock.patch.object(polymarket, "_price_point", side_effect=price):
            out = polymarket.get_prediction_markets("anything", as_of_date="2026-06-01")
        self.assertIn("1-week +5.0pp", out)

    def test_no_observation_reports_the_gap(self):
        market = self._market("Open then?", start="2026-01-01T00:00:00Z",
                              end="2026-12-31T00:00:00Z")
        with mock.patch.object(
            polymarket, "_request", return_value={"events": [{"markets": [market]}]}
        ), mock.patch.object(polymarket, "_price_point", return_value=None):
            out = polymarket.get_prediction_markets("anything", as_of_date="2026-06-01")
        self.assertIn("none had a price observation", out)


@pytest.mark.unit
class PolymarketResilienceTests(unittest.TestCase):
    def test_network_error_degrades_gracefully(self):
        # An external-service hiccup must not raise into the analyst.
        with mock.patch.object(
            polymarket, "_request", side_effect=requests.RequestException("boom")
        ):
            out = polymarket.get_prediction_markets("Fed rate cut")
        self.assertIn("unavailable", out.lower())
        self.assertIn("Fed rate cut", out)


@pytest.mark.unit
class PolymarketRoutingTests(unittest.TestCase):
    def setUp(self):
        config_module._config = copy.deepcopy(default_config.DEFAULT_CONFIG)

    def tearDown(self):
        config_module._config = copy.deepcopy(default_config.DEFAULT_CONFIG)

    def test_category_routes_to_polymarket(self):
        self.assertEqual(
            router.get_category_for_method("get_prediction_markets"),
            "prediction_markets",
        )
        set_config({"data_vendors": {"prediction_markets": "polymarket"}})
        with mock.patch.dict(
            router.VENDOR_METHODS,
            {"get_prediction_markets": {"polymarket": lambda *a, **k: "POLY_OK"}},
            clear=False,
        ):
            out = router.route_to_vendor("get_prediction_markets", "fed", 5)
        self.assertEqual(out, "POLY_OK")


if __name__ == "__main__":
    unittest.main()
