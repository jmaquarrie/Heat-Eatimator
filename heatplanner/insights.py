"""Savings dashboard: weekly metrics from the recorded data, and the recommendations list.

Metrics come only from obs.json (what the meters recorded), never from the model, so they are evidence Hermes
and the owner can trust. Recommendations are a small list Hermes rewrites each week (Sunday); until it has,
built-in suggestions computed from the same metrics are shown. The owner marks items done or dismissed, and
those statuses survive Hermes's rewrites (matched by id).
"""
import datetime as dt
import re
import statistics as st
from zoneinfo import ZoneInfo

from . import data, model

LOCAL = ZoneInfo("Europe/London")
STORE = "recommendations.json"
HISTORY = "recommendations_history.json"
CATEGORIES = ("base_load", "hot_water", "heating", "battery", "tariff", "house", "data", "planner", "other")
ACTORS = ("you", "installer", "planner", "hermes")
STATUSES = ("open", "in_progress", "done", "dismissed")
STALE_DAYS = 8


def _days(rows, cfg):
    """Whole local days (46+ half-hours) with their totals."""
    cosy_rate = cfg["tariff"]["rate_cosy"]
    by = {}
    for r in rows:
        t = dt.datetime.fromisoformat(r["ts"]).astimezone(LOCAL)
        by.setdefault(t.date(), []).append((t, r))
    out = []
    for d in sorted(by):
        v = by[d]
        if len(v) < 46:
            continue
        g = lambda k: [r[k] for _, r in v if r.get(k) is not None]
        outs, rooms = g("outdoor"), g("room")
        heat, water = sum(g("heat_kwh")), sum(g("water_kwh"))
        has_grid = any(r.get("grid_kwh") is not None for _, r in v)
        grid = cost = noncosy = premium = 0.0
        for t, r in v:
            gk = r.get("grid_kwh")
            if gk is None:
                continue
            rate, slot = model.rate_at(cfg, t.hour + t.minute / 60)
            grid += gk
            cost += gk * rate
            if slot != "cosy":
                noncosy += gk
                premium += gk * (rate - cosy_rate)
        room, out_ = (st.mean(rooms) if rooms else None), (st.mean(outs) if outs else None)
        dT = (room - out_) if room is not None and out_ is not None else None
        out.append({"date": d.isoformat(), "outdoor": _r(out_, 1), "room": _r(room, 2), "heat_kwh": round(heat, 1),
                    "water_kwh": round(water, 1), "grid_kwh": round(grid, 1) if has_grid else None,
                    "cost_gbp": round(cost, 2) if has_grid else None,
                    "noncosy_kwh": round(noncosy, 1) if has_grid else None, "noncosy_premium_gbp": round(premium, 2) if has_grid else None,
                    "base_load_kw": round((grid - heat) / 24, 2) if has_grid else None,
                    "heat_kwh_per_kday": round(heat / dT, 3) if dT and dT > 3 else None})
    return out


def _r(x, n):
    return None if x is None else round(x, n)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return st.mean(xs) if xs else None


def _median(xs):
    xs = [x for x in xs if x is not None]
    return st.median(xs) if xs else None


def metrics(cfg=None, params=None, days=7):
    """Last `days` whole days against the `days` before, plus hourly patterns over the last `days`."""
    cfg = cfg or data.load_config()
    params = params or data.load_params()
    rows = data.load_rows()
    D = _days(rows, cfg)
    last, prev = D[-days:], D[-2 * days:-days]
    first_day = last[0]["date"] if last else None
    recent = [r for r in rows if first_day and dt.datetime.fromisoformat(r["ts"]).astimezone(LOCAL).date().isoformat() >= first_day]
    n = max(1, len(last))
    imp_h, water_h = [0.0] * 24, [0.0] * 24
    for r in recent:
        t = dt.datetime.fromisoformat(r["ts"]).astimezone(LOCAL)
        if r.get("grid_kwh") is not None and model.rate_at(cfg, t.hour + t.minute / 60)[1] != "cosy":
            imp_h[t.hour] += r["grid_kwh"] / n
        water_h[t.hour] += (r.get("water_kwh") or 0) / n
    w_tot = sum(water_h)
    w_cosy = sum(water_h[h] for h in range(24) if model.rate_at(cfg, h + 0.25)[1] == "cosy")
    # room held above the pump's recorded setpoint while cycling (setpoint steady for 2 h)
    hold = []
    for i in range(4, len(recent)):
        r = recent[i]
        sp, room, hf = r.get("setpoint"), r.get("room"), r.get("heating")
        if sp is None or room is None or hf is None or not 0.05 < hf < 0.95:
            continue
        if all(recent[j].get("setpoint") == sp for j in range(i - 4, i)):
            hold.append(room - sp)
    run = [r for r in recent if (r.get("heating") or 0) >= 0.8 and r.get("lwt") and r.get("outdoor") is not None]
    above = [r["lwt"] - (r.get("lwt_offset") or 0) - model.lwt_curve(model.DEFAULT_PARAMS, r["outdoor"]) for r in run]
    cops = [r["cop"] for r in run if r.get("cop") and 1.5 < r["cop"] < 7.5]
    lk, pk = _mean(x["heat_kwh_per_kday"] for x in last), _mean(x["heat_kwh_per_kday"] for x in prev)
    setpoint_rows = sum(1 for r in recent if r.get("setpoint") is not None)
    return {
        "days": days, "from": first_day, "to": last[-1]["date"] if last else None, "days_with_data": len(last),
        "cost_gbp_day": _r(_mean(x["cost_gbp"] for x in last), 2), "cost_gbp_day_prev": _r(_mean(x["cost_gbp"] for x in prev), 2),
        "outdoor_c": _r(_mean(x["outdoor"] for x in last), 1), "outdoor_c_prev": _r(_mean(x["outdoor"] for x in prev), 1),
        "room_c": _r(_mean(x["room"] for x in last), 2),
        "heat_kwh_day": _r(_mean(x["heat_kwh"] for x in last), 1), "water_kwh_day": _r(_mean(x["water_kwh"] for x in last), 1),
        "heat_kwh_per_kday": _r(lk, 3), "heat_kwh_per_kday_prev": _r(pk, 3),
        "heating_change_pct_weather_adjusted": _r(100 * (lk - pk) / pk, 1) if lk and pk else None,
        "base_load_kw": _r(_median(x["base_load_kw"] for x in last), 2), "base_load_setting_kw": cfg.get("house_load_kw"),
        "noncosy_kwh_day": _r(_mean(x["noncosy_kwh"] for x in last), 1),
        "noncosy_premium_gbp_day": _r(_mean(x["noncosy_premium_gbp"] for x in last), 2),
        "import_outside_cosy_by_hour": [round(x, 2) for x in imp_h],
        "hot_water_by_hour": [round(x, 2) for x in water_h],
        "hot_water_cosy_share": _r(w_cosy / w_tot, 2) if w_tot > 0.2 else None,
        "room_above_setpoint_c": _r(st.median(hold), 2) if len(hold) >= 10 else None, "room_above_setpoint_rows": len(hold),
        "lwt_above_default_curve_c": _r(st.mean(above), 1) if len(above) >= 10 else None,
        "cop_running": _r(st.mean(cops), 2) if len(cops) >= 10 else None,
        "setpoint_recorded_share": _r(setpoint_rows / len(recent), 2) if recent else 0,
        "daily": D[-14:],
        "rates": {"cosy": cfg["tariff"]["rate_cosy"], "standard": cfg["tariff"]["rate_standard"], "peak": cfg["tariff"]["rate_peak"]},
    }


# ------------------------------------------------------------------ built-in suggestions (until Hermes reviews)
def builtin(m, cfg, params):
    cosy, std = cfg["tariff"]["rate_cosy"], cfg["tariff"]["rate_standard"]
    eff = cosy / max(0.5, (cfg["battery"].get("rte") or 0.9))      # battery-shifted energy costs about this
    heat_day = (m.get("heat_kwh_day") or 10.0) * eff                  # rough daily heating spend at shifted prices
    items = []

    def add(id_, title, detail, cat, actor, saving, evidence, conf="estimate"):
        items.append({"id": id_, "title": title, "detail": detail, "category": cat, "action_by": actor,
                      "saving_gbp_day": None if saving is None else round(saving, 2), "confidence": conf, "evidence": evidence})

    bl = m.get("base_load_kw")
    if bl is not None:
        add("base-load", "Cut the always-on house load",
            "Check the Anker app's home load around 03:00, when only always-on devices run. A typical house idles at 100-200 W; "
            "300 W or more is worth hunting down (servers, old fridges/freezers, dehumidifiers, towel rails, standby).",
            "base_load", "you", 2.4 * eff,
            "House load (grid import minus heat pump) is %.2f kW, about %.0f kWh a day. Every 100 W running all day costs about £%.2f a day "
            "even after the battery shifts it to Cosy. Saving shown is per 100 W cut." % (bl, bl * 24, 2.4 * eff))
    share, wd = m.get("hot_water_cosy_share"), m.get("water_kwh_day")
    if share is not None and share < 0.7 and wd:
        add("hot-water-cosy", "Reheat hot water in a Cosy window",
            "Set the Daikin hot-water schedule to reheat at 04:00-07:00 and/or 13:00-16:00. Hot water plus heating can draw more than "
            "the battery's 2.5 kW output, so reheats outside Cosy partly come from the grid at the standard rate. A slightly lower tank "
            "temperature (keeping the weekly disinfection cycle) helps further.",
            "hot_water", "you", wd * (1 - share) * 0.5 * (std - cosy),
            "%.0f%% of hot-water energy (%.1f kWh a day) is used outside Cosy. Saving assumes half of that is bought at the standard rate." % (100 * (1 - share), wd * (1 - share)))
    ov = m.get("room_above_setpoint_c")
    ov_src = "measured" if ov is not None else "model"
    if ov is None:
        ov = params.get("setpoint_overshoot_c", 0.3)
    if ov and ov > 0.15:
        add("overshoot", "Stop the room running above its setpoint",
            "The room is held above the pump's setpoint while it cycles. Ask your installer about the room-thermostat modulation and "
            "hysteresis settings. Roughly 7% of heating per °C.",
            "heating", "installer", heat_day * 0.07 * ov,
            "Room %.2f °C above setpoint while cycling (%s)." % (ov, ov_src), "measured" if ov_src == "measured" else "model estimate")
    la = m.get("lwt_above_default_curve_c")
    off_min = (cfg.get("lwt_offset") or {}).get("min", -10)
    if la is not None and la > 3:
        add("weather-curve", "Lower the Daikin weather curve itself",
            "The water offset is already at its limit (%d), and the water still runs about %.0f °C above the default curve. The next step "
            "down has to come from the base curve in the Daikin settings. Do it together with balancing the radiators, and watch the "
            "morning warm-up." % (off_min, la),
            "heating", "installer", heat_day * 0.013 * 5,
            "Running water %.1f °C above the default curve (offset removed). Efficiency improves about 1.3%% per °C cooler; saving shown is for 5 °C." % la)
    add("balance-radiators", "Balance the radiators",
        "Hallway and landing run 2-3 °C cooler than the main room, which has the sensor. Open the cold rooms' radiator valves and "
        "slightly close the main room's lockshield, so cooler water heats the whole house evenly.",
        "house", "you", None, "From the other-room sensors. Mainly comfort; it makes a lower weather curve workable.", "comfort")
    morning = sum(m["import_outside_cosy_by_hour"][7:13])
    if morning > 0.5:
        add("battery-morning", "Keep the battery from running out before 13:00",
            "07:00-13:00 is the longest gap between Cosy windows, and that's when the battery runs low on cold days. Moving hot water "
            "into Cosy helps most; the planner also warms the house in 04:00-07:00 and coasts through the morning.",
            "battery", "planner", morning * (std - cosy),
            "%.1f kWh a day bought from the grid between 07:00 and 13:00 at the standard rate." % morning, "measured")
    occ, mn = cfg.get("occupancy") or {}, cfg["comfort"]["min_setpoint_c"]
    if occ.get("away_weekdays") and mn >= 18.5:
        add("away-minimum", "Let the house cool a little on away days",
            "Your lowest setpoint (%.1f °C) also applies while nobody is home (%s, %s-%s). Letting the morning block drop to about 17.5 °C "
            "on those days, then warming up in the 13:00-16:00 Cosy window, saves heating you don't feel. This needs a separate "
            "\"minimum while away\" setting in the planner (ask Claude to add it)." % (
                mn, ", ".join("Mon Tue Wed Thu Fri Sat Sun".split()[d] for d in occ["away_weekdays"]),
                planner_hhmm(occ.get("away_from", 8.5)), planner_hhmm(occ.get("away_to", 16))),
            "planner", "planner", 0.25 * len(occ["away_weekdays"]) / 7,
            "Model: 14-37p per away day on your data (7 °C and 3 °C days); averaged over the week.", "model estimate")
    if (m.get("setpoint_recorded_share") or 0) < 0.8:
        add("data-setpoint", "Let the planner record the pump's setpoint",
            "Learning and the overshoot figure need the pump's real setpoint. It's recorded from this release; give it a week. Keep "
            "the HA automation on so the plan and what runs match.", "data", "you", None,
            "Setpoint recorded for %.0f%% of the last week." % (100 * (m.get("setpoint_recorded_share") or 0)), "data")
    items.sort(key=lambda x: -(x["saving_gbp_day"] or 0))
    return items


def planner_hhmm(h):
    return "%02d:%02d" % (int(h), round((h % 1) * 60))


# ------------------------------------------------------------------ store
def load():
    return data.load_json(STORE, None)


def view(cfg=None, params=None):
    """Everything the Savings page needs."""
    cfg = cfg or data.load_config()
    params = params or data.load_params()
    m = metrics(cfg, params)
    st_ = load()
    statuses = (st_ or {}).get("statuses", {})
    if st_ and st_.get("items"):
        rec = dict(st_, source="hermes")
    else:
        rec = {"source": "builtin", "items": builtin(m, cfg, params), "summary": None, "updated_at": None, "by": "planner"}
    for it in rec["items"]:
        s = statuses.get(it["id"]) or {}
        it["status"], it["status_at"], it["note"] = s.get("status", "open"), s.get("at"), s.get("note")
    age = None
    if rec.get("updated_at"):
        age = (dt.datetime.now(LOCAL) - dt.datetime.fromisoformat(rec["updated_at"])).days
    rec["stale"] = rec["source"] == "hermes" and age is not None and age > STALE_DAYS
    rec["age_days"] = age
    return {"metrics": m, "recommendations": rec}


_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")


def save_from_agent(body, by="hermes"):
    """Hermes's weekly rewrite. Validates, archives the previous week, keeps the owner's statuses."""
    items = body.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 12:
        raise ValueError("items: 1-12 recommendations required")
    clean, seen = [], set()
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            raise ValueError("item %d: must be an object" % i)
        id_ = str(it.get("id", "")).strip().lower()
        if not _ID.match(id_) or id_ in seen:
            raise ValueError("item %d: id must be a unique slug (a-z, 0-9, -)" % i)
        seen.add(id_)
        title, detail, ev = (str(it.get(k) or "").strip() for k in ("title", "detail", "evidence"))
        if not 5 <= len(title) <= 120:
            raise ValueError("%s: title 5-120 characters" % id_)
        if len(detail) < 20 or len(detail) > 1500:
            raise ValueError("%s: detail 20-1500 characters" % id_)
        if not ev or len(ev) > 800:
            raise ValueError("%s: evidence (1-800 characters) is required: say which numbers this rests on" % id_)
        cat, actor = it.get("category", "other"), it.get("action_by", "you")
        if cat not in CATEGORIES:
            raise ValueError("%s: category must be one of %s" % (id_, ", ".join(CATEGORIES)))
        if actor not in ACTORS:
            raise ValueError("%s: action_by must be one of %s" % (id_, ", ".join(ACTORS)))
        sv = it.get("saving_gbp_day")
        if sv is not None:
            try:
                sv = round(float(sv), 2)
            except (TypeError, ValueError):
                raise ValueError("%s: saving_gbp_day must be a number or null" % id_)
            if not -5 <= sv <= 10:
                raise ValueError("%s: saving_gbp_day out of range" % id_)
        conf = it.get("confidence", "estimate")
        if conf not in ("measured", "estimate", "model estimate", "comfort", "data", "experiment"):
            raise ValueError("%s: confidence must be measured, estimate, model estimate, comfort, data or experiment" % id_)
        clean.append({"id": id_, "title": title, "detail": detail, "evidence": ev, "category": cat, "action_by": actor,
                      "saving_gbp_day": sv, "confidence": conf})
    summary = str(body.get("summary") or "").strip()
    if not 20 <= len(summary) <= 1200:
        raise ValueError("summary: 20-1200 characters, plain English, for the owner")
    old = load() or {}
    if old.get("items"):
        hist = data.load_json(HISTORY, [])
        hist.append({k: old.get(k) for k in ("updated_at", "by", "week_of", "summary", "items", "metrics_snapshot")})
        data.save_json(HISTORY, hist[-26:])
    now = dt.datetime.now(LOCAL)
    new = {"updated_at": now.isoformat(timespec="seconds"), "by": by,
           "week_of": (now.date() - dt.timedelta(days=now.weekday())).isoformat(), "summary": summary, "items": clean,
           "statuses": old.get("statuses", {}), "metrics_snapshot": {k: v for k, v in metrics().items() if k not in ("daily",)}}
    data.save_json(STORE, new)
    return new


def set_status(id_, status, note=None, by="you"):
    if status not in STATUSES:
        raise ValueError("status must be one of %s" % ", ".join(STATUSES))
    s = load() or {"items": [], "statuses": {}}
    s.setdefault("statuses", {})[id_] = {"status": status, "at": dt.datetime.now(LOCAL).isoformat(timespec="seconds"), "by": by,
                                       "note": (note or "").strip()[:300] or None}
    data.save_json(STORE, s)
    return s["statuses"][id_]


def history():
    return data.load_json(HISTORY, [])
