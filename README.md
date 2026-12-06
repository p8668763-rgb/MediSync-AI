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

Recommended: Python 3.10 or newer.

```bash
python -m venv .venv
```

Windows PowerShell:
```powershell
.venv\Scripts\Activate.ps1
```

Install dependencies:
```bash
pip install -r requirements.txt
```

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
- Predictions use a simple average daily consumption baseline over synthetic 30-day history. They are not validated machine-learning forecasts.
- Transfers are simulated local inventory updates only. No real hospital, supplier, transport or patient system is connected.
- All procurement and redistribution proposals require authorised human review.
- Do not use this prototype to make real clinical or procurement decisions.

## Project structure

```text
medisync_ai/
├── app.py
├── requirements.txt
├── README.md
├── .gitignore
├── data/
│   └── .gitkeep
└── utils/
    ├── __init__.py
    └── engine.py
```

## V3 hackathon additions
Transport-aware greedy proposals use assumed route distances and delivery days. Approval in Stock Exchange is an immediate simulated receipt, not actual transport; Digital Twin separately models transit delays. Reviewer names are self-declared, not authenticated, and activity is session-only. Model Validation benchmarks a random forest against a seven-day moving average; it does not replace the operational weighted forecast. Digital Twin compares one-time redistribution with no intervention, without procurement or recurring replanning. All results are synthetic.

## V4 Resilience Lab
Open Resilience Lab, select demand surge, delivery delay, blocked direct route and illustrative equity weight, then evaluate policies. Uses SciPy MILP for horizon-level allocation, Monte Carlo Poisson demand for risk estimates, and daily FEFO simulation of expected demand with arrivals. The optimisation is not a full time-expanded network solver; uncertainty estimates ignore expiry and replenishment, equity is a synthetic proxy, and costs are illustrative. No live data or clinical decisions. Results are proposals only.

## Premium frontend edition
Run from this directory so Streamlit loads `.streamlit/config.toml`:

    python -m pip install -r requirements.txt
    python -m streamlit run app.py

All 12 V4 modules and original backend files are retained. New frontend assets are `premium.py`, `premium.css` and `.streamlit/config.toml`. All data is simulated.

QA: Python compilation, new Plotly figure construction, CSV serialization/roundtrip for all three exports, simulated transfer inventory conservation, and resilience scenario execution passed. Streamlit is unavailable in the build environment and dependency installation failed due to network/DNS restrictions. Browser navigation, actual download buttons, inventory form submission and responsive rendering remain unverified. Before competition use, launch locally, visit every sidebar page, save a test inventory quantity, approve a simulated transfer, download both Reports CSVs and the Resilience Lab policy CSV, and check narrow and wide browser layouts. Use a disposable copy for mutation tests.
