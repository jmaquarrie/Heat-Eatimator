"""Offline checks for the what-if and push paths (no Home Assistant needed).

    python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dev"))

import make_demo_data as demo  # noqa: E402
from heatplanner import data, planner  # noqa: E402


def json_copy(x):
    import json
    return json.loads(json.dumps(x))


class Offline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        demo.main(cls.tmp)

    def setUp(self):
        data.DATA_DIR = self.tmp
        self.cfg = data.load_config()
        self.plan = data.load_json("plan_latest.json", None)
        self.addCleanup(data.save_json, "plan_latest.json", json_copy(self.plan))

    def keep_ended(self, vals, base):
        """Edits may only touch blocks that haven't ended yet (the demo plan is for today)."""
        import datetime as dt
        ended = planner.ended_blocks(self.cfg, dt.date.fromisoformat(self.plan["for_date"]))
        return [base[i] if i in ended else v for i, v in enumerate(vals)]

    def fake(self):
        ha = demo.FakeHA()
        planner.ensure_helper(ha, self.cfg)
        ha.posted = []
        ha.rest = lambda path, *a, **k: ha.posted.append((path, a[1] if len(a) > 1 else None))
        ha.state = lambda e: {"state": "on"}
        return ha

    def test_simulate_matches_stored_plan(self):
        for name in ("Optimised", "Current routine"):
            st = self.plan["strategies"][name]
            r = planner.simulate_values(self.cfg, self.plan, st["values"], st.get("offsets"))
            self.assertAlmostEqual(r["total"], self.plan["strategies"][name]["total"], places=6)
            self.assertTrue(r["exact"])

    def test_simulate_rejects_bad_values(self):
        with self.assertRaises(ValueError):
            planner.simulate_values(self.cfg, self.plan, [18] * 6)
        with self.assertRaises(ValueError):
            planner.simulate_values(self.cfg, self.plan, [18, 20, 19, 25, 19, 20, 16])

    def test_legacy_plan_without_sim_block(self):
        legacy = {k: v for k, v in self.plan.items() if k != "sim"}
        r = planner.simulate_values(self.cfg, legacy, self.plan["strategies"]["Optimised"]["values"])
        self.assertFalse(r["exact"])
        self.assertTrue(0 < r["total"] < 50)          # older plans re-simulate approximately (no offset physics)

    def test_push_edit_writes_only_planner_helper(self):
        ha = self.fake()
        live_before = [dict(b) for b in ha.live["saturday"]]
        vals = self.keep_ended([18, 20, 19, 21, 19, 20, 16], [b["temperature"] for b in self.plan["blocks_raw"]])
        new = planner.push_values(ha, self.cfg, self.plan, vals)
        self.assertEqual(new["chosen"], "Your edit")
        self.assertTrue(new["pushed"]["verified"])
        day = ha.helper[new["weekday"]]
        self.assertEqual([b["data"]["temperature"] for b in day], [b["temperature"] for b in planner.plan_blocks(self.cfg, vals, new["strategies"]["Your edit"]["offsets"])])
        self.assertEqual(ha.live["saturday"], live_before)
        self.assertEqual(data.load_json("plan_latest.json", None)["chosen"], "Your edit")
        planner.publish_sensors(ha, self.cfg, new)
        self.assertTrue(all(p.startswith("/api/states/sensor.heatplanner_") for p, _ in ha.posted))
        # undo puts the optimiser's plan back and drops the edit
        back = planner.restore_plan(ha, self.cfg, data.load_json("plan_latest.json", None))
        self.assertEqual(back["chosen"], self.plan["chosen"])
        self.assertNotIn("Your edit", back["strategies"])
        self.assertEqual([b["data"]["temperature"] for b in ha.helper[back["weekday"]]], [b["temperature"] for b in self.plan["blocks"]])
        with self.assertRaises(ValueError):
            planner.restore_plan(ha, self.cfg, back)
        data.save_json("plan_latest.json", self.plan)

    def test_offsets_planned_pushed_and_bounded(self):
        opt = self.plan["strategies"]["Optimised"]
        self.assertEqual(len(opt["offsets"]), len(self.cfg["blocks"]))
        ref = self.plan["strategies"]["Setpoints only (offset unchanged, for reference)"]
        self.assertLessEqual(opt["total"], ref["total"] + 1e-9)          # tuning offsets can only help the score
        self.assertTrue(all(-10 <= o <= 5 for o in opt["offsets"]))
        with self.assertRaises(ValueError):
            planner.simulate_values(self.cfg, self.plan, opt["values"], [0, 0, -12, 0, 0, 0, 0])
        ha = self.fake()
        offs = self.keep_ended([-3, -3, -3, 0, 0, 0, 3], opt["offsets"])
        new = planner.push_values(ha, self.cfg, self.plan, opt["values"], offs)
        day = ha.helper[new["weekday"]]
        self.assertEqual(day[-1]["data"].get("lwt_offset"), 3)
        self.assertTrue(all("lwt_offset" in b["data"] for b in day))
        data.save_json("plan_latest.json", self.plan)

    def test_lower_offset_raises_cop_and_caps_output(self):
        from heatplanner import model
        p = model.DEFAULT_PARAMS
        self.assertGreater(model.cop_lwt(p, 5, model.lwt_curve(p, 5) - 3), model.cop_lwt(p, 5, model.lwt_curve(p, 5)))
        self.assertLess(model.emitter_max(p, 30, 20), model.emitter_max(p, 35, 20))

    def test_learn_fits_weather_curve_and_radiators(self):
        from heatplanner import learn, model
        rows = []
        for i in range(200):
            to = -2 + (i % 12)
            lwt = 38.0 - 0.6 * to
            room = 20.0
            q = 0.9 * (lwt - 2.5 - room)                        # true k_emit 0.9
            cop = model.cop_published(to, lwt)
            rows.append({"ts": "2026-11-%02dT%02d:%02d:00+00:00" % (1 + i // 48, (i % 48) // 2, 30 * (i % 2)),
                         "outdoor": to, "lwt": lwt, "room": room, "heating": 1.0, "heat_kwh": q / cop / 2, "cop": cop, "target": 20})
        new, notes, info = learn.fit(rows)
        self.assertLess(abs(new["lwc_b"] - (0.5 * -0.55 + 0.5 * -0.6)), 0.05)   # blended with prior at weight 50%
        self.assertGreater(new["k_emit_kw_per_k"], 0.9)                           # pulled from prior 1.0 toward 0.9..
        self.assertLess(new["k_emit_kw_per_k"], 1.0)

    def test_ended_blocks_rule(self):
        import datetime as dt
        d = dt.date(2026, 11, 21)
        at = lambda h, m=0: dt.datetime(2026, 11, 21, h, m)
        self.assertEqual(planner.ended_blocks(self.cfg, d, at(15, 30)), {0, 1, 2})     # 00-04, 04-07, 07-13 done
        self.assertEqual(planner.ended_blocks(self.cfg, d, at(13, 0)), {0, 1, 2})      # 13:00 exactly: 07-13 has ended
        self.assertEqual(planner.ended_blocks(self.cfg, d + dt.timedelta(days=1), at(23)), set())
        self.assertEqual(len(planner.ended_blocks(self.cfg, d - dt.timedelta(days=1), at(1))), 7)
        with self.assertRaises(ValueError):
            planner.check_unchanged(self.cfg, {0}, [18] * 7, [19] + [18] * 6)
        planner.check_unchanged(self.cfg, {0}, [18] * 7, [18] * 6 + [20])            # future change is fine

    def test_push_today_after_2200_leaves_tomorrow_alone(self):
        import copy, datetime as dt
        now = dt.datetime.now(planner.LOCAL).replace(tzinfo=None)
        plan = copy.deepcopy(self.plan)
        # pretend tonight's plan was made at 22:00 today, for tomorrow
        plan["sim"]["start"] = now.replace(hour=22, minute=0, second=0, microsecond=0).isoformat()
        plan["sim"]["tomorrow"] = plan["for_date"] = (now.date() + dt.timedelta(days=1)).isoformat()
        plan["weekday"] = planner.DAYS[(now.date() + dt.timedelta(days=1)).weekday()]
        self.assertTrue(planner.today_tail_available(plan))
        ha = self.fake()
        old_today = [b[2] for b in plan["sim"]["fixed"]]
        tv = list(old_today); tv[6] = 20.5                          # 22:00-24:00 never ends before midnight
        offs = [b[2] for b in plan["sim"]["fixed_off"]]; offs[6] = -2
        new, pushed = planner.push_today(ha, self.cfg, plan, tv, offs)
        self.assertTrue(pushed["verified"])
        today_name = planner.DAYS[now.weekday()]
        self.assertEqual(ha.helper[today_name][-1]["data"], {"temperature": 20.5, "lwt_offset": -2})
        self.assertEqual(new["blocks"], plan["blocks"])                 # tomorrow untouched
        self.assertEqual(new["sim"]["fixed"][6][2], 20.5)
        if now.hour >= 4:                                               # 00:00-04:00 has ended: refuse
            bad = list(tv); bad[0] = old_today[0] + 1
            with self.assertRaises(ValueError):
                planner.push_today(ha, self.cfg, new, bad, offs)
        if self.plan["for_date"] == now.date().isoformat():          # plan for today: use the normal editor
            with self.assertRaises(ValueError):
                planner.push_today(ha, self.cfg, self.plan, tv, offs)
        data.save_json("plan_latest.json", self.plan)

    def test_week_ahead_view_pin_and_undo(self):
        day = next(o["date"] for o in self.plan["outlook"] if "error" not in o)
        v = planner.day_view(self.cfg, self.plan, day)
        self.assertEqual(v["kind"], "outlook")
        self.assertEqual(v["chosen"], "Optimised")
        self.assertEqual(len(v["blocks_raw"]), len(self.cfg["blocks"]))
        self.assertTrue(v["trace_best"] and v["trace_current"])
        # simulating the preview's own values reproduces the view's numbers
        opt = v["strategies"]["Optimised"]
        r = planner.simulate_for_date(self.cfg, self.plan, day, opt["values"], opt["offsets"])
        self.assertAlmostEqual(r["total"], opt["total"], places=6)
        # pin an edit: written to that weekday now, and remembered for the nightly run
        ha = self.fake()
        vals = list(opt["values"]); vals[3] = 21.5
        pushed, blocks = planner.push_future(ha, self.cfg, self.plan, day, vals, opt["offsets"])
        self.assertTrue(pushed["verified"])
        import datetime as dt
        wd = planner.DAYS[dt.date.fromisoformat(day).weekday()]
        self.assertIn(21.5, [b["data"]["temperature"] for b in ha.helper[wd]])
        self.assertIn(day, planner.load_overrides())
        v2 = planner.day_view(self.cfg, self.plan, day)
        self.assertEqual(v2["chosen"], "Your edit")
        self.assertTrue(planner.annotate_outlook(self.cfg, json_copy(self.plan))["outlook"][[o.get("date") for o in self.plan["outlook"]].index(day)]["edited"])
        # undo puts the preview back and forgets the pin
        planner.restore_future(ha, self.cfg, self.plan, day)
        self.assertNotIn(day, planner.load_overrides())
        with self.assertRaises(ValueError):
            planner.day_view(self.cfg, self.plan, "2001-01-01")

    def test_nightly_keeps_a_pinned_edit(self):
        import datetime as dt
        tmp = tempfile.mkdtemp()
        now = dt.datetime.now(planner.LOCAL)
        plan_day = (now.date() if now.hour < 22 else now.date() + dt.timedelta(days=1)).isoformat()
        data.DATA_DIR = tmp
        pinned = [19.0, 20.0, 19.0, 21.0, 20.0, 19.5, 17.0]
        data.save_json("day_overrides.json", {plan_day: {"values": pinned, "offsets": [0, -1, -1, 0, 0, 0, 0], "at": "x"}})
        demo.main(tmp)
        p = data.load_json("plan_latest.json", None)
        self.assertEqual(p["chosen"], "Your edit")
        self.assertEqual([b["temperature"] for b in p["blocks_raw"]], pinned)
        self.assertTrue(p["manual"]["pinned"])
        self.assertIn("Optimised", p["strategies"])                      # still compared against the optimiser
        data.DATA_DIR = self.tmp

    def test_agent_projection_suggest_and_guard_rails(self):
        from heatplanner import agent, revisions
        ha = self.fake()
        ha.state = lambda e: {"state": {"sensor.heat_pump_climate_control_room_temperature": "19.2",
                                        "sensor.marstek_m1_battery_state_of_charge": "60"}.get(e, "0"), "attributes": {}}
        cfg = self.cfg
        self.addCleanup(data.save_json, "plan_latest.json", json_copy(self.plan))   # restore even if an assert fails
        p = agent.project_today(ha, cfg, self.plan)
        self.assertEqual(p["room_now"], 19.2)                         # starts from the measured room, not last night's guess
        self.assertTrue(p["trace"])
        sg = agent.suggest_today(ha, cfg, self.plan)
        self.assertGreaterEqual(sg["score_gain_gbp"], -1e-9)          # never worse than what's in force
        self.assertGreaterEqual(sg["score_gain_points"], 0)
        for i in sg["locked_blocks"]:                                 # ended blocks untouched
            self.assertEqual(sg["suggested"]["values"][i], sg["current"]["values"][i])
        with self.assertRaises(ValueError):                           # reason required
            agent.adjust(ha, cfg, self.plan, sg["suggested"]["values"], sg["suggested"]["offsets"], "")
        big = list(sg["current"]["values"]); big[6] = min(22, big[6] + 3) if big[6] <= 19 else big[6] - 3
        with self.assertRaises(ValueError):                           # more than 2 °C in one go
            agent.adjust(ha, cfg, self.plan, big, sg["current"]["offsets"], "testing a big jump")
        from heatplanner import model
        ok = model.rise_blocks(cfg)
        for i, (c, n) in enumerate(zip(sg["current"]["values"], sg["suggested"]["values"])):
            if not ok[i]:
                self.assertLessEqual(n, c, "suggestion raises block %d outside Cosy" % i)
        up = list(sg["current"]["values"]); up[4] = min(22, up[4] + 0.5)   # 16-19 is outside Cosy
        if up[4] > sg["current"]["values"][4] and 4 not in sg["locked_blocks"]:
            with self.assertRaisesRegex(ValueError, "Cosy"):
                agent.adjust(ha, cfg, self.plan, up, sg["current"]["offsets"], "testing the cosy rule on adjust")
        vals = list(sg["current"]["values"]); vals[6] = vals[6] + 0.5 if vals[6] < 22 else vals[6] - 0.5
        res = agent.adjust(ha, cfg, self.plan, vals, sg["current"]["offsets"], "House is running cool, warming the evening")
        self.assertEqual(res["revision"]["by"], "hermes")
        self.assertEqual(res["message"]["kind"], "update")
        self.assertIn("warming the evening", res["message"]["text"])
        with self.assertRaises(ValueError):                           # too soon after the last adjustment
            agent.adjust(ha, cfg, data.load_json("plan_latest.json", None), sg["current"]["values"], sg["current"]["offsets"], "and back again")
        today = agent.now_local().date().isoformat()                  # after 22:00 Hermes adjusts the rest of today
        self.assertTrue(any(r["by"] == "hermes" for r in revisions.for_date(today) + revisions.for_date(self.plan["for_date"])))

    def test_learn_fits_running_curve_level_and_overshoot(self):
        """Owner data 2026-11: running LWT sat ~9 C above the default curve and the slope fit was too noisy (r2 0.05),
        so the old code kept the prior. The level must still be learned; overshoot comes from the recorded setpoint."""
        import random, datetime as dt
        from heatplanner import learn, model
        rnd = random.Random(1)
        rows, t0 = [], dt.datetime(2026, 11, 10, tzinfo=dt.timezone.utc)
        for i in range(600):
            out = 5 + rnd.uniform(-1, 1)
            off = rnd.choice([-10, -5, -3])
            heating = rnd.choice([1.0, 1.0, 0.5])
            rows.append({"ts": (t0 + dt.timedelta(minutes=30 * i)).isoformat(), "outdoor": out, "room": 20.3 + rnd.uniform(-0.2, 0.2),
                         "setpoint": 20.0, "heating": heating, "lwt": 46 - 0.55 * out + 0.9 * off + rnd.gauss(0, 4),
                         "lwt_offset": off, "heat_kwh": 0.5, "cop": 4.4, "target": 18.0, "water_kwh": 0.0, "om_temp": out})
        new, notes, info = learn.fit(rows)
        self.assertGreater(new["lwc_a"], model.DEFAULT_PARAMS["lwc_a"] + 3, notes)
        self.assertGreater(new["setpoint_overshoot_c"], 0.25)

    def test_savings_insights_and_recommendations(self):
        from heatplanner import insights
        self.addCleanup(lambda: [os.path.exists(data.path(f)) and os.remove(data.path(f)) for f in (insights.STORE, insights.HISTORY)])
        v = insights.view()
        self.assertEqual(v["recommendations"]["source"], "builtin")
        self.assertTrue(v["recommendations"]["items"])
        m = v["metrics"]
        self.assertEqual(len(m["import_outside_cosy_by_hour"]), 24)
        self.assertIn("base_load_kw", m)
        first = v["recommendations"]["items"][0]["id"]
        insights.set_status(first, "done", "fixed the fridge")
        self.assertEqual({i["id"]: i["status"] for i in insights.view()["recommendations"]["items"]}[first], "done")
        with self.assertRaises(ValueError):
            insights.set_status(first, "maybe")
        good = {"summary": "Mild week; hot water still reheats at 02:00, which is the easiest win.",
                "items": [{"id": first, "title": "Same item, rewritten", "detail": "A detail that is long enough to pass.",
                           "evidence": "1.4 kWh/day outside Cosy", "category": "hot_water", "action_by": "you", "saving_gbp_day": 0.11,
                           "confidence": "measured"},
                          {"id": "new-idea", "title": "Another idea", "detail": "Another detail long enough to pass.",
                           "evidence": "model", "category": "heating", "action_by": "installer", "saving_gbp_day": None, "confidence": "estimate"}]}
        for bad in ({**good, "summary": "x"}, {**good, "items": []},
                    {**good, "items": [dict(good["items"][0], evidence="")]},
                    {**good, "items": [dict(good["items"][0], category="magic")]},
                    {**good, "items": [good["items"][0], good["items"][0]]}):
            with self.assertRaises(ValueError):
                insights.save_from_agent(bad)
        insights.save_from_agent(good)
        r = insights.view()["recommendations"]
        self.assertEqual(r["source"], "hermes")
        self.assertFalse(r["stale"])
        self.assertEqual({i["id"]: i["status"] for i in r["items"]}, {first: "done", "new-idea": "open"})   # owner status kept
        insights.save_from_agent(good)
        self.assertEqual(len(insights.history()), 1)      # previous week archived

    def test_sync_estimate(self):
        import datetime as dt
        from heatplanner import server
        n = dt.datetime(2026, 11, 30, 8, 1, tzinfo=server.LOCAL)
        auto = {"attributes": {"last_triggered": "2026-11-30T07:50:00+00:00"}}
        self.assertEqual(server.sync_estimate(auto, 100, n), {"at": "08:35", "known": True})   # 25 min after 07:50 -> 08:15 -> next check 08:35
        self.assertEqual(server.sync_estimate(None, 100, n)["at"], "08:05")
        self.assertIsNone(server.sync_estimate(None, 3, n)["at"])
        self.assertIn('hp-shell-', server.service_worker())
        self.assertNotIn('hp-shell-v', server.service_worker())

    def test_points_score(self):
        self.assertEqual(planner.score_points(5.0, 5.0), 100)          # routine = 100
        self.assertEqual(planner.score_points(4.0, 5.0), 120)          # 20% better
        self.assertEqual(planner.score_points(6.0, 5.0), 80)
        self.assertIsNone(planner.score_points(1.0, 0.0))
        idx = data.load_json("plans_index.json", [])
        self.assertIn("score", idx[-1])
        self.assertGreaterEqual(idx[-1]["score"], 100)                  # the chosen plan never scores below the routine

    def test_settings_validate_pin_save_preview(self):
        from heatplanner import settings
        st = settings.get_settings()
        paths = [f["path"] for sec in st["sections"] for f in sec["fields"]]
        self.assertGreater(len(paths), 60)
        self.assertNotIn("schedule_entity", paths)                       # the helpers it writes to can't be changed
        with self.assertRaises(ValueError):
            settings.parse("comfort.min_setpoint_c", 30)
        with self.assertRaises(ValueError):
            settings.parse("blocks", "0,4,3,24")
        self.assertEqual(settings.parse("tariff.cosy", "4-7, 13-16"), [[4.0, 7.0], [13.0, 16.0]])
        self.assertEqual(settings.parse("blocks", "0,6,12,18,24"), [[0, 6], [6, 12], [12, 18], [18, 24]])
        self.assertEqual(settings.parse("occupancy.away_weekdays", "Mon, Wed"), [0, 2])
        with self.assertRaises(ValueError):                              # cross-field check
            settings.build({"comfort.hard_floor_c": 21, "comfort.soft_floor_c": 20})
        before = data.load_json("config.json", {})
        try:
            pv = settings.preview({"comfort.soft_penalty_gbp_per_kh": 0.5})
            self.assertIn("replanned", pv["after"])
            self.assertEqual(data.load_json("config.json", {}), before)  # preview saves nothing
            settings.save({"params.ua_kw_per_k": 0.31, "optimiser.min_gain_points": 1.5})
            self.assertEqual(data.load_params()["ua_kw_per_k"], 0.31)  # pinned over the fitted value
            self.assertEqual(data.load_config()["optimiser"]["min_gain_points"], 1.5)
            v, d, src = settings.current("params.ua_kw_per_k")
            self.assertEqual(src, "pinned")
            settings.save({}, ["params.ua_kw_per_k", "optimiser.min_gain_points"])
            self.assertNotEqual(data.load_params()["ua_kw_per_k"], 0.31)
            self.assertTrue(data.load_json("settings_log.json", []))
        finally:
            data.save_json("config.json", before)

    def test_focus_slider_scales_comfort(self):
        from heatplanner import model
        ctx, fixed, params, _, fo = planner.sim_context(self.cfg, self.plan)
        cold = [16.0] * 7
        pens = []
        for f in range(5):
            c = dict(self.cfg, comfort=dict(self.cfg["comfort"], focus=f))
            pens.append(model.evaluate(c, params, ctx, fixed, cold, offsets=[0] * 7 if fo else None, fixed_off=fo)["penalty"])
        self.assertTrue(all(a < b for a, b in zip(pens, pens[1:])), pens)       # more comfort focus = being cold costs more
        from heatplanner import settings
        self.assertEqual(settings.parse("comfort.focus", 4), 4)
        with self.assertRaises(ValueError):
            settings.parse("comfort.focus", 7)

    def test_ai_routine_base_evaluate_set_apply(self):
        import datetime as dt
        from heatplanner import ai
        today, tomorrow = ai.allowed_dates()
        ha = self.fake()
        for d in (today, tomorrow):
            try:
                b = ai.base(self.cfg, self.plan, d)
            except ValueError:
                continue                                                  # e.g. no plan covers that day in this demo
            self.assertIn(b["name"], ("Optimised", "Today's plan"))
            vals = list(b["values"]); offs = b["offsets"]
            vals[6] = min(self.cfg["comfort"]["max_setpoint_c"], vals[6] + 1.0)   # 22-24 never ends early
            ev = ai.evaluate(self.cfg, self.plan, d, vals, offs)
            self.assertIn("score", ev["summary"]); self.assertIn("vs_base", ev)
            with self.assertRaises(ValueError):                            # reason required
                ai.set_routine(ha, self.cfg, self.plan, d, vals, offs, "")
            far = list(b["values"]); far[6] = b["values"][6] + 4 if b["values"][6] <= 18 else b["values"][6] - 4
            with self.assertRaises(ValueError):                            # too far from Optimised
                ai.set_routine(ha, self.cfg, self.plan, d, far, offs, "Testing a big difference from optimised")
            res = ai.set_routine(ha, self.cfg, self.plan, d, vals, offs, "Colder evening forecast than the model assumed.", apply=True)
            self.assertTrue(res["routine"]["applied"])
            self.assertEqual(ha.helper[planner.DAYS[dt.date.fromisoformat(d).weekday()]][-1]["data"]["temperature"], vals[6])
            view = self.plan if d == self.plan["for_date"] else planner.day_view(self.cfg, self.plan, d)
            view = ai.inject(self.cfg, self.plan, json_copy(view), d)
            self.assertIn("AI routine", view["strategies"])
            ai.clear(d)
            self.plan = json_copy(self.plan)
            data.save_json("plan_latest.json", self.plan)
        with self.assertRaises(ValueError):                                # only today or tomorrow
            ai.base(self.cfg, self.plan, (dt.date.fromisoformat(tomorrow) + dt.timedelta(days=2)).isoformat())

    def test_steady_low_flow_physics(self):
        from heatplanner import model
        p = model.DEFAULT_PARAMS
        self.assertGreater(model.load_factor(p, 0.3), model.load_factor(p, 0.95))      # gentle running is more efficient
        self.assertAlmostEqual(model.load_factor(p, p["cop_load_ref"]), 1.0)          # measured COP applies at its load
        st = self.plan["strategies"]
        self.assertIn("Steady low-flow", st)
        self.assertEqual(min(st["Steady low-flow"]["offsets"]), self.plan["lwt_offset"]["min"])
        # the owner's finding: steady low-flow should beat the setback routine on electricity and comfort
        self.assertLess(st["Steady low-flow"]["grid_cost"], st["Current routine"]["grid_cost"])
        self.assertLess(st["Steady low-flow"]["hours_below"], st["Current routine"]["hours_below"])
        # and the optimiser should do at least as well as steady low-flow
        self.assertLessEqual(st["Optimised"]["total"], st["Steady low-flow"]["total"] + 1e-6)

    def test_cosy_rises_only(self):
        from heatplanner import model
        cfg = model.DEFAULT_CONFIG
        ok = model.rise_blocks(cfg)          # blocks 04-07, 13-16, 22-24 overlap Cosy
        self.assertEqual(ok, [False, True, False, True, False, False, True])
        self.assertEqual(model.enforce_cosy_rises(cfg, [20, 20, 21, 20, 21, 20, 19], 18), [18, 20, 20, 20, 20, 20, 19])
        # preheat moves a warm-up into the latest earlier Cosy block instead of losing it
        self.assertEqual(model.enforce_cosy_rises(cfg, [18, 19.5, 20, 20, 20, 20, 19.5], 18, preheat=True), [18, 20, 20, 20, 20, 20, 19.5])
        off = dict(cfg, optimiser=dict(cfg["optimiser"], cosy_rises_only=False))
        self.assertEqual(model.enforce_cosy_rises(off, [20, 20, 21], 18), [20, 20, 21])
        # every generated plan obeys it (your routine is the baseline and is left alone)
        prev = self.plan["sim"]["fixed"][-1][2]
        for name, r in self.plan["strategies"].items():
            if name in ("Current routine", "Your edit", "AI routine"):
                continue
            v = r["values"]
            for i in range(len(v)):
                if not ok[i]:
                    self.assertLessEqual(v[i], v[i - 1] if i else prev, "%s raises block %d outside Cosy" % (name, i))
        # Hermes's AI routine is held to the same rule
        from heatplanner import ai
        b = ai.base(self.cfg, self.plan, self.plan["for_date"])
        if not b["ended_blocks"]:
            vals = list(b["values"])
            vals[2] = vals[1] + 0.5            # 07:00 block above 04:00 block
            with self.assertRaises(ValueError):
                ai.set_routine(None, self.cfg, self.plan, self.plan["for_date"], vals, b["offsets"], reason="testing the cosy rule here")

    def test_min_setpoint_is_a_hard_floor(self):
        """Issue 2026-11-30: min_setpoint_c 19 still produced 18.0 blocks (routine start values and the Cosy-rule
        clip carried 18.0 through). Every generated plan must stay >= min_setpoint_c, rule on or off."""
        import copy
        from heatplanner import model, planner
        base = copy.deepcopy(self.cfg)
        base["comfort"] = dict(base["comfort"], min_setpoint_c=19.0, focus=1)
        ctx, _, params, _, fixed_off = planner.sim_context(base, self.plan)
        fixed = [(a, b, 18.0) for a, b in base["blocks"]]     # in force tonight: 18.0, below the new minimum
        routine = [18.0, 20.0, 18.0, 20.5, 19.0, 19.0, 18.0]
        offs = [0] * len(base["blocks"])
        fo = model.blocks_from_values(base, offs)
        for rule in (True, False):
            cfg = dict(base, optimiser=dict(base["optimiser"], cosy_rises_only=rule))
            strat = planner.strategies(cfg, ctx, routine, prev=18.0)
            for k, v in strat.items():
                if k != "Current routine":
                    self.assertGreaterEqual(min(v), 19.0, "%s (rule %s): %s" % (k, rule, v))
            vals, o, _ = model.optimise(cfg, params, ctx, fixed, list(strat.values()), offsets=offs, fixed_off=fo,
                                        tune_offsets=True, offset_cands=model.offset_candidates(cfg), passes=2, offset_starts=1)
            self.assertGreaterEqual(min(vals), 19.0, "Optimised (rule %s): %s" % (rule, vals))
        self.assertEqual(model.clamp_setpoints(base, [17, 18.2, 19.3, 25]), [19.0, 19.0, 19.5, base["comfort"]["max_setpoint_c"]])

    def test_house_and_heating_cost_split(self):
        for r in self.plan["strategies"].values():
            self.assertAlmostEqual(r["house_cost"] + r["heating_cost"], r["grid_cost"], places=6)
            self.assertGreater(r["house_cost"], 0)

    def test_chat_channel(self):
        from heatplanner import agent
        m1 = agent.chat_add("you", "Can you warm the snug for 7pm?")
        agent.chat_add("hermes", "Will do.")
        self.assertEqual([m["from"] for m in agent.chat_since(m1["id"] - 1)], ["you", "hermes"])
        self.assertEqual(len(agent.chat_since(0, "you")), len([m for m in agent.chat_load()["messages"] if m["from"] == "you"]))
        agent.mark_read(m1["id"])
        self.assertEqual(agent.status_cursor(), m1["id"])

    def test_comfort_hours_and_grid_meter(self):
        for r in self.plan["strategies"].values():
            self.assertIn("hours_below", r)
        self.assertIn("current_grid_cost", self.plan["outlook"][0])
        import datetime as dt
        g0 = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
        grid = [g0 + dt.timedelta(minutes=30 * i) for i in range(4)]
        ser = [(g0 + dt.timedelta(minutes=10 * i), 100 + 0.1 * i) for i in range(13)]
        inc = data._dense_increments(ser, grid)
        self.assertAlmostEqual(sum(inc.values()), 1.2, places=6)
        self.assertAlmostEqual(inc[grid[0]], 0.3, places=6)


if __name__ == "__main__":
    unittest.main()
