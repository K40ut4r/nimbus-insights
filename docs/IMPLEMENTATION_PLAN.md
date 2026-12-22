# Nimbus: Local Weather Station & Short-Term Forecast
### EFM IoT module, Project 15 (Station météo locale et prévision à court terme)

> Working name: **Nimbus**.
> **Team:** Aya Laajoul ([@Aya04LA](https://github.com/Aya04LA)) and Kaoutar ([@K40ut4r](https://github.com/K40ut4r)).
> **Assumptions:** we only use the hardware listed in the PDF, plus a school 3D printer with a ~200 × 200 mm bed. The deadline isn't known yet, so the schedule below is a 5-week template you can stretch or squeeze.

---

## Who builds what

The project is split into **two repos that each stand on their own**. Each person owns a complete, demoable system with their own name on it, their own CI badge and their own "wow" moment. The two are joined by one shared file: the **contract** (MQTT topics + payload fields + valid ranges).

| | 🛰️ **Aya: [nimbus-station](https://github.com/Aya04LA/nimbus-station)** | 🧠 **Kaoutar: [nimbus-insights](https://github.com/K40ut4r/nimbus-insights)** |
|---|---|---|
| Owns | Hardware, CAD/3D printing, PCB, ESP32 firmware | Raspberry Pi gateway, database, ML, API, dashboard, public deploy |
| Plan sections | §2 hardware, §4 3D design, §5 custom board, §6 firmware | §7 backend, §8 ML, §10 dashboard, §11 deploy |
| Signature "wow" | Printed Stevenson screen + custom Nimbus Node PCB; **spray water → instant wake + blue flash + chirp** | **"Our 3 h forecast beats the public API"** chart with real error numbers; live public dashboard |
| Engineering highlight | Code-defined PCB and enclosure, regenerated + DRC-checked in CI; measured deep-sleep current | Contract-validated ingest; station simulator with physics tests; 3 models each scored against a baseline; load test |
| Already done | ✅ PCB v1 (0 DRC errors, Gerbers) · ✅ printed sled · ✅ contract header generator | ✅ contract validator · ✅ station simulator + chart · ✅ CI with tests |

### Where the two halves meet (on purpose)
| Interface | Producer → consumer | How it stays in sync |
|---|---|---|
| `contract/nimbus-contract.json` | both | Identical copy in each repo; CI in each repo **fails on drift** against the other |
| MQTT telemetry / status / alert | Aya's firmware → Kaoutar's ingest | Firmware topics and ranges are *generated* from the contract; the server *validates* against it |
| `config` topic (`interval_s`, `edge_model`) | Kaoutar's server → Aya's firmware | Contract-defined, clamped on the device |
| **`edge_model.h`**: the on-device rain model | **Kaoutar trains → Aya runs it on the ESP32** | Versioned; the server announces the expected version on `config` |

The `edge_model.h` handoff is the best demo moment for the jury, so present it **together**: a model trained by one teammate predicts rain on hardware built by the other, even with the network unplugged.

### Neither person waits for the other
- **Kaoutar** builds and demos against the **station simulator** (`python -m nimbus.simulator --mqtt …`). It publishes contract-valid data with realistic physics, so the pipeline, models and dashboard can be finished before the station is on the roof.
- **Aya** tests the firmware against any MQTT broker + `mosquitto_sub`, validating payloads with the same contract.
- Integration day is just pointing the real station at the Pi.

### Demo split (5 min)
1. Aya (2 min): the station hardware, the PCB, spray test → instant rain alert, network unplugged → edge model still predicts.
2. Kaoutar (2 min): live dashboard on a phone, the model report card ("beats persistence and the API by X"), the bias-correction gain, security + load-test numbers.
3. Together (1 min): the contract and the `edge_model.h` handoff, plus both repos with green CI.

---

## 0. TL;DR

A solar-shielded, 3D-printed weather station built on an ESP32. It measures temperature, humidity, pressure, light and rain, then publishes over **MQTT** to a **Raspberry Pi**. The Pi stores the data, pulls **Open-Meteo** forecasts and runs three ML models:

1. a **1–3 h forecast** of temperature and pressure,
2. a **rain / no-rain classifier** based on pressure tendency,
3. a **bias corrector** that learns how wrong the API is for *our* spot.

The station also exposes a **local JSON endpoint**, **deep-sleeps** to save power, can **wake up instantly when rain hits the sensor**, and runs a tiny **on-device rain model** so the rain alert still works if the network goes down.

The work lives in **two GitHub repos**, one per teammate, each with its own CI and joined by a shared contract (see *Who builds what*). A polished dashboard is published on **GitHub Pages**.

The "wow" points for the demo:

- a real **Stevenson screen** (the louvred white tower that real weather stations use), printed in parts;
- a **"rain is coming" RGB glow plus buzzer**;
- a **custom carrier board** for the ESP32 (see §5);
- a live chart showing the local model beating the public forecast. We'll prove it with real error numbers.

---

## 1. What the subject requires → what we deliver

This is the grading checklist. Keep it in the final report.

| Requirement (PDF) | Our deliverable |
|---|---|
| Measure temp, humidity, pressure, light, rain | DHT22 (or DHT11) + BMP280 + LDR + rain sensor (analog + digital) |
| Publish continuously | MQTT `nimbus/<id>/telemetry` every N minutes, QoS 1 |
| Compare with API forecasts | Pi fetches Open-Meteo hourly, and the dashboard overlays *local vs API vs our model* |
| Rain alert | Rain-sensor interrupt **and** a predicted-rain alert → RGB LED, buzzer, MQTT `alert` topic, dashboard banner |
| HTTP to a platform **or** MQTT | Both: MQTT to the Pi, and HTTP JSON from the Pi API |
| Local JSON endpoint | `GET http://nimbus.local/api/now` on the ESP32 (awake mode) |
| Deep sleep for autonomy | Battery mode: wake → measure → publish → sleep, with a ring buffer in RTC memory |
| AI: 1–3 h forecast of T and P (time series) | Persistence baseline → linear/Ridge → gradient boosting (optional tiny LSTM); scored with MAE/RMSE |
| AI: rain/no-rain from pressure tendency | Zambretti-style rule baseline → logistic regression / random forest; precision, recall, F1, confusion matrix |
| AI: bias correction (API vs local) | Regression on the residual (local − API) → corrected forecast; RMSE before and after |
| Security: read-only public API | The dashboard API is GET-only; no write routes are exposed publicly |
| Security: request rate limiting | Open-Meteo calls are cached (1 per 15 min) and the public API is rate-limited per IP |
| Security: no secrets in published code | `secrets.h` and `.env` are git-ignored, example files are committed, and a secret scanner runs in CI |
| Extensions (optional) | Anemometer (stretch goal) and comparison of several forecast sources (Open-Meteo models: ECMWF, GFS, ICON…) |

---

## 2. Hardware we have (from the PDF) and how we use it

| Part | Role | Notes / gotchas |
|---|---|---|
| ESP32 DevKit | Main node | Analog sensors **must use ADC1 (GPIO 32–39)**, because ADC2 stops working when Wi-Fi is on |
| BMP280 | Pressure (+ a second temperature reading) | I²C at 0x76 or 0x77. Read the chip ID: **0x58 means BMP280, 0x60 means BME280** (cheap boards are often mislabelled; a BME280 gives humidity for free) |
| DHT22 (DHT11 if that's all we have) | Temperature and humidity | DHT22 is far better (±0.5 °C vs ±2 °C). Read at most once every 2 s |
| Rain sensor (FC-37/YL-83 plate + comparator) | Rain intensity (AO) and wet/dry (DO) | DO is active-LOW when wet, so it can wake the ESP32 from deep sleep |
| LDR (photoresistor) | Light level / day-night / cloudiness | Voltage divider with 10 kΩ → ADC1 |
| RGB LED, LED, buzzer | Status, rain alert, forecast mood | Through 220 Ω resistors |
| Raspberry Pi | Broker, database, ML, API, dashboard host | Stays indoors |
| *(If available from the annex list)* hall sensor / reed contact | Anemometer pulse counter | Stretch goal only |

### Pin map (ESP32 DevKit, 30/38-pin)

| Signal | GPIO | Why |
|---|---|---|
| BMP280 SDA / SCL | 21 / 22 | Default I²C |
| DHT22 data | 4 | Any digital pin works (10 kΩ pull-up; usually on the module already) |
| Rain AO | 34 | ADC1, input-only |
| Rain DO | 27 | RTC GPIO → `ext0` deep-sleep wake on LOW |
| Rain sensor VCC | 25 (switched) | Optional: power the plate only while reading to slow corrosion (see the tradeoff in §9) |
| LDR divider | 35 | ADC1, input-only |
| RGB LED R / G / B | 16 / 17 / 18 | LEDC PWM |
| Buzzer | 19 | LEDC tone |
| Mode jumper | 33 | Jumper to GND = battery / deep-sleep mode; open = always-on mode |

> Simulation: **Tinkercad Circuits has no ESP32** (only Arduino and micro:bit), so simulate the firmware in **Wokwi** instead. It's free in the browser and supports ESP32, DHT22 and a photoresistor. If its parts list has no BMP280, stub that reading. Use Tinkercad for the **3D enclosure** and Wokwi or Fritzing for the **wiring diagram** in the report.

---

## 3. System architecture

```mermaid
flowchart LR
  subgraph Outdoor["Outdoor: Nimbus node (3D-printed)"]
    S[DHT22 · BMP280 · LDR · Rain] --> E[ESP32]
    E --> L[RGB LED + buzzer]
    E -. "GET /api/now (local JSON)" .- U((Phone / laptop on LAN))
  end
  E -- "MQTT (user/pass, ACL)\nnimbus/node1/telemetry" --> M[(Mosquitto broker)]
  subgraph Pi["Raspberry Pi (docker compose)"]
    M --> I[Ingest service] --> DB[(SQLite / TimescaleDB)]
    W[Open-Meteo fetcher\ncached, 1 call / 15 min] --> DB
    DB --> ML[ML jobs: train hourly,\npredict every 10 min]
    ML --> DB
    DB --> API[FastAPI: read-only,\nrate-limited]
    ML -- "nimbus/node1/alert" --> M
  end
  M -- alert --> E
  API --> D[Dashboard\nGitHub Pages + live via tunnel]
```

### MQTT topics

| Topic | Direction | Payload | QoS / retain |
|---|---|---|---|
| `nimbus/node1/telemetry` | node → Pi | `{"ts":…,"seq":…,"t":21.4,"h":55.2,"p":1009.8,"t_bmp":21.9,"light":0.62,"rain_a":0.08,"rain_wet":false,"vbat":4.02,"rssi":-61,"fw":"1.0.0"}` | 1 / no |
| `nimbus/node1/status` | node → Pi | `online` / `offline` (Last Will) | 1 / **retained** |
| `nimbus/node1/alert` | both | `{"type":"rain_now"\|"rain_forecast","p":0.82,"source":"edge"\|"server"}` | 1 / no |
| `nimbus/node1/config` | Pi → node | `{"interval_s":300}` (authenticated, validated, clamped to 60–3600 s) | 1 / retained |

**Data validation on ingest:** values outside physical ranges are dropped and logged (T −40…60, RH 0…100, P 870…1085 hPa). A gap or repeated `seq` is flagged. A **stuck-sensor detector** raises a warning when a value is identical for over 1 h. The DHT and BMP temperatures are cross-checked against each other.

### Two power modes (deep sleep vs local endpoint)

The PDF asks for both a **local JSON endpoint** and **deep sleep**, but a sleeping ESP32 can't answer HTTP. So we make it a mode:

- **Always-on mode** (USB powered, the default for the demo): measures every 60 s, serves `GET /api/now`, `GET /api/history` (last 60 points from RAM) and `GET /health`, and is discoverable as `nimbus.local` via mDNS.
- **Battery mode** (mode jumper fitted): wakes every 5 min (configurable), reads the sensors, publishes, then sleeps again. It keeps the last 36 pressure readings (3 h) in `RTC_DATA_ATTR` memory, which survives deep sleep, so the **edge rain model** can run without the network. The **rain DO pin wakes it instantly** (`ext0`).
- **Measure, don't guess:** a DevKit board keeps drawing current in deep sleep because of its USB-UART chip and regulator, typically several mA instead of the ESP32's µA. Measure the real figure with a multimeter in series and report it. That number is also the honest argument for the custom carrier board in §5.

---

## 4. 3D-printed design (Tinkercad, ≤ 200 × 200 mm bed)

### Design language
White or light grey (reflects the sun, so temperature readings stay correct), soft radii (≥ 2 mm fillets), one accent colour for the "Nimbus" logo and the LED window. Everything is modular and assembles with **snap-fits and zip ties**, so we don't need screws we don't own.

### Parts list

| # | Part | Approx. size | Print notes |
|---|---|---|---|
| 1 | **Stevenson screen louvre plate** ×6 | Ø110 mm, 2 mm wall, 20° downward slope, 12 mm spacing, Ø60 mm centre opening | Each plate is a shallow cone, so print it **rim-down: no supports**. 3 integrated pegs + sockets stack the plates |
| 2 | **Screen top cap** | Ø118 mm, solid, slight dome | Has the LDR window (part 3) in the centre |
| 3 | **Light dome** | Ø25 mm hemisphere, 0.8 mm wall | Translucent/natural PETG, vase mode. The LDR sits under it, looking at the sky |
| 4 | **Sensor sled** | 70 × 30 mm | Hangs in the middle of the screen and holds the DHT22 and BMP280 **in shade, in moving air** |
| 5 | **Electronics box** | ~95 × 70 × 45 mm outside | Holds the ESP32 / carrier board. Lid overlaps with a 3 mm drip lip; cables enter **from the bottom only** (drip loop) |
| 6 | **LED light pipe / window** | Ø8 mm | Clear print or a thin (0.6 mm) white wall so the RGB LED glows through the lid |
| 7 | **Rain sensor cradle** | Fits the 54 × 40 mm plate, tilted 30° | Water must run off, otherwise the sensor reads "wet" for hours after the rain stops. Includes a drain edge |
| 8 | **Mast clamp** | For a Ø20–32 mm pole or broomstick | Zip-tie slots, so no bolts are needed |
| 9 | *(stretch)* **Anemometer** | 3 cups, Ø~120 mm rotor | Only if we have a hall/reed sensor plus a magnet and a bearing |
| 10 | *(show-off, optional)* **Indoor "forecast orb"** | Ø80 mm sphere on a base | Diffused RGB glow: blue = rain coming, amber = rising pressure. Only if we have a **second ESP32** |

### Material and print settings
- **PETG or ASA if the school has it.** PLA softens in direct summer sun (around 55–60 °C) and can warp. PLA is fine for the classroom demo.
- 0.2 mm layers, 3 walls, 20 % gyroid infill, white filament.
- Check the bed size before slicing; everything above fits a 200 × 200 mm bed with room to spare.

### Tinkercad workflow
1. Build each part from basic shapes (Tube, Cone, Box, Round Roof) and "Hole" shapes. Group, then align. Name each design `nimbus-<part>`.
2. **Measure the real modules with calipers first** (DHT, BMP breakout, rain comparator, ESP32 board), because clone boards vary by ±1–2 mm. Add 0.3 mm clearance to every pocket.
3. Print a **tolerance test** first: one sled pocket and one snap-fit. It takes 20 minutes and saves hours.
4. Export STL → slice in the school's slicer → commit the STLs and the Tinkercad share links to `hardware/cad/`.
5. Tip: we can also write the parts as **parametric OpenSCAD files** (change one number and the whole screen resizes), export STL and import that into Tinkercad for finishing touches. Claude can generate these.

---

## 5. "Our own ESP": what's realistic

**Honest constraint:** a 3D printer prints plastic, and an ESP32 is a silicon chip. We can't print a working ESP32. "Designing our own ESP" therefore means designing our **own circuit board around the ESP32**. There are three levels:

| Option | What it is | Needs | Recommended? |
|---|---|---|---|
| **A. Custom carrier "sled"** (no purchase) | A 3D-printed board-shaped frame: the DevKit snaps in, wire channels lead to labelled sensor ports, and the top plate carries a printed pinout and the Nimbus logo. Looks like "our board" inside the box | Printer only | ✅ Always do this |
| **B. Custom carrier PCB "Nimbus Node"** | Designed in **EasyEDA** (free). The DevKit plugs into female headers; the board has labelled connectors for every sensor, the LDR divider, the RGB LED and resistors, the buzzer, the mode jumper, and a **low-quiescent 3.3 V regulator** for battery mode. Its outline matches the printed box | 5 boards from a PCB fab cost a few dollars plus shipping (1–2 weeks). **This means buying something**, which conflicts with the "only what we have" rule | ⭐ Best show-off. Do the design + 3D render even if we never order it |
| **C. Fully custom ESP32 board** | A bare ESP32-WROOM module + USB-UART chip + regulator + auto-reset circuit + USB-C | SMD soldering or paid assembly, plus debugging | ❌ Too risky for an EFM timeline |

Plan: **A for sure, B designed in all cases** (schematic, PCB layout and 3D render in the report and the repo), and **B ordered only if the school or team agrees to spend a little**.

---

## 6. Firmware (ESP32, PlatformIO + Arduino framework)

```
firmware/
  platformio.ini            # envs: esp32dev, native (unit tests)
  include/secrets.example.h # Wi-Fi + MQTT creds template (real secrets.h is git-ignored)
  src/main.cpp              # mode select, scheduler
  src/sensors.{h,cpp}       # read + validate + median-of-3 filtering
  src/net.{h,cpp}           # Wi-Fi, MQTT (PubSubClient), reconnect w/ backoff, LWT
  src/web.{h,cpp}           # local JSON endpoint (always-on mode)
  src/edge_model.h          # GENERATED from Python: logistic-regression coefficients
  src/ui.{h,cpp}            # RGB states, buzzer patterns
  test/                     # Unity tests run on the PC (env: native)
```

Key behaviours:
- **Offline buffer:** if MQTT is down, readings are queued in a ring buffer (RAM or LittleFS) and flushed in order with their original timestamps. NTP is used for time.
- **Edge rain model:** a 3 h pressure tendency + humidity + hour of day go into a logistic regression whose coefficients are exported from Python into `edge_model.h`. The alert still works with no network.
- **LED language:** slow green breathe = OK · blue pulse = rain predicted · fast blue + 3 chirps = rain detected now · amber = sensor fault · red blink = no network.
- **Unit-tested pure functions:** sea-level pressure conversion, dew point, ADC → % rain, validation ranges, the edge model maths, and the ring buffer.

---

## 7. Raspberry Pi gateway and backend (Python)

`docker compose up` brings up:
- **Mosquitto**: `allow_anonymous false`, a password file, and an **ACL** (the node may only write `nimbus/node1/#` telemetry/status/alert and read its own config).
- **ingest**: subscribes to the node's topics, validates readings, writes to **SQLite** (simple, enough for one station; TimescaleDB is the upgrade path).
- **weather_api**: fetches Open-Meteo `hourly=temperature_2m,relative_humidity_2m,surface_pressure,pressure_msl,precipitation,precipitation_probability` for our coordinates. **Cached, at most 1 call every 15 min**, with retry and backoff. Open-Meteo needs no API key for non-commercial use, so there is no secret to leak.
- **ml**: re-trains nightly, predicts every 10 min, and publishes `rain_forecast` alerts.
- **api** (FastAPI): **GET-only**, CORS-restricted, **rate-limited** (e.g. 60 requests/min per IP), with OpenAPI docs. Routes: `/now`, `/history?hours=24`, `/forecast`, `/metrics/models`, `/health`.

> Compare like with like: the BMP280 measures **station pressure**. Compare it to Open-Meteo `surface_pressure`, or convert it to sea level using our altitude before comparing it to `pressure_msl`.

---

## 8. AI / ML part

### The data problem (and the fix)
Models need weeks of history, and we won't have that. So:
1. **Start logging in week 1**, even with breadboard wiring. Data collection is the **critical path** of the whole project.
2. **Pre-train on Open-Meteo history** for our exact coordinates: the free *Historical Weather* (archive) API gives years of hourly temperature, pressure, humidity and rain. The *Historical Forecast* API gives what the forecast *said* at the time, which is perfect for bias correction.
3. **Fine-tune and validate on our own station data.** Always split **by time** (train on the past, test on the future), never shuffle.

### Model 1: 1–3 h forecast of temperature and pressure
- Features: lags (t−10 min … t−3 h), rolling mean and slope, 3 h pressure tendency, hour of day as sin/cos, light level, and the API forecast for the target hour.
- Models, from simplest to most complex: **persistence** (value stays the same) → **Ridge regression** → **gradient boosting** (`HistGradientBoostingRegressor`) → *(optional)* a tiny LSTM/GRU.
- Metrics: MAE and RMSE per horizon (+1 h, +2 h, +3 h), **skill score vs persistence and vs raw Open-Meteo**. A model only counts as good if it beats persistence.

### Model 2: rain / no-rain classifier from pressure tendency
- Labels: our rain sensor (`rain_wet` in the next 1–3 h) plus Open-Meteo precipitation for pre-training.
- Baseline: the **Zambretti** rule (the classic barometer forecast based on pressure and tendency). Models: logistic regression → random forest.
- Metrics: precision, recall, F1, **confusion matrix**, false-alarm rate. Rain is rare, so use class weights and report PR-AUC instead of accuracy.
- Export the logistic regression to `edge_model.h` → **Edge AI on the ESP32**.

### Model 3: API bias correction
- Target: `local_measured − api_forecast` (the residual). Features: hour, API temp/humidity/cloud cover, light, season.
- Corrected forecast = API + predicted residual. Report **RMSE of raw API vs corrected API** on the held-out weeks.

### MLOps-lite
Training scripts live in `ml/` (notebooks only for exploration). Trained models are saved with a version and their metrics in JSON. CI runs a smoke test on a tiny fixture dataset. The dashboard has a **"Model report card"** page.

---

## 9. Tradeoffs to discuss in the report (graders love this)

| Decision | Chose | Gave up | Why |
|---|---|---|---|
| Deep sleep vs local endpoint | Two modes behind a jumper | No single "best" mode | The PDF asks for both, and physics doesn't allow both at once |
| Rain sensor always powered | Powered (for instant wake on rain) | Faster plate corrosion (electrolysis) | Instant alert is the headline feature. Alternative: switch power by GPIO and poll |
| SQLite vs InfluxDB/Timescale | SQLite | Built-in time-series features | One station and few writes per minute; zero ops on a Pi |
| MQTT TLS on the LAN | Password + ACL, TLS optional | Encryption in transit on the LAN | TLS on an ESP32 costs RAM and setup time; any traffic beyond the LAN goes through an HTTPS tunnel |
| DevKit vs custom PCB | DevKit + printed sled (+ PCB design) | Low sleep current | Purchasing constraint; measured numbers show the gap |
| PLA vs PETG | Whatever the school has (PETG preferred) | UV/heat resistance | Availability |

---

## 10. Dashboard (the part people see)

A web app styled like a weather app, following our Apple-style design guidelines: glassy cards, system font with tight tracking, spring-based transitions, instant hover/press feedback, and full `prefers-reduced-motion` support.

- **Now:** big temperature, a "feels like" value, a pressure trend arrow (↗ ↘ with the hPa/3 h value), humidity, light, and a rain status chip.
- **Next 3 h:** three lines on one chart: *our model*, *Open-Meteo*, and *actual* (filled in as time passes). It visibly shows who was right.
- **Rain radar-ish card:** probability from the edge model vs the server model vs the API.
- **Model report card:** MAE/RMSE per horizon vs persistence, the confusion matrix, and the bias-correction gain.
- **Station health:** uptime, RSSI, battery voltage, last seen, dropped/invalid readings, MQTT online status.

Stack: a light, static frontend (e.g. Vite + TypeScript + a charting library) that reads the FastAPI JSON. It builds to static files, so it is free to host.

---

## 11. GitHub, CI and deployment

### Repo layout
```
Aya04LA/nimbus-station                      K40ut4r/nimbus-insights
├─ contract/   (shared, identical)          ├─ contract/   (shared, identical)
├─ hardware/                                ├─ nimbus/
│  ├─ option-a-sled/  printed sled          │  ├─ contract.py   validator
│  ├─ option-b-pcb/   Nimbus Node PCB       │  ├─ simulator.py  fake station
│  └─ enclosure/      screen, box, clamp    │  ├─ gateway/      ingest, Open-Meteo
├─ firmware/   PlatformIO project           │  ├─ ml/           models + edge export
├─ tools/      contract header generator    │  └─ api/          FastAPI
├─ docs/                                    ├─ dashboard/      frontend
└─ .github/workflows/ci.yml                 ├─ deploy/         docker compose, mosquitto
                                            ├─ tests/
                                            └─ .github/workflows/ci.yml
```

### CI (GitHub Actions, free)
- **nimbus-station:**
  - `contract`: the firmware header is up to date, and the contract is identical to nimbus-insights'.
  - `sled`: rebuild the STL.
  - `pcb`: re-route the board and fail on any DRC error.
  - `firmware`: `pio run` + `pio test -e native`, once the firmware exists.
- **nimbus-insights:**
  - `python`: `ruff` + `pytest`, plus a simulated dataset + chart as artifacts.
  - `contract`: the drift check against nimbus-station.
  - Later: a model smoke-train and the dashboard build.
- **Both:** add a **gitleaks** secret scan, which enforces "no secrets in published code".

### Deployment (free tier)
- **Dashboard → GitHub Pages.** It has a **replay mode** that plays back a recorded week of real data, so the public link always works even when the Pi is off.
- **Live data:** the Pi runs `docker compose`. To share it live, use a **Cloudflare Tunnel** (free) to the read-only API. There's no port forwarding and HTTPS is automatic.
- **Load test:** run k6 or Locust against the Pi API and put the **real measured** requests/s and latency in the README. Never estimate these numbers.

### README must contain
Hero photo or GIF, architecture diagram, wiring diagram, BOM, how to build and flash, the model results table (real numbers), the tradeoffs table, the security section, and load-test results.

---

## 12. Schedule (5-week template)

| Week | 🛰️ Aya: nimbus-station | 🧠 Kaoutar: nimbus-insights | Together |
|---|---|---|---|
| **1** | Measure the DevKit + sensors; breadboard everything; firmware: read sensors → MQTT per contract | Mosquitto (auth + ACL) + ingest → SQLite, fed by the **simulator**; download Open-Meteo history | Agree on contract v1 ✅; **real logging starts** as soon as the breadboard publishes |
| **2** | Print the tolerance test + sled; offline buffer, LED/buzzer language, local JSON endpoint | Open-Meteo fetcher + cache; FastAPI `/now` `/history`; persistence + Ridge baselines | Integration test: real station → Pi |
| **3** | Stevenson screen, light dome, rain cradle, mast clamp; deep sleep + wake-on-rain; order the PCB if the school agrees | Rate limiting, health checks; dashboard v1; rain classifier vs Zambretti; **export `edge_model.h`** | Hand off `edge_model.h` v1 |
| **4** | Assemble + install outdoors; edge model on device; `config` topic; **measure deep-sleep current** | Dashboard v2 (report card, health); bias correction + GBM on real data; GitHub Pages + tunnel; **load test** | Real data accumulating |
| **5** | Polish, photos, firmware 1.0.0, hardware README final | Final metrics, confusion matrices, replay mode, README final | Report, slides, rehearse the demo split |

**Rule for fairness:** each person writes their own README, commits from their own GitHub account, and presents their own half. The README of each repo links to the other.

---

## 13. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Not enough local data for ML | Pre-train on Open-Meteo history; start logging in week 1 |
| It doesn't rain during the project | Validate the rain model on API history; demo with a spray bottle (rain-now path) + a replayed rainy day |
| DHT reads wrong inside the box | It's in the louvred screen, never in the sealed box; cross-check against the BMP280 temperature |
| Printer queue / failed prints | Print the tolerance test first; parts are small and independent; STLs ready by week 2 |
| School Wi-Fi blocks MQTT / mDNS | Run the Pi as its own hotspot for the demo, or use a phone hotspot |
| Water gets into the electronics | Bottom-only cable entry, drip lip, the box sits under the screen; demo setup indoors |

---

## 14. Demo script (5 minutes)
1. **Aya:** show the printed station (screen, LED glowing green), then the custom board inside.
2. **Kaoutar:** open the dashboard on a phone through the public link (live data).
3. **Aya:** **spray water on the rain sensor** → the ESP32 wakes instantly → blue flash + chirp. **Kaoutar:** the dashboard banner appears within seconds.
4. **Aya:** pull the Pi's network → the station keeps predicting rain with the **edge model** (LED still reacts).
5. **Kaoutar:** show the model report card: "our 1 h forecast beats both persistence and the public API by X" (real numbers).
6. **Together:** the contract + the `edge_model.h` handoff, then both repos with green CI.
