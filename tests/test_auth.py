import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest
from utils.auth import authorize_mutation, has_role


class HasRoleTests(unittest.TestCase):
    def test_role_matching_is_case_insensitive_and_admin_is_privileged(self):
        roles = {
            "manager@example.org": ["inventory_manager"],
            "admin@example.org": ["admin"],
        }

        self.assertTrue(has_role("MANAGER@example.org", roles, "inventory_manager"))
        self.assertFalse(has_role("manager@example.org", roles, "transfer_approver"))
        self.assertTrue(has_role("admin@example.org", roles, "transfer_approver"))

    def test_missing_or_malformed_role_assignments_are_denied(self):
        self.assertFalse(has_role("", {"": ["admin"]}, "inventory_manager"))
        self.assertFalse(has_role("user@example.org", {"user@example.org": None}, "admin"))
        self.assertFalse(has_role("user@example.org", [], "admin"))

    def test_authorization_is_deny_by_default(self):
        unauthenticated = {
            "auth_configured": True,
            "is_authenticated": False,
            "email": "",
            "role_mapping": {},
        }
        missing_config = {
            "auth_configured": False,
            "is_authenticated": True,
            "email": "user@example.org",
            "role_mapping": {"user@example.org": ["admin"]},
        }
        session_spoof = {
            "auth_configured": True,
            "is_authenticated": True,
            "email": "user@example.org",
            "role_mapping": {},
            "roles": ["admin"],
        }

        self.assertEqual(
            authorize_mutation(unauthenticated, "inventory_manager")["code"],
            "unauthenticated",
        )
        self.assertEqual(
            authorize_mutation(missing_config, "inventory_manager")["code"],
            "demo_read_only",
        )
        self.assertEqual(
            authorize_mutation(session_spoof, "inventory_manager")["code"],
            "forbidden",
        )

    def test_missing_empty_and_malformed_hospital_assignments_deny_access(self):
        hospital_names = ["Aster City Hospital", "Riverbend Medical Centre"]
        cases = [
            {"roles": ["inventory_manager"]},
            {"roles": ["inventory_manager"], "hospitals": []},
            {"roles": ["inventory_manager"], "hospitals": "not-a-list"},
            {"roles": ["inventory_manager"], "hospitals": ["Unknown Hospital"]},
        ]
        for assignment in cases:
            with self.subTest(assignment=assignment):
                context = {
                    "auth_configured": True,
                    "is_authenticated": True,
                    "email": "local@example.org",
                    "role_mapping": {"local@example.org": assignment},
                    "hospital_names": hospital_names,
                }
                result = authorize_mutation(
                    context,
                    "inventory_manager",
                    "Aster City Hospital",
                )
                self.assertFalse(result["ok"])
                self.assertEqual(result["code"], "hospital_forbidden")

    def test_required_admin_permission_is_rejected_but_admin_role_remains_privileged(self):
        context = {
            "auth_configured": True,
            "is_authenticated": True,
            "email": "admin@example.org",
            "role_mapping": {"admin@example.org": ["admin"]},
            "hospital_names": ["Aster City Hospital", "Riverbend Medical Centre"],
        }
        for required_role in ("inventory_manager", "transfer_approver"):
            self.assertTrue(authorize_mutation(context, required_role)["ok"])
        self.assertFalse(authorize_mutation(context, "admin")["ok"])

    def test_hospital_normalization_does_not_merge_distinct_hospitals(self):
        context = {
            "auth_configured": True,
            "is_authenticated": True,
            "email": "aster@example.org",
            "role_mapping": {
                "aster@example.org": {
                    "roles": ["inventory_manager"],
                    "hospitals": ["Aster City Hospital"],
                },
            },
            "hospital_names": ["Aster City Hospital", "AsterCity Hospital"],
        }
        self.assertTrue(
            authorize_mutation(
                context,
                "inventory_manager",
                "  ASTER CITY HOSPITAL  ",
            )["ok"]
        )
        self.assertFalse(
            authorize_mutation(
                context,
                "inventory_manager",
                "AsterCity Hospital",
            )["ok"]
        )

    def test_hospital_restrictions_and_admin_override(self):
        hospital_context = {
            "auth_configured": True,
            "is_authenticated": True,
            "email": "local@example.org",
            "role_mapping": {
                "local@example.org": {
                    "roles": ["inventory_manager"],
                    "hospitals": ["Aster City Hospital"],
                },
            },
            "hospital_names": ["Aster City Hospital", "Riverbend Medical Centre"],
        }
        admin_context = {
            "auth_configured": True,
            "is_authenticated": True,
            "email": "admin@example.org",
            "role_mapping": {"admin@example.org": ["admin"]},
        }

        self.assertTrue(
            authorize_mutation(
                hospital_context,
                "inventory_manager",
                "Aster City Hospital",
            )["ok"]
        )
        self.assertEqual(
            authorize_mutation(
                hospital_context,
                "inventory_manager",
                "Riverbend Medical Centre",
            )["code"],
            "hospital_forbidden",
        )
        self.assertTrue(
            authorize_mutation(
                admin_context,
                "transfer_approver",
                "Riverbend Medical Centre",
            )["ok"]
        )


class AppAuthorizationTests(unittest.TestCase):
    def test_inventory_edit_control_is_hidden_without_an_authenticated_role(self):
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        app = AppTest.from_file(str(app_path), default_timeout=60).run()
        app.radio[0].set_value("Inventory Management").run()

        self.assertFalse(app.exception)
        self.assertFalse(any(button.label == "Save inventory quantity" for button in app.button))


if __name__ == "__main__":
    unittest.main()
