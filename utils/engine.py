from contextlib import contextmanager
import hashlib
import io
import json
import os
import tempfile
import pandas as pd
import numpy as np
from datetime import date, timedelta
from utils.auth import authorize_mutation

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
INVENTORY_PATH = os.path.join(DATA_DIR, "inventory.csv")
PROCUREMENT_BUFFER_DAYS = 14
INVENTORY_COLUMNS = {
    "facility", "medicine", "quantity", "batch", "expiry_date",
    "daily_use", "minimum_reserve",
}
TRANSFER_LEDGER_PATH = os.path.join(DATA_DIR, "transfer_transactions.json")
TRANSFER_LEDGER_COLUMNS = (
    "transaction_id", "status", "proposal", "inventory_csv",
    "message", "post_stock_total",
)
MAX_MEDICINE_UNITS = 100000


class AuthorizationError(PermissionError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message

    def to_dict(self):
        return {"ok": False, "code": self.code, "message": self.message}


class TransferValidationError(ValueError):
    def __init__(self, code, field, message):
        super().__init__(message)
        self.code = code
        self.field = field
        self.message = message

    def to_dict(self):
        return {
            "ok": False,
            "code": self.code,
            "field": self.field,
            "message": self.message,
        }


def validate_transfer_proposal(inventory, proposal):
    if not isinstance(proposal, dict):
        return TransferValidationError(
            "malformed_request", "proposal", "Transfer proposal must be an object."
        ).to_dict()

    required = ("source", "destination", "medicine", "batch", "suggested_units")
    missing = [field for field in required if field not in proposal]
    if missing:
        return TransferValidationError(
            "missing_field", missing[0],
            f"Missing required transfer field: {missing[0]}.",
        ).to_dict()

    source = proposal["source"]
    destination = proposal["destination"]
    medicine = proposal["medicine"]
    batch = proposal["batch"]
    raw_units = proposal["suggested_units"]

    for field, value in (
        ("source", source), ("destination", destination),
        ("medicine", medicine), ("batch", batch),
    ):
        if not isinstance(value, str) or not value.strip():
            return TransferValidationError(
                "invalid_type", field, f"{field} must be a non-empty string."
            ).to_dict()

    allowed_hospitals = set(load_facilities()["facility"].tolist())
    if source not in allowed_hospitals:
        return TransferValidationError(
            "invalid_hospital", "source", "Source hospital is not recognized."
        ).to_dict()
    if destination not in allowed_hospitals:
        return TransferValidationError(
            "invalid_hospital", "destination", "Destination hospital is not recognized."
        ).to_dict()
    if source == destination:
        return TransferValidationError(
            "same_hospital", "destination",
            "Source and destination hospitals must be different.",
        ).to_dict()

    if not isinstance(inventory, pd.DataFrame):
        return TransferValidationError(
            "malformed_inventory", "inventory", "Inventory data is unavailable."
        ).to_dict()
    known_medicines = set(inventory["medicine"].dropna().astype(str))
    if medicine not in known_medicines:
        return TransferValidationError(
            "invalid_medicine", "medicine", "Medicine is not present in inventory."
        ).to_dict()

    if (
        isinstance(raw_units, (bool, np.bool_))
        or not isinstance(raw_units, (int, np.integer))
    ):
        return TransferValidationError(
            "invalid_quantity", "suggested_units",
            "Quantity must be a positive whole number.",
        ).to_dict()
    units = int(raw_units)
    if units <= 0:
        return TransferValidationError(
            "invalid_quantity", "suggested_units",
            "Quantity must be greater than zero.",
        ).to_dict()
    if units > MAX_MEDICINE_UNITS:
        return TransferValidationError(
            "invalid_quantity", "suggested_units",
            f"Quantity exceeds the maximum of {MAX_MEDICINE_UNITS:,} units.",
        ).to_dict()

    source_rows = inventory[
        (inventory["facility"] == source)
        & (inventory["medicine"] == medicine)
        & (inventory["batch"] == batch)
    ]
    if len(source_rows) != 1:
        return TransferValidationError(
            "invalid_batch", "batch",
            "The medicine batch is not available at the source hospital.",
        ).to_dict()
    source_row = source_rows.iloc[0]

    expiry = pd.Timestamp(source_row["expiry_date"])
    if expiry.date() <= date.today():
        return TransferValidationError(
            "expired_batch", "batch", "The source batch is expired."
        ).to_dict()
    if expiry.date() <= date.today() + timedelta(days=14):
        return TransferValidationError(
            "ineligible_batch", "batch",
            "The source batch expires within 14 days and cannot be transferred.",
        ).to_dict()

    available = int(source_row["quantity"])
    if units > available:
        return TransferValidationError(
            "insufficient_stock", "suggested_units",
            "The source batch has insufficient available stock.",
        ).to_dict()

    same_facility_rows = inventory[
        (inventory["facility"] == source)
        & (inventory["medicine"] == medicine)
        & (pd.to_datetime(inventory["expiry_date"]).dt.date > date.today())
    ]
    remaining = int(same_facility_rows["quantity"].sum()) - units
    reserve = int(same_facility_rows["minimum_reserve"].max())
    if remaining < reserve:
        return TransferValidationError(
            "reserve_violation", "suggested_units",
            "The transfer would reduce source stock below its safety reserve.",
        ).to_dict()

    destination_rows = inventory[
        (inventory["facility"] == destination)
        & (inventory["medicine"] == medicine)
    ]
    if destination_rows.empty:
        return TransferValidationError(
            "invalid_destination", "destination",
            "The destination hospital does not have a record for this medicine.",
        ).to_dict()

    stale_error = _validate_stale_transfer_proposal(inventory, proposal)
    if stale_error:
        code = "stale_proposal"
        if stale_error.startswith("Stale transfer proposal: source quantity"):
            code = "stale_source_quantity"
        return TransferValidationError(
            code, "proposal", stale_error
        ).to_dict()

    return {
        "ok": True,
        "code": "valid",
        "field": None,
        "message": "Transfer proposal is valid.",
    }


def create_transfer_transaction_id(proposal):
    canonical = {
        key: proposal.get(key)
        for key in (
            "source", "destination", "medicine", "batch",
            "suggested_units", "inventory_revision",
        )
    }
    payload = json.dumps(canonical, sort_keys=True, default=str)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"TR-{digest[:16]}"


def _ensure_transfer_transaction_id(proposal):
    if not isinstance(proposal, dict):
        raise ValueError("Transfer proposal must be an object.")
    transaction_id = proposal.get("transaction_id")
    if not isinstance(transaction_id, str) or not transaction_id.strip():
        transaction_id = create_transfer_transaction_id(proposal)
    return transaction_id.strip()


def inventory_revision(inventory):
    df = _validate_inventory(inventory)
    ordered = df.sort_values(
        ["facility", "medicine", "batch"],
        kind="stable",
    ).reset_index(drop=True)
    payload = ordered.to_csv(index=False, date_format="%Y-%m-%d")
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def reconcile_inventory_session(session_state):
    persisted = load_inventory()
    revision = inventory_revision(persisted)
    previous = session_state.get("inventory")
    changed = previous is not None and inventory_revision(previous) != revision
    session_state["inventory"] = persisted
    session_state["inventory_revision"] = revision
    if changed:
        session_state["inventory_changed"] = True
        session_state.pop("resilience_result", None)
        session_state.pop("resilience_settings", None)
    else:
        session_state["inventory_changed"] = False
    return persisted, changed


def _transfer_ledger_path():
    return os.path.join(DATA_DIR, "transfer_transactions.json")


def _read_transfer_ledger():
    path = _transfer_ledger_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as ledger_file:
            ledger = json.load(ledger_file)
    except (json.JSONDecodeError, OSError) as error:
        raise ValueError(f"Transfer ledger could not be read: {error}") from error
    if not isinstance(ledger, dict):
        raise ValueError("Transfer ledger is invalid.")
    return ledger


def _write_transfer_ledger(ledger):
    os.makedirs(DATA_DIR, exist_ok=True)
    path = _transfer_ledger_path()
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=DATA_DIR,
            prefix=".transfer-ledger-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = temporary_file.name
            json.dump(ledger, temporary_file, sort_keys=True)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def load_transfer_transactions():
    return _read_transfer_ledger()


def proposal_signature(proposal):
    if not isinstance(proposal, dict):
        return None
    canonical = {
        key: proposal.get(key)
        for key in ("source", "destination", "medicine", "batch", "suggested_units")
    }
    payload = json.dumps(canonical, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@contextmanager
def _inventory_lock():
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(f"{INVENTORY_PATH}.lock", "a+b") as lock_file:
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0)
            if not lock_file.read(1):
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _validate_inventory(inventory):
    if not isinstance(inventory, pd.DataFrame):
        raise TypeError("Inventory must be a pandas DataFrame.")
    missing = INVENTORY_COLUMNS.difference(inventory.columns)
    if missing:
        raise ValueError(f"Inventory is missing required columns: {', '.join(sorted(missing))}.")

    df = inventory.copy()
    for column in ("facility", "medicine", "batch"):
        df[column] = df[column].astype("string").str.strip()
        if df[column].isna().any() or df[column].eq("").any():
            raise ValueError(f"Inventory column '{column}' must not contain blank values.")
    allowed_facilities = set(load_facilities()["facility"])
    unknown_facilities = set(df["facility"]) - allowed_facilities
    if unknown_facilities:
        raise ValueError("Inventory contains an unknown facility.")

    df["expiry_date"] = pd.to_datetime(df["expiry_date"], errors="coerce")
    if df["expiry_date"].isna().any():
        raise ValueError("Inventory contains an invalid expiry date.")
    for column in ("quantity", "daily_use", "minimum_reserve"):
        df[column] = pd.to_numeric(df[column], errors="coerce")
        if df[column].isna().any() or not np.isfinite(df[column]).all():
            raise ValueError(f"Inventory column '{column}' must contain finite numeric values.")
        if (df[column] < 0).any():
            raise ValueError(f"Inventory column '{column}' must not contain negative values.")
    if (df["quantity"] % 1 != 0).any() or (df["minimum_reserve"] % 1 != 0).any():
        raise ValueError("Inventory quantities and minimum reserves must be whole numbers.")
    if (df["quantity"] > MAX_MEDICINE_UNITS).any():
        raise ValueError(
            f"Inventory quantities must not exceed {MAX_MEDICINE_UNITS:,} units."
        )

    if df.duplicated(["facility", "medicine", "batch"]).any():
        raise ValueError("Inventory contains duplicate facility, medicine, and batch records.")
    return df


def _write_inventory_locked(inventory):
    inventory = _validate_inventory(inventory)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=DATA_DIR,
            prefix=".inventory-", suffix=".tmp", delete=False,
        ) as temporary_file:
            temporary_path = temporary_file.name
            inventory.to_csv(temporary_file, index=False)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, INVENTORY_PATH)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _read_inventory():
    return _validate_inventory(pd.read_csv(INVENTORY_PATH))

def load_facilities():
    return pd.DataFrame([
        {"facility":"Aster City Hospital","city":"Dehradun","lead_time_days":3,"safety_factor":1.5},
        {"facility":"Riverbend Medical Centre","city":"Rishikesh","lead_time_days":4,"safety_factor":1.5},
        {"facility":"North Valley Hospital","city":"Haridwar","lead_time_days":2,"safety_factor":1.4},
        {"facility":"Himalayan Care Institute","city":"Roorkee","lead_time_days":5,"safety_factor":1.6},
        {"facility":"GreenCross General Hospital","city":"Saharanpur","lead_time_days":3,"safety_factor":1.5},
    ])

def load_inventory():
    if os.path.exists(INVENTORY_PATH):
        return _read_inventory()
    rows = []
    base = date.today()
    stocks = {
        "Medicine X":[5,100,20,40,12],
        "Medicine Y":[80,10,15,30,60],
        "Medicine Z":[20,15,120,25,10],
        "Medicine P":[35,45,18,70,22],
        "Medicine Q":[12,25,55,16,40],
    }
    facilities = load_facilities()["facility"].tolist()
    for med, quantities in stocks.items():
        for i, facility in enumerate(facilities):
            days = [18,120,65,35,210][(i + len(med)) % 5]
            rows.append({
                "facility":facility, "medicine":med, "quantity":quantities[i],
                "batch":f"{med.replace(' ','')}-{i+1:02d}",
                "expiry_date":base + timedelta(days=days),
                "daily_use":float({"Medicine X":[2.0,3.0,1.0,1.2,1.0],
                                   "Medicine Y":[2.0,1.0,1.0,1.5,2.0],
                                   "Medicine Z":[1.0,1.0,2.0,1.0,1.0],
                                   "Medicine P":[1.5,1.0,1.0,2.0,1.0],
                                   "Medicine Q":[1.0,1.0,1.5,1.0,1.5]}[med][i]),
                "minimum_reserve":int(max(5, quantities[i] * 0.2)),
            })
    df = _validate_inventory(pd.DataFrame(rows))
    with _inventory_lock():
        if os.path.exists(INVENTORY_PATH):
            return _read_inventory()
        _write_inventory_locked(df)
    return df

def save_inventory(df, auth_context=None):
    auth = authorize_mutation(auth_context, "inventory_manager")
    if not auth["ok"]:
        raise AuthorizationError(auth["code"], auth["message"])
    validated = _validate_inventory(df)
    hospitals = auth.get("hospitals")
    if hospitals is not None:
        if any(hospital not in set(hospitals) for hospital in validated["facility"]):
            raise AuthorizationError(
                "hospital_forbidden",
                "The account lacks permission for an inventory facility.",
            )
    with _inventory_lock():
        _write_inventory_locked(validated)


def update_inventory_quantity(facility, medicine, batch, quantity, auth_context=None):
    auth = authorize_mutation(auth_context, "inventory_manager", facility)
    if not auth["ok"]:
        raise AuthorizationError(auth["code"], auth["message"])
    if not all(isinstance(value, str) and value.strip()
               for value in (facility, medicine, batch)):
        raise ValueError("Facility, medicine, and batch must be non-empty strings.")
    if facility not in set(load_facilities()["facility"].tolist()):
        raise ValueError("Facility is not recognized.")
    if isinstance(quantity, (bool, np.bool_)) or not isinstance(quantity, (int, np.integer)):
        raise ValueError("Inventory quantity must be a non-negative whole number.")
    if quantity < 0:
        raise ValueError("Inventory quantity must not be negative.")
    if quantity > MAX_MEDICINE_UNITS:
        raise ValueError(f"Inventory quantity exceeds the maximum of {MAX_MEDICINE_UNITS:,} units.")
    with _inventory_lock():
        inventory = _read_inventory()
        known_medicines = set(inventory["medicine"].dropna().astype(str))
        if medicine not in known_medicines:
            raise ValueError("Medicine is not present in inventory.")
        mask = (
            (inventory["facility"] == facility)
            & (inventory["medicine"] == medicine)
            & (inventory["batch"] == batch)
        )
        if mask.sum() != 1:
            raise ValueError("Inventory record was not found or is ambiguous.")
        inventory.loc[mask, "quantity"] = int(quantity)
        _write_inventory_locked(inventory)
        return inventory


def _validate_stale_transfer_proposal(inventory, proposal):
    if not isinstance(proposal, dict):
        return "Stale transfer proposal: proposal must be an object."
    required = ("source", "destination", "medicine", "batch", "suggested_units")
    missing = [field for field in required if field not in proposal]
    if missing:
        return f"Stale transfer proposal: missing fields: {', '.join(missing)}."

    source = proposal["source"]
    destination = proposal["destination"]
    medicine = proposal["medicine"]
    batch = proposal["batch"]
    raw_units = proposal["suggested_units"]
    if source == destination:
        return "Stale transfer proposal: source and destination must be different."
    if (
        isinstance(raw_units, (bool, np.bool_))
        or not isinstance(raw_units, (int, np.integer, float, np.floating))
        or not np.isfinite(raw_units)
        or raw_units <= 0
        or float(raw_units) % 1 != 0
    ):
        return "Stale transfer proposal: suggested_units must be a positive whole number."

    units = int(raw_units)
    source_rows = inventory[
        (inventory["facility"] == source)
        & (inventory["medicine"] == medicine)
        & (inventory["batch"] == batch)
    ]
    if len(source_rows) != 1:
        return "Stale transfer proposal: source medicine batch is no longer available."
    source_row = source_rows.iloc[0]
    if int(source_row["quantity"]) < units:
        return "Stale transfer proposal: source batch no longer has enough stock."
    if pd.Timestamp(source_row["expiry_date"]).date() <= date.today() + timedelta(days=14):
        return "Stale transfer proposal: source batch is expired or within 14 days of expiry."

    if "source_available_quantity" in proposal:
        raw_source_quantity = proposal["source_available_quantity"]
        if (
            isinstance(raw_source_quantity, (bool, np.bool_))
            or not isinstance(raw_source_quantity, (int, np.integer))
            or int(raw_source_quantity) != int(source_row["quantity"])
        ):
            return "Stale transfer proposal: source quantity changed; recalculate transfers."
    if "source_expiry_days" in proposal:
        raw_expiry_days = proposal["source_expiry_days"]
        if (
            isinstance(raw_expiry_days, (bool, np.bool_))
            or not isinstance(raw_expiry_days, (int, np.integer))
        ):
            return "Stale transfer proposal: source expiry assumptions changed."
        expected_days = (
            pd.Timestamp(source_row["expiry_date"]).date() - date.today()
        ).days
        if int(proposal["source_expiry_days"]) != expected_days:
            return "Stale transfer proposal: source expiry assumptions changed."

    destination_rows = inventory[
        (inventory["facility"] == destination)
        & (inventory["medicine"] == medicine)
    ]
    if destination_rows.empty:
        return "Stale transfer proposal: destination is no longer available."
    if "destination_available_quantity" in proposal:
        raw_destination_quantity = proposal["destination_available_quantity"]
        if (
            isinstance(raw_destination_quantity, (bool, np.bool_))
            or not isinstance(raw_destination_quantity, (int, np.integer))
        ):
            return "Stale transfer proposal: destination quantity changed; recalculate transfers."
        usable_destination = destination_rows[
            pd.to_datetime(destination_rows["expiry_date"]).dt.date
            > date.today()
        ]
        expected_destination = int(usable_destination["quantity"].sum())
        if int(proposal["destination_available_quantity"]) != expected_destination:
            return "Stale transfer proposal: destination quantity changed; recalculate transfers."
    return None


def approve_transfer(proposal, auth_context=None):
    if not isinstance(proposal, dict):
        auth = authorize_mutation(auth_context, "transfer_approver")
        if not auth["ok"]:
            raise AuthorizationError(auth["code"], auth["message"])
    else:
        auth = authorize_mutation(
            auth_context,
            "transfer_approver",
            proposal.get("source"),
        )
        if not auth["ok"]:
            raise AuthorizationError(auth["code"], auth["message"])
        destination = proposal.get("destination")
        if isinstance(destination, str):
            destination_auth = authorize_mutation(
                auth_context, "transfer_approver", destination
            )
            if not destination_auth["ok"]:
                raise AuthorizationError(
                    destination_auth["code"], destination_auth["message"]
                )
    with _inventory_lock():
        inventory = _read_inventory()
        if not isinstance(proposal, dict):
            validation = validate_transfer_proposal(inventory, proposal)
            return inventory, (
                f"Validation failed [{validation['code']}] "
                f"{validation['message']}"
            )
        transaction_id = _ensure_transfer_transaction_id(proposal)
        ledger = _read_transfer_ledger()
        existing = ledger.get(transaction_id)

        if existing:
            recorded_proposal = existing.get("proposal")
            if (
                isinstance(recorded_proposal, dict)
                and proposal_signature(recorded_proposal) != proposal_signature(proposal)
            ):
                return inventory, (
                    "Validation failed [transaction_conflict] "
                    "Transaction ID is already used for a different transfer."
                )
            status = existing.get("status")
            if status == "completed":
                message = existing.get("message", "Transfer already completed.")
                return inventory, f"Transfer already completed: {transaction_id}. {message}"
            if status == "pending":
                inventory_csv = existing.get("inventory_csv")
                if not isinstance(inventory_csv, str):
                    raise ValueError("Pending transfer has no recoverable inventory snapshot.")
                pre_inventory_csv = existing.get("pre_inventory_csv")
                if not isinstance(pre_inventory_csv, str):
                    raise ValueError("Pending transfer has no pre-transfer inventory snapshot.")
                target = _validate_inventory(
                    pd.read_csv(io.StringIO(inventory_csv), parse_dates=["expiry_date"])
                )
                pre_target = _validate_inventory(
                    pd.read_csv(io.StringIO(pre_inventory_csv), parse_dates=["expiry_date"])
                )
                if inventory_revision(inventory) != inventory_revision(pre_target):
                    existing["status"] = "stale"
                    existing["stale_at"] = date.today().isoformat()
                    existing["stale_reason"] = "Inventory changed after transfer began."
                    ledger[transaction_id] = existing
                    _write_transfer_ledger(ledger)
                    return inventory, (
                        "Transfer not applied: inventory changed after this transaction "
                        "started. Recalculate the proposal."
                    )
                pre_stock_total = existing.get("pre_stock_total")
                post_stock_total = existing.get("post_stock_total")
                if (
                    not isinstance(pre_stock_total, int)
                    or not isinstance(post_stock_total, int)
                    or pre_stock_total != int(pre_target["quantity"].sum())
                    or post_stock_total != int(target["quantity"].sum())
                    or pre_stock_total != post_stock_total
                ):
                    existing["status"] = "stale"
                    existing["stale_at"] = date.today().isoformat()
                    existing["stale_reason"] = "Pending transaction failed conservation validation."
                    ledger[transaction_id] = existing
                    _write_transfer_ledger(ledger)
                    return inventory, (
                        "Transfer not applied: pending transaction failed inventory "
                        "conservation validation."
                    )
                _write_inventory_locked(target)
                existing["status"] = "completed"
                existing["completed_at"] = date.today().isoformat()
                ledger[transaction_id] = existing
                _write_transfer_ledger(ledger)
                message = existing.get("message", "Simulated transfer completed.")
                return target, f"Transfer already completed: {transaction_id}. {message}"
            if status == "stale":
                return inventory, (
                    "Transfer not applied: "
                    + existing.get("stale_reason", "The transaction is stale.")
                )

        validation = validate_transfer_proposal(inventory, proposal)
        if not validation["ok"]:
            return inventory, (
                f"Validation failed [{validation['code']}] "
                f"{validation['message']}"
            )

        stale_error = _validate_stale_transfer_proposal(inventory, proposal)
        if stale_error:
            return inventory, stale_error

        updated, message = apply_transfer(inventory, proposal, auth_context)
        if not message.startswith("Simulated transfer completed"):
            return inventory, message

        safe_proposal = {
            key: (int(value) if isinstance(value, (np.integer,)) else
                  float(value) if isinstance(value, (np.floating,)) else value)
            for key, value in proposal.items()
        }
        pending_record = {
            "transaction_id": transaction_id,
            "status": "pending",
            "proposal": safe_proposal,
            "inventory_csv": updated.to_csv(index=False),
            "pre_inventory_csv": inventory.to_csv(index=False),
            "pre_stock_total": int(inventory["quantity"].sum()),
            "message": message,
            "post_stock_total": int(updated["quantity"].sum()),
            "started_at": date.today().isoformat(),
        }
        ledger[transaction_id] = pending_record
        _write_transfer_ledger(ledger)

        _write_inventory_locked(updated)

        completed_record = dict(pending_record)
        completed_record["status"] = "completed"
        completed_record["completed_at"] = date.today().isoformat()
        ledger[transaction_id] = completed_record
        _write_transfer_ledger(ledger)
        return updated, f"Simulated transfer completed [{transaction_id}]: {message}"

def load_consumption():
    # Reproducible synthetic 30-day history for each facility/medicine pair.
    inv = load_inventory()
    rng = np.random.default_rng(42)
    rows = []
    for _, r in inv.drop_duplicates(["facility","medicine"]).iterrows():
        for day in range(30):
            use = max(0, int(round(r["daily_use"] + rng.normal(0, max(.25, r["daily_use"]*.18)))))
            rows.append({"facility":r["facility"],"medicine":r["medicine"],"day":day+1,"units_used":use})
    return pd.DataFrame(rows)

def build_forecast(inventory, consumption):
    required_consumption = {"facility", "medicine", "day", "units_used"}
    if not isinstance(consumption, pd.DataFrame):
        raise ValueError("Consumption history must be a pandas DataFrame.")
    missing = required_consumption.difference(consumption.columns)
    if missing:
        raise ValueError(
            "Consumption history is missing required columns: "
            + ", ".join(sorted(missing))
            + "."
        )
    if consumption.empty:
        raise ValueError("Consumption history must not be empty.")
    consumption = consumption.copy()
    consumption["day"] = pd.to_numeric(consumption["day"], errors="coerce")
    consumption["units_used"] = pd.to_numeric(consumption["units_used"], errors="coerce")
    if consumption[["day", "units_used"]].isna().any().any():
        raise ValueError("Consumption history contains invalid day or units_used values.")
    if not np.isfinite(consumption["day"]).all() or not np.isfinite(consumption["units_used"]).all():
        raise ValueError("Consumption history values must be finite.")
    if (consumption["day"] <= 0).any():
        raise ValueError("Consumption history day values must be positive.")
    if (consumption["day"] % 1 != 0).any():
        raise ValueError("Consumption history day values must be whole numbers.")
    if (consumption["units_used"] < 0).any():
        raise ValueError("Consumption history units_used values must be non-negative.")
    consumption["day"] = consumption["day"].astype(int)
    recent = consumption[consumption.day > 20].groupby(["facility","medicine"])["units_used"].mean()
    baseline = consumption.groupby(["facility","medicine"])["units_used"].mean()
    avg = (
        (0.7 * recent + 0.3 * baseline)
        .rename("daily_use")
        .reset_index()
    )
    inventory = inventory.copy()
    inventory.loc[pd.to_datetime(inventory.expiry_date).dt.date <= date.today(), "quantity"] = 0
    inventory = inventory.groupby(["facility","medicine"], as_index=False).agg(quantity=("quantity","sum"), daily_use=("daily_use","first"), minimum_reserve=("minimum_reserve","max"))
    df = inventory.merge(avg, on=["facility","medicine"], how="left", suffixes=("_record",""))
    df["daily_use"] = df["daily_use"].fillna(df["daily_use_record"]).clip(lower=.1)
    df["days_until_stockout"] = (df["quantity"] / df["daily_use"]).replace([np.inf,-np.inf], np.nan).fillna(999).round(1)
    df["risk"] = np.select(
        [df["days_until_stockout"] <= 7, df["days_until_stockout"] <= 14],
        ["High","Medium"], default="Low"
    )
    return df[["facility","medicine","quantity","daily_use","days_until_stockout","risk","minimum_reserve"]]

def build_expiry_risks(inventory):
    df = inventory.copy()
    df["expiry_date"] = pd.to_datetime(df["expiry_date"])
    df["days_to_expiry"] = (df["expiry_date"].dt.date - date.today()).apply(lambda x:x.days)
    df["risk"] = np.select(
        [df["days_to_expiry"] <= 14, df["days_to_expiry"] <= 30],
        ["Critical","High"], default="Monitor"
    )
    return df[["facility","medicine","batch","quantity","expiry_date","days_to_expiry","risk"]]

def build_transfer_recommendations(inventory, forecast, facilities):
    rows = []
    for med, group in forecast.groupby("medicine"):
        surplus = {r.facility: max(0, int(r.quantity-r.minimum_reserve-14*r.daily_use)) for r in group.itertuples()}
        batches = inventory[(inventory.medicine == med) & (pd.to_datetime(inventory.expiry_date).dt.date > date.today()+timedelta(days=14))].sort_values("expiry_date")
        remaining = {i: int(r.quantity) for i,r in batches.iterrows()}
        for receiver in group[group.days_until_stockout <= 7].sort_values("days_until_stockout").itertuples():
            need = max(0, int(np.ceil(receiver.daily_use*10+receiver.minimum_reserve-receiver.quantity)))
            for i, donor in batches.iterrows():
                if donor.facility == receiver.facility: continue
                units = min(need, remaining[i], surplus.get(donor.facility,0))
                if units <= 0: continue
                rows.append(dict(medicine=med, source=donor.facility, destination=receiver.facility, batch=donor.batch, source_available_surplus=surplus[donor.facility], suggested_units=units, destination_days_of_stock=receiver.days_until_stockout, source_expiry_days=(pd.Timestamp(donor.expiry_date).date()-date.today()).days, reason="Earliest eligible batch; donor retains reserve and 14-day demand buffer."))
                remaining[i]-=units; surplus[donor.facility]-=units; need-=units
    return pd.DataFrame(rows, columns=["medicine","source","destination","batch","source_available_surplus","suggested_units","destination_days_of_stock","source_expiry_days","reason"])

def calculate_procurement_target(daily_use, lead_time_days, minimum_reserve):
    values = (daily_use, lead_time_days, minimum_reserve)
    if any(isinstance(value, (bool, np.bool_)) for value in values):
        raise ValueError("Procurement inputs must be numeric.")
    try:
        numeric = tuple(float(value) for value in values)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Procurement inputs must be finite numbers.") from error
    if not np.isfinite(numeric).all():
        raise ValueError("Procurement inputs must be finite numbers.")
    if any(value < 0 for value in numeric):
        raise ValueError("Procurement inputs must be non-negative.")
    demand, lead_time, reserve = numeric
    return int(np.ceil(demand * (lead_time + PROCUREMENT_BUFFER_DAYS) + reserve))


def calculate_suggested_order(target_stock, quantity):
    if isinstance(quantity, (bool, np.bool_)):
        raise ValueError("Quantity must be numeric.")
    try:
        target_value = float(target_stock)
        available = float(quantity)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Procurement quantities must be finite numbers.") from error
    if not np.isfinite(target_value) or target_value < 0 or not target_value.is_integer():
        raise ValueError("Target stock must be a non-negative whole number.")
    target = int(target_value)
    if not np.isfinite(available) or available < 0:
        raise ValueError("Quantity must be non-negative and finite.")
    if not available.is_integer():
        raise ValueError("Quantity must be a whole number.")
    return max(0, target - int(available))


def build_procurement(inventory, forecast):
    fac = load_facilities()
    avg = forecast[["facility", "medicine", "daily_use"]].rename(columns={"daily_use": "avg_daily_use"})
    df = forecast.drop(columns=["daily_use"]).merge(avg, on=["facility","medicine"], how="left").merge(fac[["facility","lead_time_days"]], on="facility")
    df["target_stock"] = [
        calculate_procurement_target(daily_use, lead_time, reserve)
        for daily_use, lead_time, reserve in zip(
            df["avg_daily_use"],
            df["lead_time_days"],
            df["minimum_reserve"],
        )
    ]
    df["suggested_order"] = [
        calculate_suggested_order(target, quantity)
        for target, quantity in zip(df["target_stock"], df["quantity"])
    ]
    df["priority_score"] = (df["suggested_order"] / df["target_stock"].clip(lower=1) * 100).round(1)
    df["priority"] = np.select([df["priority_score"] >= 60, df["priority_score"] >= 25],["High","Medium"],default="Low")
    return df[["facility","medicine","quantity","avg_daily_use","lead_time_days","target_stock","suggested_order","priority_score","priority"]]

def build_decisions(inventory, forecast, expiry, transfers, procurement):
    decisions = []
    for _, r in forecast[forecast.risk == "High"].iterrows():
        decisions.append({"priority":"HIGH","title":f"{r.medicine} stockout risk at {r.facility}",
                          "explanation":f"Current stock is {int(r.quantity)} units and estimated use is {r.daily_use:.1f} units/day. This is approximately {r.days_until_stockout:.1f} days of stock.",
                          "action":"Review eligible redistribution first; if insufficient, raise a procurement request."})
    for _, r in expiry[expiry.risk == "Critical"].iterrows():
        decisions.append({"priority":"HIGH","title":f"Expiry risk: {r.medicine} at {r.facility}",
                          "explanation":f"Batch {r.batch} contains {int(r.quantity)} units and expires in {int(r.days_to_expiry)} days.",
                          "action":"Check demand and batch eligibility; prioritise FEFO use or authorised redistribution."})
    for _, r in transfers.iterrows():
        decisions.append({"priority":"ACTION","title":f"Redistribution opportunity: {r.medicine}",
                          "explanation":r.reason,"action":f"Review transfer of {int(r.suggested_units)} units from {r.source} to {r.destination}."})
    for _, r in procurement[procurement.suggested_order > 0].sort_values("priority_score",ascending=False).head(5).iterrows():
        decisions.append({"priority":r.priority.upper(),"title":f"Procurement suggestion: {r.medicine} at {r.facility}",
                          "explanation":f"Target stock is {int(r.target_stock)} units; current stock is {int(r.quantity)}. Supplier lead time is {int(r.lead_time_days)} days.",
                          "action":f"Review purchase recommendation for {int(r.suggested_order)} units."})
    return decisions[:20]

def apply_transfer(inventory, proposal, auth_context=None):
    df = inventory.copy()
    auth = authorize_mutation(auth_context, "transfer_approver")
    if not auth["ok"]:
        return df, f"Authorization denied [{auth['code']}] {auth['message']}"
    if isinstance(proposal, dict):
        source = proposal.get("source")
        destination = proposal.get("destination")
        for hospital in (source, destination):
            if isinstance(hospital, str):
                hospital_auth = authorize_mutation(
                    auth_context, "transfer_approver", hospital
                )
                if not hospital_auth["ok"]:
                    return df, (
                        f"Authorization denied [{hospital_auth['code']}] "
                        f"{hospital_auth['message']}"
                    )
    validation = validate_transfer_proposal(inventory, proposal)
    if not validation["ok"]:
        return df, (
            f"Validation failed [{validation['code']}] {validation['message']}"
        )
    src = (df.facility == proposal["source"]) & (df.medicine == proposal["medicine"]) & (df.batch == proposal["batch"])
    raw_units = proposal["suggested_units"]
    valid_integer = isinstance(raw_units, (int, np.integer))
    valid_float = (
        isinstance(raw_units, (float, np.floating))
        and np.isfinite(raw_units)
        and raw_units.is_integer()
    )
    if (
        isinstance(raw_units, (bool, np.bool_))
        or not (valid_integer or valid_float)
        or raw_units <= 0
        or src.sum() != 1
    ):
        return df, "Transfer blocked: invalid batch or quantity."
    units = int(raw_units)
    r = df.loc[src].iloc[0].copy()
    valid = df[(df.facility == r.facility)&(df.medicine == r.medicine)&(pd.to_datetime(df.expiry_date).dt.date > date.today())]
    if r.quantity < units or valid.quantity.sum()-units < valid.minimum_reserve.max() or pd.Timestamp(r.expiry_date).date() <= date.today()+timedelta(days=14): return df, "Transfer blocked: stock, reserve or expiry constraint."
    dst = (df.facility == proposal["destination"]) & (df.medicine == r.medicine)
    if not dst.any(): return df, "Transfer blocked: destination missing."
    target = df.loc[dst].iloc[0]
    df.loc[src,"quantity"] -= units
    same = dst & (df.batch == r.batch) & (pd.to_datetime(df.expiry_date)==pd.Timestamp(r.expiry_date))
    if same.any(): df.loc[same,"quantity"] += units
    else:
        r["facility"]=proposal["destination"]; r["quantity"]=units; r["daily_use"]=target.daily_use; r["minimum_reserve"]=target.minimum_reserve
        df=pd.concat([df,pd.DataFrame([r])],ignore_index=True)
    return df, f"Simulated transfer completed: {units} units, batch {r.batch}."
