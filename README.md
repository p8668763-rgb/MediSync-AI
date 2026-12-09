# MediSync AI

**AI-powered healthcare medicine supply intelligence platform** built as a simulated competition prototype.

## What it demonstrates

1. Predictive Stockout Intelligence — estimates days of stock remaining from synthetic consumption history.
2. Medicine Expiry Intelligence — flags batches approaching expiry and supports FEFO review.
3. Smart Resource Redistribution — matches surplus facilities to facilities with predicted shortages while protecting source reserves.
4. Intelligent Procurement Planning — calculates reorder targets using daily use, lead time, safety reserve and a target buffer.
5. AI Decision Intelligence — explains risks and suggests next actions.

## Simulated network

Five fictional healthcare facilities:
- Aster City Hospital — Dehradun
- Riverbend Medical Centre — Rishikesh
- North Valley Hospital — Haridwar
- Himalayan Care Institute — Roorkee
- GreenCross General Hospital — Saharanpur

All facilities, stock quantities, batches, expiry dates and consumption records are synthetic.

## Run locally

Recommended: Python 3.14, matching the pinned and tested dependency lock.

```bash
python -m venv .venv
```

Windows PowerShell:
```powershell
.venv\Scripts\Activate.ps1
```

Install dependencies:
```bash
pip install -r requirements.lock
```

For deployment, configure Streamlit OpenID Connect in `.streamlit/secrets.toml` (or
the hosting provider's secret manager). The example below is a template only; do
not commit the real client secret or cookie secret:

```toml
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"
cookie_secret = "replace with a securely generated random value"

[auth.google]
client_id = "your-oauth-client-id"
client_secret = "your-oauth-client-secret"
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"

[roles]
"inventory.manager@example.org" = { roles = ["inventory_manager"], hospitals = ["Aster City Hospital"] }
"transfer.approver@example.org" = { roles = ["transfer_approver"], hospitals = ["Aster City Hospital", "Riverbend Medical Centre"] }
```

Only authenticated accounts listed under `[roles]` can mutate inventory or
approve transfers; the `admin` role grants both permissions. Without OIDC
configuration, the app remains read-only. Reviewer identity is taken from the
authenticated account, not entered by the user.

Launch:
```bash
streamlit run app.py
```

The app opens locally in your browser, usually at `http://localhost:8501`.

## GitHub submission

Create a **public** repository with one branch. Keep the repository under the event's 10 MB limit. Do not upload `.venv`, secrets, real patient data or large generated files.

```bash
git init
git add .
git commit -m "Initial MediSync AI prototype"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/medisync-ai.git
git push -u origin main
```

## Important limitations

- This is a simulated decision-support demonstration, not a production healthcare system.
- Predictions use a weighted demand estimate (70% recent 10-day average, 30% 30-day average) over synthetic consumption history. They are not validated machine-learning forecasts.
- Transfers are simulated local inventory updates only. No real hospital, supplier, transport or patient system is connected.
- All procurement and redistribution proposals require authorised human review.
- Do not use this prototype to make real clinical or procurement decisions.

## Procurement calculation

The operational weighted daily-use estimate is:

```text
Weighted Daily Use = (0.70 × mean units used over days 21–30)
                   + (0.30 × mean units used over days 1–30)
```

The prototype target stock and recommended order are:

```text
Target Stock = ceil(Weighted Daily Use × (Lead Time + 14) + Minimum Reserve)
Suggested Order = max(0, Target Stock - Available Stock)
```

Target stock uses upward rounding to the nearest whole unit. The suggested
order also is a whole unit quantity and is never negative. The 14-day buffer
is a synthetic planning assumption used by this prototype; it is not a
clinically validated healthcare requirement. This model is not sufficient for
real clinical or procurement decisions.

## Project structure

```text
medisync_ai/
├── app.py
├── premium.py
├── premium.css
├── requirements.txt
├── requirements.lock
├── README.md
├── .gitignore
├── data/
│   └── inventory.csv
├── utils/
│   ├── __init__.py
│   ├── advanced.py
│   ├── auth.py
│   ├── engine.py
│   └── resilience.py
├── .github/
│   └── workflows/
│       └── test.yml
└── tests/
    ├── test_auth.py
    └── test_engine.py
```

## V3 hackathon additions
Transport-aware greedy proposals use assumed route distances and delivery days. Approval in Stock Exchange is an immediate simulated receipt, not actual transport; Digital Twin separately models transit delays. Transfer activity is session-only. Model Validation benchmarks a random forest against a seven-day moving average; it does not replace the operational weighted forecast. Digital Twin compares one-time redistribution with no intervention, without procurement or recurring replanning. All results are synthetic.

## V4 Resilience Lab
Open Resilience Lab, select demand surge, delivery delay, blocked direct route and illustrative equity weight, then evaluate policies. Uses SciPy MILP for horizon-level allocation, Monte Carlo Poisson demand for risk estimates, and daily FEFO simulation of expected demand with arrivals. The optimisation is not a full time-expanded network solver; uncertainty estimates ignore expiry and replenishment, equity is a synthetic proxy, and costs are illustrative. No live data or clinical decisions. Results are proposals only.

## Premium frontend edition
Run from this directory so Streamlit loads `.streamlit/config.toml`:

    python -m pip install -r requirements.lock
    python -m streamlit run app.py

All 12 V4 modules and original backend files are retained. New frontend assets are `premium.py`, `premium.css` and `.streamlit/config.toml`. All data is simulated.

Run the automated unit tests with `python -m unittest discover -s tests -v`.
The GitHub Actions workflow runs these tests and audits pinned dependencies with
`pip-audit`. Browser navigation, actual download buttons, and responsive layout
still need manual verification before deployment.
