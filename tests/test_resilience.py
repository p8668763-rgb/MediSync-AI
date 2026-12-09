import unittest

from utils import engine
from utils.resilience import scenario


class ResilienceTests(unittest.TestCase):
    def setUp(self):
        self.inventory = engine.load_inventory()
        self.consumption = engine.load_consumption()
        self.facilities = engine.load_facilities()
        self.forecast = engine.build_forecast(
            self.inventory,
            self.consumption,
        )

    def test_resilience_scenario_is_reproducible_with_same_seed(self):
        first = scenario(
            self.inventory,
            self.forecast,
            self.facilities,
            14,
            1.5,
            None,
            0,
            1.0,
            42,
        )
        second = scenario(
            self.inventory,
            self.forecast,
            self.facilities,
            14,
            1.5,
            None,
            0,
            1.0,
            42,
        )
        self.assertTrue(first[0].equals(second[0]))
        self.assertTrue(first[1].equals(second[1]))
        self.assertEqual(set(first[2]), set(second[2]))

    def test_resilience_returns_four_expected_policies(self):
        summary, _, _, _, _ = scenario(
            self.inventory,
            self.forecast,
            self.facilities,
            14,
            1.5,
            None,
            0,
            1.0,
            42,
        )
        self.assertEqual(
            set(summary["policy"]),
            {"No intervention", "Procurement", "Redistribution", "Hybrid"},
        )

    def test_resilience_blocked_route_and_delay_remain_deterministic(self):
        names = self.facilities["facility"].tolist()
        blocked = (names[0], names[1])
        summary, _, _, _, _ = scenario(
            self.inventory,
            self.forecast,
            self.facilities,
            7,
            2.0,
            blocked,
            2,
            1.0,
            7,
        )
        self.assertEqual(len(summary), 4)
        self.assertTrue((summary["unmet"] >= 0).all())
        self.assertTrue((summary["waste"] >= 0).all())
        self.assertTrue((summary["cost"] >= 0).all())


if __name__ == "__main__":
    unittest.main()
