# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a Home Assistant custom integration for Fairland pool heat pumps and pool pumps (Inverflow Plus and OEM rebrands such as Madimack). It connects directly to Fairland's iGarden cloud API (not Tuya) to monitor and control devices.

## Development Commands

```bash
# Install dependencies
scripts/setup

# Run linting (ruff format + ruff check with auto-fix)
scripts/lint

# Run the test suite (no HA install needed; see "Verifying Against Real Devices")
pip install -r requirements-test.txt && pytest tests/
# or, without setup: uvx --python 3.13 pytest tests/

# Config flow tests against a real Home Assistant (pytest-homeassistant-custom-component,
# Python 3.13); separate from tests/ because that conftest stubs homeassistant.*
pip install -r requirements-test-ha.txt && pytest tests_ha/

# Run local Home Assistant instance for testing
scripts/develop
```

`scripts/lint` needs `ruff` on PATH; if it is missing, run `uvx ruff@<version> format . && uvx ruff@<version> check --fix .` with the version pinned in `requirements.txt`. An unpinned `uvx ruff` pulls a newer release whose extra rules auto-fix unrelated files. Note CI lints the whole repo (`ruff check .`), so `tests/` must lint clean too.

The `scripts/develop` command creates a `config/` directory and starts Home Assistant with debug logging enabled. The custom component is added to PYTHONPATH automatically.

## Architecture

### Data Flow

1. **FairlandApiClient** (`api.py`) - HTTP client for the iGarden cloud
   - Four regional servers (`API_REGIONS` in `const.py`); an account exists on exactly ONE region, auto-detected by trying each at login (#74)
   - Handles authentication (login with password, token management)
   - Fetches courtyards (device groups) and devices
   - Gets/sets device data points (dps)
   - The cloud allows only one active session per account (server-side, #69)
   - Every request passes `ssl=` with the context from `ssl_context.py`, which adds the GeoTrust G2 TLS CN intermediate to certifi: since the 2026-12-09 certificate renewal api-eu/api-hk send their server certificate twice instead of certificate + intermediate, which OpenSSL rejects (#125). Full verification stays on; keep it even if the servers get fixed, it is harmless

2. **FairlandDataUpdateCoordinator** (`coordinator.py`) - Polls API at configurable interval (default 30s)
   - Fetches all devices in selected courtyard
   - Updates device status data points for each device

3. **FairlandData** (`data.py`) - Runtime data container attached to config entry
   - Holds client, coordinator, and integration references

4. **Entity Platforms** - Binary Sensor, Climate, Sensor, Switch, Number, Select entities created per device, dispatched on `categoryCode` (`heatPump`, `waterPump`, `saltMachine`, `sandCylinder`).

### Device Data Points (dps)

Devices expose functionality through numbered data points. **The dpId namespace is per `categoryCode`** — e.g. heat-pump dp 108 = Lower Temperature Limit, water-pump dp 108 = Backwash Countdown. Never share dp maps across categories.

Heat pump (`heatPump`): `101` power switch, `102` running/preset mode, `103` current temperature, `106` HVAC mode (0=Auto, 1=Heat, 2=Cool), `107` target temperature, `113` operating status, `138` remote-switch status (enum 0=on/1=off — exposed as an enum sensor, not a bool, so a 0 value isn't read as "off").

Water pump (`waterPump`): `5` current power, `102` running rate, `103` mode enum, `104` backwash duration, `105` power switch, `108` backwash countdown, `109` energy, `111` speed setpoint.

Salt chlorinator (`saltMachine`, #80): `101` salt ppm, `103` power, `108` ORP setpoint, `110` pH setpoint (scale 1), `111`/`112` ORP/pH measured, `102`/`105`/`133` temps (102=pool °C, 133=pool °F, 105=controller), `119` water-quality enum, `122` polarity-reversal interval, `125`/`113` chlorine output target/actual, `132` mode enum, `114`/`115`/`117`/`118`/`154` binary status/alarms. Binary alarm polarity is derived from the dpProperty true/false labels, not guessed. `146` "VSP device control" (#107) is raw with an empty dpProperty: two bytes base64, byte 0 = VSP toggle (1/0), byte 1 = speed (0 OFF, 1 SP1, 2 SP2, 3 SP3), decoded from #107 dumps (on+SP2 `AQI=`, on+OFF `AQA=`, off `AAA=`; SP1/SP3 inferred). Exposed as a VSP Control switch + VSP Speed select (`vsp.py`); each rewrites only its own byte and they share a pending write via `coordinator.shared_pending_writes`, so a toggle followed by a speed change doesn't write the stale byte back. Whether toggle-off with a speed set is accepted by the firmware is unverified.

Multiport valve (`sandCylinder`, #80/#81): `101` water temp (scale 1), `102` pressure (MPa, scale 3 — HA has no MPa unit so it rides as a plain unit string), `105` backwash-trigger pressure (MPa setpoint), `106` mode-switch command enum, `107` current valve position enum, `108`/`109`/`111`/`112`/`113` backwash/protection setpoints, `115`/`116` countdown sensors, `118`/`123`/`125` config/pump selects. Entity names and enum option names are taken verbatim from the firmware's own `nameLanguage`/`propNameLanguage` (en-US) in the diagnostics. Enum labels here are localized (Chinese), so `sandCylinder` selects map by the integer key (`int_to_option`) instead of by label.

Swim jet (`poolSurfer`, productCode `iupstream1`, #85): counter-current swimming machine. Every dp carries a full `nameLanguage`/`dpPropertyNameLanguage` (en-US + de/fr/es/cs) — these (NOT the `dpProperty` raw labels, which are stale here) are the naming source, like `sandCylinder`. `23` speed setpoint (%, rw — "Current rotational speed"), `28`/`29`/`30` per-mode default speed/speed/duration (rw config), `21` "Working mode" select (0=free/timed, 1-4=training 1-4, 5=surf, 6=custom; raw dpProperty labels say "TRAINING_MODE_P*" and are wrong, so it maps by `int_to_option`). The mode is READ from dp21 but writing dp21 alone does nothing — the change must go through the packed raw field `20` "Mode + Status" (two LE uint16s: mode=dp21, status=dp22), so the select writes dp20 = `<mode, running-status>` base64-encoded (running-status 3=free, 13=training/surf/custom; also `AAAIAA==` = timer's status 8). A **Pause** switch also writes dp20, holding the current mode and toggling only the run state between running and suspend (free 3↔4, timer 8↔9, training/surf/custom 13↔14; only the 14 suspend is observed, the rest follow the running+1 pattern). A **Start Timer** button (`button.py`, #96) writes dp20 = `<mode 0, status 8>` (`AAAIAA==`) to start the device's native countdown (which uses the dp29/dp30 default speed/duration), because the mode select's "Free or timed mode" option only ever starts Free Mode (status 3) — the firmware has no separate timer *mode*, only the TIMING_MODE_* family in the dp22 state machine, so it maps to a one-shot button, not a select option. That the `<0,8>` write *starts* the timer is decoded from PR #88 but unverified on-device (only observed while a timer was already running). The Power switch on `22`, the Pause switch, the Start Timer button, and the mode select all write via dp20; `22` "System state machine" — exposed both as a read-only status enum sensor (raw dpProperty labels POWER_OFF_STATUS/FREE_MODE_*) and as the **Power switch** (there is no boolean power dp; the manual + on/off diagnostics confirm power-on runs Free Mode P0, i.e. dp22 0=POWER_OFF ↔ 3=FREE_MODE_RUNNING — the switch writes those enum ints via `enum_on_value`/`enum_off_value`), `2` model enum (SJ230/200/160/100), `4` driver-board fault — exposed both as a binary PROBLEM sensor and as a raw numeric "Fault Code" sensor (it is a 0-65535 code register, 0=OK, not a bool), `42`/`40`/`41` session distance(m,scale2)/duration(s)/intensity(%), `12` motor power (W), `9`/`11` actual/commanded motor speed (rpm), `10` bus voltage (scale1), `8`/`13` motor/bus current (scale2), `6`/`7`/`50`/`51`/`52` internal temps (scale1). Deliberately omitted: firmware-debug dps (RTOS stack sizes `58`-`65`, RCC flags `55`/`56`, ota size `15`, commissioning timers `16`-`18`, device log `57`, wifi level `53`, device clock `24`) and the raw training-program blobs (`20`/`27`/`31`-`38`).

Battery swim jet (`interjetlithium`, productCode `lithiumjetx30p30`, #94): the X-series lithium counter-current jets (X35-P30 … X20-P10, dp `1` model enum) — a wholly separate dp namespace from `poolSurfer`. Full 26-language `nameLanguage` is the naming source, but the `dpProperty` unit strings are Chinese (摄氏度/伏特V/安培A), so units are set in the dp maps. `3` battery %, `10` charging bool, `18`/`19`/`20` battery cell temp (s1)/voltage (s2)/current (s2), `23`/`24` battery fw version/cycle count, `14` actual speed (0-2000, no firmware unit — none applied), `15`/`16`/`17` driver temp/bus voltage/bus current (all s1), `21`/`22` hard/soft boot counters (max 255, kept MEASUREMENT so a wrap can't corrupt statistics). Writable: `4` "Mode Settings" — **no value labels in dpProperty**, so it is a select mapping by int key with labels from the official Swim Jet X user manual (app mode dial: 0/1/2/3/4/E/F): 0=P0 standby, 1-4=P1-P4 flow speeds, 5=PE turbo (5 min), 6=PF surf. PE/PF exceed the dpProperty max of 4 (suspected stale, like the poolSurfer enums). **Verified on-device** by the reporter in #94 on an X30-P30: P0-P4 match the P mode shown on the unit, PE and PF do nothing on that model (they are kept as options because the manual lists them for the range, but a mid-range unit ignores them), and writing dp 4 does **not** start the jet remotely — it has to be switched on at the hardware button on the battery first, and only then does a mode write take effect. Whether the timer (dp `7`) round-trips is still unverified. Manual archived at `diagnostics/issue-94-swim-jet-x-manual.pdf`; fault codes are just E0 motor / B0 battery. `7` "Timer Settings" (no firmware unit; seconds confirmed by the hardware timer's 15-90 min options = 0-5400 step 900). There is **no power dp, no running-state dp and no readable fault code** (only the write-only `9` clear-fault); write-only momentary dps (`9`, `13`) and the raw usage report `11` (big-endian uint16 <mode, minutes> pairs — note poolSurfer's dp 20 raw is little-endian) are not exposed.

Swim-jet fault codes (from the user manual §10.2; surfaced on dp `4`). We show dp4's raw integer only — the firmware's encoding is **unverified** (suspected `group<<8 | index`, e.g. E2 02 → 514) and we have no faulted capture, so no code→text map is applied. Add a decoded enum sensor once a faulted diagnostic confirms the encoding. Table for reference: `E0 01` bus voltage abnormal, `E0 02` output overcurrent, `E0 03` output current imbalance, `E0 04` output short-circuit, `E0 05` output phase loss, `E0 06` motor stall, `E0 07` motor dry-run (not submerged), `E1 01` MOSFET over-temp, `E1 02` enclosure over-temp, `E2 01` temp-sensor fault, `E2 02` motor-drive fault, `E2 03` driver-board comms fault (>30s). Non-shutdown throttling states shown on the display as `A1` (MOSFET temp), `A2` (enclosure temp), `A3` (output current).

Air-to-water heat pump (`airtowaterheatpump`, productCode `airwaterhp2601`, #116): iGarden InverX7 series (iGXC08 … iGXC16T, R290 monoblock) for space heating/cooling + domestic hot water, NOT a pool heat pump. ~1300 dps, mostly installer parameters, relay-debugging outputs (`45`-`67`, look like switches, must not be exposed) and per-module telemetry for modules 0-7. Full 26-language `nameLanguage`/`dpPropertyNameLanguage`, but the en-US names are partly raw identifiers and the `dpProperty` enum labels are Chinese, so names are cleaned up in the maps, selects map by `int_to_option` and enum sensors take English `enum_labels`. `-32700` (`AIR_TO_WATER_NOT_FITTED`) = sensor not fitted: skipped at setup, shown as unknown at runtime. Exposed (the controller's main screen + zone overview, InverX7 user manual §5.1/§5.12): switches `19` zone A / `21` hot water / `23` force hot water (0/1 enums, written as ints; `2` "Unit start" is write-only, there is no readable unit power), selects `6400` mode (1 cool, 2 heat, 3 auto) and `6410` power mode (0 standard, 1 turbo, 2 silent, 3 auto; en-US label "Eco" is wrong, 静音 = silent per manual), numbers `6402`/`6401`/`6403` heating/cooling/hot-water water setpoint with min/max read at setup from the installer-limit dps `803`/`802`, `801`/`800`, `799`/`798` (`min_dp`/`max_dp`; the dpProperty range is far wider), sensors `826` zone A temp, `828` hot water, `3350` outdoor, `3348` room, `3376`/`3357` water in/out, `1353` flow (m³/h, scale 3), `793` run state, `771` current mode, `3377` power, diagnostic `3367`-`3372` input power/output per mode, `1034` compressor speed (rps), `1025` compressor hours. The #116 unit is single-zone with water-temperature control (`6498` ZONE_CTRL = 0 "1 ZONE.TW"), so zone B (`20`, `6406`-`6409`, gated by `829`) and the room setpoints (`6404`/`6405`, only act with a room thermostat) are left out. `820`-`825` are energy per hour of the current day (manual: main-screen bar chart), not a meter; no total energy dp exists (the 24 h/30 d/12 m history in the app isn't in the dps). **Verified on-device** by the reporter in #116 (iGXC11T, v0.14.0): the hot water switch and the setpoints reach the unit; zone A, force hot water and the two selects were not explicitly confirmed but use the same write paths. Climate/water_heater entities are deliberately not built (nobody asked). Manual (Dutch) archived at `diagnostics/issue-116-inverx7-manual-nl.pdf`, error codes in its §8.2.

Device alarms (all categories, #102): alarms are NOT in the dps. Every device in `deviceAllGroupInfo` carries a device-level `alarmStatus` (0/1, seen on saltMachine and heatPump with no dp changing) → generic **Alarm** binary sensor. Which alarm it was lives in a separate history endpoint `POST /fyld-device-api/deviceAlarmApi/deviceAlarmPage` `{deviceId, pageNum, pageSize}` → `data.records` (code/level, `name`/`reason`/`solution` as language dicts, `clearStatus` 1=cleared, `createTime`/`clearTime` epoch ms) → **Latest Alarm** sensor (state = code, so repeats of the same code are no state change; when it happened and cleared stays in the `created`/`cleared_at` attributes, shown via the README dashboard card rather than extra timestamp sensors, decided in #102) and an **Alarm** event entity (`event.py`) that fires once per new record for automations; records already in the history when the entity starts only set its baseline, so restarts don't replay them. Probed on the maintainer's heat pump: `pageNum` is ignored (page 2 = page 1), `pageSize` works, heat pumps leave `name` all-null so the description falls back to `reason` (E3 = "No water protection"), and E3s last 2-4 s, so `alarmStatus` polling misses most of them. Order is not reliable (#102 saw it unsorted), so records are sorted by `createTime`. The coordinator fetches the newest `ALARM_HISTORY_SIZE` records per device per poll (must cover all alarms of one poll, or events are missed), stripped to the needed fields (records carry `sn`/`picture`); a failing fetch sets `alarms` to None and leaves the dps alone. `deviceAlarmApi/ctrlPage` returns `{warnOrError, infos}` (empty when no alarm, active-alarm schema unseen); `deviceAlarmList` → 400010. Verified live in #102 on an InverCHLOR 20 (repeated A3 "Air in cell") and an InverFLOW pump (E209 "Loss of prime"); a chlorinator E3 is still unseen.

Device online state (all categories, #105): the device-level `deviceStatus` in `deviceAllGroupInfo` is 1 while online and 0 once the device stopped reporting; `onlineTime`/`offlineTime` stay null. The cloud keeps serving an offline device's last dp values, so `FairlandEntity.available` returns False for `deviceStatus` 0 (only an explicit 0; a missing field counts as online) and the coordinator logs the change once each way at info. Verified on the maintainer's powered-off heat pump and the #105 decommissioned chlorinator. Entity `available` overrides must call `super().available`, never `coordinator.last_update_success` directly, or they bypass the offline check.

**dpProperty is the source of truth and firmware-specific** — never hardcode what it provides:
- `scale` (value = raw / 10^scale) differs per device for the same dpId
- enum options differ (e.g. dp 103 mode: 2 modes on some pumps, 3 on others, #77)
- `min`/`max`/`step` and even the `unit` differ (backwash times: seconds on some firmwares, minutes on others)
- Some dps exist in the cloud schema but are never populated by a given firmware (always null) — gate entity creation on `dpValue is not None` where that matters (`require_value` pattern in `sensor.py`, `switch.py`, `binary_sensor.py`)

### Config Flow

User provides iGarden app credentials. Integration fetches available courtyards, user selects one, and all devices in that courtyard become available. `scan_interval` is not part of setup: it lives in `entry.options`, edited by an `OptionsFlowWithReload` (needs HA 2025.8+; hence no update listener). Config entry minor version 1.3 moved it from `data` to `options` (`async_migrate_entry`); the coordinator still falls back to `data` if options are unset. Real-HA config flow tests are in `tests_ha/`. Note: the flow stores a device-list snapshot in `entry.data["devices"]` that nothing reads afterwards (excluded from diagnostics).

## Verifying Against Real Devices

The maintainer owns a heat pump but no water pump (and no salt chlorinator) — those changes are verified with diagnostics JSONs that users attach to issues. In those files, live device state is under the top-level `devices` key (coordinator data); `entry_data` is config only.

**Test suite (`tests/`)** runs without an HA install: `tests/conftest.py` stubs `homeassistant.*` in `sys.modules` and loads each platform (including `climate`) via `importlib`, then feeds real device dicts. One fixture per category (`heat_pump`, `water_pump`, `salt_machine`, `sand_cylinder`). Tests assert which entities are created and how values/units/scales/polarity come out — the exact bug classes that have bitten this project. The stubs are intentionally permissive, so they verify dp mapping but cannot catch misuse of the real HA entity API. Sanitized, anonymized fixtures live in `tests/fixtures/*.json` (one device per category). When a new firmware or category shows up, add a sanitized fixture and a test.

**Local diagnostics archive (`diagnostics/`)** holds the raw user-attached JSONs for reference when investigating. It is gitignored (PII + size) and never committed — only its `README.md` and the naming convention are. To turn a raw dump into a committed fixture, strip it to one device with just the per-dp `dpId`/`dpValue`/`dpProperty`/`dpMode`/`dpType` fields and anonymize `id`/`deviceName`.

## Release Process

1. Land the change commits, make sure CI (Lint + Validate) is green
2. Bump `manifest.json` version in its own `chore: bump version to X.Y.Z` commit, push, wait for CI
3. `gh release create vX.Y.Z --target main --title vX.Y.Z --notes ...` — notes style: short prose intro explaining the problem, bolded `**Fixed:**`/`**New:**` bullets, thanks to the reporting user, `Full Changelog` compare link
4. Changes outside `custom_components/` (workflows, docs, dev tooling) don't need a release

## Code Style

Uses `ruff` for formatting and linting. Run `scripts/lint` before commits.
