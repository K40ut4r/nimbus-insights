# The Nimbus contract

[`nimbus-contract.json`](nimbus-contract.json) is the **only** thing the two halves of Nimbus agree on:

```
 nimbus-station (Aya)                         nimbus-insights (Kaoutar)
 ESP32 firmware  â”€â”€ MQTT nimbus/{id}/telemetry â”€â”€â–¶  ingest Â· ML Â· API Â· dashboard
                 â—€â”€â”€ nimbus/{id}/config â”€â”€â”€â”€â”€â”€â”€â”€â”€
                 â—€â”€â–¶ nimbus/{id}/alert â”€â”€â”€â”€â”€â”€â”€â”€â”€â–¶
```

As long as both sides respect it, each person can build, test and demo their part **without waiting for the other**:
- the station can be tested against any MQTT broker plus `mosquitto_sub`;
- the server can be fed by the **station simulator** in nimbus-insights before the real station exists.

## Rules
1. An identical copy lives in both repos (`contract/nimbus-contract.json`). CI in each repo fetches the other repo's copy and **fails on drift**.
2. To change it, open a PR in **both** repos, bump `version`, and get the other person's review.
   - Adding an optional field is a minor bump.
   - Renaming or removing a field, or making a field required, is a major bump.
3. The firmware never hard-codes topics or ranges. They come from `firmware/include/nimbus_contract.h` in nimbus-station, which is generated from this file.
4. The server validates every message against this file. Messages that break it are logged and counted, never stored silently.
