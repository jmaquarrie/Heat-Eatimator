# Hermes: weekly savings review

Every Sunday you review the last week's measured data and rewrite the **Savings** page's recommendations. The owner
reads them in the planner app (More → Savings, or `/#savings`). This file covers when it runs, the steps, the API, how
to judge evidence, and how to keep your memory so each week's advice is better than the last.

Read `HERMES_AGENT.md` first for the API key, the guard rails and the intraday job. This review is a separate,
weekly job. It writes advice. It never changes the heating, the settings, Home Assistant or the Daikin.

---

## 1. When it runs

- **Trigger:** the planner POSTs to your webhook (`agent.webhook_url`) on `agent.weekly_review_day` at
  `agent.weekly_review_time`. The defaults are Sunday (6) at 18:00, and both can be changed in Settings → Hermes.
  ```json
  {"type": "weekly_review", "at": "2026-12-06T18:00", "insights_url": "/api/agent/insights",
   "post_url": "/api/agent/recommendations", "instructions": "HERMES_WEEKLY_REVIEW.md"}
  ```
- **Fallback:** if you have your own scheduler, also schedule Sunday 18:30. If `/api/agent/insights` shows
  `recommendations.updated_at` is already today, do nothing.
- **Overdue:** if a review is missed, the page marks it overdue after 8 days. Run it as soon as you notice.

## 2. The procedure (about 10 minutes of work)

1. **Load your memory** (section 6): `owner_profile.md`, `house_facts.md`, `recommendation_ledger.json`,
   `experiments.md`, and the last two entries of `weekly_reviews.md`.
2. **Fetch the inputs:**
   - `GET /api/agent/insights`: measured metrics, the current recommendations with the owner's statuses and notes,
     the last 8 weeks of past reviews, and the fitted model parameters.
   - `GET /api/agent/state`: plan, live readings, guard rails, today's projection.
   - Optional: `GET /api/actuals?date=YYYY-MM-DD` for hourly detail on a particular day, and `GET /api/params` for
     backtest notes.
3. **Check the data before using it** (section 4). Write down the days you can't trust and why.
4. **Update the experiments:** for every item the owner marked `in_progress` or `done`, measure the effect (section 5)
   and record it in `experiments.md` and the ledger.
5. **Draft at most 8 recommendations,** ranked by £ a day (section 3). Keep the same `id` for the same idea every week,
   so the owner's statuses carry over.
6. **POST them** to `/api/agent/recommendations` (section 7). Fix and resend if you get a 400 back; the error says
   which field is wrong.
7. **Write your memory** (section 6): a new `weekly_reviews.md` entry, plus updates to the ledger, the facts and the
   experiments.
8. **Optional:** if something needs the owner this week (an overdue experiment or a data fault), add one line to the
   chat with `POST /api/agent/message`. The review POST already posts its own summary to the chat, so don't repeat it.

## 3. What makes a good recommendation

- **One action, one owner:** set `action_by` to `you` (the owner), `installer`, `planner` (a code or setting change in
  this tool) or `hermes` (something you will do).
- **Show the sums in `evidence`:** "1.4 kWh/day of hot water outside Cosy × (28.7p − 14.1p) × 50% from the grid ≈ 10p/day".
  Name the metric and the dates.
- **Be honest about `confidence`:**
  - `measured`: straight from the meters.
  - `estimate`: a measured quantity times a stated assumption.
  - `model estimate`: the planner's model.
  - `comfort`: no £ saving claimed.
  - `data`: a data-quality fix.
  - `experiment`: a trial you're running.
- **Be conservative with `saving_gbp_day`:** use the low end of a range, and null when you can't put a number on it.
  Never let savings stack up into something bigger than the heating bill. The heating share is roughly
  `heat_kwh_day × 15.6p`.
- **Plain English:** short sentences, no jargon, UK units and spelling. Say plainly when something is an assumption.
- **Respect the owner:**
  - Don't re-suggest a `dismissed` item unless the evidence has changed a lot. If you do, say what changed in
    `evidence`, and say it only once.
  - Leave `done` items in the list only while you're measuring their effect (2–3 weeks), with the result in
    `evidence`. Then drop them.
- **Rank by** £ a day × confidence × how easy it is. The page sorts by £ a day.
- **The summary** (20–1200 characters, shown at the top of the page and in the chat): 2–4 sentences on what changed
  this week, the best next step, and how last week's experiment went, with numbers.

**Starting set:** the built-in suggestions are a good first week. Reuse their ids: `base-load`, `hot-water-cosy`,
`overshoot`, `weather-curve`, `balance-radiators`, `battery-morning`, `away-minimum`, `data-setpoint`.

Each item:
```json
{"id": "hot-water-cosy", "title": "Reheat hot water in a Cosy window",
 "detail": "What to do and how, in 1-4 sentences.",
 "evidence": "The numbers this rests on, with dates.",
 "category": "hot_water", "action_by": "you", "saving_gbp_day": 0.11, "confidence": "measured"}
```
- `category`: `base_load`, `hot_water`, `heating`, `battery`, `tariff`, `house`, `data`, `planner` or `other`.
- Limits: 1–12 items; title 5–120 characters; detail 20–1500; evidence 1–800 (required); saving −5…10 or null.

## 4. Reading the metrics (and their traps)

From `metrics` in `/api/agent/insights`: the last 7 whole days, compared with the 7 before.

| Field | Meaning | Trap |
|---|---|---|
| `cost_gbp_day` | Whole-house grid import × tariff rates, without the standing charge | Swings with the weather. Never compare weeks without adjusting for weather. |
| `heat_kwh_per_kday` | Pump kWh ÷ (room − outside), per day | The best week-to-week heating comparison. Still noisy: see below. |
| `heating_change_pct_weather_adjusted` | The same, as a % change on the previous week | Treat under ±10% as noise. |
| `base_load_kw` | Median of (grid − pump) ÷ 24 | Includes hot water and battery losses. Compare with `base_load_setting_kw`. |
| `noncosy_kwh_day`, `noncosy_premium_gbp_day` | Grid import outside Cosy, and what it costs above Cosy prices | The best single "money left on the table" number. |
| `import_outside_cosy_by_hour` | When that happens | Morning peaks mean the battery ran out or a draw went over 2.5 kW. |
| `hot_water_by_hour`, `hot_water_cosy_share` | When the tank reheats | Under 70% in Cosy means rescheduling is worth it. |
| `room_above_setpoint_c` | Room − pump setpoint while cycling | Null until the setpoint has been recorded for about a week. |
| `lwt_above_default_curve_c` | Running water temperature above the default curve, offset removed | ~10 °C on this house. That's why the offset alone can't lower the water further. |
| `cop_running` | HA COP while heating | It's the Daikin's own estimate, not measured heat. |
| `setpoint_recorded_share` | Share of half-hours with the real pump setpoint | Under 0.8 means overshoot and backtests are unreliable. |
| `daily` | The last 14 days, one row each | Use it to spot bad days. |

**Days you can't trust** (exclude them and say so):
- Home Assistant automations off, or the plan not reaching the pump. 25–29 Nov 2026 were like this: the owner turned
  the automation off and set the pump by hand. Check that `setpoint` follows the plan; `/api/agent/state` also shows
  `live.following`.
- Gaps: fewer than 46 half-hours, or `grid_kwh` missing.
- Holidays, guests, the log fire (`fire_day`), a defrost-heavy cold snap, or a changed hot-water schedule: these move
  the numbers for reasons other than the plan.
- The pump's daily energy counter counts in **whole kWh**. One day's figure can be ±1 kWh, so use weekly averages.

## 5. Measuring whether a change worked

- **Weather-adjust everything.** Compare `heat_kwh_per_kday` before and after, or compare days with mean outdoor
  temperature within ±1 °C of each other.
- **Need at least 5 comparable days on each side,** and a change of more than ±10% before you call it real. Otherwise
  write "too early: n days, change x%".
- **One change at a time.** If the owner changed two things in the same week, say you can't separate them.
- **Base-load changes:** compare `base_load_kw` medians. 50 W or more is detectable within a week.
- **Hot-water schedule changes:** compare `hot_water_cosy_share` and `noncosy_kwh_day` directly. These move within days.
- **Record the outcome** in `experiments.md` and the ledger, as a measured £ a day with dates. Use it to correct future
  estimates: if your estimate was 2× the result, scale similar estimates down.

## 6. Memory: what to keep and how

Keep these files in your `heatpump` profile's memory folder. Keep them short and factual, with every number dated.
Never store secrets (tokens, keys, passwords) or anything not needed for this job.

**`owner_profile.md`**: preferences that change rarely. Rewrite it in place when something changes.
```
- Comfortable at 20 °C; lowest setpoint 19.0 (set 2026-11-30). Overnight floor 18.0.
- Away Mon/Tue/Sat 08:18-16:00. Log fire weekend evenings.
- Prefers direct, numbers-first advice; UK units. Dislikes "balanced" plans that don't save money.
- Rule of thumb: warm-ups only in Cosy.
```

**`house_facts.md`**: measured constants, each with its date and source. Supersede old values; don't delete them.
```
- Base load 0.60 kW median (grid−pump), 23-29 Nov 2026 [insights]. Includes hot water + battery losses.
- Running water ~10 °C above the default curve; offset −10 is the floor [insights, 23-29 Nov].
- COP while running ~4.2-4.6 at 3-10 °C outside [HA].
- Hallway/landing 2-3 °C cooler than the main room [other_rooms].
- Battery 10 kWh, 2.5 kW out; runs low 07-13 on cold days [import_outside_cosy_by_hour].
- SUPERSEDED 2026-12-07: base load 0.53 kW (29 Nov single day).
```

**`recommendation_ledger.json`**: one entry per recommendation `id`, kept across weeks. This is what stops you
repeating yourself.
```json
{"hot-water-cosy": {"first_suggested": "2026-12-06", "estimates": [{"week": "2026-11-30", "gbp_day": 0.11}],
  "status_history": [{"at": "2026-12-08", "status": "in_progress", "note": "moved reheat to 04:30"}],
  "outcome": {"measured_gbp_day": 0.08, "from": "2026-12-08", "to": "2026-12-14", "days": 7, "method": "noncosy_kwh_day 3.5→3.0"},
  "next": "drop from list after 2026-12-21 if outcome holds"}}
```

**`experiments.md`**: append-only, one block per trial.
```
## 2026-12-08 hot-water-cosy
Change: DHW reheat 01:00 → 04:30 (owner). Metric: hot_water_cosy_share, noncosy_kwh_day.
Before (23-29 Nov): 31%, 3.5 kWh/day. After (8-14 Dec): 85%, 3.0 kWh/day. Weather 5.1 → 4.6 °C.
Result: −0.5 kWh/day outside Cosy ≈ 7p/day. Estimate was 11p: scale hot-water estimates ×0.7.
```

**`weekly_reviews.md`**: append-only, one entry per Sunday, at most about 15 lines.
```
## 2026-12-06
Data: 7/7 days OK (or: excluded 3 Dec, automation off). Outdoor 4.6 °C (prev 5.1).
Cost £4.80/day (prev £5.15); heating 1.10 kWh/°C·day (−9%, noise band); base 0.58 kW; outside Cosy 3.0 kWh/day.
Posted 7 items; top: base-load 0.38, weather-curve 0.18, battery-morning 0.15.
Owner: hot-water-cosy in progress; balance-radiators dismissed ("not now").
Next week: measure hot-water-cosy; re-check overshoot once setpoint share > 0.8.
```

**Rules for updating memory:**
- Update it after every review, **before** you post anything else.
- Always copy the owner's statuses and notes from `/api/agent/insights` into the ledger. They are the ground truth for
  what was tried.
- **Prune** `weekly_reviews.md` to the last 12 entries. First carry anything still relevant into `house_facts.md` or
  the ledger.
- When a measured outcome disagrees with an estimate, write down the correction factor and use it next time.
- When you're unsure whether a fact is still true, mark it `(check)` and verify it next week; don't silently keep it.
- Keep it short. Long memories get skimmed and contradict themselves.

## 7. API reference

Headers: `X-Agent-Key: <agent key>`, plus `Content-Type: application/json` on POSTs. The base is the planner, e.g.
`http://192.168.1.152:8110`.

```bash
B=http://192.168.1.152:8110; H="X-Agent-Key: $HEATPLANNER_AGENT_KEY"
curl -s -H "$H" $B/api/agent/insights | jq '.metrics, .recommendations.items[] | {id, status, note}'
curl -s -H "$H" -H "Content-Type: application/json" -X POST $B/api/agent/recommendations -d @review.json
```

- `GET /api/agent/insights` returns:
  - `metrics` (section 4);
  - `recommendations` (`source` is `hermes` or `builtin`, plus `updated_at`, `stale`, `summary`, and `items[]` with the
    owner's `status`, `status_at` and `note`);
  - `history` (your last 8 reviews, each with a `metrics_snapshot`);
  - `params` (the fitted model);
  - `guide`.
- `POST /api/agent/recommendations` takes `{"summary": "...", "items": [ ... ]}`:
  - It replaces the list, archives the previous one to the history (26 weeks kept), keeps the owner's statuses by `id`,
    and posts the summary and top items to the chat.
  - It returns `{"ok": true, "week_of", "items"}`, or a 400 with the reason.
- **The owner's side, which you can't call:** `POST /api/recommendations/status {id, status, note}`, with status
  `open`, `in_progress` ("Trying it"), `done` or `dismissed` ("Not for me").

## 8. Boundaries

- **Advice only.** This job doesn't change setpoints, settings, Home Assistant or the Daikin. Changes to the plan go
  through the intraday rules in `HERMES_AGENT.md`, and settings changes are the owner's.
- **Never** touch `schedule.heat_pump_schedule_2`, and never write secrets anywhere.
- **Planner changes:** if a recommendation needs one (e.g. `away-minimum`), set `action_by: "planner"` and say it needs
  a code change; the owner will ask Claude.
