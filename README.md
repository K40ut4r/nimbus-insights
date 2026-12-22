# Nimbus Insights

**Turning a homemade weather station into a forecast that beats the public one, for one exact spot.**
Data pipeline, machine learning, API and dashboard by **Kaoutar** ([@K40ut4r](https://github.com/K40ut4r)).

![CI](https://github.com/K40ut4r/nimbus-insights/actions/workflows/ci.yml/badge.svg)

![Three days of simulated station data: temperature, pressure and rain](docs/simulated-3-days.svg)

The Nimbus station ([nimbus-station](https://github.com/Aya04LA/nimbus-station), built by Aya) measures the weather on site every few minutes. This repo is **everything that happens to that data next**:
- it's ingested and validated;
- it's compared with the regional forecast;
- it's used to predict the next 1–3 hours;
- the results are served as a live dashboard anyone can open.

> EFM project, IoT module: Project 15, *Station météo locale et prévision à court terme*.

## The question this project answers
> *Can a €20 station on a roof, plus a little machine learning, forecast the next 3 hours **better than a free national weather API** for that exact spot?*

Every model is scored against two baselines on held-out data:
- **persistence**: "the next 3 hours look like now";
- **raw Open-Meteo**: the public forecast.

Error numbers are published only once they're measured. None are invented.

## What's in here

### 🧠 Three models, each with a baseline to beat
| Model | Predicts | Baseline | Metric |
|---|---|---|---|
| Short-term forecaster | temperature and pressure at +1, +2, +3 h | persistence, Open-Meteo | MAE / RMSE per horizon |
| Rain classifier | rain in the next 1–3 h, from **pressure tendency** + humidity | Zambretti rule (classic barometer forecast) | precision / recall / F1, confusion matrix |
| Bias corrector | how wrong the API is *here* (local − API) | raw API | RMSE before vs after |

The rain classifier is exported as C coefficients (`edge_model.h`) and **runs on the ESP32 in Aya's firmware**, so rain alerts keep working with no network. A model trained here, executing on hardware there.

### 🛰️ A station simulator, so nothing waits on hardware
[`nimbus/simulator.py`](nimbus/simulator.py) generates telemetry that follows the contract, with believable physics:
- a daily temperature cycle;
- low-pressure fronts in which **pressure falls before rain** (the chart above);
- a rain plate that wets fast and dries slowly.

It can write datasets or publish live to MQTT, and its physics are checked by tests.
```bash
python -m nimbus.simulator --days 14 --csv data/sim.csv     # training/dev dataset
python -m nimbus.simulator --mqtt localhost --speed 60      # live feed for the dashboard, 60x speed
```

### 📜 Contract-validated ingest
Every MQTT message is checked against [`contract/nimbus-contract.json`](contract/), the interface shared with nimbus-station. Messages are checked for types, physical ranges, enums and NaN. Invalid messages are counted and logged, never stored silently. CI fails if this copy of the contract drifts from Aya's.

### 📊 Dashboard + public API (in progress)
- A weather-app-style dashboard: now, next 3 h (*our model vs Open-Meteo vs what actually happened*), a model report card, and station health.
- A read-only, rate-limited FastAPI on the Raspberry Pi.
- Public demo on GitHub Pages, with a replay mode so it works even when the Pi is off.
- **Real** load-test numbers.

## Status
| | |
|---|---|
| ✅ | Contract validator (stdlib only) with 15 tests |
| ✅ | Station simulator with physics tests: pressure falls before rain, warm afternoons, dark nights |
| ✅ | CI: lint, format, tests, contract drift check against nimbus-station |
| 🔜 | Pi gateway: Mosquitto (auth + per-station ACL) → ingest → SQLite |
| 🔜 | Open-Meteo fetcher (cached, rate-limited) + historical download for pre-training |
| 🔜 | Models 1–3 + report card; `edge_model.h` export for the firmware |
| 🔜 | FastAPI + dashboard + GitHub Pages replay + Cloudflare Tunnel live view |
| 🔜 | Load test (k6 or Locust), with real numbers in this README |

## Run it
```bash
pip install -e ".[dev]"
pytest -q
python -m nimbus.simulator --days 3 --svg docs/simulated-3-days.svg
```

## Repo map
```
contract/   shared interface with nimbus-station
nimbus/     contract.py · simulator.py · preview.py (gateway, ml, api coming)
tests/      contract + simulator tests
docs/       project plan, charts
```

---
Part of **Nimbus**, a two-person project:

| | Owner | Repo |
|---|---|---|
| 🛰️ The station: hardware, CAD, firmware | Aya Laajoul | [nimbus-station](https://github.com/Aya04LA/nimbus-station) |
| 🧠 The intelligence: data, ML, API, dashboard | Kaoutar | **nimbus-insights** (you are here) |
