# Tasks: Kaoutar (nimbus-insights)

The task split for the project, from the plan's 5-week schedule.

- Aya's tasks and the **shared** ones are GitHub issues in [nimbus-station](https://github.com/Aya04LA/nimbus-station/issues), labelled `aya` or `together`, with milestones Week 1–5.
- Kaoutar's are below. Once this repo is on GitHub, turn each one into an issue here with the same labels and milestones, so the work is tracked and credited in this repo.

## Week 1: data flowing
- [ ] Mosquitto on the Pi with auth + ACL (one user per station, limited to `nimbus/<station>/#`)
- [ ] Ingest: MQTT → contract validation → SQLite, fed by `nimbus/simulator.py --mqtt`
- [ ] Download Open-Meteo history (Historical Weather + Historical Forecast APIs) for the station's location
- [ ] 🤝 Real logging starts: the station publishes to the Pi ([nimbus-station#6](https://github.com/Aya04LA/nimbus-station/issues/6))

## Week 2: API + first models
- [ ] Open-Meteo fetcher with a cache (at most 1 call / 15 min)
- [ ] FastAPI `/now` and `/history` (read-only)
- [ ] Persistence and Ridge baselines for the 1–3 h temperature/pressure forecast
- [ ] 🤝 Integration test: real station → Pi → API ([nimbus-station#9](https://github.com/Aya04LA/nimbus-station/issues/9))

## Week 3: dashboard + rain model
- [ ] Rate limiting and health checks on the API
- [ ] Dashboard v1 (load the `apple-design` guidelines first)
- [ ] Rain classifier (logistic regression / random forest) vs the Zambretti baseline: precision, recall, F1, confusion matrix
- [ ] Export `edge_model.h` in the format in [nimbus-station/firmware/README.md](https://github.com/Aya04LA/nimbus-station/blob/main/firmware/README.md#edge_modelh-format-the-handoff-from-nimbus-insights)
- [ ] 🤝 Hand off `edge_model.h` v1 ([nimbus-station#14](https://github.com/Aya04LA/nimbus-station/issues/14))

## Week 4: real data + deploy
- [ ] Dashboard v2: forecast report card, station health
- [ ] API bias correction + gradient boosting on real station data
- [ ] Public deploy: GitHub Pages replay + Cloudflare Tunnel for live data
- [ ] Load test the API and put the **measured** numbers in the README
- [ ] 🤝 `config` topic end to end ([nimbus-station#18](https://github.com/Aya04LA/nimbus-station/issues/18))

## Week 5: results + demo
- [ ] Final metrics and confusion matrices on real data
- [ ] Replay mode for the demo
- [ ] README final: architecture, tradeoffs, real results
- [ ] 🤝 Report, slides and demo rehearsal ([nimbus-station#20](https://github.com/Aya04LA/nimbus-station/issues/20))
