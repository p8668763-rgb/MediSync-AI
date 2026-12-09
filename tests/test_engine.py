import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from utils import engine


def inventory_fixture():
    expiry = pd.Timestamp.today().normalize() + pd.Timedelta(days=90)
    return pd.DataFrame([
        {
            "facility": "Aster City Hospital",
            "medicine": "Medicine X",
            "quantity": 100,
            "batch": "SRC-01",
            "expiry_date": expiry,
            "daily_use": 2.0,
            "minimum_reserve": 10,
        },
        {
            "facility": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "quantity": 0,
            "batch": "DST-01",
            "expiry_date": expiry,
            "daily_use": 2.0,
            "minimum_reserve": 5,
        },
    ])


def authorized_context(role="admin", email="admin@example.org", hospitals=None):
    assignment = ["admin"] if role == "admin" else [role]
    if hospitals is not None:
        assignment = {"roles": assignment, "hospitals": hospitals}
    elif role != "admin":
        assignment = {
            "roles": assignment,
            "hospitals": [
                "Aster City Hospital",
                "Riverbend Medical Centre",
            ],
        }
    return {
        "auth_configured": True,
        "is_authenticated": True,
        "email": email,
        "role_mapping": {email: assignment},
        "hospital_names": [
            "Aster City Hospital",
            "Riverbend Medical Centre",
        ],
    }


class InventoryPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name)
        self.patches = (
            patch.object(engine, "DATA_DIR", str(self.data_dir)),
            patch.object(engine, "INVENTORY_PATH", str(self.data_dir / "inventory.csv")),
        )
        for patcher in self.patches:
            patcher.start()
        self.auth = authorized_context()
        engine.save_inventory(inventory_fixture(), self.auth)

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        self.temp_dir.cleanup()

    def test_unauthorized_inventory_and_transfer_mutations_are_denied(self):
        unauthenticated = {
            "auth_configured": True,
            "is_authenticated": False,
            "email": "",
            "role_mapping": {},
        }
        before = engine.load_inventory()
        before_ledger = engine.load_transfer_transactions()
        proposal = {
            "transaction_id": "TR-UNAUTHORIZED",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }

        with self.assertRaisesRegex(engine.AuthorizationError, "Authentication"):
            engine.update_inventory_quantity(
                "Aster City Hospital", "Medicine X", "SRC-01", 80,
                unauthenticated,
            )
        after_update = engine.load_inventory()
        with self.assertRaisesRegex(engine.AuthorizationError, "Authentication"):
            engine.approve_transfer(proposal, unauthenticated)
        after_transfer = engine.load_inventory()

        self.assertEqual(
            before.set_index("batch")["quantity"].to_dict(),
            after_update.set_index("batch")["quantity"].to_dict(),
        )
        self.assertEqual(
            before.set_index("batch")["quantity"].to_dict(),
            after_transfer.set_index("batch")["quantity"].to_dict(),
        )
        self.assertEqual(before_ledger, engine.load_transfer_transactions())

    def test_wrong_role_and_hospital_role_are_denied(self):
        wrong_role = authorized_context("transfer_approver")
        hospital_role = authorized_context(
            "inventory_manager",
            "local@example.org",
            ["Aster City Hospital"],
        )
        before = engine.load_inventory()

        with self.assertRaisesRegex(engine.AuthorizationError, "lacks permission"):
            engine.update_inventory_quantity(
                "Riverbend Medical Centre", "Medicine X", "DST-01", 12,
                wrong_role,
            )
        with self.assertRaisesRegex(engine.AuthorizationError, "hospital"):
            engine.update_inventory_quantity(
                "Riverbend Medical Centre", "Medicine X", "DST-01", 12,
                hospital_role,
            )

        self.assertEqual(
            before.set_index("batch")["quantity"].to_dict(),
            engine.load_inventory().set_index("batch")["quantity"].to_dict(),
        )

    def test_authorized_inventory_and_transfer_operations_succeed(self):
        inventory_context = authorized_context("inventory_manager")
        transfer_context = authorized_context("transfer_approver")
        proposal = {
            "transaction_id": "TR-AUTHORIZED-001",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }

        updated = engine.update_inventory_quantity(
            "Aster City Hospital", "Medicine X", "SRC-01", 100,
            inventory_context,
        )
        approved, message = engine.approve_transfer(proposal, transfer_context)

        self.assertEqual(int(updated["quantity"].sum()), 100)
        self.assertTrue(message.startswith("Simulated transfer completed"))
        self.assertEqual(int(approved["quantity"].sum()), 100)

    def test_inventory_updates_read_latest_values_and_save_atomically(self):
        engine.update_inventory_quantity(
            "Aster City Hospital", "Medicine X", "SRC-01", 80, self.auth
        )
        updated = engine.update_inventory_quantity(
            "Riverbend Medical Centre", "Medicine X", "DST-01", 12, self.auth
        )

        self.assertEqual(
            updated.set_index("batch")["quantity"].to_dict(),
            {"SRC-01": 80, "DST-01": 12},
        )
        self.assertEqual(list(self.data_dir.glob(".inventory-*.tmp")), [])

    def test_invalid_inventory_is_rejected_without_overwriting_saved_data(self):
        invalid = inventory_fixture()
        invalid.loc[0, "quantity"] = -1

        with self.assertRaisesRegex(ValueError, "must not contain negative values"):
            engine.save_inventory(invalid, self.auth)

        saved = engine.load_inventory()
        self.assertEqual(int(saved.loc[saved["batch"] == "SRC-01", "quantity"].iloc[0]), 100)

    def test_duplicate_batches_and_invalid_expiry_dates_are_rejected(self):
        duplicated = pd.concat([inventory_fixture(), inventory_fixture().iloc[[0]]])
        invalid_date = inventory_fixture()
        invalid_date.loc[0, "expiry_date"] = pd.NaT

        with self.assertRaisesRegex(ValueError, "duplicate"):
            engine.save_inventory(duplicated, self.auth)
        with self.assertRaisesRegex(ValueError, "invalid expiry date"):
            engine.save_inventory(invalid_date, self.auth)

    def test_transfer_approval_preserves_total_stock(self):
        proposal = {
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }

        updated, message = engine.approve_transfer(proposal, self.auth)

        self.assertTrue(message.startswith("Simulated transfer completed"))
        self.assertEqual(int(updated["quantity"].sum()), 100)
        self.assertEqual(int(engine.load_inventory()["quantity"].sum()), 100)

    def test_duplicate_transfer_approval_is_idempotent(self):
        proposal = {
            "transaction_id": "TR-DUPLICATE-001",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }

        first, first_message = engine.approve_transfer(proposal, self.auth)
        second, second_message = engine.approve_transfer(proposal, self.auth)

        self.assertTrue(first_message.startswith("Simulated transfer completed"))
        self.assertTrue(second_message.startswith("Transfer already completed"))
        self.assertEqual(int(first["quantity"].sum()), 100)
        self.assertEqual(first.set_index("batch")["quantity"].to_dict(),
                         second.set_index("batch")["quantity"].to_dict())

    def test_concurrent_duplicate_transfer_approval_executes_once(self):
        proposal = {
            "transaction_id": "TR-CONCURRENT-001",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }
        results = []
        barrier = threading.Barrier(2)

        def approve():
            barrier.wait()
            results.append(engine.approve_transfer(proposal, self.auth))

        threads = [threading.Thread(target=approve) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        saved = engine.load_inventory()
        self.assertEqual(int(saved["quantity"].sum()), 100)
        self.assertEqual(
            int(saved.loc[saved["batch"] == "SRC-01", "quantity"].iloc[0]),
            90,
        )
        self.assertEqual(
            int(saved.loc[saved["facility"] == "Riverbend Medical Centre", "quantity"].sum()),
            10,
        )
        messages = [message for _, message in results]
        self.assertEqual(
            sum(message.startswith("Simulated transfer completed") for message in messages),
            1,
        )

    def test_pending_transfer_record_recovers_inventory_after_partial_failure(self):
        proposal = {
            "transaction_id": "TR-PENDING-001",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }
        updated, message = engine.apply_transfer(
            engine.load_inventory(), proposal, self.auth
        )
        pending = {
            "TR-PENDING-001": {
                "transaction_id": "TR-PENDING-001",
                "status": "pending",
                "proposal": proposal,
                "inventory_csv": updated.to_csv(index=False),
                "pre_inventory_csv": engine.load_inventory().to_csv(index=False),
                "pre_stock_total": 100,
                "message": message,
                "post_stock_total": int(updated["quantity"].sum()),
            }
        }
        engine._write_transfer_ledger(pending)

        recovered, recovered_message = engine.approve_transfer(proposal, self.auth)

        self.assertTrue(recovered_message.startswith("Transfer already completed"))
        self.assertEqual(int(recovered["quantity"].sum()), 100)
        self.assertEqual(
            int(recovered.loc[recovered["batch"] == "SRC-01", "quantity"].iloc[0]),
            90,
        )
        ledger = engine.load_transfer_transactions()
        self.assertEqual(ledger["TR-PENDING-001"]["status"], "completed")

    def test_failed_pending_inventory_write_can_be_replayed(self):
        proposal = {
            "transaction_id": "TR-FAILED-WRITE-001",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }

        with patch.object(engine, "_write_inventory_locked",
                          side_effect=OSError("simulated persistence failure")):
            with self.assertRaisesRegex(OSError, "simulated persistence failure"):
                engine.approve_transfer(proposal, self.auth)

        recovered, recovered_message = engine.approve_transfer(proposal, self.auth)
        self.assertTrue(recovered_message.startswith("Transfer already completed"))
        self.assertEqual(int(recovered["quantity"].sum()), 100)

    def test_two_sessions_reconcile_to_persisted_inventory(self):
        session_a = {}
        session_b = {}

        inventory_a, changed_a = engine.reconcile_inventory_session(session_a)
        inventory_b, changed_b = engine.reconcile_inventory_session(session_b)
        self.assertFalse(changed_a)
        self.assertFalse(changed_b)
        self.assertEqual(
            inventory_a.set_index("batch")["quantity"].to_dict(),
            inventory_b.set_index("batch")["quantity"].to_dict(),
        )

        engine.update_inventory_quantity(
            "Aster City Hospital", "Medicine X", "SRC-01", 75, self.auth
        )
        reconciled_b, changed_b = engine.reconcile_inventory_session(session_b)

        self.assertTrue(changed_b)
        self.assertEqual(
            int(reconciled_b.loc[reconciled_b["batch"] == "SRC-01", "quantity"].iloc[0]),
            75,
        )

    def test_stale_transfer_proposal_is_rejected_without_modification(self):
        proposal = {
            "transaction_id": "TR-STALE-001",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
            "source_available_quantity": 99,
            "source_available_surplus": 50,
            "destination_available_quantity": 0,
        }
        before = engine.load_inventory()

        rejected, message = engine.approve_transfer(proposal, self.auth)

        self.assertIn("Validation failed [", message)
        self.assertIn("Stale transfer proposal", message)
        self.assertEqual(
            before.set_index("batch")["quantity"].to_dict(),
            rejected.set_index("batch")["quantity"].to_dict(),
        )

    def test_concurrent_distinct_transfers_compete_for_limited_stock(self):
        proposal_a = {
            "transaction_id": "TR-COMPETE-A",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 60,
        }
        proposal_b = {
            "transaction_id": "TR-COMPETE-B",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 60,
        }
        results = []
        barrier = threading.Barrier(2)

        def approve(proposal):
            barrier.wait()
            results.append(engine.approve_transfer(proposal, self.auth))

        threads = [
            threading.Thread(target=approve, args=(proposal_a,)),
            threading.Thread(target=approve, args=(proposal_b,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        saved = engine.load_inventory()
        successful = [
            message for _, message in results
            if message.startswith("Simulated transfer completed")
        ]
        blocked = [
            message for _, message in results
            if (
                message.startswith("Transfer blocked")
                or message.startswith("Stale transfer proposal")
                or message.startswith("Validation failed")
            )
        ]
        self.assertEqual(len(successful), 1)
        self.assertEqual(len(blocked), 1)
        self.assertEqual(int(saved["quantity"].sum()), 100)
        self.assertGreaterEqual(
            int(saved.loc[saved["batch"] == "SRC-01", "quantity"].iloc[0]),
            10,
        )

    def test_new_identical_transfer_has_a_new_transaction_id_after_mutation(self):
        proposal = {
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
            "inventory_revision": engine.inventory_revision(engine.load_inventory()),
        }
        first_id = engine.create_transfer_transaction_id(proposal)
        engine.update_inventory_quantity(
            "Aster City Hospital", "Medicine X", "SRC-01", 80, self.auth
        )
        proposal["inventory_revision"] = engine.inventory_revision(engine.load_inventory())
        second_id = engine.create_transfer_transaction_id(proposal)

        self.assertNotEqual(first_id, second_id)

    def test_pending_recovery_does_not_overwrite_newer_inventory(self):
        proposal = {
            "transaction_id": "TR-NEWER-INVENTORY",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }
        updated, message = engine.apply_transfer(
            engine.load_inventory(), proposal, self.auth
        )
        pre_inventory = engine.load_inventory()
        pending = {
            "TR-NEWER-INVENTORY": {
                "transaction_id": "TR-NEWER-INVENTORY",
                "status": "pending",
                "proposal": proposal,
                "inventory_csv": updated.to_csv(index=False),
                "pre_inventory_csv": pre_inventory.to_csv(index=False),
                "pre_stock_total": int(pre_inventory["quantity"].sum()),
                "message": message,
            }
        }
        engine._write_transfer_ledger(pending)
        engine.update_inventory_quantity(
            "Aster City Hospital", "Medicine X", "SRC-01", 75, self.auth
        )

        result, recovery_message = engine.approve_transfer(proposal, self.auth)

        self.assertIn("inventory changed", recovery_message)
        self.assertEqual(
            int(result.loc[result["batch"] == "SRC-01", "quantity"].iloc[0]),
            75,
        )
        ledger = engine.load_transfer_transactions()
        self.assertEqual(ledger["TR-NEWER-INVENTORY"]["status"], "stale")

    def test_table_driven_invalid_transfer_requests_do_not_mutate_state(self):
        valid = {
            "transaction_id": "TR-INVALID-TABLE",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }
        cases = [
            ("missing_field", {key: value for key, value in valid.items()
                              if key != "medicine"}),
            ("malformed_request", None),
            ("invalid_hospital", dict(valid, source="Unknown Hospital")),
            ("invalid_hospital", dict(valid, destination="Unknown Hospital")),
            ("invalid_medicine", dict(valid, medicine="Unknown Medicine")),
            ("invalid_batch", dict(valid, batch="UNKNOWN-BATCH")),
            ("invalid_quantity", dict(valid, suggested_units=-1)),
            ("invalid_quantity", dict(valid, suggested_units=0)),
            ("invalid_quantity", dict(valid, suggested_units=10.5)),
            ("invalid_quantity", dict(valid, suggested_units=float("nan"))),
            ("invalid_quantity", dict(valid, suggested_units=float("inf"))),
            ("invalid_quantity", dict(valid, suggested_units=True)),
            ("invalid_quantity", dict(valid, suggested_units="10")),
            ("same_hospital", dict(valid, destination="Aster City Hospital")),
            ("invalid_quantity", dict(valid, suggested_units=100001)),
        ]

        for label, proposal in cases:
            with self.subTest(label=label, proposal=proposal):
                before = engine.load_inventory()
                before_ledger = engine.load_transfer_transactions()
                rejected, message = engine.approve_transfer(proposal, self.auth)
                after = engine.load_inventory()
                after_ledger = engine.load_transfer_transactions()

                self.assertIn("Validation failed", message)
                self.assertEqual(
                    before.set_index("batch")["quantity"].to_dict(),
                    rejected.set_index("batch")["quantity"].to_dict(),
                )
                self.assertEqual(
                    before.set_index("batch")["quantity"].to_dict(),
                    after.set_index("batch")["quantity"].to_dict(),
                )
                self.assertEqual(before_ledger, after_ledger)

    def test_expired_and_reserve_violation_requests_are_rejected(self):
        expired_inventory = inventory_fixture()
        expired_inventory.loc[0, "expiry_date"] = pd.Timestamp.today().normalize()
        expired_inventory.loc[0, "quantity"] = 100

        reserve_inventory = inventory_fixture()
        reserve_inventory.loc[0, "quantity"] = 10
        reserve_inventory.loc[0, "minimum_reserve"] = 10

        cases = [
            ("expired_batch", expired_inventory),
            ("reserve_violation", reserve_inventory),
        ]
        for code, inventory in cases:
            with self.subTest(code=code):
                proposal = {
                    "source": "Aster City Hospital",
                    "destination": "Riverbend Medical Centre",
                    "medicine": "Medicine X",
                    "batch": "SRC-01",
                    "suggested_units": 10,
                }
                validation = engine.validate_transfer_proposal(inventory, proposal)
                self.assertFalse(validation["ok"])
                self.assertEqual(validation["code"], code)

    def test_legitimate_transfer_remains_valid_and_conserves_inventory(self):
        proposal = {
            "transaction_id": "TR-VALID-001",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }
        before = engine.load_inventory()
        updated, message = engine.approve_transfer(proposal, self.auth)

        self.assertTrue(message.startswith("Simulated transfer completed"))
        self.assertEqual(int(before["quantity"].sum()), int(updated["quantity"].sum()))
        self.assertEqual(
            int(updated.loc[updated["batch"] == "SRC-01", "quantity"].iloc[0]),
            90,
        )

    def test_table_driven_invalid_inventory_updates_do_not_mutate_state(self):
        cases = [
            ("facility", "Unknown Hospital", "Medicine X", "SRC-01", 50),
            ("medicine", "Aster City Hospital", "Unknown Medicine", "SRC-01", 50),
            ("batch", "Aster City Hospital", "Medicine X", "UNKNOWN-BATCH", 50),
            ("quantity", "Aster City Hospital", "Medicine X", "SRC-01", -1),
            ("quantity", "Aster City Hospital", "Medicine X", "SRC-01", 0.5),
            ("quantity", "Aster City Hospital", "Medicine X", "SRC-01", True),
            ("quantity", "Aster City Hospital", "Medicine X", "SRC-01", float("nan")),
            ("quantity", "Aster City Hospital", "Medicine X", "SRC-01", 100001),
        ]
        for field, facility, medicine, batch, quantity in cases:
            with self.subTest(field=field, quantity=quantity):
                before = engine.load_inventory()
                with self.assertRaises(ValueError):
                    engine.update_inventory_quantity(
                        facility, medicine, batch, quantity, self.auth
                    )
                after = engine.load_inventory()
                self.assertEqual(
                    before.set_index("batch")["quantity"].to_dict(),
                    after.set_index("batch")["quantity"].to_dict(),
                )

    def test_malformed_transaction_ledger_is_rejected_without_inventory_change(self):
        ledger_path = engine._transfer_ledger_path()
        with open(ledger_path, "w", encoding="utf-8") as ledger_file:
            ledger_file.write("{not-json")
        before = engine.load_inventory()
        proposal = {
            "transaction_id": "TR-MALFORMED-LEDGER",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }

        with self.assertRaisesRegex(ValueError, "ledger"):
            engine.approve_transfer(proposal, self.auth)

        after = engine.load_inventory()
        self.assertEqual(
            before.set_index("batch")["quantity"].to_dict(),
            after.set_index("batch")["quantity"].to_dict(),
        )
        with open(ledger_path, "w", encoding="utf-8") as ledger_file:
            ledger_file.write("{}")

    def test_pending_transaction_missing_inventory_snapshot_is_rejected(self):
        proposal = {
            "transaction_id": "TR-MISSING-SNAPSHOT",
            "source": "Aster City Hospital",
            "destination": "Riverbend Medical Centre",
            "medicine": "Medicine X",
            "batch": "SRC-01",
            "suggested_units": 10,
        }
        engine._write_transfer_ledger({
            "TR-MISSING-SNAPSHOT": {
                "transaction_id": "TR-MISSING-SNAPSHOT",
                "status": "pending",
                "proposal": proposal,
            }
        })
        before = engine.load_inventory()

        with self.assertRaisesRegex(ValueError, "recoverable inventory"):
            engine.approve_transfer(proposal, self.auth)

        after = engine.load_inventory()
        self.assertEqual(
            before.set_index("batch")["quantity"].to_dict(),
            after.set_index("batch")["quantity"].to_dict(),
        )

    def test_forecast_procurement_and_transfer_totals_are_consistent(self):
        inventory = engine.load_inventory()
        consumption = engine.load_consumption()
        forecast = engine.build_forecast(inventory, consumption)
        procurement = engine.build_procurement(inventory, forecast)

        for row in procurement.itertuples():
            target = engine.calculate_procurement_target(
                row.avg_daily_use,
                row.lead_time_days,
                forecast.loc[
                    (forecast["facility"] == row.facility)
                    & (forecast["medicine"] == row.medicine),
                    "minimum_reserve",
                ].iloc[0],
            )
            order = engine.calculate_suggested_order(target, row.quantity)
            self.assertEqual(row.target_stock, target)
            self.assertEqual(row.suggested_order, order)
            self.assertGreaterEqual(row.suggested_order, 0)


class ForecastTests(unittest.TestCase):
    def test_procurement_normal_and_zero_demand_expected_values(self):
        self.assertEqual(
            engine.calculate_procurement_target(2.0, 3, 10),
            44,
        )
        self.assertEqual(
            engine.calculate_procurement_target(0, 0, 5),
            5,
        )

    def test_procurement_fractional_and_rounding_boundaries(self):
        self.assertEqual(
            engine.calculate_procurement_target(0.5, 1, 0),
            8,
        )
        self.assertEqual(
            engine.calculate_procurement_target(0.5, 0.5, 0),
            8,
        )
        self.assertEqual(
            engine.calculate_procurement_target(0.25, 3, 1),
            6,
        )

    def test_procurement_insufficient_and_excess_inventory(self):
        self.assertEqual(engine.calculate_suggested_order(44, 20), 24)
        self.assertEqual(engine.calculate_suggested_order(44, 44), 0)
        self.assertEqual(engine.calculate_suggested_order(44, 100), 0)

    def test_procurement_rejects_invalid_numerical_values(self):
        invalid_targets = [
            (-1, 3, 10),
            (2, -1, 10),
            (2, 3, -1),
            (True, 3, 10),
            (float("nan"), 3, 10),
            (float("inf"), 3, 10),
            ("two", 3, 10),
        ]
        for values in invalid_targets:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    engine.calculate_procurement_target(*values)

        for quantity in (-1, 10.5, True, float("nan"), float("inf"), "ten"):
            with self.subTest(quantity=quantity):
                with self.assertRaises(ValueError):
                    engine.calculate_suggested_order(44, quantity)

    def test_missing_and_invalid_consumption_history_is_rejected(self):
        inventory = inventory_fixture().iloc[[0]].copy()
        valid = pd.DataFrame({
            "facility": ["Aster City Hospital"] * 30,
            "medicine": ["Medicine X"] * 30,
            "day": list(range(1, 31)),
            "units_used": [2.0] * 30,
        })

        missing = valid.drop(columns=["units_used"])
        with self.assertRaisesRegex(ValueError, "missing required columns"):
            engine.build_forecast(inventory, missing)

        invalid = valid.copy()
        invalid.loc[0, "units_used"] = float("nan")
        with self.assertRaisesRegex(ValueError, "invalid day or units_used"):
            engine.build_forecast(inventory, invalid)

        negative = valid.copy()
        negative.loc[0, "units_used"] = -1
        with self.assertRaisesRegex(ValueError, "non-negative"):
            engine.build_forecast(inventory, negative)

        empty = valid.iloc[0:0].copy()
        with self.assertRaisesRegex(ValueError, "must not be empty"):
            engine.build_forecast(inventory, empty)

    def test_forecast_and_procurement_share_weighted_recent_demand(self):
        inventory = inventory_fixture().iloc[[0]].copy()
        consumption = pd.DataFrame({
            "facility": ["Aster City Hospital"] * 30,
            "medicine": ["Medicine X"] * 30,
            "day": list(range(1, 31)),
            "units_used": [0] * 20 + [10] * 10,
        })

        forecast = engine.build_forecast(inventory, consumption)
        procurement = engine.build_procurement(inventory, forecast)

        self.assertAlmostEqual(float(forecast.iloc[0]["daily_use"]), 8.0)
        self.assertAlmostEqual(float(procurement.iloc[0]["avg_daily_use"]), 8.0)

    def test_expired_quantity_is_excluded_from_stockout_forecast(self):
        inventory = inventory_fixture().iloc[[0]].copy()
        inventory.loc[0, "quantity"] = 20
        inventory.loc[0, "expiry_date"] = pd.Timestamp.today().normalize() - pd.Timedelta(days=1)
        inventory.loc[1] = inventory.iloc[0]
        inventory.loc[1, "batch"] = "CURRENT"
        inventory.loc[1, "quantity"] = 5
        inventory.loc[1, "expiry_date"] = pd.Timestamp.today().normalize() + pd.Timedelta(days=20)
        consumption = pd.DataFrame({
            "facility": ["Aster City Hospital"],
            "medicine": ["Medicine X"],
            "day": [1],
            "units_used": [2],
        })

        forecast = engine.build_forecast(inventory, consumption)

        self.assertEqual(int(forecast.iloc[0]["quantity"]), 5)


if __name__ == "__main__":
    unittest.main()
