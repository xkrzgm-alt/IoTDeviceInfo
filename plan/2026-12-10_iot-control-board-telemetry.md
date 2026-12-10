# Source device telemetry from the IoT detail page

Use **主控上报信息** for built-in 4G modules and **温控详情** for cabinet temperature. Keep external InHand and Hongdian router queries unchanged.

## What the portal confirms

The public frontend for the linked device reads both sections from `GET /iot/machine/run/{id}`, using the response's `data` object. The board section reads `imei`, `iccid`, `networkTypeName`, `extendReportTime`, and `networkInfo`. The portal accepts `networkInfo` as an object or JSON string and extracts operator and band from `currentOperatorInfo.raw` / `.parsed`; it reads generic signal strength from `signal.dbm`. Temperature uses `temperature`, `targetTemperature`, and `temperatureReportTime`, not the existing `deviceTemperature` field in the operating summary.

This establishes the frontend mapping, not the authenticated wire values or temperature units. Before finalizing the mapping, use a sanitized schema fixture or obtain **separate approval** for a read-only check limited to the designated reference cabinet. Record only reviewed key paths, types, presence/empty flags and verified semantics; do not save the raw payload or expose credentials or device field values. Confirm temperature units and any explicitly named RF metrics before mapping them.

## Activation and validation

The local implementation is staged behind `IOT_RUN_TELEMETRY_ENABLED=1` (default off). To validate after separate authorization, resolve the exact cabinet with `DeviceInfoFetcher().get_device_snapshot(...)` and pass only the checked snapshot to `run_detail_schema(...)`; share its bounded keys/types/presence output, not the snapshot. Confirm field semantics before enabling the flag. Bare temperature readings display without a unit; explicit °C/°F readings use the matching API fields. Full backend releases include the updated device/temperature clients.

On 2026-12-10, the approved single-cabinet check confirmed `data.networkInfo` is a JSON string with `currentOperatorInfo.raw`, `signal.dbm` is an integer, and the temperature strings carry explicit Fahrenheit markers. The cabinet resolved uniquely to the expected run-detail ID. Both normalizers produced the expected field names; no response values were retained.

## Changes

1. **`device_info.py`** — Reuse the existing IoT login, device lookup and run-detail request. Resolve the cabinet by an exact, unique code match before using its internal ID; reject conflicting identity fields when returned. Fetch the run detail once per device query and share it between the two normalizers. Preserve basic and operating info if either telemetry section fails to parse.
2. **`jc_module_client.py`, `main.py`, `backend/routers/query.py`** — Route the existing `JC` built-in module path to the verified board report first. Do not infer an embedded modem merely because a router lookup failed, or attach board data to a router known to belong to a different cabinet. Normalize operator, band, signal and report time, plus same-device IMEI/ICCID for the existing SIM lookup. Keep generic dBm distinct from RSRP/RSSI unless the provider confirms the measurement. Use the existing JC log as a fallback when the board report has no usable modem data; keep unavailable status unknown rather than treating a stale report or failure as proof of current connectivity.
3. **`device_info.py`, `temperature_client.py`, `main.py`, `backend/routers/query.py`, `backend/models/schemas.py`** — Prefer IoT cabinet temperature, target and report time in the GUI and FastAPI. Preserve zero/negative readings, partial reports and the existing API field names used for display (`celsius`/`fahrenheit`, target fields) once units are verified. Keep Dash as the fallback when IoT has no usable temperature reading; don't manufacture IoT history or present Dash and IoT readings as one sample. If the portal reports only a snapshot, return no IoT history.
4. **Consumers and packaging** — Check `/api/query` output against `HWProgM/dashboard/device_search.py` and `miniprogram-1/miniprogram/pages/index/index.ts`. Keep changes additive; update signal renderers/types only as needed to show a new generic dBm field accurately. Ensure `deploy_fastapi.sh` includes any newly required runtime files and backs them up for rollback. Do not deploy or rebuild a distributed artifact without approval.

## Verification

- Mock provider envelopes with synthetic values: exact/ambiguous cabinet match, board `networkInfo` object/JSON string, raw/parsed operator and band, malformed/missing sections, zero signal/temperature, negative temperature, and independent failure/fallback of each source.
- Exercise GUI formatting and FastAPI serialization through the query path. Verify RF/Hongdian still use their own providers, SIM lookup cannot use a mismatched board identity, and the consumers display the normalized temperatures and correctly labeled signal.
- Run `python -m pytest -q tests`, compile checks for touched Python modules, and consumer checks if their files change. Live validation and production rollout remain separate approvals.
