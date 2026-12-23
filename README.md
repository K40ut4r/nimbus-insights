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

### 🕰️ Years of history to train on
[`nimbus/history.py`](nimbus/history.py) downloads hourly temperature, humidity, surface pressure and rain for the station's coordinates, from two [Open-Meteo](https://open-meteo.com/) APIs:

| Source | What it is | Used as |
|---|---|---|
| `archive` | ERA5 reanalysis (weather models corrected with observations) | what happened |
| `forecast` | the first hours of every archived model run, stitched together | what the public forecast said |

```bash
python -m nimbus.history --lat 33.5731 --lon -7.5898    # 2022 to 7 days ago, into data/openmeteo/
```
There is one CSV per source and year. Years already on disk are never downloaded again, and `load()` / `load_pairs()` read the files without touching the network. A first run for Casablanca took 10 requests and gave **43,440 hours with both sources and no gaps** (1 January 2022 to 15 December 2026).

**A trap we avoided:** left on its default, the archive uses the same weather model as the archived forecasts until mid-November 2022. For our location the two temperature series were *identical*, which would have made the public forecast look perfect. The archive is therefore pinned to ERA5. Against it, the forecast's mean absolute temperature error is 1.07 °C over the whole period.

**Limits:** ERA5 describes a grid cell several kilometres wide, not our roof. It's good for pre-training; the final "do we beat the forecast?" score has to come from the station's own readings.

### 📏 The baselines: what every model has to beat
[`ml/baselines.py`](ml/baselines.py) scores four ways to predict temperature and pressure 1 to 3 hours ahead. It learns on 2022–2025 (2025 picks the settings) and is scored once on 2026, which it has never seen. MAE / RMSE, lower is better, best in bold:

| Predicting | Persistence | Public forecast | Forecast, anchored | Ridge |
|---|---|---|---|---|
| temperature +1 h (°C) | 0.78 / 1.06 | 1.05 / 1.43 | 0.39 / 0.55 | **0.28 / 0.43** |
| temperature +2 h (°C) | 1.52 / 2.01 | 1.05 / 1.43 | 0.66 / 0.89 | **0.54 / 0.77** |
| temperature +3 h (°C) | 2.21 / 2.88 | 1.05 / 1.43 | 0.87 / 1.15 | **0.75 / 1.04** |
| pressure +1 h (hPa) | 0.33 / 0.41 | 0.30 / 0.39 | 0.27 / 0.35 | **0.20 / 0.26** |
| pressure +2 h (hPa) | 0.60 / 0.73 | **0.30 / 0.39** | 0.32 / 0.41 | 0.31 / 0.41 |
| pressure +3 h (hPa) | 0.83 / 1.02 | **0.30 / 0.39** | 0.37 / 0.48 | 0.41 / 0.55 |

*Forecast, anchored* is the value now plus the change the public forecast announced. *Ridge* is a linear model on the last 24 hours and the time of day and year.

- Ridge beats persistence at every horizon, in all 12 months of the test.
- Ridge beats the public forecast on temperature. **On pressure it wins only at +1 h**; at +2 h and +3 h the public forecast is still better.

**How to read these numbers:** "what really happened" is ERA5 here, not our station. ERA5 is smoother than a real sensor, so expect larger errors on the roof. The archived forecast can also include model runs made after the moment we predict from. So it is never given to Ridge, and as an opponent it is, if anything, flattered.

```bash
pip install -e ".[ml]"
python -m ml.baselines --lat 33.5731 --lon -7.5898    # writes ml/results/baselines.json
```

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
| ✅ | Pi gateway: Mosquitto (no anonymous access, per-station ACL) → ingest → SQLite |
| ✅ | Open-Meteo fetcher, at most one call per 15 min, every fetch stored for scoring |
| ✅ | Read-only, rate-limited FastAPI: `/now`, `/history`, `/forecast`, `/stations`, `/health` |
| ✅ | Historical download for pre-training: hourly weather and archived forecasts since 2022 |
| ✅ | Persistence and Ridge baselines for the 1–3 h forecast, scored on 2026 |
| ✅ | 95 tests: contract, simulator, ingest rules, API, rate limiter, forecast cache, history, baselines, broker ACL |
| 🔜 | Models 1–3 + report card; `edge_model.h` export |
| 🔜 | Dashboard + GitHub Pages replay + Cloudflare Tunnel live view |
| 🔜 | Load test (k6 or Locust), with real numbers in this README |

## The gateway (Raspberry Pi)
```mermaid
flowchart LR
  S[Nimbus station<br/>ESP32] -- "MQTT QoS 1<br/>user = station id" --> M[(Mosquitto<br/>auth + ACL)]
  M --> I[ingest<br/>contract validation]
  I --> D[(SQLite, WAL)]
  O[Open-Meteo<br/>≤ 1 call / 15 min] --> F[forecast] --> D
  D -- read-only --> A[FastAPI<br/>rate-limited] --> W[dashboard]
```

| Piece | What it does | Why this way |
|---|---|---|
| [`gateway/mosquitto/`](gateway/mosquitto/) | Broker with no anonymous access. The ACL uses `%u`: a station's user name **is** its station id | A stolen station password can't publish as another station, or touch `config`. [`tests/test_acl.py`](tests/test_acl.py) checks the ACL against the contract |
| [`nimbus/ingest.py`](nimbus/ingest.py) | Validates every message, stores readings, alerts and online/offline status | Invalid data is **recorded with the reason** in `quality_events`, never silently dropped. It also flags QoS 1 duplicates, `seq` gaps (lost readings), `seq` resets (station reboots) and timestamps from the future |
| [`nimbus/openmeteo.py`](nimbus/openmeteo.py) | Stores the public forecast for the station location | Uses `surface_pressure`, which is comparable with the station's own pressure, unlike `pressure_msl`. Every fetch is kept, because "beat the public forecast" is scored against what it *said at the time* |
| [`nimbus/api.py`](nimbus/api.py) | Serves the data to the dashboard | SQLite opened with `mode=ro`, so no request can change data. Parameterised queries, bounded `hours`, and a token bucket per client (429 + `Retry-After`) |
| SQLite in WAL mode | One writer (ingest), many readers (API) | One station at one reading per minute is about 525k rows a year: no database server needed on a Pi |

### API
| Endpoint | Returns |
|---|---|
| `GET /now?station=node1` | latest reading, age, `stale` flag (> 15 min), online/offline, public forecast for this hour |
| `GET /history?station=&hours=24` | readings averaged into at most 600 points (`hours` from 1 to 744) |
| `GET /forecast?hours=24` | latest Open-Meteo forecast from now on |
| `GET /stations` | every station, reading count, last seen, status |
| `GET /health` | DB reachable, data freshness per station, messages rejected in 24 h, forecast age |

Interactive docs are at `/docs`.

## Run it
```bash
pip install -e ".[dev,ml]"
pytest -q
python -m nimbus.simulator --days 3 --svg docs/simulated-3-days.svg
```

On the Pi:
```bash
cp .env.example .env                              # MQTT password, station location
./gateway/mosquitto/add-user.sh nimbus-server     # server user
./gateway/mosquitto/add-user.sh node1             # one user per station (= station id)
docker compose up -d                              # broker, ingest, forecast, API on :8000
python -m nimbus.simulator --mqtt localhost --speed 60   # optional: fake station for testing
```

## Repo map
```
contract/   shared interface with nimbus-station
nimbus/     contract · simulator · preview · db · ingest · openmeteo · history · api
ml/         forecast baselines and their results
gateway/    Mosquitto config, ACL, user script
tests/      contract, simulator, ingest, API, forecast cache, history, baselines, ACL
docs/       project plan, charts
```

Weather data by [Open-Meteo.com](https://open-meteo.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). Contains modified Copernicus Climate Change Service information (ERA5).

---
Part of **Nimbus**, a two-person project:

| | Owner | Repo |
|---|---|---|
| 🛰️ The station: hardware, CAD, firmware | Aya Laajoul | [nimbus-station](https://github.com/Aya04LA/nimbus-station) |
| 🧠 The intelligence: data, ML, API, dashboard | Kaoutar | **nimbus-insights** (you are here) |
