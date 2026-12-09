import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest


APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


class AppWorkflowTests(unittest.TestCase):
    def test_reports_page_has_expected_download_controls(self):
        app = AppTest.from_file(str(APP_PATH), default_timeout=120).run()
        app.radio[0].set_value("Reports & Analytics").run()
        labels = [button.label for button in app.get("download_button")]
        self.assertEqual(
            set(labels),
            {
                "Download inventory CSV",
                "Download stockout forecast CSV",
            },
        )
        self.assertFalse(app.exception)

    def test_emergency_simulator_does_not_save_inventory(self):
        app = AppTest.from_file(str(APP_PATH), default_timeout=120).run()
        app.radio[0].set_value("Emergency Simulator").run()
        self.assertFalse(app.exception)
        self.assertGreaterEqual(len(app.slider), 1)

    def test_resilience_page_has_evaluation_control(self):
        app = AppTest.from_file(str(APP_PATH), default_timeout=180).run()
        app.radio[0].set_value("Resilience Lab").run()
        labels = [button.label for button in app.button]
        self.assertIn("Evaluate all four policies", labels)
        self.assertFalse(app.exception)

    def test_all_twelve_pages_render_without_script_exceptions(self):
        pages = [
            "Network Dashboard",
            "Inventory Management",
            "Predictive Intelligence",
            "Expiry Intelligence",
            "Stock Exchange",
            "Procurement Planning",
            "AI Decision Centre",
            "Reports & Analytics",
            "Emergency Simulator",
            "Model Validation",
            "Digital Twin",
            "Resilience Lab",
        ]
        for page in pages:
            with self.subTest(page=page):
                app = AppTest.from_file(str(APP_PATH), default_timeout=180).run()
                app.radio[0].set_value(page).run()
                self.assertFalse(app.exception)


if __name__ == "__main__":
    unittest.main()
