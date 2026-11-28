# Fairland (iGarden) Integration for Home Assistant

[![HACS Badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/custom-components/hacs)
[![GitHub Release](https://img.shields.io/github/release/siedi/ha-fairland.svg)](https://github.com/siedi/ha-fairland/releases)
[![Quality Scale: Bronze](https://img.shields.io/badge/quality%20scale-bronze-cd7f32.svg)](custom_components/fairland/quality_scale.yaml)

This integration enables monitoring and control of Fairland pool equipment in Home Assistant — heat pumps, pool pumps (Inverflow Plus and OEM-rebadged variants such as Madimack), salt chlorinators, multiport (sand-filter) valves and swim jets — connecting directly to Fairland's iGarden cloud API rather than using Tuya.

## Compatibility

Requires Home Assistant **2025.8.0** or newer.

> **Important:** This integration only works with Fairland devices that use the **iGarden app** (and its corresponding firmware/cloud). It is **not compatible** with the Fairland SmartPool app, which is Tuya-based and uses a completely different API.
>
> If your device is paired with the SmartPool app, look into Tuya-based integrations instead (e.g. [LocalTuya](https://github.com/rospogriern/localtuya) or the built-in Tuya integration).

## Known Limitations

> **Single active session per account:** The iGarden cloud only allows one active session per account at a time. While the Home Assistant integration is connected, the iGarden mobile app will show your device as "offline" and cannot control it — and vice versa. This is enforced server-side; no header or client-fingerprint trick defeats it.
>
> **Recommended workaround:** Create a second iGarden account (different email) and use the iGarden app to *share* your device between the two accounts. Configure the Home Assistant integration with one account and log into the iGarden **app** with the other. HA and your phone will then use independent sessions and stop kicking each other out.
>
> Either direction works: the integration reads both devices you own and devices shared to your account. See [#69](https://github.com/siedi/ha-fairland/issues/69) for the full context.

## Supported Devices

* Fairland pool heat pumps on the iGarden platform
* Fairland Inverflow Plus pool pumps on the iGarden platform
* Fairland inverter salt chlorinators (i-Salt and OEM rebrands) on the iGarden platform
* Multiport valve / sand-filter controllers on the iGarden platform
* iGarden Swim Jet counter-current swimming machines, including the battery-powered X-series (X35-P30 … X20-P10)
* iGarden InverX7 air-to-water heat pumps for space heating, cooling and hot water (e.g. iGXC11T), new and not yet verified on a device (see #116)
* OEM-rebadged variants of the above — Madimack pool pumps (e.g. Inverflow Plus 1.5hp) are Fairland OEM rebrands and run on the same iGarden cloud, so they are supported as well

## Features

* Monitor operational parameters of your Fairland device
* Control settings directly from Home Assistant
* Support for multiple Fairland device types — heat pumps, pool pumps, salt chlorinators, multiport valves, swim jets and air-to-water heat pumps
* Direct cloud API connection to Fairland (not using Tuya)
* Alarms for every device: an **Alarm** problem sensor that is on while the device reports an active alarm, an **Alarm** event that fires once for every new alarm (use it for notifications, see [Alarm notifications](#alarm-notifications)), and a **Latest Alarm** sensor with the code of the most recent alarm from the cloud alarm history (e.g. `E3`), its description, cause and remedy, and the last few alarms as attributes (see [Alarm dashboard card](#alarm-dashboard-card)). Many alarms clear within seconds, so they are missed by the Alarm problem sensor but still show up in the event and in Latest Alarm

## Installation

### Option 1: HACS (recommended)

1. Make sure [HACS](https://hacs.xyz/) is installed in your Home Assistant instance.
2. Go to HACS → Integrations.
3. Click the three dots in the top right corner and select "Custom repositories".
4. Add the URL `https://github.com/siedi/ha-fairland` with category "Integration".
5. Click "Add".
6. Search for "Fairland" and install the integration.
7. Restart Home Assistant.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=siedi&repository=ha-fairland&category=Integration)

### Option 2: Manual Installation

1. Download the contents of this repository.
2. Copy the `custom_components/fairland` directory into the `custom_components` directory of your Home Assistant installation.
3. Restart Home Assistant.

## Configuration

Add the integration through the Home Assistant UI:

1. Go to Settings → Devices & Services → Integrations
2. Click the "+ Add Integration" button
3. Search for "Fairland"
4. Follow the configuration steps

You will need your Fairland app account credentials to set up the integration.

### Options

The polling interval (scan interval, default 30 seconds) is not asked during setup. To change it, go to Settings → Devices & Services → Fairland and click **Configure**. The integration reloads when you save.

## Removal

1. Go to Settings → Devices & Services → Fairland, open the three-dot menu and choose **Delete**. This removes the integration together with its devices and entities.
2. HACS installs: also remove the repository in HACS, then restart Home Assistant.
3. Manual installs: delete the `custom_components/fairland` directory, then restart Home Assistant.

Nothing needs to be changed in the iGarden app.

## Supported Entities

The integration creates a range of entities depending on the type of device discovered on your iGarden account.

### For heat pumps

#### Climate Entity
* Heat pump control (on/off, mode, temperature)

#### Sensors
* Current temperature
* Target temperature
* Operating mode
* Energy consumption
* Other operational parameters

#### Switches/Controls
* Power switch
* Mode selection (Heating, Cooling, Auto)
* Additional operational controls, which shouldn't be touched unless you know what you're doing

### For pool pumps

* **Power switch** — turn the pump on/off
* **Speed Setpoint** (number, 30-100%, slider) — target pump speed in Manual Inverter mode
* **Backwash Duration** (number, configuration) — how long a backwash cycle should run; range and unit (minutes or seconds) follow what your pump's firmware reports
* **Mode** (select) — the available modes (e.g. Auto Inverter / Manual Inverter / Backwash) are read from what your pump's firmware reports; selecting **Backwash** starts a real backwash cycle on the pump
* **Current Power** (sensor, W) — instantaneous power draw
* **Running Rate** (sensor, %) — real-time motor speed; only created on pumps whose firmware reports it
* **Backwash Countdown** (sensor, diagnostic) — time remaining in the active backwash cycle, in the unit your pump's firmware reports
* **Energy Consumption** (sensor, kWh, `TOTAL_INCREASING`) — cumulative energy, works directly with the Energy Dashboard

### For salt chlorinators

* **Power switch**, plus switches for Turbo boost, Timer, real-time salinity monitoring and Backwash (where the firmware supports it)
* **Mode** and **Polarity Reversal Interval** (selects) — options are read from what your device reports
* **VSP Control** (switch) and **VSP Speed** (select: OFF, SP1, SP2, SP3) — the app's External control button for a variable-speed pump wired to the chlorinator, on firmwares that report it
* Setpoints (number): pH, ORP, target chlorine output, pool volume and acid dosing rate; ranges follow what your device reports
* Sensors: salt concentration, pH, ORP, pool water temperature (°C and °F), controller temperature, chlorine output, power, voltage, current, runtime, water quality and active profile
* Diagnostic binary sensors: water flow fault, acid dosing, salt low, replace probe, calibration required and pool cover closed

### For multiport valves (sand filters)

* **Mode** (select) — e.g. Filter, Backwash, Rinse, Recirculate, Waste, Closed; selecting a mode drives the valve. **Pump Control**, **Pressure Unit** and **Temperature Detection** selects round it out
* Setpoints (number): backwash trigger pressure, timed backwash interval, backwash duration, washing time ratio, low-temperature protection and VS-pump backwash speed
* Sensors: water temperature, pressure, current valve position and the backwash/rinse countdowns

### For swim jets

* **Working Mode** (select) — free/timed, training programs, surf and custom
* **Speed** (number), plus the per-mode default speed and timer duration
* **Driver Board Fault** (binary sensor)
* Sensors: status, model, session distance/duration/intensity, motor power, motor and commanded speed, bus voltage, motor/bus current and the internal temperatures (diagnostic)

### For battery swim jets (X-series)

* **Mode** (select) — P0 standby, flow speeds P1–P4, PE turbo and PF surf. The firmware provides no names for these modes; the labels follow the official user manual and are still being verified against the cloud (see #94)
* **Timer Settings** (number) — session runtime in 15-minute steps, matching the hardware timer button
* **Charging** (binary sensor)
* Sensors: battery level, actual speed, model, and diagnostic battery/driver telemetry (cell temperature, battery voltage/current, cycle count, driver temperature, bus voltage/current, boot counters)

### For air-to-water heat pumps (InverX7)

* **Zone A**, **Hot Water** and **Force Hot Water** (switches), the on/off buttons of the controller's main screen
* **Mode** (select) — cool, heat or auto; **Power Mode** (select) — standard, turbo, silent or auto
* **Heating Setpoint**, **Cooling Setpoint** and **Hot Water Setpoint** (numbers), limited to the range the installer set on the unit
* Sensors: zone A, hot water, room and outdoor temperature, water inlet/outlet temperature, water flow, operating status, current mode and power, plus diagnostic input power and output per mode, compressor speed and running time
* Only zone A is supported for now, and only water-temperature control. Sensors the unit doesn't have fitted are left out. Control from Home Assistant has not been confirmed on a real unit yet (see #116)

## Alarm notifications

The integration does not send notifications itself; you decide where alarms should go. Every device has an **Alarm** event entity (`event.<device>_alarm`) that fires once per new alarm from the cloud alarm history, even when the same code repeats. Its attributes carry `code`, `description`, `reason`, `solution`, `level`, `created`, `cleared` and `cleared_at`. Alarms that were already in the history when Home Assistant started are not replayed.

Example automation that sends a push notification to the Home Assistant companion app:

```yaml
automation:
  - alias: "Fairland alarm notification"
    triggers:
      - trigger: state
        entity_id: event.inverter_heat_pump_alarm  # your device's Alarm event
        not_from: unavailable
    actions:
      - action: notify.mobile_app_your_phone
        data:
          title: "Fairland alarm {{ trigger.to_state.attributes.code }}"
          message: >-
            {{ trigger.to_state.attributes.description }}.
            {{ trigger.to_state.attributes.solution }}
```

Heat pumps can raise the same alarm many times in a row (e.g. `E3` "No water protection" every few seconds while the filter pump is off), so consider adding a `delay` or a condition on `code` if that gets noisy.

## Alarm dashboard card

Latest Alarm keeps its state when the same code repeats, so the time shown in its popup is when the code last *changed*, not when the alarm happened. The real times are in its `created` and `cleared_at` attributes. Example entities card:

```yaml
type: entities
title: Pool alarms
entities:
  - entity: binary_sensor.inverter_heat_pump_alarm  # your device's Alarm sensor
    name: Current alarm
  - entity: sensor.inverter_heat_pump_latest_alarm
    name: Last recorded alarm
  - type: attribute
    entity: sensor.inverter_heat_pump_latest_alarm
    attribute: description
    name: Description
  - type: attribute
    entity: sensor.inverter_heat_pump_latest_alarm
    attribute: created
    name: Occurred
    time_format: datetime
  - type: attribute
    entity: sensor.inverter_heat_pump_latest_alarm
    attribute: cleared_at
    name: Cleared
    time_format: datetime
```

## Energy Monitoring

> **Note:** Pool pumps expose `sensor.<device>_energy_consumption` natively (kWh, `TOTAL_INCREASING`) and can be added straight to the Energy Dashboard without the utility_meter / integration recipe below. The recipe in this section is only required for **heat pumps**, which expose instantaneous power (kW) but not cumulative energy.

### Heat pumps: deriving energy from power

To monitor your Fairland heat pump's energy consumption in the Home Assistant Energy Dashboard, you need to create an integration sensor that converts power (kW) to energy (kWh). Follow these steps:

#### Option: Configure via YAML

1. Add the following configuration to your `configuration.yaml`:

```yaml
# Energy monitoring for Fairland heat pump
utility_meter:
  fairland_energy_daily:
    source: sensor.fairland_energy_kwh
    cycle: daily
  fairland_energy_monthly:
    source: sensor.fairland_energy_kwh
    cycle: monthly

sensor:
  - platform: integration
    source: sensor.fairland_power
    name: fairland_energy_kwh
    unit_prefix: k
    round: 2
```
2. Adjust `sensor.fairland_power` to match your actual power sensor entity ID. If you're unsure, go to **Developer Tools > States** and search for "fairland" to find the correct entity ID.

3. Restart Home Assistant to apply the changes.

#### Adding to Energy Dashboard

1. Go to **Settings > Dashboards > Energy**.
2. In the **Electricity grid** section, click **Add Consumption**.
3. Under **Individual devices**, select your `sensor.fairland_energy_kwh` sensor (heat pumps) or `sensor.<device>_energy_consumption` (pool pumps).
4. Click **Save**.

Now your Fairland device's energy consumption will be tracked in the Energy Dashboard!

#### Understanding the Configuration

* The `integration` sensor automatically converts power (kW) to energy (kWh) by integrating the power usage over time.
* `unit_prefix`: k ensures the values are displayed in kilowatt-hours (kWh) instead of watt-hours (Wh).
* The `utility_meter` entities provide daily and monthly consumption statistics.

#### Troubleshooting

If you don't see data in the Energy Dashboard:

* Verify that your power sensor (`sensor.fairland_power`) is providing valid readings
* Check that the integration sensor (`sensor.fairland_energy_kwh`) is working correctly
* Make sure you've selected the correct sensor in the Energy Dashboard configuration

## Troubleshooting

If you experience issues with the integration, first check the Home Assistant logs for entries related to "fairland": **Settings → System → Logs**, then search for `fairland`.

### Login problems during setup

The iGarden cloud runs several regional servers (EU, US, HK, CN) and your account exists on exactly one of them — decided by the app when the account was registered, not necessarily matching your country. The integration tries all regions automatically during setup, so you don't need to configure anything.

If the setup dialog still fails with an authentication or unknown error, the log contains a line like:

```
Login failed: <code> <message>
```

(requires v0.3.3 or newer). Please include this line when opening an issue — the error code tells us exactly what the cloud rejected. Error `400000` on all regions means the credentials really don't match any iGarden account (note: SmartPool app accounts are a different system and not supported).

### Debug logging (integration already set up)

1. Go to **Settings → Devices & Services → Fairland (iGarden)**
2. Open the three-dot menu (⋮) in the top right corner and select **Enable debug logging**
3. Reproduce the problem, then disable debug logging the same way — Home Assistant offers the collected log as a download

> **Note:** The debug logging menu entry only appears if the `logger` integration is loaded. It is part of `default_config:`; if you maintain a manual `configuration.yaml` without `default_config:`, add a `logger:` line and restart.

### Debug logging (setup not possible yet)

The UI toggle requires a configured integration. If you can't get past the setup dialog, enable debug logging via `configuration.yaml` instead:

```yaml
logger:
  default: info
  logs:
    custom_components.fairland: debug
```

Then restart Home Assistant, retry the setup, and check the logs.

### Diagnostics download

For device-related issues (wrong values, missing entities), attach a diagnostics dump to your report: **Settings → Devices & Services → Fairland (iGarden) → three-dot menu (⋮) on the entry → Download diagnostics**. The dump contains your devices' raw data points; credentials, serial numbers, and location data are redacted automatically.

## Development
This custom component is based on integration_blueprint template.

## License
This project is licensed under the MIT License - see the LICENSE file for details.