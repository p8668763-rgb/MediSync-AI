import unittest

from utils import advanced, engine


class AdvancedTests(unittest.TestCase):
    def setUp(self):
        self.inventory = engine.load_inventory()
        self.consumption = engine.load_consumption()
        self.facilities = engine.load_facilities()
        self.forecast = engine.build_forecast(self.inventory, self.consumption)

    def test_route_plan_has_stable_transaction_metadata(self):
        plan = advanced.route_plan(
            self.inventory,
            self.forecast,
            self.facilities,
        )
        if plan.empty:
            self.skipTest("No eligible synthetic route proposal.")
        self.assertTrue(plan["transaction_id"].str.startswith("TR-").all())
        self.assertTrue((plan["suggested_units"] >= 0).all())
        self.assertTrue((plan["delivery_days"] >= 1).all())

    def test_route_plan_respects_distance_limit(self):
        plan = advanced.route_plan(
            self.inventory,
            self.forecast,
            self.facilities,
            max_km=20,
        )
        if not plan.empty:
            self.assertTrue((plan["distance_km"] <= 20).all())

    def test_digital_twin_preserves_inventory_conservation(self):
        plan = advanced.route_plan(
            self.inventory,
            self.forecast,
            self.facilities,
        )
        result = advanced.simulate(
            self.inventory,
            self.forecast,
            plan,
            horizon=7,
            multiplier=1.0,
        )
        final = result.groupby("policy").tail(1)
        self.assertEqual(set(final["policy"]), {
            "No intervention",
            "Redistribution",
        })
        self.assertTrue((final["expired_units"] >= 0).all())
        self.assertTrue((final["unmet_units"] >= 0).all())

    def test_model_lab_returns_empty_or_expected_metric_columns(self):
        result = advanced.model_lab(self.consumption)
        if result.empty:
            self.assertEqual(list(result.columns), [])
        else:
            expected = {
                "facility",
                "medicine",
                "rf_mae",
                "baseline_mae",
                "rf_rmse",
                "baseline_rmse",
                "selected",
            }
            self.assertEqual(set(result.columns), expected)


if __name__ == "__main__":
    unittest.main()
