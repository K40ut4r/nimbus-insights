# Nimbus Insights

**Can a homemade weather station beat the public forecast for one exact spot?**
Data pipeline, machine learning, API and dashboard by **Kaoutar** ([@K40ut4r](https://github.com/K40ut4r)).

![CI](https://github.com/K40ut4r/nimbus-insights/actions/workflows/ci.yml/badge.svg)

![Three days of simulated station data: temperature, pressure and rain](docs/simulated-3-days.svg)

The Nimbus station ([nimbus-station](https://github.com/Aya04LA/nimbus-station), built by Aya) measures the weather on site every few minutes. This repo is **everything that happens to that data next**:
- it's ingested and validated;
- it's compared with the regional forecast;
- it's used to predict the next 1–3 hours;
- the results are served as a live dashboard anyone can open.

> EFM project, IoT module: Project 15, *Station météo locale et prévision à court terme*.

**[▶ Open the demo](https://k40ut4r.github.io/nimbus-insights/)**: a real week in Casablanca, replayed hour by hour, with our forecast, the public one, and what happened.

## The question this project answers
> *Can a small homemade station on a roof, plus a little machine learning, forecast the next 3 hours **better than a free national weather API** for that exact spot?*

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

The rain classifier is exported as C coefficients (`edge_model.h`) **for the ESP32 in Aya's firmware**, so rain alerts can work with no network: a model trained here, for hardware there. The file is ready; it still has to be installed and flashed.

### 🛰️ A station simulator, so nothing waits on hardware
[`nimbus/simulator.py`](nimbus/simulator.py) generates telemetry that follows the contract, with believable physics:
- a daily temperature cycle;
- low-pressure fronts in which **pressure falls before rain** (the chart above);
- a rain plate that wets fast and dries slowly.

It can write datasets or publish live to MQTT, and its physics are checked by tests.
```bash
python -m nimbus.simulator --days 14 --csv data/sim.csv     # training/dev dataset
python -m nimbus.simulator --mqtt localhost --user sim-1 --password "..." --interval 5   # live feed, one reading every 5 s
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

### 🌧️ Will it rain in the next 3 hours?
[`ml/rain.py`](ml/rain.py) compares a logistic regression and a random forest with the Zambretti rule, the classic barometer forecast that Aya's firmware uses today. "Rain" means at least 0.1 mm in one of the next 3 hours, which is the case for 13 % of the hours of 2026. Same rules as above: thresholds chosen on 2025, scored on 2026.

| Method | Precision | Recall | F1 | False-alarm rate | F1 when dry now |
|---|---|---|---|---|---|
| Already raining (no model) | 87 % | 65 % | 0.75 | 1 % | 0.00 |
| Zambretti rule (baseline) | 26 % | 7 % | 0.12 | 3 % | 0.08 |
| **Edge model**: logistic regression, the ESP32's 4 inputs | 28 % | 54 % | 0.37 | 22 % | 0.18 |
| Random forest, same 4 inputs | 37 % | 42 % | 0.40 | 11 % | 0.20 |
| **Server model**: logistic regression, last 24 h | 71 % | 74 % | 0.73 | 5 % | 0.31 |
| Random forest, last 24 h | 78 % | 72 % | 0.75 | 3 % | 0.25 |
| Public forecast (flattered, see above) | 82 % | 55 % | 0.66 | 2 % | **0.44** |

| Confusion matrix (hours) | Rain caught | Rain missed | False alarms | Correctly dry |
|---|---|---|---|---|
| Zambretti rule | 83 | 1025 | 240 | 7001 |
| Edge model | 599 | 509 | 1571 | 5670 |
| Server model | 821 | 287 | 328 | 6913 |

What this says, good and bad:
- **The edge model beats the rule it replaces**: F1 0.37 against 0.12 (95 % interval of the gain: +0.17 to +0.32). It catches 7 times more rainy hours.
- **It also cries wolf**: about 7 warnings in 10 are false.
- **Rain that hasn't started yet is hard.** Much of the server model's score comes from rain that is already falling, and simply answering "it's raining, so it will rain" does as well overall. The last column keeps only the hours that are dry now: there the public forecast is still the best.
- **Pressure tendency is not what helps here.** Removing it changes nothing on 2025; humidity does the work. A random forest on the same inputs gains little, so the inputs are the limit. Adding the *level* of pressure and the temperature, which the station already measures, lifts F1 on 2025 from 0.42 to 0.58. That's the next thing to try on the ESP32.

```bash
python -m ml.rain --lat 33.5731 --lon -7.5898    # about 30 s, writes ml/results/rain.json (all the numbers above)
```

### 📟 The model on the ESP32
[`ml/export_edge.py`](ml/export_edge.py) writes the edge model as [`edge_model.h`](ml/results/edge_model.h), in the format Aya's firmware reads. CI compiles the header with gcc and checks that C and Python give the same probabilities.

The station doesn't score hours, it sends **alerts**, and after each one it stays quiet until the probability has dropped 0.1 below the threshold. With the threshold that scores hours best (0.15), it could stay silent for 17 days. So the exported threshold is chosen by replaying that alert logic on 2025. Result on 2026:

| | Alerts sent | Followed by rain within 3 h | Rain episodes caught |
|---|---|---|---|
| Zambretti rule | 144 | 28 (19 %) | 23 of 106 |
| Edge model 1.0.0 | 213 | 49 (23 %) | 44 of 106 |

It catches nearly twice as many episodes, but most alerts are still false. Version 1.0.0 proves the path from training to chip; it is not yet a forecast to rely on.

```bash
python -m ml.export_edge --version 1.0.0    # after ml.rain; then copy to nimbus-station/firmware/include/
```

### 📊 The dashboard
[`dashboard/`](dashboard/) is served by the API itself, at `/`. It shows the weather now, the next 3 hours (**our model next to Open-Meteo**), and the last 24 hours or 7 days of measurements. In French and English, light and dark, on a phone or a computer.

- **No framework and no build step:** HTML, CSS and JavaScript modules, no dependency to update. The charts are about 150 lines of SVG. The price is writing by hand what a chart library would give.
- **It says what it doesn't know.** A simulated station is labelled as such. If readings stop, the forecast is hidden instead of being computed from old data. Gaps in the measurements stay visible as gaps.
- **Accessible:** charts can be read with the arrow keys or as a table, and the reduced motion, reduced transparency and high contrast settings are respected.

The forecast it shows comes from [`ml/station_model.py`](ml/station_model.py): the Ridge model above, without rainfall in mm, which the station can't measure. On 2026 its errors are the same to two decimals. [`nimbus/predict.py`](nimbus/predict.py) runs it without any ML library, and a test checks that it builds its inputs exactly as in training. It needs the last 24 hours of readings. **Those scores are on ERA5; it hasn't been scored on the real station yet.**

```bash
python -m ml.station_model --lat 33.5731 --lon -7.5898    # writes nimbus/models/forecast.json
NIMBUS_DB=nimbus.db uvicorn nimbus.api:app --port 8000    # dashboard on http://localhost:8000
```

Still to come: a model report card and station health.

### ▶ The public demo
The [demo](https://k40ut4r.github.io/nimbus-insights/) is the same page on GitHub Pages, so it works when the Pi is off. It replays 8 to 15 December 2026: our model's forecast, Open-Meteo's, and what happened next.

- **It's real weather, but not our station:** ERA5 data for Casablanca, labelled as such on the page. A recording of the station will replace it.
- **The week isn't picked for its scores:** it's the last one in the downloaded history. The model was trained on 2022–2025 only.
- **Result on that week**, mean absolute error at +3 h: temperature 0.75 °C for our model against 1.12 °C for Open-Meteo; pressure 0.39 hPa against 0.24 hPa, so there the public forecast wins.

```bash
python -m nimbus.replay --lat 33.5731 --lon -7.5898 --place Casablanca    # writes dashboard/replay.json
```
On the Pi, the same replay is at `/?replay`.

## Status
| | |
|---|---|
| ✅ | Contract validator (stdlib only) with 15 tests |
| ✅ | Station simulator with physics tests: pressure falls before rain, warm afternoons, dark nights |
| ✅ | CI: lint, format, tests, contract drift check against nimbus-station |
| ✅ | Pi gateway: Mosquitto (no anonymous access, per-station ACL) → ingest → SQLite |
| ✅ | Open-Meteo fetcher, at most one call per 15 min, every fetch stored for scoring |
| ✅ | Read-only, rate-limited FastAPI: `/now`, `/history`, `/forecast`, `/predict`, `/alerts`, `/stations`, `/health` |
| ✅ | Historical download for pre-training: hourly weather and archived forecasts since 2022 |
| ✅ | Persistence and Ridge baselines for the 1–3 h forecast, scored on 2026 |
| ✅ | Rain classifier scored against the Zambretti rule on 2026 |
| ✅ | `edge_model.h` export for the ESP32, checked against a C compiler in CI |
| ✅ | Dashboard v1: conditions now, our 3 h forecast vs Open-Meteo, 24 h and 7-day charts |
| ✅ | 184 Python tests and 18 JavaScript tests: contract, simulator, ingest rules, API, dashboard, rate limiter, forecast cache, history, baselines, rain models, edge export, broker ACL |
| 🔜 | Bias correction and models on real station data + report card |
| ✅ | Laptop demo: the whole project in one command, without hardware or network |
| ✅ | Linked demo: the station's real firmware on a virtual ESP32, feeding this backend and dashboard |
| ✅ | Public demo: a real week replayed on GitHub Pages |
| 🔜 | Live view through a Cloudflare Tunnel (configured, not tried yet) |
| 🔜 | Dashboard v2 (report card, station health) |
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
| `GET /predict?station=` | our temperature and pressure at +1, +2, +3 h, with Open-Meteo's for the same times (`ready: false` without 24 h of readings) |
| `GET /alerts?station=&hours=24&limit=5` | the station's latest alerts, newest first: rain, rain predicted, sensor fault |
| `GET /stations` | every station, reading count, last seen, status |
| `GET /health` | DB reachable, data freshness per station, messages rejected in 24 h, forecast age |

Interactive docs are at `/docs`.

## The whole project on one laptop
No station, no Raspberry Pi, no broker, no internet: the backup plan for a demo.
```bash
pip install -e .          # once, with internet
python -m nimbus.demo     # opens the dashboard
```
A simulated station feeds the real validation, database, API and dashboard, with a new reading every 10 seconds. Type a letter, then Enter: `w` pours water on the rain sensor, `x` sends an impossible reading that gets refused, `o` unplugs the station, `q` quits. The page follows within about 15 seconds. The data is labelled as simulated, and `/?replay` shows the real week next to Open-Meteo, offline too. With `--lan`, a phone on the same Wi-Fi can open the page.

### With the virtual ESP32
```bash
git clone https://github.com/Aya04LA/nimbus-station    # once, next to this repository
python -m nimbus.demo --board                          # both pages, side by side
```
The readings then come from the [virtual board](https://github.com/Aya04LA/nimbus-station/blob/main/firmware/README.md#virtual-board-the-firmware-without-the-hardware): the station's real firmware, running in a web page. Pour water on its rain sensor and the alert shows up on the dashboard. Every message goes through the same validation as on the Pi.

- **The server follows the board's clock**, because the board always starts at 11:00 UTC and can skip an hour in seconds. The eight days before that are simulated.
- **Only this demo accepts data over HTTP**, and only from pages on the same computer. The API on the Pi stays read-only.
- **What it doesn't show:** MQTT itself (messages go over HTTP here), electrical problems and real sensors.

## Run it
```bash
pip install -e ".[dev,ml]"
pytest -q
node --test tests/dashboard/*.test.mjs
python -m nimbus.simulator --days 3 --svg docs/simulated-3-days.svg
```

On the Pi:
```bash
cp .env.example .env                              # MQTT password, station location
./gateway/mosquitto/add-user.sh nimbus-server     # server user
./gateway/mosquitto/add-user.sh node1             # one user per station (= station id)
docker compose up -d                              # broker, ingest, forecast, API and dashboard on :8000
./gateway/mosquitto/add-user.sh sim-1             # optional: a fake station for testing
python -m nimbus.simulator --mqtt localhost --user sim-1 --password "..." --interval 5
# Keep --speed at 1 here: faster, its clock runs ahead and ingest rejects readings from the future
docker compose --profile public up -d             # optional: public read-only link, see docker-compose.yml
```

## Repo map
```
contract/   shared interface with nimbus-station
nimbus/     contract · simulator · preview · db · ingest · openmeteo · history · predict · replay · api · demo
dashboard/  the web page: HTML, CSS, JavaScript modules
ml/         forecast baselines, rain classifier and their results
gateway/    Mosquitto config, ACL, user script
tests/      contract, simulator, ingest, API, forecast cache, history, baselines, rain models, ACL
docs/       project plan, charts
```

Weather data by [Open-Meteo.com](https://open-meteo.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). Contains modified Copernicus Climate Change Service information (ERA5).

---
Part of **Nimbus**, a two-person project:

| | Owner | Repo |
|---|---|---|
| 🛰️ The station: hardware, CAD, firmware | Aya Laajoul | [nimbus-station](https://github.com/Aya04LA/nimbus-station) |
| 🧠 The intelligence: data, ML, API, dashboard | Kaoutar | **nimbus-insights** (you are here) |
