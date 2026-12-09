import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError
from utils.advanced import model_lab, route_plan, simulate
import pandas as pd
import re
import plotly.express as px
import plotly.graph_objects as go
from datetime import date
from utils.engine import (
    load_inventory, load_consumption, load_facilities, build_forecast,
    build_expiry_risks, build_transfer_recommendations, build_procurement,
    build_decisions, approve_transfer, update_inventory_quantity,
    reconcile_inventory_session, inventory_revision, AuthorizationError,
)
from utils.auth import has_role

st.set_page_config(page_title="MediSync AI", page_icon="🏥", layout="wide", initial_sidebar_state="expanded")

from premium import (
    setup, hero, facility_cards, feature_image, heatmap, depletion, expiry_chart,
    ICONS, MEDICINE_COLORS, NETWORK_COLOR, STOCKOUT_RISK_COLORS,
    EXPIRY_RISK_COLORS,
)
setup()
try:
    AUTH_CONFIGURED = bool(st.secrets.get("auth", {}))
    ROLE_MAPPING = st.secrets.get("roles", {})
except StreamlitSecretNotFoundError:
    AUTH_CONFIGURED = False
    ROLE_MAPPING = {}

try:
    inventory, inventory_changed = reconcile_inventory_session(st.session_state)
except (OSError, ValueError, pd.errors.ParserError) as error:
    st.error(f"Inventory data could not be loaded: {error}")
    st.stop()
if "transfers" not in st.session_state:
    st.session_state.transfers = []
if "page" not in st.session_state:
    st.session_state.page = "Network Dashboard"

inventory = st.session_state.inventory.copy()
facilities = load_facilities()
consumption = load_consumption()

with st.sidebar:
    st.markdown("## 🏥 MediSync AI")
    st.caption("Healthcare Supply Intelligence")
    st.markdown("---")
    pages = [
        "Network Dashboard", "Inventory Management", "Predictive Intelligence",
        "Expiry Intelligence", "Stock Exchange", "Procurement Planning",
        "AI Decision Centre", "Reports & Analytics", "Emergency Simulator", "Model Validation", "Digital Twin", "Resilience Lab"
    ]
    page = st.radio("NAVIGATION", pages, index=pages.index(st.session_state.page), label_visibility="collapsed", format_func=lambda p: f"{ICONS[p]}  {p}")
    st.session_state.page = page
    st.markdown("---")
    st.markdown("**NETWORK STATUS**")
    st.success("5 facilities in simulation")
    st.caption("Demo environment • Synthetic data")
    st.caption("MediSync AI / Premium")
    if st.user.get("is_logged_in", False):
        email = st.user.get("email", "")
        st.caption(f"Signed in: {email}")
        if st.button("Sign out"):
            st.logout()
    elif AUTH_CONFIGURED and st.button("Sign in"):
        st.login()
    if not AUTH_CONFIGURED:
        st.caption("Authentication is not configured; inventory changes and approvals are disabled.")
    elif not st.user.get("is_logged_in", False):
        st.caption("Sign in to access authorised inventory changes and transfer approvals.")

forecast = build_forecast(inventory, consumption)
expiry = build_expiry_risks(inventory)
transfers = route_plan(inventory, forecast, facilities)
procurement = build_procurement(inventory, forecast)
decisions = build_decisions(inventory, forecast, expiry, transfers, procurement)

def header(title, subtitle):
    st.markdown(f"<h1 style='margin-bottom:0'>{title}</h1><p style='color:#9fb2c8;margin-top:4px'>{subtitle}</p>", unsafe_allow_html=True)

def user_has_role(role):
    if not st.user.get("is_logged_in", False):
        return False
    return has_role(
        st.user.get("email", ""),
        ROLE_MAPPING,
        role,
    )

def mutation_auth_context():
    return {
        "auth_configured": AUTH_CONFIGURED,
        "is_authenticated": bool(st.user.get("is_logged_in", False)),
        "email": st.user.get("email", ""),
        "role_mapping": ROLE_MAPPING,
        "hospital_names": load_facilities()["facility"].tolist(),
    }

def feature_header(title, subtitle, image, alt):
    text_column, image_column = st.columns([1.7, 1], vertical_alignment="center")
    with text_column:
        header(title, subtitle)
    with image_column:
        feature_image(image, alt)

def dashboard_action_context(item):
    title = item["title"]
    priority = item["priority"].upper()

    if title.startswith("Expiry risk: "):
        medicine, separator, facility = title[len("Expiry risk: "):].rpartition(" at ")
        if not separator:
            raise ValueError(f"Unable to identify the facility in action title: {title}")
        category = "Expiry risk"
        impact = "Prioritise eligible use to limit near-expiry waste."
    elif title.startswith("Procurement suggestion: "):
        medicine, separator, facility = title[len("Procurement suggestion: "):].rpartition(" at ")
        if not separator:
            raise ValueError(f"Unable to identify the facility in action title: {title}")
        category = "Procurement"
        impact = "Move stock toward target before supplier lead time."
    elif " stockout risk at " in title:
        medicine, facility = title.split(" stockout risk at ", 1)
        category = "Stockout risk"
        impact = "Reduce projected shortage exposure."
    elif title.startswith("Redistribution opportunity: "):
        medicine = title[len("Redistribution opportunity: "):]
        transfer_text = item["action"].partition(" from ")[2]
        source, separator, destination = transfer_text.partition(" to ")
        if not separator:
            raise ValueError(f"Unable to identify the transfer route in action: {item['action']}")
        destination = destination.removesuffix(".")
        facility = f"{source} → {destination}"
        category = "Redistribution"
        impact = "Improve receiving-site cover while protecting donor reserves."
    else:
        raise ValueError(f"Unsupported dashboard action title: {title}")

    return {
        "category": category,
        "facility": facility,
        "medicine": medicine,
        "priority": priority,
        "impact": impact,
    }

def highlight_decision_quantities(text):
    return re.sub(r"(?<![\w.-])\d+(?:\.\d+)?(?![\w.])", r"**\g<0>**", text)

if page == "Network Dashboard":
    hero()
    total_units = int(inventory["quantity"].sum())
    at_risk = int((forecast["risk"] == "High").sum())
    expiring = int(expiry["risk"].isin(["Critical", "High"]).sum())
    stubs = len(transfers)
    c1,c2,c3,c4 = st.columns(4)
    c1.metric("Medicine stock units", f"{total_units:,}", "Across 5 facilities")
    c2.metric("High-risk medicine / facility pairs", at_risk, "Forecast horizon: 7 days")
    c3.metric("Batches needing attention", expiring, "Expiry within 30 days")
    c4.metric("Transfer proposals", stubs, "Before authorisation")
    st.markdown("### Facility network")
    facility_cards(inventory, facilities, forecast)
    st.plotly_chart(
        heatmap(inventory),
        width="stretch",
        alt="Inventory heatmap comparing medicine stock units across the five simulated hospitals.",
    )
    st.markdown("### Network inventory")
    summary = inventory.groupby("facility", as_index=False)["quantity"].sum().sort_values("quantity", ascending=False)
    fig = px.bar(summary, x="facility", y="quantity", template="medisync")
    fig.update_traces(marker_color=NETWORK_COLOR)
    fig.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=310, margin=dict(l=10,r=10,t=20,b=10))
    st.plotly_chart(
        fig,
        width="stretch",
        alt="Total medicine stock units held at each simulated hospital.",
    )
    st.markdown("### Immediate attention")
    urgent = forecast[forecast["risk"].isin(["High","Medium"])].sort_values("days_until_stockout")
    if urgent.empty:
        st.success("No forecast stockout risks in the current synthetic scenario.")
    else:
        urgent_display = urgent[
            ["facility", "medicine", "risk", "days_until_stockout", "quantity", "daily_use"]
        ].rename(columns={
            "facility": "Facility",
            "medicine": "Medicine",
            "risk": "Risk",
            "days_until_stockout": "Days left",
            "quantity": "Stock units",
            "daily_use": "Use / day",
        })

        def attention_row_style(row):
            color = (
                "rgba(255, 99, 127, 0.16)"
                if row["Risk"] == "High"
                else "rgba(243, 183, 106, 0.12)"
            )
            return [f"background-color: {color}"] * len(row)

        st.dataframe(
            urgent_display.style.apply(attention_row_style, axis=1),
            width="stretch",
            hide_index=True,
            alt="High and medium stockout risks by facility and medicine, ordered by days remaining.",
            column_config={
                "Facility": st.column_config.TextColumn("Facility", width="medium"),
                "Medicine": st.column_config.TextColumn("Medicine", width="small"),
                "Stock units": st.column_config.NumberColumn("Stock units", width="small", format="%d"),
                "Use / day": st.column_config.NumberColumn("Use / day", width="small", format="%.1f"),
                "Days left": st.column_config.NumberColumn("Days left", width="small", format="%.1f"),
                "Risk": st.column_config.TextColumn("Risk", width="small"),
            },
        )

    st.markdown("### AI action queue")
    for index, item in enumerate(decisions[:4]):
        context = dashboard_action_context(item)
        badge_color = {
            "HIGH": "red",
            "CRITICAL": "red",
            "MEDIUM": "orange",
            "LOW": "green",
            "ACTION": "violet",
        }[context["priority"]]
        with st.container(border=True, height="stretch", key=f"dashboard_action_card_{index}"):
            title_column, severity_column = st.columns([0.85, 0.15], vertical_alignment="center")
            with title_column:
                st.markdown(f"**{context['medicine']}**")
                location_label = "Transfer route" if context["category"] == "Redistribution" else "Affected hospital"
                st.caption(f"{location_label} · {context['facility']}")
            severity_column.badge(context["priority"], color=badge_color)

            problem_column, action_column, impact_column = st.columns([1, 1.15, 0.9])
            with problem_column:
                st.caption("PROBLEM")
                st.write(item["explanation"])
            with action_column:
                with st.container(border=True):
                    st.caption("RECOMMENDED ACTION")
                    st.write(item["action"])
            with impact_column:
                st.caption("EXPECTED IMPACT")
                st.write(context["impact"])

elif page == "Inventory Management":
    feature_header("Inventory Management", "Facility-level stock, batch expiry and daily consumption records.", "inventory-pharmacy.jpg", "Pharmacy staff selecting medication from a storage shelf.")
    f1,f2 = st.columns(2)
    selected_facility = f1.selectbox("Facility", ["All facilities"] + facilities["facility"].tolist())
    selected_med = f2.selectbox("Medicine", ["All medicines"] + sorted(inventory["medicine"].unique().tolist()))
    view = inventory.copy()
    if selected_facility != "All facilities": view = view[view.facility == selected_facility]
    if selected_med != "All medicines": view = view[view.medicine == selected_med]
    st.dataframe(
        view.sort_values(["facility", "medicine"]),
        width="stretch",
        hide_index=True,
        alt="Filtered medicine stock records by facility, medicine, and batch.",
    )
    if user_has_role("inventory_manager"):
        st.markdown("### Update a stock record")
        with st.form("stock_update"):
            a,b,c = st.columns(3)
            facility = a.selectbox("Facility", facilities["facility"].tolist(), key="edit_fac")
            medicine = b.selectbox("Medicine", sorted(inventory["medicine"].unique()), key="edit_med")
            batch = st.selectbox("Batch", sorted(inventory[(inventory.facility == facility) & (inventory.medicine == medicine)].batch.unique().tolist()))
            quantity = c.number_input("New quantity (units)", min_value=0, max_value=100000, value=0, step=1)
            submitted = st.form_submit_button("Save inventory quantity")
            if submitted:
                if not user_has_role("inventory_manager"):
                    st.error("Inventory changes require an authorised inventory manager.")
                    st.stop()
                try:
                    st.session_state.inventory = update_inventory_quantity(
                        facility, medicine, batch, int(quantity),
                        mutation_auth_context(),
                    )
                except (OSError, ValueError, AuthorizationError) as error:
                    st.error(f"Could not update inventory: {error}")
                    st.stop()
                st.session_state.inventory_revision = inventory_revision(
                    st.session_state.inventory
                )
                st.session_state.inventory_changed = False
                st.session_state.pop("resilience_result", None)
                st.session_state.pop("resilience_settings", None)
                st.success(f"Updated {medicine} at {facility} to {quantity} units.")
                st.rerun()
    else:
        st.info("Sign in with the inventory_manager or admin role to update stock.")

elif page == "Predictive Intelligence":
    feature_header("Predictive Stockout Intelligence", "Estimate days of stock remaining using recent simulated consumption.", "predictive-monitor.jpg", "A healthcare monitor representing technology used to support clinical operations.")
    st.info("Demo method: weighted recent demand (70% last 10 days, 30% full 30 days). This is a planning estimate, not a clinical forecast.")

    # Risk summary
    high_count = (forecast["risk"] == "High").sum()
    medium_count = (forecast["risk"] == "Medium").sum()
    low_count = (forecast["risk"] == "Low").sum()

    c1, c2, c3 = st.columns(3)

    c1.metric("🔴 High Risk", int(high_count))
    c2.metric("🟠 Medium Risk", int(medium_count))
    c3.metric("🟢 Low Risk", int(low_count))

    # Risk alerts
    if high_count > 0:
        st.error(
            f"⚠️ {high_count} medicine records need "
            "immediate replenishment attention."
        )
    else:
        st.success("No high-risk stockout records detected.")

    if medium_count > 0:
        st.warning(
            f"{medium_count} medicine records require monitoring."
        )

    # Risk legend
    st.caption(
        "🔴 High: ≤ 7 days | "
        "🟠 Medium: 8–14 days | "
        "🟢 Low: > 14 days"
    )

    # Prioritise high-risk records
    risk_priority = {"High": 0, "Medium": 1, "Low": 2}

    forecast_display = forecast.copy()
    forecast_display["_priority"] = (
        forecast_display["risk"].map(risk_priority).fillna(3)
    )

    forecast_display = forecast_display.sort_values(
        ["_priority", "days_until_stockout"]
    )

    st.dataframe(
        forecast_display.drop(columns=["_priority"]),
        width="stretch",
        alt="Daily demand, stockout days, and risk classification for each facility and medicine.",
    )

    fig = px.bar(forecast, x="facility", y="days_until_stockout", color="risk", facet_col="medicine", facet_col_wrap=2,
                    color_discrete_map=STOCKOUT_RISK_COLORS, template="medisync")
    for annotation in fig.layout.annotations:
        _, _, medicine = annotation.text.partition("=")
        if medicine in MEDICINE_COLORS:
            annotation.font.color = MEDICINE_COLORS[medicine]
    fig.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=550, margin=dict(t=35,b=10))
    st.plotly_chart(
        fig,
        width="stretch",
        alt="Days of stock remaining by hospital and medicine, colored by stockout risk.",
    )
    selected = st.selectbox("Forecast facility", facilities.facility.tolist())
    st.plotly_chart(
        depletion(forecast, selected),
        width="stretch",
        alt=f"Projected inventory depletion by medicine at {selected} over 14 days.",
    )
    st.caption("Days until stockout = available quantity ÷ average daily use. Reorder lead time and safety stock are considered separately in procurement planning.")

elif page == "Expiry Intelligence":
    feature_header("Medicine Expiry Intelligence", "Identify batches at risk and prioritise earliest-expiry-first (FEFO) actions.", "expiry-medicine-storage.jpg", "Medicine bottles representing pharmaceutical inventory storage.")
    expiring_count = int((expiry["days_to_expiry"] <= 30).sum())
    high_risk_count = int((expiry["risk"] == "Critical").sum())
    medium_risk_count = int((expiry["risk"] == "High").sum())
    total_metric, high_metric, medium_metric = st.columns(3, gap="small")
    total_metric.metric(
        "Total expiring batches",
        expiring_count,
        help="Batches with 30 days or fewer until expiry.",
    )
    high_metric.metric(
        "High-risk batches",
        high_risk_count,
        help="Counts batches with the existing Critical classification (14 days or fewer).",
    )
    medium_metric.metric(
        "Medium-risk batches",
        medium_risk_count,
        help="Counts batches with the existing High classification (15–30 days).",
    )
    expiry_sorted = expiry.sort_values(["expiry_date", "days_to_expiry"]).copy()
    expiry_table = expiry_sorted.copy()
    expiry_table["expiry_date"] = pd.to_datetime(expiry_table["expiry_date"]).dt.date
    expiry_table["risk"] = expiry_table["risk"].map(lambda risk: [risk])

    st.markdown("### Batch inventory")
    st.caption("Quantities are stock units. Sorted by earliest expiry date; risk labels retain the existing expiry classifications.")
    st.dataframe(
        expiry_table[
            ["facility", "medicine", "batch", "quantity", "expiry_date", "days_to_expiry", "risk"]
        ],
        column_config={
            "facility": st.column_config.TextColumn("Facility", width=140),
            "medicine": st.column_config.TextColumn("Medicine", width=110),
            "batch": st.column_config.TextColumn("Batch", width=100),
            "quantity": st.column_config.NumberColumn(
                "Quantity", width=80, format="%,d", alignment="right"
            ),
            "expiry_date": st.column_config.DateColumn(
                "Expiry date", width=105, format="DD MMM YYYY"
            ),
            "days_to_expiry": st.column_config.NumberColumn(
                "Days to expiry", width=100, format="%d", alignment="center"
            ),
            "risk": st.column_config.MultiselectColumn(
                "Risk",
                width=80,
                options=["Critical", "High", "Monitor"],
                color=[
                    EXPIRY_RISK_COLORS["Critical"],
                    EXPIRY_RISK_COLORS["High"],
                    EXPIRY_RISK_COLORS["Monitor"],
                ],
            ),
        },
        width="stretch",
        height=540,
        row_height=48,
        hide_index=True,
        alt="Medicine batches sorted by expiry date with stock quantity and risk status",
    )
    st.plotly_chart(
        expiry_chart(expiry),
        width="stretch",
        alt="Medicine batches ordered by days to expiry, with risk shown by outline color.",
    )
    st.markdown("### Suggested actions")
    st.caption("Review batches in FEFO order. Recommendations are simulated and require authorised staff review.")
    if expiry_sorted.empty:
        st.success("No medicine batches are currently listed for expiry review.")
    else:
        risk_colors = {"Critical": "red", "High": "orange", "Monitor": "green"}
        card_grid = st.grid(2, min_column_width=320, wrap=True, gap="small")
        for index, (_, row) in enumerate(expiry_sorted.iterrows()):
           days_to_expiry = int(row["days_to_expiry"])
           quantity = int(row["quantity"])
           expiry_date = pd.to_datetime(row["expiry_date"]).strftime("%d %b %Y")

           if row["risk"] == "Critical":
               if days_to_expiry < 0:
                   action = (
                       f"Hold the {quantity:,} units from issue and send batch {row['batch']} "
                       "for authorised expired-stock handling."
                   )
               elif days_to_expiry <= 7:
                   action = (
                       f"Prioritise this batch for FEFO issue at {row['facility']}; confirm "
                       f"near-term demand for {quantity:,} units and verify the expiry before use."
                   )
               else:
                   action = (
                       f"Plan FEFO use of these {quantity:,} units before {expiry_date}; "
                       "confirm site demand and review any surplus for authorised redistribution."
                   )
           elif row["risk"] == "High":
               action = (
                   f"Place this batch ahead of later-expiring {row['medicine']} stock and "
                   f"check that site demand can use {quantity:,} units by {expiry_date}."
               )
           elif days_to_expiry <= 60:
               action = (
                   f"Keep this {row['medicine']} batch in routine FEFO rotation and review "
                   f"the {quantity:,} units again at the next inventory check."
               )
           else:
               action = (
                   f"Retain the {quantity:,} units in normal FEFO rotation; schedule the next "
                   "review before this batch enters the 30-day expiry window."
               )

           with card_grid.cell():
               with st.container(
                   border=True,
                   height="stretch",
                   gap=None,
                   key=f"expiry_batch_card_{index}",
               ):
                   with st.container(horizontal=True, vertical_alignment="center"):
                       st.markdown(f"**{row['facility']}**")
                       st.badge(row["risk"], color=risk_colors[row["risk"]])
                   st.markdown(
                       f"**{row['medicine']}** · **{days_to_expiry} days until expiry**"
                   )
                   st.caption(f"{quantity:,} units · Batch ID {row['batch']}")
                   with st.expander("Recommended action"):
                       st.write(action)

elif page == "Stock Exchange":
    feature_header("Smart Resource Redistribution", "Match surplus facilities with predicted shortage locations while protecting minimum reserves.", "resource-logistics.jpg", "A worker handling a supply box in a distribution warehouse.")
    st.caption("Proposals are simulated. No real medicine movement or hospital communication occurs.")
    if st.session_state.get("inventory_changed", False):
        st.warning("Inventory changed since the last calculation. Transfer proposals have been recalculated from persisted inventory.")
        st.session_state.inventory_changed = False
    if transfers.empty:
        st.success("No eligible transfer proposals under current stock and reserve constraints.")
    else:
        st.dataframe(
            transfers,
            width="stretch",
            hide_index=True,
            alt="Proposed medicine transfers with source, destination, quantity, and route details.",
        )
        st.markdown("### Review and approve a transfer")
        choices = [f"{r['medicine']} · {r['source']} → {r['destination']} · {r['suggested_units']} units · {r['batch']}" for _,r in transfers.iterrows()]
        choice = st.selectbox("Proposed transfer", choices)
        idx = choices.index(choice)
        row = transfers.iloc[idx]
        a,b,c = st.columns(3)
        a.metric("Source", row["source"])
        b.metric("Transfer units", int(row["suggested_units"]))
        c.metric("Destination", row["destination"])
        st.write(f"**Reason:** {row['reason']}")
        can_approve = user_has_role("transfer_approver")
        if not can_approve:
            st.info("Sign in with the transfer_approver or admin role to approve transfers.")
        if st.button("Approve simulated transfer", type="primary", disabled=not can_approve):
            if not user_has_role("transfer_approver"):
                st.error("Transfer approval requires an authorised transfer approver.")
                st.stop()
            try:
                updated, message = approve_transfer(row, mutation_auth_context())
            except (OSError, ValueError, AuthorizationError) as error:
                st.error(f"Could not approve transfer: {error}")
                st.stop()
            if (
                not message.startswith("Simulated transfer completed")
                and not message.startswith("Transfer already completed")
            ):
                st.error(message)
                st.stop()
            st.session_state.inventory = updated
            st.session_state.inventory_revision = inventory_revision(updated)
            st.session_state.inventory_changed = False
            st.session_state.pop("resilience_result", None)
            st.session_state.pop("resilience_settings", None)
            status = "Approved (simulated)" if message.startswith("Simulated transfer completed") else "Already approved (idempotent)"
            st.session_state.transfers.append({"transaction_id":row["transaction_id"],"medicine":row["medicine"],"source":row["source"],"destination":row["destination"],"batch":row["batch"],"units":int(row["suggested_units"]),"status":status,"reviewer":st.user.get("email", ""),"date":str(date.today())})
            st.success(message)
            st.rerun()
    if st.session_state.transfers:
        st.markdown("### Transfer activity")
        st.dataframe(
            pd.DataFrame(st.session_state.transfers),
            width="stretch",
            hide_index=True,
            alt="Previously approved simulated medicine transfers.",
        )

elif page == "Procurement Planning":
    header("Intelligent Procurement Planning", "Calculate suggested purchase quantities using demand, safety stock and supplier lead time.")
    st.info("Recommendations are generated from synthetic consumption rates and configured lead times.")
    st.dataframe(
        procurement.sort_values("priority_score", ascending=False),
        width="stretch",
        hide_index=True,
        alt="Medicine reorder quantities and priority scores by hospital.",
    )
    st.markdown("### Procurement logic")
    st.latex(r"Target\ Stock = \lceil (Weighted\ Daily\ Use \times (Lead\ Time + 14)) + Minimum\ Reserve \rceil")
    st.latex(r"Suggested\ Order = \max(0, Target\ Stock - Available\ Stock)")
    st.caption(
        "The 14-day buffer is a prototype modelling assumption, not a clinically "
        "validated healthcare requirement. Target stock is rounded upward to the "
        "nearest whole unit before calculating the non-negative procurement quantity."
    )
    st.caption("Quantities are illustrative planning outputs and require review by authorised procurement staff.")

elif page == "AI Decision Centre":
    header(
        "AI Decision Centre",
        "Prioritised recommendations linking forecast signals to practical next steps.",
    )
    st.caption(
        "SIMULATED RECOMMENDATIONS · Review all suggested actions before taking action."
    )
    if not decisions:
        st.success("No recommendations require review in the current simulated scenario.")
    else:
        priority_order = {
            "HIGH": 0,
            "CRITICAL": 0,
            "ACTION": 1,
            "MEDIUM": 2,
            "LOW": 3,
        }
        severity_styles = {
            "HIGH": {
                "key": "high",
                "label": "HIGH",
                "badge": "red",
                "icon": "warning",
            },
            "CRITICAL": {
                "key": "high",
                "label": "CRITICAL",
                "badge": "red",
                "icon": "warning",
            },
            "ACTION": {
                "key": "action",
                "label": "ACTION",
                "badge": "violet",
                "icon": "local_shipping",
            },
            "MEDIUM": {
                "key": "medium",
                "label": "MEDIUM",
                "badge": "orange",
                "icon": "warning",
            },
            "LOW": {
                "key": "low",
                "label": "LOW · MONITOR",
                "badge": "green",
                "icon": "visibility",
            },
        }
        decision_card_colors = {
            "high": {
                "accent": "#EF4444",
                "border": "rgba(239,68,68,.25)",
                "tint": "rgba(239,68,68,.10)",
                "glow": "rgba(239,68,68,.05)",
                "hover_glow": "rgba(239,68,68,.14)",
            },
            "action": {
                "accent": "#A78BFA",
                "border": "rgba(167,139,250,.25)",
                "tint": "rgba(167,139,250,.10)",
                "glow": "rgba(167,139,250,.05)",
                "hover_glow": "rgba(167,139,250,.14)",
            },
            "medium": {
                "accent": "#F59E0B",
                "border": "rgba(245,158,11,.25)",
                "tint": "rgba(245,158,11,.10)",
                "glow": "rgba(245,158,11,.05)",
                "hover_glow": "rgba(245,158,11,.14)",
            },
            "low": {
                "accent": "#10B981",
                "border": "rgba(16,185,129,.25)",
                "tint": "rgba(16,185,129,.10)",
                "glow": "rgba(16,185,129,.05)",
                "hover_glow": "rgba(16,185,129,.14)",
            },
        }
        category_icons = {
            "Stockout risk": "warning",
            "Redistribution": "local_shipping",
            "Procurement": "shopping_cart",
            "Expiry risk": "schedule",
        }
        ordered_decisions = sorted(
            enumerate(decisions),
            key=lambda entry: (
                priority_order.get(str(entry[1]["priority"]).upper(), len(priority_order)),
                entry[0],
            ),
        )
        decision_grid = st.grid(
            2, min_column_width=360, wrap=True, gap="small"
        )
        for index, item in ordered_decisions:
            priority = str(item["priority"]).upper()
            if priority not in severity_styles:
                raise ValueError(f"Unsupported AI decision priority: {item['priority']}")
            context = dashboard_action_context(item)
            if context["category"] not in category_icons:
                raise ValueError(
                    f"Unsupported AI decision category: {context['category']}"
                )
            style = severity_styles[priority]
            card_key = f"decision_card_{style['key']}_{index}"
            colors = decision_card_colors[style["key"]]
            location_label = (
                "Transfer route"
                if context["category"] == "Redistribution"
                else "Hospital"
            )
            with decision_grid.cell():
                st.html(
                    f"<style>.st-key-{card_key}{{"
                    f"box-sizing:border-box;border:1px solid {colors['border']};"
                    f"border-left:4px solid {colors['accent']};"
                    f"border-radius:18px;padding:16px;"
                    f"background:linear-gradient(135deg,{colors['tint']},#10182b 58%);"
                    f"box-shadow:0 0 16px {colors['glow']};"
                    f"transition:transform .18s ease,border-color .18s ease,"
                    f"box-shadow .18s ease;"
                    f"}}.st-key-{card_key}:hover{{transform:translateY(-2px);"
                    f"border-color:{colors['accent']};"
                    f"box-shadow:0 8px 24px {colors['hover_glow']};}}</style>"
                )
                with st.container(
                    height="stretch",
                    key=card_key,
                ):
                    title_col, badge_col = st.columns(
                        [0.78, 0.22], vertical_alignment="center"
                    )
                    title_col.markdown(
                        f":material/{category_icons[context['category']]}: "
                        f"**{item['title']}**"
                    )
                    title_col.caption(
                        f"{context['category']} · {location_label}: "
                        f"{context['facility']} · {context['medicine']}"
                    )
                    badge_col.badge(
                        style["label"],
                        color=style["badge"],
                        icon=f":material/{style['icon']}:",
                    )

                    problem_col, action_col = st.columns(2, gap="small")
                    with problem_col:
                        st.caption("PROBLEM")
                        st.markdown(highlight_decision_quantities(item["explanation"]))
                    with action_col:
                        st.caption("SUGGESTED ACTION")
                        st.markdown(highlight_decision_quantities(item["action"]))
                    st.caption(f"EXPECTED IMPACT · {context['impact']}")

elif page == "Reports & Analytics":
    header("Reports & Analytics", "Network performance, inventory balance and risk distribution.")
    a,b = st.columns(2)
    with a:
        risk_counts = forecast["risk"].value_counts().rename_axis("risk").reset_index(name="records")
        fig = px.bar(risk_counts, y="risk", x="records", orientation="h", color="risk",
                     color_discrete_map=STOCKOUT_RISK_COLORS, template="medisync")
        fig.update_layout(paper_bgcolor="rgba(0,0,0,0)", height=330, title="Stockout risk distribution")
        st.plotly_chart(
            fig,
            width="stretch",
            alt="Count of high, medium, and low stockout-risk facility-medicine pairs.",
        )
    with b:
        exp_counts = expiry["risk"].value_counts().rename_axis("risk").reset_index(name="batches")
        fig = px.bar(exp_counts, x="risk", y="batches", color="risk", template="medisync",
                     color_discrete_map=EXPIRY_RISK_COLORS)
        fig.update_layout(paper_bgcolor="rgba(0,0,0,0)", height=330, title="Expiry risk by batch")
        st.plotly_chart(
            fig,
            width="stretch",
            alt="Count of batches in each expiry-risk classification.",
        )
    st.plotly_chart(
        heatmap(inventory),
        width="stretch",
        alt="Inventory heatmap comparing medicine stock units across the five simulated hospitals.",
    )
    st.markdown("### Download current network data")
    csv = st.session_state.inventory.to_csv(index=False).encode("utf-8")
    st.download_button("Download inventory CSV", csv, "medisync_inventory.csv", "text/csv")
    fcsv = forecast.to_csv(index=False).encode("utf-8")
    st.download_button("Download stockout forecast CSV", fcsv, "medisync_forecast.csv", "text/csv")

elif page == "Emergency Simulator":
    header("Emergency Simulator", "Stress-test the network without changing saved inventory.")
    facility = st.selectbox("Affected facility", facilities.facility.tolist())
    multiplier = st.slider("Demand multiplier", 1.0, 5.0, 2.0, .25)
    scenario = consumption.copy()
    scenario["units_used"] = scenario["units_used"].astype("float64")
    scenario.loc[scenario.facility == facility, "units_used"] *= multiplier
    stressed = build_forecast(inventory, scenario)
    a,b = st.columns(2)
    a.metric("Baseline high-risk pairs", int((forecast.risk == "High").sum()))
    b.metric("Scenario high-risk pairs", int((stressed.risk == "High").sum()))
    comparison = forecast.merge(stressed, on=["facility","medicine"], suffixes=("_baseline","_scenario"))
    st.dataframe(
        comparison[[
            "facility",
            "medicine",
            "days_until_stockout_baseline",
            "days_until_stockout_scenario",
            "risk_scenario",
        ]],
        width="stretch",
        hide_index=True,
        alt="Baseline and scenario stockout days and scenario risk by hospital and medicine.",
    )
    st.subheader("Scenario transfer proposals")
    st.dataframe(
        build_transfer_recommendations(inventory, stressed, facilities),
        width="stretch",
        hide_index=True,
        alt="Transfer proposals calculated from the selected facility's stressed demand.",
    )
    st.caption("What-if analysis only; no inventory changes are saved.")

elif page == "Model Validation":
    header(
        "AI Forecast Intelligence Dashboard",
        "Explore observed medicine use and the existing seven-day operational demand forecast.",
    )
    st.caption(
        "SIMULATED DEMONSTRATION · All consumption and facility data is synthetic; "
        "forecasts are for planning illustration, not clinical decisions."
    )

    scores = model_lab(consumption)
    medicine_options = sorted(consumption["medicine"].unique().tolist())
    facility_options = sorted(consumption["facility"].unique().tolist())
    medicine_col, facility_col = st.columns(2, gap="small")
    selected_medicine = medicine_col.selectbox(
        "Medicine", medicine_options, key="forecast_lab_medicine"
    )
    selected_facility = facility_col.selectbox(
        "Hospital", facility_options, key="forecast_lab_facility"
    )

    selected_history = consumption.loc[
        (consumption["medicine"] == selected_medicine)
        & (consumption["facility"] == selected_facility)
    ].sort_values("day")
    selected_projection = forecast.loc[
        (forecast["medicine"] == selected_medicine)
        & (forecast["facility"] == selected_facility)
    ].iloc[0]

    recent_mean = float(selected_history["units_used"].tail(7).mean())
    previous_mean = float(selected_history["units_used"].iloc[-14:-7].mean())
    trend_change = recent_mean - previous_mean
    change_ratio = trend_change / previous_mean if previous_mean > 0 else 0
    if previous_mean == 0:
        trend = "Increasing" if recent_mean > 0 else "Stable"
    elif change_ratio > 0.05:
        trend = "Increasing"
    elif change_ratio < -0.05:
        trend = "Decreasing"
    else:
        trend = "Stable"

    trend_display = {
        "Increasing": "↗ Increasing",
        "Decreasing": "↘ Decreasing",
        "Stable": "→ Stable",
    }
    trend_badge_colors = {
        "Increasing": "orange",
        "Decreasing": "green",
        "Stable": "blue",
    }
    stockout_badge_colors = {"High": "red", "Medium": "orange", "Low": "green"}

    at_risk_pairs = forecast[forecast["risk"].isin(["High", "Medium"])]
    attention_hospitals = int(at_risk_pairs["facility"].nunique())
    forecast_horizon = 7

    st.markdown("### Forecast overview")
    performance_col, trend_col, attention_col, horizon_col = st.columns(
        4, gap="small"
    )
    if scores.empty:
        performance_col.metric(
            "Overall forecasting performance",
            "Not available",
            delta="Insufficient holdout data",
            delta_color="off",
            delta_arrow="off",
        )
    else:
        mean_rf_mae = float(scores["rf_mae"].mean())
        mean_baseline_mae = float(scores["baseline_mae"].mean())
        performance_col.metric(
            "Overall forecasting performance",
            f"{mean_rf_mae:.2f} units/day MAE",
            delta=round(mean_rf_mae - mean_baseline_mae, 2),
            delta_color="inverse",
            delta_description="vs moving-average baseline",
            help=(
                "Mean absolute error from the existing experimental random-forest "
                "benchmark. It is separate from the operational weighted-average "
                "forecast below; lower error is better."
            ),
        )
    trend_col.metric(
        "Medicine demand trend",
        trend_display[trend],
        delta=round(trend_change, 2),
        delta_color=trend_badge_colors[trend],
        delta_arrow="off",
        delta_description="units/day vs prior 7-day average",
        help="Compares the latest seven-day average with the preceding seven days.",
    )
    attention_col.metric(
        "Hospitals requiring attention",
        f"{attention_hospitals} / {len(facility_options)}",
        delta=f"{len(at_risk_pairs)} High/Medium-risk pairs",
        delta_color="off",
        delta_arrow="off",
        help="Facilities with at least one existing High or Medium stockout-risk pair.",
    )
    horizon_col.metric(
        "Forecast horizon",
        f"{forecast_horizon} days",
        delta="Existing daily-rate estimate",
        delta_color="off",
        delta_arrow="off",
    )
    st.caption(
        "The performance KPI reports benchmark MAE, not an accuracy or confidence "
        "score. The operational forecast remains the existing weighted recent/30-day estimate."
    )

    st.markdown("### Demand forecast")
    history_end = int(selected_history["day"].max())
    forecast_days = list(range(history_end + 1, history_end + forecast_horizon + 1))
    forecast_daily_use = float(selected_projection["daily_use"])
    medicine_color = MEDICINE_COLORS.get(selected_medicine, "#06B6D4")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=selected_history["day"],
            y=selected_history["units_used"],
            name="Observed demand (synthetic)",
            mode="lines+markers",
            line=dict(color=medicine_color, width=2),
            marker=dict(color=medicine_color, size=5),
            hovertemplate=(
                "Day %{x}<br>Observed: %{y:.1f} units/day"
                "<extra>%{fullData.name}</extra>"
            ),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=forecast_days,
            y=[forecast_daily_use] * forecast_horizon,
            name="Forecast demand (7 days)",
            mode="lines+markers",
            line=dict(color=medicine_color, width=3, dash="dash"),
            marker=dict(color=medicine_color, size=8, symbol="diamond"),
            hovertemplate=(
                "Day %{x}<br>Forecast: %{y:.2f} units/day"
                "<extra>%{fullData.name}</extra>"
            ),
        )
    )
    fig.add_vrect(
        x0=history_end + 0.5,
        x1=forecast_days[-1] + 0.5,
        fillcolor="rgba(59,130,246,0.08)",
        line_width=0,
        layer="below",
    )
    fig.add_vline(
        x=history_end + 0.5,
        line_dash="dot",
        line_color="#64748B",
    )
    fig.update_layout(
        template="medisync",
        title=f"{selected_medicine} demand · {selected_facility}",
        xaxis_title="Day in simulation",
        yaxis_title="Medicine use (units/day)",
        xaxis=dict(range=[1, forecast_days[-1] + 0.5], dtick=5),
        hovermode="x unified",
        legend=dict(orientation="h", y=1.02, x=0),
        height=390,
        margin=dict(l=20, r=20, t=75, b=25),
    )
    st.plotly_chart(
        fig,
        width="stretch",
        alt=f"Observed {selected_medicine} demand and its seven-day forecast at {selected_facility}.",
    )
    st.caption(
        "The shaded region is the seven-day horizon. Future points repeat the existing "
        "weighted daily-use estimate; the model does not provide day-by-day changes or confidence intervals."
    )

    st.markdown("### Forecast insights")
    st.caption(
        "Automatically summarized from the selected synthetic consumption history "
        "and current operational forecast."
    )
    trend_insight_col, stock_insight_col = st.columns(2, gap="small")
    with trend_insight_col.container(border=True):
        st.badge(
            trend_display[trend],
            color=trend_badge_colors[trend],
        )
        st.markdown("**Medicine demand trend**")
        st.write(
            f"Recent consumption averaged **{recent_mean:.1f} units/day**, "
            f"compared with **{previous_mean:.1f} units/day** in the preceding week."
        )
        if trend == "Increasing":
            st.caption(
                "Suggested review: check that planned replenishment reflects the recent increase."
            )
        elif trend == "Decreasing":
            st.caption(
                "Suggested review: reassess planned orders against recent use while maintaining required reserves."
            )
        else:
            st.caption(
                "Suggested review: continue routine replenishment checks; the recent rate is broadly steady."
            )

    stockout_risk = str(selected_projection["risk"])
    days_until_stockout = float(selected_projection["days_until_stockout"])
    with stock_insight_col.container(border=True):
        st.badge(
            f"{stockout_risk} stockout risk",
            color=stockout_badge_colors[stockout_risk],
        )
        st.markdown("**What the stock forecast means**")
        st.write(
            f"At the estimated **{forecast_daily_use:.2f} units/day**, current stock "
            f"is projected to cover about **{days_until_stockout:.1f} days** at "
            f"{selected_facility}."
        )
        if stockout_risk == "High":
            st.caption(
                "Suggested review: assess replenishment or available transfer options promptly."
            )
        elif stockout_risk == "Medium":
            st.caption(
                "Suggested review: check order timing and supplier lead time before cover tightens."
            )
        else:
            st.caption(
                "Suggested review: maintain routine stock monitoring and replenishment checks."
            )

    with st.expander("Technical Model Metrics", expanded=False):
        st.caption(
            "Evaluation methodology is unchanged: chronological holdout of the final "
            "seven target days, with one-step predictions using observed prior demand. "
            "The experimental random-forest benchmark is compared with the moving-average baseline."
        )
        st.caption(
            "The operational forecast above remains the existing weighted-average model. "
            "Holdout metrics are error measurements, not accuracy percentages or confidence scores."
        )
        if scores.empty:
            st.info("Not enough historical data is available for the existing holdout evaluation.")
        else:
            technical_scores = scores.rename(
                columns={
                    "facility": "Hospital",
                    "medicine": "Medicine",
                    "rf_mae": "Random forest MAE",
                    "baseline_mae": "Moving average MAE",
                    "rf_rmse": "Random forest RMSE",
                    "baseline_rmse": "Moving average RMSE",
                    "selected": "Lower-MAE method",
                }
            )
            st.dataframe(
                technical_scores,
                column_config={
                    "Random forest MAE": st.column_config.NumberColumn(format="%.3f"),
                    "Moving average MAE": st.column_config.NumberColumn(format="%.3f"),
                    "Random forest RMSE": st.column_config.NumberColumn(format="%.3f"),
                    "Moving average RMSE": st.column_config.NumberColumn(format="%.3f"),
                },
                hide_index=True,
                width="stretch",
                alt="Existing per-hospital and per-medicine forecast benchmark metrics",
            )

elif page == "Digital Twin":
    header("Network Digital Twin", "Compare no action with a one-time transport-aware redistribution plan.")
    days=st.slider("Simulation days",7,30,30)
    shock=st.slider("Network demand multiplier",1.0,3.0,1.0,.25)
    max_km=st.slider("Maximum route distance (synthetic km)",20,100,100)
    scenario=forecast.copy(); scenario.daily_use*=shock; scenario.days_until_stockout=scenario.quantity/scenario.daily_use
    plan=route_plan(inventory,scenario,facilities,max_km)
    result=simulate(inventory,forecast,plan,days,shock)
    st.dataframe(
        result.groupby("policy").tail(1),
        width="stretch",
        hide_index=True,
        alt="Final unmet-demand and expired-stock outcomes by digital-twin policy.",
    )
    st.plotly_chart(
        px.line(result, x="day", y="unmet_units", color="policy", template="medisync"),
        width="stretch",
        alt="Cumulative unmet demand over time with and without redistribution.",
    )
    st.dataframe(
        plan,
        width="stretch",
        hide_index=True,
        alt="Proposed transport-aware medicine transfers for the digital-twin scenario.",
    )
    st.caption("No procurement arrivals or repeated replanning; fractional demand represents expected consumption. No saved stock is changed.")



if page == 'Resilience Lab':
    from utils.resilience import scenario
    header('Resilience Lab', 'Counterfactual decision intelligence | simulated network')
    st.caption('Compare four policies using common stochastic demand, constrained allocation and daily batch expiry. No live actions.')
    a,b,c=st.columns(3)
    horizon=a.slider('Simulation days',7,30,14); surge=b.slider('Demand multiplier',1.,5.,1.5,.25); delay=c.slider('Delivery delay (days)',0,7,0)
    names=facilities.facility.tolist(); routes=[(x,y) for i,x in enumerate(names) for y in names[i+1:]]
    blocked=st.selectbox('Blocked direct route',[None]+routes,format_func=lambda x:'None' if x is None else ' / '.join(x))
    equity=st.slider('Illustrative equity weighting',0.,3.,1.,.25)
    st.caption('Vulnerability uses synthetic facility-order proxy, not measured rural access. Costs are illustrative cost units. Direct routes only.')
    if st.button('Evaluate all four policies',type='primary'):
        with st.spinner('Solving allocation and simulating outcomes...'):
            st.session_state.resilience_result=scenario(inventory,forecast,facilities,horizon,surge,blocked,delay,equity)
            st.session_state.resilience_settings=(horizon,surge,blocked,delay,equity)
    if 'resilience_result' in st.session_state:
        if st.session_state.resilience_settings!=(horizon,surge,blocked,delay,equity): st.warning('Settings changed: rerun to update results.')
        summary,series,plans,risks,orders=st.session_state.resilience_result
        best=summary.sort_values('score').iloc[0]; base=summary.iloc[0]
        a,b,c=st.columns(3); a.metric('Recommended policy',best.policy); b.metric('Unmet units avoided',round(base.unmet-best.unmet,1)); c.metric('Estimated cost units',round(best.cost,1))
        st.dataframe(
            summary.round(2),
            width="stretch",
            hide_index=True,
            alt="Outcome and decision scores for all four simulated resilience policies.",
        )
        st.plotly_chart(
            px.line(series, x="day", y="unmet", color="policy", template="medisync", title="Cumulative unmet demand"),
            width="stretch",
            alt="Cumulative unmet medicine demand over time for each resilience policy.",
        )
        st.plotly_chart(
            px.bar(summary, x="policy", y="waste", template="medisync", title="Expired units"),
            width="stretch",
            alt="Estimated expired medicine units under each resilience policy.",
        )
        st.markdown("### Prediction agent: seven-day stockout probability")
        st.dataframe(
            risks.sort_values("stockout_probability_7d", ascending=False),
            width="stretch",
            hide_index=True,
            alt="Seven-day stockout probability by hospital and medicine.",
        )
        st.markdown("### Logistics and procurement agents: proposed actions")
        chosen = st.selectbox(
            "Inspect policy",
            summary.policy.tolist(),
            index=summary.policy.tolist().index(best.policy),
        )
        st.dataframe(
            plans[chosen],
            width="stretch",
            hide_index=True,
            alt=f"Proposed medicine transfers under the {chosen} policy.",
        )
        st.dataframe(
            orders[chosen].query("order_units > 0"),
            width="stretch",
            hide_index=True,
            alt=f"Positive procurement quantities under the {chosen} policy.",
        )
        st.info('Decision score = 100 × vulnerability-weighted unmet units + expired units + illustrative cost. Allocation uses horizon-level optimisation; daily simulation checks actual timing. Proposals require human review and are not executed here.')
        st.download_button('Export policy comparison',summary.to_csv(index=False),'policy_comparison.csv','text/csv')


st.markdown("---")
st.caption("SIMULATION ONLY · All facilities, stock records, consumption data and recommendations are synthetic. Not for real clinical or procurement decisions.")
