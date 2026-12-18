"""Pruebas del módulo DP del widget (sin interfaz). Uso:  python tests/test_dp.py
Cada prueba es una regla que el cálculo debe cumplir siempre; si una falla, dice cuál y por qué."""
import copy
import importlib.util
import json
import math
import os
import random
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location("wmq", os.path.join(ROOT, "widget_marino_qt.py"))
W = importlib.util.module_from_spec(spec)
sys.modules["wmq"] = W
spec.loader.exec_module(W)

PSV = json.load(open(os.path.join(ROOT, "examples", "dp_example_psv.json"), encoding="utf-8"))
SYM = {"type": "supply", "loa": 80, "beam": 18, "draft": 6, "thrusters": [
    {"name": "BT1", "kind": "tunnel", "x": 33, "y": 0, "power_kw": 900, "group": "A"},
    {"name": "BT2", "kind": "tunnel", "x": 31, "y": 0, "power_kw": 900, "group": "B"},
    {"name": "PS", "kind": "main", "x": -36, "y": -5, "power_kw": 2400, "rudder": True, "group": "A"},
    {"name": "SB", "kind": "main", "x": -36, "y": 5, "power_kw": 2400, "rudder": True, "group": "B"},
    {"name": "AZ", "kind": "azimuth", "x": -30, "y": 0, "power_kw": 700, "group": "A"}]}
NAN, INF = float("nan"), float("inf")
T0 = 1_800_000_000
RESULTS = []


def test(fn):
    RESULTS.append(fn)
    return fn


def rand_env(rng):
    return {"wind": (rng.uniform(0, 50), rng.uniform(0, 360)), "current": (rng.uniform(0, 2), rng.uniform(0, 360)),
            "waves": [(rng.uniform(0, 4), rng.uniform(5, 14), rng.uniform(0, 360))]}


# ----------------------------------------------------------------------------------------------- física
@test
def force_signs():
    g = W.dp_vessel_geometry(SYM)
    for nm, f in (("wind", lambda d: W.dp_wind_force(g, 15, d)), ("current", lambda d: W.dp_current_force(g, 1, d)),
                  ("waves", lambda d: W.dp_wave_drift(g, 3, 9, d))):
        assert f(0)[0] < 0, f"{nm} from the bow must push aft"
        assert f(90)[1] < 0, f"{nm} from starboard must push to port"
        assert f(45)[2] < 0, f"{nm} from the starboard bow must turn the bow to port"


@test
def dynamic_factor():
    g = W.dp_vessel_geometry(SYM)
    env = {"wind": (30, 40), "current": (1, 70), "waves": [(2, 8, 20)]}
    a, b = W.dp_env_load(g, env), W.dp_env_load(g, env, dyn=1.0)
    assert all(abs(x - 1.25 * y) < 1e-6 * max(1, abs(y)) for x, y in zip(a, b)), "loads must be × 1.25 (DNV L1)"


@test
def linear_in_load():
    g = W.dp_vessel_geometry(SYM)
    L = W.dp_env_load(g, {"wind": (30, 40), "current": (1, 40), "waves": []})
    s1 = W.dp_max_scale(SYM["thrusters"], L)[0]
    s2 = W.dp_max_scale(SYM["thrusters"], tuple(2 * x for x in L))[0]
    assert abs(s1 / s2 - 2) < 1e-6, "twice the load must give twice the use"


@test
def more_thrust_never_worse():
    rng = random.Random(3)
    for _ in range(150):
        env = rand_env(rng)
        u1 = W.dp_utilization(SYM, env, "wcf")[0]
        v2 = copy.deepcopy(SYM)
        v2["thrusters"][rng.randrange(5)]["power_kw"] *= 1.3
        u2 = W.dp_utilization(v2, env, "wcf")[0]
        if u1 > 1e6 and u2 > 1e6:
            continue                                     # (no aguanta en ninguno de los dos)
        assert u2 <= u1 + 1e-6, f"more thrust made it worse: {u1} → {u2} with {env}"


@test
def symmetric_vessel_symmetric_envelope():
    lim = dict(W.dp_limits(SYM, W.dp_std_env(), "intact", step=15, iters=11))
    worst = max(abs(lim[d] - lim[(360 - d) % 360]) for d in lim)
    assert worst <= 0.5, f"a symmetric vessel must hold the same from port and starboard (diff {worst} kn)"


@test
def envelope_is_100_percent():
    for case in ("intact", "wcf"):
        for d, x in W.dp_limits(PSV, W.dp_std_env(), case, step=30, iters=11):
            if 0 < x < 120:
                u = W.dp_utilization(PSV, W.dp_std_env()(d, x), case)[0]
                assert abs(u - 100) < 3, f"at the limit ({case}, {d}°, {x} kn) the use must be ~100 % (is {u:.1f})"


@test
def limit_band_first_loss_and_lower_edge():
    orig = W.dp_holds
    try:
        W.dp_holds = lambda v, e, c: 2.2 <= e["wind"][0] <= 12.4 or 90 <= e["wind"][0] <= 91
        (d, lo, hi), = W.dp_limits_band({}, lambda d, x: {"wind": (x, d)}, step=360)
        assert abs(lo - 2.2) < 0.1 and abs(hi - 12.4) < 0.1, f"band must be 2.2–12.4 (is {lo}–{hi})"
        W.dp_holds = lambda v, e, c: e["wind"][0] <= 47.3
        (d, lo, hi), = W.dp_limits_band({}, lambda d, x: {"wind": (x, d)}, step=360)
        assert lo == 0 and abs(hi - 47.3) < 0.1
    finally:
        W.dp_holds = orig


# --------------------------------------------------------------------------------------- propulsores
@test
def thruster_loss_power_nogo():
    load = (0.0, 100.0, 0.0)
    base = W.dp_max_scale(PSV["thrusters"], load)[0]
    t2 = copy.deepcopy(PSV["thrusters"])
    for t in t2:
        t["loss_pct"] = 20
    assert abs(W.dp_max_scale(t2, load)[0] / base - 0.8) < 1e-3, "20 % loss must give 80 % of the capacity"
    P = sum(W.dp_thruster_power(t) for t in PSV["thrusters"])
    r = W.dp_max_scale(PSV["thrusters"], load, frozenset(), P / 2)[0] / base
    assert abs(r - 0.5 ** (2 / 3)) < 1e-3, "half the power must give (1/2)^(2/3) of the thrust"
    one = [{"name": "a", "kind": "azimuth", "thrust_kn": 100, "x": 0, "y": 0, "forbidden": [[60, 120]]}]
    for ang, ok in ((59, True), (61, False), (90, False), (180, True)):
        L = (-math.cos(math.radians(ang)), -math.sin(math.radians(ang)), 0)
        assert (W.dp_max_scale(one, L)[0] > 1) == ok, f"no-go 60–120: pushing to {ang}° must be {'possible' if ok else 'impossible'}"
    t3 = copy.deepcopy(PSV)
    for t in t3["thrusters"]:
        if t["kind"] == "azimuth":
            t["forbidden"] = [[80, 100], [260, 280]]
    a = dict(W.dp_limits(PSV, W.dp_std_env(), "intact", step=30, iters=9))
    b = dict(W.dp_limits(t3, W.dp_std_env(), "intact", step=30, iters=9))
    assert all(b[d] <= a[d] + 0.3 for d in a), "a no-go zone can never give more capacity"


@test
def scenarios_and_ungrouped():
    sc, inc = W.dp_scenarios(PSV, "wcf")
    assert not inc and sorted(map(str, sc)) == sorted(map(str, [frozenset(["PS"]), frozenset(["SB"])]))
    v = copy.deepcopy(PSV)
    v["thrusters"][5]["group"] = None
    sc, inc = W.dp_scenarios(v, "wcf")
    assert inc and len(sc) == 3, "an ungrouped thruster is lost on its own and makes the result incomplete"
    env = {"wind": (20, 60), "current": (0.5, 90), "waves": [(1.5, 7, 60)]}
    vs = copy.deepcopy(v)
    del vs["thrusters"][5]
    u_single = max(W.dp_utilization(v, env, "wcf")[0], 0)
    assert u_single >= W.dp_utilization(vs, env, "intact")[0] - 1e-6
    v0 = copy.deepcopy(PSV)
    for t in v0["thrusters"]:
        t.pop("group", None)
    sc, inc = W.dp_scenarios(v0, "wcf")
    assert inc and len(sc) == len(v0["thrusters"])


# ------------------------------------------------------------------------------------- niveles y textos
@test
def levels():
    assert W.dp_thresholds({"warn": 150, "alarm": 200})[2] is False, "thresholds above 100 % are not valid"
    for u in (97, 100, 110, INF):
        assert W.dp_raw_level(u, 90, 95) == "alarm"
    for u in (NAN, -1, None):
        assert W.dp_raw_level(u, 50, 80) == "none", "not computable must never be green or red"
    assert W.dp_raw_level(49.9, 50, 80) == "ok" and W.dp_raw_level(50, 50, 80) == "warn"


@test
def pct_text():
    assert W.dp_pct_text(49.6, True) == "~45 %", "estimated: down to steps of 5"
    assert W.dp_pct_text(49.6, False) == "50 %"
    assert W.dp_pct_text(NAN, True) == "—" and W.dp_pct_text(5000, True) == "> 999 %"


# ------------------------------------------------------------------------------------------- datos
@test
def plot_check():
    full = [[a, 40] for a in range(0, 360, 15)]
    assert W.dp_plot_check(full) is None
    assert W.dp_plot_check([[a, 40] for a in range(0, 360, 45)]) is None
    assert W.dp_plot_check([[0, 40]])
    assert W.dp_plot_check([[a, 40] for a in range(30, 331, 30)]), "gap across 360° must be found"
    assert W.dp_plot_check(full[:-1] + [[345, NAN]]) and W.dp_plot_check(full[:-1] + [[345, 0]])
    assert W.dp_plot_check(full + [[360, 40]]), "0° and 360° are the same direction"
    assert math.isnan(W.dp_plot_utilization([[0, 40]], 10, 0))


def d_of(wind=10.0, hs=1.0, tp=8.0, rows=None):
    r = (lambda t: [t, hs, 90, tp, None, None, None, None, None, None]) if rows is None else rows
    return {"wind_series": [(T0, wind, 90), (T0 + 3600, wind, 90)], "wave_series": [r(T0), r(T0 + 3600)]}


@test
def forecast_values():
    for lab, d, inv in (("wind −5", d_of(wind=-5), ["wind"]), ("wind NaN", d_of(wind=NAN), ["wind"]),
                        ("wave −0.3", d_of(hs=-0.3), ["waves"]), ("wave NaN", d_of(hs=NAN), ["waves"]),
                        ("calm", d_of(hs=0.0, tp=None), []), ("ok", d_of(), [])):
        env, _ = W.dp_env_at(d, T0, 0)
        assert env["_invalid"] == inv, f"{lab}: invalid {env['_invalid']} (should be {inv})"
    env, _ = W.dp_env_at(d_of(hs=0.0, tp=None), T0, 0)
    assert "waves" not in env["_missing"], "a valid height ~0 is calm, not missing"
    env, _ = W.dp_env_at(d_of(rows=lambda t: [t] + [None] * 9), T0, 0)
    assert "waves" in env["_missing"], "an unknown height is missing, not calm"
    env, _ = W.dp_env_at(d_of(rows=lambda t: [t, 2.5, 180, 12, None, None, 2.0, 180, 13, None]), T0, 0)
    assert env.get("_derived") and abs(env["waves"][1][0] - 1.5) < 1e-6, "missing wind sea from total: √(2.5²−2²)"


@test
def vessel_values():
    for mod, bad in ((lambda t: t.update(power_kw=-500), True), (lambda t: t.update(thrust_kn=NAN), True),
                     (lambda t: t.update(x=INF), True), (lambda t: None, False)):
        v = copy.deepcopy(PSV)
        mod(v["thrusters"][0])
        assert bool(W.dp_vessel_check(v)) == bad


@test
def envelope_at_todays_wind_is_today():
    rng = random.Random(1)
    for _ in range(150):
        w = (rng.uniform(0, 40), rng.uniform(0, 360))
        env = {"wind": w, "current": (rng.uniform(0, 2), rng.uniform(0, 360))}
        kind = rng.choice(["parts", "total", "calm"])
        if kind == "parts":
            sw = (rng.uniform(.1, 3), rng.uniform(8, 15), rng.uniform(0, 360))
            ws = (rng.uniform(.1, 3), rng.uniform(3, 8), rng.uniform(0, 360))
            env.update(waves=[sw, ws], windsea=ws)
        elif kind == "total":
            tot = (rng.uniform(.1, 4), rng.uniform(4, 15), rng.uniform(0, 360))
            env.update(waves=[tot], windsea=tot, _total_only=True)
        else:
            env["waves"] = [(rng.uniform(.1, 3), rng.uniform(8, 15), rng.uniform(0, 360))]
        u1 = W.dp_utilization(PSV, env, "intact")[0]
        u2 = W.dp_utilization(PSV, W.dp_grow_env(env)(w[1], w[0]), "intact")[0]
        assert abs(u1 - u2) <= 1e-6 * max(1, u1), f"{kind}: envelope at today's wind must use today's sea"
    env = {"wind": (10, 0), "current": None, "waves": [(2.0, 14.0, 0)]}
    env.update(windsea=env["waves"][0], _total_only=True)
    f = W.dp_grow_env(env)
    assert [(round(h, 2), tp) for h, tp, _ in f(0, 2)["waves"]] == [(2.0, 14.0)], "a total wave never shrinks"


@test
def plot_tables_from_text():
    rows = "Limiting wind speed (knots)\r\nWind dir (deg) All thrusters Worst failure\r\n" + "\r\n".join(
        f" {a} {60 + 10 * math.cos(math.radians(a)):.1f} {40 + 5 * math.cos(math.radians(a)):.1f}" for a in range(0, 360, 10))
    tabs = W.dp_plot_tables(rows)
    assert len(tabs) == 2 and len(tabs[0][1]) == 36, f"one row per direction: {[(n, len(p)) for n, p in tabs]}"
    head = "Dir " + " ".join(str(a) for a in range(0, 360, 30))
    tabs = W.dp_plot_tables(head + "\nIntact " + " ".join("50" for _ in range(12)) + "\nWCF " + " ".join("30" for _ in range(12)))
    assert [n for n, _ in tabs] == ["Intact", "WCF"] and len(tabs[0][1]) == 12, f"directions in a row: {tabs}"
    pts, interp = W.dp_resample15([(a, 50 + a / 10) for a in range(0, 360, 10)])
    assert interp and len(pts) == 24 and dict(pts)[15] == 51.5
    assert W.dp_plot_tables("Page 3 of 12\n2026 10 15") == []


@test
def best_heading_and_cause():
    d = {"wind_series": [(T0, 8.4, 8.0), (T0 + 3600, 8.4, 8.0)],
         "cur_series": [(T0, (2.91, 13.0), None), (T0 + 3600, (2.91, 13.0), None)],
         "wave_series": [[T0, 0.3, 200, 10.5, 0.1, 8, 0.3, 202, 10.5, 2.0]] * 1 + [[T0 + 3600, 0.3, 200, 10.5, 0.1, 8, 0.3, 202, 10.5, 2.0]]}
    c = {"on": True, "vessel": PSV, "mode": "model", "case": "intact"}
    scan = W._dp_headings_calc(c, d, T0)
    assert len(scan) == 72
    h, u = W.dp_best_heading(scan, 284)
    assert 180 <= h <= 210 and u < 20, f"bow into a 2.9 kn current from SSW must be best ({h}°, {u:.0f} %)"
    env, _ = W.dp_env_at(d, T0, 284)
    assert W.dp_cause(PSV, env).startswith("current 2.9 kn on port beam"), W.dp_cause(PSV, env)
    assert W.dp_side(0) == "ahead" and W.dp_side(90) == "on stbd beam" and W.dp_side(315) == "on port bow"
    assert W.dp_best_heading([(0, 50), (10, 49), (180, 49.5)], 170)[0] == 180, "near-ties: the one closest to now"


def main():
    t0, bad = time.time(), 0
    for fn in RESULTS:
        try:
            fn()
            print(f"OK    {fn.__name__}")
        except AssertionError as e:
            bad += 1
            print(f"FAIL  {fn.__name__}: {e}")
    print(f"\n{len(RESULTS) - bad}/{len(RESULTS)} OK in {time.time() - t0:.1f} s")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
