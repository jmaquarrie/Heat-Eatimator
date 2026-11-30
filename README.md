# Heat Planner

Nightly planner for a Daikin Altherma heat pump on Octopus Cosy with a home battery. Each night it
forecasts tomorrow, simulates candidate heating schedules, and writes the cheapest comfortable one to
the Home Assistant schedule helper `schedule.heat_pump_planner`. Background, hardware and the model
are in [HANDOVER.md](HANDOVER.md); changes since then and deployment steps are in [HANDOVER_BACK.md](HANDOVER_BACK.md).

Python stdlib only. Runs on LXC 122 as `heatplanner-web` (port 8110) plus two timers.

## Dashboard

`http://192.168.1.152:8110/`. The original page is still at `/classic`.

| Section | What it does |
|---|---|
| Status chips | Plan pushed and verified, whether the thermostat is following the plan, Daikin API calls left, live grid power (if a meter is configured) |
| Now | Room now against target and against what the model predicted, the next setpoint change, today's setpoints with a "now" marker, tariff now and next, battery, outside, heating state |
| Plan | Headline in real pounds with comfort kept separate, plus a shared-time chart: room against setpoint and comfort floors, outside temperature, pump kWh per hour, battery, Cosy and Peak shading, hover readout. **Drag the handles** on the setpoint line to try changes |
| Edit | ±0.5 °C and water offset per block with instant re-simulation (`/api/simulate`, no HA calls); push with confirmation; **undo** puts the optimiser's plan back. **Every view opens on today**; a day picker and the Week cards open any later day (pushing one pins the edit, which the 22:00 run the night before keeps). Blocks that have ended are locked |
| Compare | Strategy cards led by electricity in pounds and comfort as "time below 19.5°"; the model score and its breakdown are folded away under "How the planner scores a plan" |
| Week | Six-day preview: electricity per day against routine, comfort, setpoint strip |
| Who's home | Weekly pattern plus a two-week calendar; tap a day to cycle Home, Out and Away |
| Model | Data-maturity banner, fitted parameters, backtest bars, yesterday predicted against measured, and **measured grid import and cost** from your meter |
| History | Recent plans, activity log |

Changes made during the day (by you, by Hermes or by an undo) are drawn on the chart: the setpoint as
first planned (dotted), a marker at each change (**H** = Hermes, **Y** = you) with its reason, measured room
temperature so far today, and a "Changes to this day" list.

**Hermes chat:** the orb in the bottom-right corner opens a chat with Hermes. Hermes's change updates appear
there and on the Now card. See [HERMES_AGENT.md](HERMES_AGENT.md) for the agent API (state, projection from
now, suggest, guarded adjust, messages, webhook).

On phones the sections become five tabs (Now, Plan, Week, Home, More) with a bottom tab bar.
Light and dark themes.

### Install on your phone
The page has an app manifest and icons. On iPhone, Safari > Share > Add to Home Screen opens it
full-screen. Android's install prompt and offline viewing (showing the last plan when the LXC is
unreachable) need the page served over **HTTPS**, because browsers only run service workers in a
secure context. Putting the dashboard behind nginx proxy manager with a certificate (and auth)
turns both on. Nothing else needs changing.

### Grid meter (Anker Smart Meter Gen 2)
Add its entities to `/opt/heatplanner/data/config.json`:

```json
{"entities": {"grid_import_kwh": "sensor.<your meter's grid import energy>",
              "grid_power": "sensor.<your meter's grid power>"}}
```

`grid_import_kwh` can be a daily-resetting or a lifetime kWh counter. It is collected into the
30-minute store at each data run, and the Model tab then shows each day's measured import split
into Cosy, Standard and Peak, with its cost at your rates. `grid_power` (W, positive = importing)
appears as a live chip.

### Savings
More → **Savings** (`/#savings`) shows what the meters recorded over the last 7 days against the 7 before:
- cost a day;
- heating adjusted for weather (pump kWh ÷ (inside − outside));
- the house's always-on load;
- energy bought outside Cosy and what it cost above Cosy prices;
- the hot-water share in Cosy;
- room above setpoint;
- hourly bars of full-price import and hot water;
- a 14-day table.

Below the figures is a list of **recommendations**, ranked by estimated £ a day, each with its evidence and who acts.
Until Hermes reviews, built-in suggestions computed from the same data are shown. Hermes rewrites the list every
Sunday (`agent.weekly_review_day` / `weekly_review_time`; the planner wakes it through the webhook). Mark items
**Trying it**, **Done** or **Not for me**; the status carries over between reviews, and Hermes measures what worked.
How Hermes does this, and how it keeps its memory, is in `HERMES_WEEKLY_REVIEW.md`. API: `GET /api/insights`,
`POST /api/recommendations/status` (write key).

### Settings
Settings is its own page: the gear button in the header (or `#settings`, the desktop nav, or More on phones)
replaces the dashboard with the settings, and **← Back to dashboard** returns. It exposes about 80 factors in groups:
- comfort floors and how much being cold "costs";
- your day: sleep, out-of-the-house hours, log fire, house load;
- tariff prices and windows, and automatic price detection;
- battery;
- water offset range and the weather curve;
- house and heat pump physics: heat loss, thermal mass, free and solar gains, capacity, COP;
- planner behaviour: when to change your routine, search effort, time blocks, week-ahead assumptions;
- Hermes limits;
- Home Assistant entity ids.

Model parameters are refitted nightly. Setting one **pins** it (stored in `config.json` as `param_overrides`),
and the reset button returns it to the fitted value. **Preview impact** re-scores the current plan and
re-optimises the day under the proposed settings, before you save. Saves are logged (`settings_log.json`).
The schedules the planner writes to can't be changed here.

### Cost or comfort
The top of Settings has a five-level slider: Max savings, Lean savings, Balanced (default), Lean comfort,
Max comfort.
- It scales how much time below comfort counts in the score: ×0.25, ×0.5, ×1, ×2 and ×4.
- It moves the daytime comfort line by −0.5° to +0.5°, never above your comfortable temperature.
- "Time below comfort" is still reported against your real comfort floor, so figures compare across levels.

### AI routine
Hermes can set an **AI routine** for today or tomorrow, starting from the Optimised plan and within
`agent.ai_max_deviation_c` of it. It appears with an AI badge and a purple-to-pink border:
- in Compare,
- in the Plan view (a "Hermes suggested…" banner with **Use the AI routine**),
- in the day picker and the Week cards,
- as a header chip when it's in force today.

The 22:00 run keeps an applied AI routine for its day. Hermes's endpoints are in HERMES_AGENT.md.

### Score (points) vs money
Every plan gets a **score in points, with your routine = 100**:
`100 + 100 × (routine total − plan total) ÷ routine total`, where the total is electricity plus a price on
time below your comfort floors plus the end-of-day heat and battery value. Higher is better: 135 is 35%
better than your routine, 90 is 10% worse. Points add up per component, so "How the planner scores a plan"
shows where they come from. Real electricity is still shown in pounds. HA gets `sensor.heatplanner_score`
(points), and `sensor.heatplanner_saving` is now the electricity difference against your routine in £.

## Leaving water offset

With weather-dependent control the Daikin holds the water at `curve(outside) + offset`. The planner
now picks an offset per block as well as a setpoint:

* **Lower offset:** cooler radiators, better COP, but less heat output, so the room warms more slowly.
* **Higher offset:** faster heating, worse COP.
* The optimiser tunes setpoints first, then setpoints and offsets together. Each offset change is
  priced (`write_cost_gbp`, default 1p) so it doesn't flip for nothing.
* The range is `lwt_offset.min/max` in config (default −10 to +5), clipped to the entity's own limits.
* Offsets are written into the helper as block data (`{temperature, lwt_offset}`).
  `deploy/ha/planner_offset_to_daikin.yaml` applies them to `climate.altherma_leaving_water_offset`,
  with the same Daikin-budget guards as the setpoint automation.
* Set `"lwt_offset": {"enabled": false}` in `config.json` to plan setpoints only.

Model terms, all refitted daily from your LWT history once there's enough of it:
`lwc_a`/`lwc_b` (the weather curve, starting at LWT 36.4 − 0.55 × outside) and `k_emit_kw_per_k`
(radiator output per K of mean water over room). The default of 1.0 reproduces your observed
04:00–15:00 warm-up; 0.4 could not. HA-measured COP is scaled by Daikin's published LWT
sensitivity, so offsets move both halves of the COP blend.

Also changed: the end-of-window "heat left in the house" term now only charges for ending colder
than 19.5 °C. It gives no credit for ending warmer, which had made overheating at 22:00–24:00 look
profitable.

### Steady low-flow (cost first)

In late November the owner found that offset −10 all day, with 19.5 °C overnight and 20 °C by day,
used far less electricity than the routine of heating hard into warm-up blocks. The old model couldn't
see that. It had the pump always at the curve and a fixed COP per outside temperature, so a low offset
only looked like "less heat output" and the room fell short. Two physics changes fix that:

* **Room modulation:** the Daikin raises the water above the curve while the room is under its setpoint:
  `LWT = curve(outside) + offset + min(lwt_mod_max_c, lwt_mod_c_per_k × (setpoint − room))`, defaults 3 °C
  per K up to +5 °C. A steady setpoint near the room temperature keeps that boost near zero, so the water
  stays cool. A big step (18° → 20.5°) gives hot water and poor COP for hours.
* **Part-load COP:** `COP × (1 + cop_load_slope × (cop_load_ref − load))`, clamped to ×0.6…×1.25, where
  load is the heat asked for ÷ capacity. Defaults are slope 0.5 and reference 0.8 (your measured COP was
  logged mostly during bursty full-load running). Gentle continuous running scores better than bursts.

`learn.py` fits `cop_load_slope`, `cop_load_ref` and `cop_lwt_scale` nightly from HA COP against load and
water temperature, once there are 60+ hours with enough spread. Until then the defaults stand. The
defaults are an assumption tuned to match your week, not yet a fit.

A new **Steady low-flow** strategy (`steady_low_flow.night_c` / `day_c`, offset at the range minimum) is
always compared, and the optimiser also starts from it. On the demo data (cold late-November weather):

| | Electricity | Pump kWh | Time below comfort | Score |
|---|---|---|---|---|
| Your routine | £3.94 | 19.3 | 9.0 h | 100 |
| Steady low-flow (−10, 19.5/20) | £3.34 | 14.6 | 0.2 h | ~149 |
| Optimised at Balanced | same as Steady low-flow | | | |

That's 15% cheaper and warmer. At Balanced the optimiser already picks it. Max/Lean savings trade some
comfort for more.

Planning is also about 8× faster: weather, tariff, occupancy and COP-at-the-curve are computed once per
plan instead of once per candidate (a demo plan build went from 77 s to 10 s).

### Warm-ups only in Cosy

`optimiser.cosy_rises_only` (default on; the Settings checkbox "Only raise the temperature in Cosy windows"):
* The optimiser may raise the setpoint only in blocks that overlap a Cosy window: 04–07, 13–16 and 22–24 with
  the default blocks. In every other block it can hold or lower the setpoint, never raise it. Block 00–04
  is compared with the 22–24 setpoint in force the evening before.
* Generated strategies (Steady, Steady low-flow) move their warm-up back into the latest earlier Cosy block.
  For example, Steady low-flow goes to 20° at 04:00 rather than at 07:00.
* Hermes's AI routine is refused if it raises the setpoint outside Cosy.
* Your routine (the baseline) and your own hand edits aren't restricted.
* The rule acts on setpoints. If the room drifts below a held setpoint outside Cosy, the pump still tops it
  back up to that setpoint, as it would in real life.

Demo data, 30 Nov:
* Rule on: Optimised is 18° until 04:00 (the previous evening ended at 18°), 19.5° until 13:00, 20° until
  22:00, then 19.5°. That's £3.47, with 1.8 h below comfort.
* Rule off: 19.5° from midnight, the same afterwards. That's £3.43, with 0.2 h below comfort.
* Most of the gap is the first night: once the planner's own 22–24 block is 19.5°, 00–04 can hold 19.5° too.

## Battery and other entities

* The battery is modelled at 2.5 kW charge and discharge (it is managed in the Anker app, not HA).
  Limits are separate settings (`max_charge_kw`, `max_discharge_kw`); `battery.discharge_limit_entity`
  can point at a live limit if that ever changes.
* Stored every data run for later learning: battery state of charge, charging and discharging power
  (`sensor.anker_solix_battery_charging_power` / `_discharging_power`).
* Grid meter defaults: `sensor.octopus_energy_electricity_…_current_total_consumption` (Home Mini,
  lifetime kWh) and `sensor.anker_solix_grid_import_power`.
* `other_rooms` (hallway and landing motion-sensor temperatures) show on the Now screen.

## API

| Method | Path | Notes |
|---|---|---|
| GET | `/api/plan`, `/api/params`, `/api/plans`, `/api/config`, `/api/log` | stored JSON |
| GET | `/api/status` | live HA readings (REST reads only; no Daikin cloud calls) |
| GET | `/api/actuals?date=YYYY-MM-DD` | measured hourly room / kWh beside that day's prediction (default yesterday) |
| POST | `/api/simulate` `{"date", "values":[7 setpoints], "offsets":[7]}` | what-if for any editable day, read-only |
| POST | `/api/push` `{"date", "values", "offsets"}` | writes that day's weekday in `schedule.heat_pump_planner` only (week-ahead days are also pinned in `data/day_overrides.json`) |
| GET/POST | `/api/settings` | all settings with source (default/yours/fitted/pinned); POST `{changes, resets, replan}` saves |
| POST | `/api/settings/preview` | re-score and re-optimise the latest plan under proposed settings; read-only |
| GET/POST | `/api/chat` | dashboard chat with Hermes |
| GET | `/api/revisions?date=` | changes made to a day (who, when, why, before/after) |
| * | `/api/agent/*` | Hermes's API, keyed with `HEATPLANNER_AGENT_KEY`: see HERMES_AGENT.md |
| GET | `/api/day?date=` | plan-shaped view of any editable day (the plan day, the rest of today, a week-ahead day) |
| POST | `/api/restore` `{"date"}` | undo a hand edit: re-push the planner's choice (for a week-ahead day, drop the pin) |
| POST | `/api/occupancy`, `/api/rerun` | as before |

Optional: set `HEATPLANNER_WRITE_KEY=...` in `/etc/heatplanner.env` to require a key for the POST
actions that change things (`push`, `restore`, `occupancy`, `rerun`). The browser asks for it once and remembers it.
The simplest real protection is still putting the dashboard behind nginx proxy manager with auth.

## Home Assistant side

* `deploy/ha/planner_to_thermostat.yaml`: the automation linking the planner helper to
  `climate.altherma_room_temperature`. It's rate limited for the Daikin API budget. Paste it in
  yourself; the planner never installs it.
* `deploy/ha/dashboard_card.yaml`: an optional Lovelace card. After each run the planner sets
  `sensor.heatplanner_status|saving|cost|kwh|min_temp` (state `error` if a run fails, handy for an
  alert). Turn this off with `"publish_sensors": false` in `config.json`.

## Develop without HA

```
python3 dev/make_demo_data.py demo-data
HEATPLANNER_DATA=demo-data HEATPLANNER_PORT=8111 python3 -m heatplanner.server
python3 -m unittest discover -s tests
```

## Deploy to LXC 122

Same as before (see HANDOVER section 9): copy `heatplanner/` (now including `heatplanner/static/`)
to `/opt/heatplanner/`, `chown -R heatplanner:heatplanner /opt/heatplanner`, remove `__pycache__`,
then `sudo systemctl restart heatplanner-web`. What-if editing is exact for plans made by the new
code; older plans are simulated approximately (no solar term) until the next 22:00 run.
