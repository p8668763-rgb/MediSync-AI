import os
import pandas as pd
import numpy as np
from datetime import date, timedelta

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
INVENTORY_PATH = os.path.join(DATA_DIR, "inventory.csv")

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
        return pd.read_csv(INVENTORY_PATH, parse_dates=["expiry_date"])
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
    df = pd.DataFrame(rows)
    df.to_csv(INVENTORY_PATH, index=False)
    return df

def save_inventory(df):
    os.makedirs(DATA_DIR, exist_ok=True)
    df.to_csv(INVENTORY_PATH, index=False)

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
    recent = consumption[consumption.day > 20].groupby(["facility","medicine"])["units_used"].mean()
    baseline = consumption.groupby(["facility","medicine"])["units_used"].mean()
    avg = (0.7 * recent + 0.3 * baseline).rename("units_used").reset_index()
    avg.rename(columns={"units_used":"daily_use"}, inplace=True)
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

def build_procurement(inventory, forecast, consumption):
    fac = load_facilities()
    avg = consumption.groupby(["facility","medicine"], as_index=False)["units_used"].mean().rename(columns={"units_used":"avg_daily_use"})
    df = forecast.drop(columns=["daily_use"]).merge(avg, on=["facility","medicine"], how="left").merge(fac[["facility","lead_time_days"]], on="facility")
    df["target_stock"] = np.ceil(df["avg_daily_use"] * (df["lead_time_days"] + 14) + df["minimum_reserve"]).astype(int)
    df["suggested_order"] = (df["target_stock"] - df["quantity"]).clip(lower=0).astype(int)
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

def apply_transfer(inventory, proposal):
    df = inventory.copy()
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
