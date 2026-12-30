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
# El script a probar: el del repositorio, o el que se pase (python test_dp.py Metocean_widget_V1.9.py)
SCRIPT = next((a for a in sys.argv[1:] if a.endswith(".py")), os.path.join(ROOT, "widget_marino_qt.py"))
spec = importlib.util.spec_from_file_location("wmq", SCRIPT)
W = importlib.util.module_from_spec(spec)
sys.modules["wmq"] = W
spec.loader.exec_module(W)

_psv = next(p_ for p_ in (os.path.join(ROOT, "examples", "dp_example_psv.json"), os.path.join(HERE, "dp_example_psv.json"))
            if os.path.exists(p_))
PSV = json.load(open(_psv, encoding="utf-8"))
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
                u = W.dp_utilization(PSV, W.dp_std_env()(d, x), case)[0]       # (el límite se redondea hacia
                u2 = W.dp_utilization(PSV, W.dp_std_env()(d, x + 0.15), case)[0]   #  dentro: aguanta en él, y
                assert u < 100 <= u2 + 1, f"at the limit ({case}, {d}°, {x} kn) the use must be just under 100 % " \
                    f"(is {u:.1f}; +0.15 kn: {u2:.1f})"                                #  0.1 kn más ya no)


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


# ------------------------------------------------------------------------------- auditoría V1.6 (una por punto)
class _St:
    def __init__(self, dp):
        self.cfg = {"dp": dp}


def _flat(t, wind=(20, 90), cur=(0.5, 0.0), wave=(1.0, 8.0, 90), n=3):
    """Datos sencillos, iguales a cada hora: viento (kn, de dónde), corriente (kn, hacia dónde), ola total."""
    hs, tp, dr = wave
    return {"wind_series": [(t + i * 3600, wind[0], wind[1], None) for i in range(n)],
            "cur_series": [(t + i * 3600, cur, None) for i in range(n)],
            "wave_series": [[t + i * 3600, hs, dr, tp, None, None, None, None, None, None] for i in range(n)]}


@test
def a21_dtn_waves_keep_wind_sea_period():
    F = {"rows": [{"t": T0 + i * 3600, "w10": [0, 10, 12], "w50": [0, 12, 14], "cur": [0, 0.5], "sea": [2.05, 0, 14, 3],
                   "ww": [2, 90, 5], "sw": [0.4, 0, 14]} for i in range(3)]}
    ser = W.dtn_series(F)
    assert len(ser["wave"][0]) == 10, "DTN wave rows must have the same 10 fields as the model's"
    d = {"wind_series": ser["wind"], "cur_series": ser["cur"], "wave_series": ser["wave"]}
    env, _ = W.dp_env_at(d, T0 + 1800, 0)
    assert (2.0, 5.0, 90.0) in [tuple(round(x, 3) for x in w) for w in env["waves"]], env["waves"]
    assert not env.get("_derived"), "nothing is missing: the wind sea must not be rebuilt from the total"


@test
def a22_dp_wind_does_not_depend_on_display_height():
    base = dict(_flat(T0), wind=(20, 90, None), now=T0 + 1800)
    base["wind_upper"] = {"z": 100, "time": [r[0] for r in base["wind_series"]], "speed": [30.0] * 3}
    got = []
    for z in (10, 50):
        d = W.apply_wind_height(copy.deepcopy(base), z)
        got.append(W.dp_env_at(d, T0 + 1800, 0)[0]["wind"][0])
    assert abs(got[0] - 20) < 1e-9 and abs(got[1] - 20) < 1e-9, f"DP wind must stay the 10 m one (is {got})"
    F = {"rows": [{"t": T0 + i * 3600, "w10": [90, 22, 30], "w50": [90, 29.5, 35], "cur": [0, 0.5],
                   "sea": [1, 90, 8, 1.8], "ww": [1, 90, 5], "sw": [0.2, 90, 12]} for i in range(3)]}
    d = W.dtn_overlay(dict(_flat(T0), now=T0 + 1800, wind=(20, 90, None)), F, "dtn", z=50)
    assert abs(W.dp_env_at(d, T0 + 1800, 0)[0]["wind"][0] - 22) < 1e-9, "DTN at 50 m: DP uses DTN's own 10 m wind"


@test
def a23_power_after_losing_a_group():
    v = {"type": "supply", "loa": 60, "beam": 14, "draft": 5, "power_kw_max": 1000, "thrusters": [
        {"name": "A1", "kind": "azimuth", "x": -25, "y": 0, "power_kw": 500, "thrust_kn": 75, "group": "A"},
        {"name": "A2", "kind": "azimuth", "x": 25, "y": 0, "power_kw": 500, "thrust_kn": 75, "group": "A"},
        {"name": "B1", "kind": "azimuth", "x": -22, "y": 0, "power_kw": 500, "thrust_kn": 75, "group": "B"},
        {"name": "B2", "kind": "azimuth", "x": 22, "y": 0, "power_kw": 500, "thrust_kn": 75, "group": "B"}]}
    env = {"wind": (25, 90), "waves": []}
    u_auto = W.dp_utilization(v, env, "wcf")[0]
    u_500 = W.dp_utilization(dict(v, power_kw_wcf=500), env, "wcf")[0]
    u_1000 = W.dp_utilization(dict(v, power_kw_wcf={"A": 1000, "B": 1000}), env, "wcf")[0]
    assert math.isfinite(u_500) and abs(u_auto - u_500) < 1e-6, \
        f"empty: generation split equally (two groups: half) ({u_auto}, {u_500})"
    assert u_500 > u_1000 * 1.3, f"less power after the failure must mean more use ({u_500:.1f} vs {u_1000:.1f})"
    assert W.dp_power_assumed(v, "wcf") and not W.dp_power_assumed(dict(v, power_kw_wcf=500), "wcf")
    assert W.dp_parse_pwcf("PS=4000, SB=3500") == {"PS": 4000.0, "SB": 3500.0} and W.dp_parse_pwcf("900") == 900.0


@test
def a24_rose_keeps_every_plot_point():
    plot = [[a, 40.0] for a in range(0, 360, 15)]
    plot[1] = [15, 10.0]
    st = _St({"on": True, "mode": "plot", "case": "wcf", "plot": {"wcf": plot}})
    sd = W.dp_state(st, _flat(T0, wind=(15, 15)), T0 + 1800, 0.0)
    assert sd["u"] > 200 and abs(sd["lim"] - 10) < 1e-9, f"limit at 15° is 10 kn (pill {sd['u']:.0f} %, {sd['lim']})"
    assert (15.0, 10.0) in [(round(a, 3), round(x, 3)) for a, x in sd["env"]], "the 10 kn notch must be drawn"


@test
def a25_envelope_never_invents_a_zone():
    eo = W.dp_grow_env({"wind": (0, 0), "current": (4, 90), "waves": []})
    b = W.dp_limits_band(SYM, eo, "intact", step=15, iters=11, refine=True)
    ch = 0
    for (d0, _, h0), (d1, _, h1) in zip(b, b[1:] + b[:1]):
        if (h0 > 0) != (h1 > 0):
            ch += 1
            assert (d1 - d0) % 360 <= W.DP_REFINE_DEG + 1e-6, f"holds/does not hold must be found to ~1° ({d0}→{d1})"
            assert W.dp_band_at(b, (d0 + (d1 - d0) % 360 / 2) % 360) == (0.0, 0.0), "no band between them"
    assert ch >= 2, "this case has directions that never hold"
    draw = W.dp_env_draw(b, 0, 2)
    for (a0, v0), (a1, v1) in zip(draw, draw[1:]):
        if v0 == 0 and v1 > 0:
            assert a0 == a1, "next to a direction that never holds, the curve must step, not ramp"


@test
def a31_common_timeline_every_15_min():
    d = _flat(T0)
    d["wave_series"].insert(1, [T0 + 1234, 3.0, 90, 8.0, None, None, None, None, None, None])
    tt = W.dp_series_times(d)
    assert T0 + 1234 in tt and T0 + 900 in tt and T0 + 2700 in tt, "wave times and every 15 min must be there"


@test
def a32_hours_without_wind_stay_a_gap():
    d = _flat(T0, n=6)
    for i in (2, 3, 4):
        d["wind_series"][i] = (T0 + i * 3600, None, None, None)
    c = {"on": True, "mode": "plot", "case": "wcf", "plot": {"wcf": [[a, 40.0] for a in range(0, 360, 15)]}}
    ser = W._dp_series_calc(c, d, 0.0, [T0 + i * 3600 for i in range(6)])
    assert [r[0] for r in ser if r[2] is None] == [T0 + i * 3600 for i in (2, 3, 4)], ser
    for i in (2, 3, 4):                                           # (sin velocidad pero con dirección: igual)
        d["wind_series"][i] = (T0 + i * 3600, None, 90, None)
    ser = W._dp_series_calc(c, d, 0.0, [T0 + i * 3600 + 1800 for i in range(5)])
    assert [r[0] for r in ser if r[2] is None] == [T0 + i * 3600 + 1800 for i in (1, 2, 3, 4)], ser


@test
def a33_recommended_heading_must_hold():
    scan = [(0, 140.0), (10, 100.5), (20, 99.2)] + [(h, 300.0) for h in range(30, 360, 10)]
    assert W.dp_best_heading(scan, 0) == (20, 99.2), "a heading that holds beats one that turns less"
    assert W.dp_best_heading([(0, 81.0), (10, 79.5), (20, 79.0)], 0, 50, 80)[0] == 10, "never a worse colour"


@test
def a41_a42_astern_zero_and_single_direction():
    assert W.dp_thruster_limits({"kind": "main", "thrust_kn": 100, "reverse_kn": 0})[2] == 0.0
    th = {"kind": "azimuth", "thrust_kn": 100, "x": 0, "y": 0, "forbidden": [[1, 359]]}
    pcs = W.dp_az_pieces(th)
    cap = lambda dn: max(W._dp_max_extra([th], (0, 0, 0), dn, frozenset(), {}, {id(th): p})[0] for p in pcs)  # noqa
    assert abs(cap((-1, 0, 0)) - 100) < 1e-6 and cap((1, 0, 0)) <= 1e-9 and cap((0, 1, 0)) <= 1e-9


@test
def a51_total_and_parts_must_agree():
    d = _flat(T0, wave=(4.0, 10.0, 0))
    for r in d["wave_series"]:
        r[4:10] = [0.2, 90, 0.2, 180, 12.0, 5.0]
    env, _ = W.dp_env_at(d, T0 + 1800, 0)
    assert env.get("_wave_mismatch") and abs(math.hypot(*[w[0] for w in env["waves"]]) - 4.0) < 1e-6, env
    st = _St({"on": True, "vessel": SYM, "mode": "model", "case": "intact"})
    W._DP_POOL["off"] = True
    sd = W.dp_state(st, d, T0 + 1800, 0.0)
    assert sd["level"] != "ok" and sd.get("wave_mismatch"), "uncertain waves: never green"


@test
def a52_a53_today_period_and_inward_rounding():
    ws = (0.3, 1.5, 0.0)
    e = W.dp_grow_env({"wind": (10, 0), "windsea": ws, "waves": [ws]})(0, 10)
    assert (0.3, 1.5, 0.0) in [tuple(round(x, 6) for x in w) for w in e["waves"]], e["waves"]
    orig = W.dp_holds
    try:
        W.dp_holds = lambda v, e, c: 3.04 <= e["wind"][0] <= 9.09
        (d, lo, hi), = W.dp_limits_band({}, lambda d, x: {"wind": (x, d)}, step=360)
        assert lo == 3.1 and hi == 9.0, f"rounded inwards (3.1–9.0), is {lo}–{hi}"
    finally:
        W.dp_holds = orig


@test
def a71_a73_band_resumes_and_errors_are_not_results():
    W._DP_POOL["off"] = True
    c = {"on": True, "mode": "plot", "case": "wcf", "plot": {"wcf": [[a, 40.0] for a in range(0, 360, 15)]}}
    st, d = _St(c), _flat(time.time() - 3600, n=4)
    key = (id(d), 0, W.dp_ckey(c, levels=False))
    W._DP_SER["cache"][key] = [(d["wind_series"][0][0], 10.0, False)]
    W._DP_SER["partial"].add(key)
    W._DP_SER["want"] = None
    assert W.dp_series(st, d, 0.0) is not None and W._DP_SER["want"] is not None, "partial: must be resumed"
    for _ in range(100):
        if key not in W._DP_SER["partial"]:
            break
        time.sleep(0.05)
    assert len(W.dp_series(st, d, 0.0)) == len(W.dp_series_times(d, c, 0.0)), "the whole band once resumed"
    orig = W.dp_call
    try:
        def boom(*a, **k):
            raise RuntimeError("test")
        W.dp_call = boom
        k2 = ("t", 1)
        assert W.dp_env_async(k2, SYM, {"wind": (10, 0)}, "intact")[1] is False
        for _ in range(600):                                      # (puede haber otra envolvente en marcha)
            if k2 in W._DP_ENV:
                break
            time.sleep(0.05)
        assert W.dp_env_async(k2, SYM, {"wind": (10, 0)}, "intact") == ("error", True), "an error is its own state"
    finally:
        W.dp_call = orig


@test
def a74_vessel_values_from_files():
    v = copy.deepcopy(SYM)
    v["thrusters"][0]["x"] = None
    v["thrusters"][1]["thrust_kn"] = "150"
    n = W.dp_vessel_norm(v)
    assert W.dp_vessel_check(n) is None and math.isfinite(W.dp_utilization(n, {"wind": (30, 90)}, "wcf")[0])
    bad = copy.deepcopy(SYM)
    bad["thrusters"][0]["group"] = ["A"]
    assert "group" in (W.dp_vessel_check(bad) or "")
    bad = copy.deepcopy(SYM)
    bad["thrusters"][2]["rudder_lift"] = NAN
    assert "rudder" in (W.dp_vessel_check(bad) or "")


@test
def a6_fit_factor_limited_and_checked():
    v = copy.deepcopy(SYM)
    for th in v["thrusters"]:
        th["thrust_kn"] = th["power_kw"] * 0.15
    plot = [[a, 70.0] for a in range(0, 360, 30)]                 # (imposible: pide mucho más empuje)
    f, err, det = W.dp_calibrate(v, plot, W.dp_std_env(), "intact")
    assert f <= 1.0 + 1e-9 and det["at_cap"] and det["documented"], (f, det)
    assert det["cases"]["intact"]["mean"] == err and "over" in det["cases"]["intact"]


# ------------------------------------------------------------------------------- auditoría V1.7 (una por punto)
def _plot_notch(at=15, lo=10.0, hi=40.0, step=15):
    pl = [[a, hi] for a in range(0, 360, step)]
    for p_ in pl:
        if p_[0] == at:
            p_[1] = lo
    return pl


@test
def b01_dtn_wind_direction_is_the_10_m_one():
    F = {"rows": [{"t": T0 + i * 3600, "w10": [0, 22, 30], "w50": [90, 29, 35], "cur": [0, 0.5],
                   "sea": [1, 0, 8, 1.8], "ww": [1, 0, 5], "sw": [0.2, 0, 12]} for i in range(3)]}
    c = {"on": True, "mode": "plot", "case": "intact", "plot": {"intact": [[a, 20.0 if a in (0, 345, 15) else 40.0]
                                                                         for a in range(0, 360, 15)]}}
    got = []
    for z in (10, 50):
        d = W.dtn_overlay(dict(_flat(T0), now=T0 + 1800, wind=(20, 90, None)), F, "dtn", z=z)
        sd = W.dp_state(_St(c), d, T0 + 1800, 0.0)
        got.append((round(sd["wind"][0], 3), round(sd["wind"][1], 3), round(sd["u"], 2)))
    assert got[0] == got[1] == (22.0, 0.0, 121.0), f"10 m and 50 m display must give the same DP: {got}"


@test
def b03_power_known_assumed_zero():
    v = {"type": "supply", "loa": 60, "beam": 14, "draft": 5, "power_kw_max": 2000, "thrusters": [
        {"name": "A1", "kind": "azimuth", "x": -25, "y": 0, "power_kw": 500, "thrust_kn": 75, "group": "A"},
        {"name": "A2", "kind": "azimuth", "x": 25, "y": 0, "power_kw": 500, "thrust_kn": 75, "group": "A"},
        {"name": "B1", "kind": "azimuth", "x": -22, "y": 0, "power_kw": 500, "thrust_kn": 75, "group": "B"},
        {"name": "B2", "kind": "azimuth", "x": 22, "y": 0, "power_kw": 500, "thrust_kn": 75, "group": "B"}]}
    st = _St({"on": True, "vessel": v, "mode": "model", "case": "wcf", "warn": 80, "alarm": 95})
    W._DP_POOL["off"] = True
    sd = W.dp_state(st, _flat(T0, wind=(8, 90)), T0 + 1800, 0.0)
    assert sd["power_assumed"] and sd["level"] != "ok", f"assumed power: never green ({sd['u']:.0f} %, {sd['level']})"
    ser = W._dp_series_calc(st.cfg["dp"], _flat(T0, wind=(8, 90)), 0.0, [T0 + 1800])
    assert ser[0][2], "the band / warnings must also see it as uncertain"
    st.cfg["dp"]["vessel"] = dict(v, power_kw_wcf=1000)
    sd2 = W.dp_state(st, _flat(T0, wind=(8, 90)), T0 + 1800, 0.0)
    assert not sd2["power_assumed"] and sd2["level"] == "ok", "written power: no longer assumed"
    assert W.dp_utilization(dict(v, power_kw_wcf=0), {"wind": (8, 90)}, "wcf")[0] == math.inf, "0 kW = no thrust"
    assert "more than" in (W.dp_vessel_check(dict(v, power_kw_wcf=3000)) or "")
    assert "no group" in (W.dp_vessel_check(dict(v, power_kw_wcf={"X": 500})) or "")
    assert W.dp_vessel_check(dict(v, power_kw_wcf={"A": 900, "B": 1000})) is None


@test
def b04_band_catches_peaks_between_samples():
    c = {"on": True, "mode": "plot", "case": "intact", "plot": {"intact": _plot_notch()}}
    for d1 in (20, 50):                                           # giro 10°→20° y 10°→50° en una hora
        d = _flat(T0, wind=(13, 10), n=2)
        d["wind_series"][1] = (T0 + 3600, 13, d1, None)
        ser = W._dp_series_calc(c, d, 0.0, W.dp_series_times(d, c, 0.0))
        mx = max(u for _, u, _ in ser)
        assert mx >= 168, f"turning 10°→{d1}° through the 15° minimum: the peak (169 %) must be seen, max {mx:.0f}"
    st = _St({"on": True, "vessel": SYM, "mode": "model", "case": "intact"})
    d = _flat(T0, wind=(10, 0), cur=(0.2, 0.0), wave=(0.5, 8.0, 0), n=2)
    d["wind_series"][1] = (T0 + 3 * 3600, 10, 0, None)
    d["wave_series"] = [d["wave_series"][0], [T0 + 5400, 6.0, 90, 9.0] + [None] * 6,
                        [T0 + 3 * 3600, 0.5, 0, 8.0] + [None] * 6]
    ser = W._dp_series_calc(st.cfg["dp"], d, 0.0, W.dp_series_times(d))
    u_pk = W.dp_utilization(SYM, W.dp_env_at(d, T0 + 5400, 0.0)[0], "intact")[0]
    assert max(u for _, u, _ in ser) >= u_pk - 1e-6 > 50, "a wave peak between two wind hours must be seen"


@test
def b05_nmea_heading_without_the_map():
    class Inst:
        def __init__(self, age):
            self.last = {"hdg": (123.0, time.time() - age)}
        _get = W.Instruments._get if hasattr(W, "Instruments") else None

    class App:
        pass
    a = App()
    a.st = _St({})
    a.st.cfg["map_hdg_mode"] = "auto"
    for age, want in ((1, 123.0), (W.INST_FRESH_S + 60, None)):
        a.inst = type("I", (), {"last": {"hdg": (123.0, time.time() - age)},
                                "_get": lambda self, k, now: (self.last[k][0] if k in self.last
                                                              and now - self.last[k][1] <= W.INST_FRESH_S else None)})()
        assert W.dp_heading(a) == want, f"NMEA {age} s old → {want} (map never opened)"
    a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=45)
    assert W.dp_heading(a) == 45.0


@test
def b06_envelope_between_holding_directions_is_checked():
    for ck in (1.5, 2.5):
        eo = W.dp_grow_env({"wind": (0, 0), "current": (ck, 90), "waves": [(1.0, 9.0, 60)], "windsea": (0.5, 5.0, 0)})
        b = W.dp_limits_band(SYM, eo, "intact", step=15, iters=11, refine=True)
        for (d0, l0, h0), (d1, l1, h1) in zip(b, b[1:] + b[:1]):
            span = (d1 - d0) % 360 or 360
            if h0 <= 0 or h1 <= 0 or span < 2 * W.DP_REFINE_DEG:
                continue
            for f_ in (0.25, 0.5, 0.75):
                dm, hi = (d0 + span * f_) % 360, h0 + (h1 - h0) * f_
                assert W.dp_holds(SYM, eo(dm, hi - W.DP_ENV_TOL_KN), "intact"), \
                    f"drawn limit {hi:.1f} kn at {dm:.1f}° must hold (within the 0.1 kn rounding)"


@test
def b07_waves_two_hypotheses():
    d = _flat(T0, wind=(20, 0), wave=(4.0, 8.0, 90))
    for r in d["wave_series"]:
        r[4:10] = [0.2, 0, 0.2, 0, 8.0, 8.0]
    env, _ = W.dp_env_at(d, T0 + 1800, 0)
    alt = dict(env, waves=[(4.0, 8.0, 90.0)], windsea=(4.0, 8.0, 90.0))
    u_alt = W.dp_utilization(SYM, alt, "intact")[0]
    assert abs(W.dp_utilization_env(SYM, env, "intact")[0] - max(u_alt, W.dp_utilization(SYM, env, "intact")[0])) < 1e-9
    assert u_alt > W.dp_utilization(SYM, env, "intact")[0], "here the total alone (beam) is the worse one"
    d = _flat(T0, wave=(2.0, 8.0, 90))
    for r in d["wave_series"]:
        r[6:9] = [3.0, 90, 12.0]                                  # (swell 3 m, total 2 m, sin mar de viento)
    env, _ = W.dp_env_at(d, T0 + 1800, 0)
    assert env.get("_wave_mismatch") and env.get("_alt"), "one part bigger than the total: they do not match"


@test
def b08_fit_never_raises_maker_thrust():
    v = copy.deepcopy(SYM)
    v["thrusters"][0]["thrust_kn"] = 100
    fv = W.dp_apply_fit(v, 1.5)
    assert fv["thrusters"][0]["efficiency"] == 1.0 and fv["thrusters"][1]["efficiency"] == 1.5
    assert W.dp_apply_fit(v, 0.8)["thrusters"][0]["efficiency"] == 0.8, "lowering is for every thruster"


@test
def b09_worst_failure_plot_cannot_beat_intact():
    pl = {"intact": [[a, 20.0] for a in range(0, 360, 15)], "wcf": [[a, 40.0] for a in range(0, 360, 15)]}
    assert "swapped" in (W.dp_plots_check(pl) or "")
    sd = W.dp_state(_St({"on": True, "mode": "plot", "case": "wcf", "plot": pl}), _flat(T0, wind=(22, 0)), T0, 0.0)
    assert sd["level"] == "none" and sd.get("plotbad"), "inconsistent plots: not calculated, grey"
    assert W.dp_plots_check({"intact": pl["wcf"], "wcf": pl["intact"]}) is None


@test
def b10_pill_never_reuses_an_old_result():
    c = {"on": True, "mode": "plot", "case": "intact", "warn": 99.9, "alarm": 100,
         "plot": {"intact": [[a, 30.0] for a in range(0, 360, 15)]}}
    d = _flat(T0, wind=(29.945, 0))
    d["wind_series"][1] = (T0 + 3600, 33.0, 0, None)
    u = [W.dp_state(_St(c), d, T0 + dt, 0.0)["u"] for dt in (0, 200)]
    assert u[0] < 100 < u[1], f"200 s later, with more wind, the pill must change ({u})"


@test
def b11_warnings_say_no_wind_and_no_heading():
    said = []
    orig = W.dp_notify
    try:
        W.dp_notify = lambda app, msg, col: said.append(msg)

        class App:
            pass
        a = App()
        a.st = _St({"on": True, "mode": "plot", "case": "intact", "notify": True,
                    "plot": {"intact": [[x, 30.0] for x in range(0, 360, 15)]}})
        a.st.data = dict(_flat(T0), wind_series=[])
        a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=10)
        W.dp_alert_check(a)
        a.st.cfg.update(map_hdg_mode="auto", map_hdg_manual=None)
        a.inst = None
        a.st.data = _flat(T0)
        W.dp_alert_check(a)
    finally:
        W.dp_notify = orig
    assert any("no wind forecast" in m for m in said) and any("no heading" in m for m in said), said


@test
def b12_profile_text_zones_and_nan_group():
    v = copy.deepcopy(SYM)
    v["thrusters"][4]["forbidden"] = [["80", "100"]]
    n = W.dp_vessel_norm(v)
    assert W.dp_vessel_check(n) is None and math.isfinite(W.dp_utilization(n, {"wind": (20, 90)}, "intact")[0])
    v["thrusters"][4]["forbidden"] = [["a", "b"]]
    assert "no-go" in (W.dp_vessel_check(W.dp_vessel_norm(v)) or "")
    v = copy.deepcopy(SYM)
    v["thrusters"][0]["group"] = NAN
    assert "group" in (W.dp_vessel_check(v) or "")


# ------------------------------------------------------------------------------- auditoría V1.8 (una por punto)
TWO_AZ = {"type": "supply", "loa": 80, "beam": 18, "draft": 5, "wind_centroid_x": 1, "thrusters": [
    {"name": "AZ1", "kind": "azimuth", "x": -25, "y": -4, "power_kw": 1000, "thrust_kn": 100, "group": "P"},
    {"name": "AZ2", "kind": "azimuth", "x": 25, "y": 4, "power_kw": 1000, "thrust_kn": 100, "group": "S"}]}


@test
def c01_unknown_wcf_power_is_never_green():
    v = {"type": "supply", "loa": 80, "beam": 18, "draft": 5, "wind_centroid_x": 0, "thrusters": [
        {"name": "P", "kind": "main", "x": -10, "y": 0, "power_kw": 1000, "thrust_kn": 150, "group": "P"},
        {"name": "S", "kind": "main", "x": -10, "y": 0, "power_kw": 1000, "thrust_kn": 150, "group": "S"}]}
    assert W.dp_power_status(v, "wcf") == "unknown" and W.dp_power_status(v, "intact") == "known"
    st = _St({"on": True, "vessel": v, "mode": "model", "case": "wcf", "warn": 80, "alarm": 95})
    W._DP_POOL["off"] = True
    sd = W.dp_state(st, _flat(T0, wind=(20, 0)), T0 + 1800, 0.0)
    assert sd["power_status"] == "unknown" and sd["level"] != "ok", (sd["u"], sd["level"])
    assert W._dp_series_calc(st.cfg["dp"], _flat(T0, wind=(20, 0)), 0.0, [T0])[0][2], "band: uncertain too"
    assert W.dp_power_status(dict(v, power_kw_wcf={"P": 900}), "wcf") == "unknown", "one group missing: unknown"
    assert W.dp_power_status(dict(v, power_kw_wcf=900), "wcf") == "known"
    assert W.dp_power_status(dict(v, power_kw_max=2000), "wcf") == "assumed"


@test
def c02_fit_uses_every_plot_direction():
    v = copy.deepcopy(TWO_AZ)
    for dirs in (range(5, 360, 30), range(0, 360, 45)):
        pl = [[a, 20.0] for a in dirs]
        f, err, det = W.dp_calibrate(v, pl, W.dp_std_env(), "intact")
        x = det["cases"]["intact"]
        assert x["used"] == x["of"] == len(pl), f"{x['used']} of {len(pl)} directions compared"
    pl = [[a, 30.0] for a in range(0, 360, 10)]
    pl[1][1] = 5.0                                               # (un mínimo a 10°)
    f, err, det = W.dp_calibrate(v, pl, W.dp_std_env(), "intact")
    assert det["cases"]["intact"]["used"] == 36
    lim10 = dict(W.dp_limits(W.dp_apply_fit(v, f), W.dp_std_env(), "intact", iters=11, dirs=[10.0]))[10.0]
    assert det["cases"]["intact"]["max"] >= abs(lim10 - 5.0) - 0.05, "the 10° point must be compared at 10°"


@test
def c03_alternative_total_sea_stays_in_the_rose():
    d = _flat(T0, wind=(10, 0), cur=(0.0, 0.0), wave=(4.0, 8.0, 90))
    for r in d["wave_series"]:
        r[4:10] = [0.2, 0, 0.2, 0, 8.0, 8.0]
    env, _ = W.dp_env_at(d, T0 + 1800, 0)
    assert env.get("_alt", {}).get("_total_only"), "the total-alone hypothesis is a fixed total"
    u0 = max(W.dp_utilization(TWO_AZ, W.dp_grow_env(e_)(0, 0.0), "intact")[0] for e_ in W.dp_env_variants(env))
    band = W._dp_proc_job("band", (TWO_AZ, ("grow", env), "intact", 15, 11, False))
    lo, hi = W.dp_band_at(band, 0)
    assert u0 >= 100 and hi == 0.0, f"with the 4 m total kept, 0 kn needs {u0:.0f} %: the bow cannot be a band"


@test
def c04_band_and_warnings_follow_the_exact_heading():
    W._DP_POOL["off"] = True
    c = {"on": True, "mode": "plot", "case": "intact", "warn": 99, "alarm": 100, "notify": True, "notify_h": 6,
         "plot": {"intact": _plot_notch(lo=10.0, hi=40.0)}}
    now = time.time()
    d = dict(_flat(now - 3600, wind=(10.3, 15), n=12), off=0)
    st = _St(c)
    st.data = d
    k49 = (id(d), round(0.49, 1), W.dp_ckey(c, levels=False))
    W._DP_SER["cache"][k49] = [(t, 88.0, False) for t in W.dp_series_times(d, c, 0.49)]
    assert W.dp_series(st, d, 0.0) is None or W._DP_SER["cache"].get(k49) is not W.dp_series(st, d, 0.0)
    said = []
    orig = W.dp_notify
    try:
        W.dp_notify = lambda app, msg, col: said.append(msg)

        class App:
            pass
        a = App()
        a.st = st
        a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=0.0)
        a._dp_alert = None
        W.dp_alert_check(a)
    finally:
        W.dp_notify = orig
    assert any("RED now" in m for m in said), f"heading 0°: 106 % now must warn RED ({said})"


@test
def c05_old_rose_and_heading_are_not_shown_as_current():
    e1 = {"wind": (10, 0), "current": (0.0, 90), "waves": []}
    e2 = {"wind": (10, 0), "current": (3.0, 90), "waves": []}
    assert W._dp_env_qsig(e1) != W._dp_env_qsig(e2), "another current = another envelope"
    c = {"on": True, "mode": "plot", "case": "intact", "warn": 50, "alarm": 80,
         "plot": {"intact": [[a, 40.0 if a == 0 else 10.0] for a in range(0, 360, 45)]}}
    orig = W.dp_headings_async
    try:
        W.dp_headings_async = lambda c_, d_, t_: [(0, 25.0)] + [(h, 400.0) for h in range(5, 360, 5)]
        sd = W.dp_state(_St(c), _flat(T0, wind=(20, 90)), T0 + 1800, 180.0)
    finally:
        W.dp_headings_async = orig
    assert sd.get("best") is None and sd.get("best_stale"), f"000° now needs 400 %: not recommended ({sd.get('best')})"


@test
def c06_expired_forecast_warns():
    said = []
    orig = W.dp_notify
    try:
        W.dp_notify = lambda app, msg, col: said.append(msg)

        class App:
            pass
        a = App()
        a.st = _St({"on": True, "mode": "plot", "case": "intact", "notify": True,
                    "plot": {"intact": [[x, 30.0] for x in range(0, 360, 15)]}})
        a.st.data = dict(_flat(time.time() - 12 * 3600, n=11), off=0)
        a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=10)
        W.dp_alert_check(a)
    finally:
        W.dp_notify = orig
    assert any("forecast ended" in m for m in said), said


@test
def c07_group_number_and_text_clash():
    v = copy.deepcopy(TWO_AZ)
    v["thrusters"][0]["group"], v["thrusters"][1]["group"] = 1, "1"
    assert "number and as text" in (W.dp_vessel_check(W.dp_vessel_norm(v)) or "")
    v["thrusters"][0]["group"], v["thrusters"][1]["group"] = 1, 2
    n = W.dp_vessel_norm(v)
    assert W.dp_vessel_check(n) is None and W.dp_groups(n) == ["1", "2"]


@test
def c08_dp_ignores_the_displayed_height_series():
    d = dict(_flat(T0, wind=(22, 0)), wind10_series=[(T0 + i * 3600, 22.0, 0.0) for i in range(3)], wind_z=50)
    d["wind_series"] = [(r[0], NAN, r[2], None) for r in d["wind_series"]]
    env, _ = W.dp_env_at(d, T0 + 1800, 0)
    assert not env.get("_invalid") and abs(env["wind"][0] - 22) < 1e-9, env


@test
def c09_published_rose_limit_holds():
    eo = W.dp_grow_env({"wind": (20, 0), "current": (0.0, 0), "waves": []})
    b = W.dp_limits_band(TWO_AZ, eo, "intact", step=15, iters=11, refine=True)
    bad = [a / 4 for a in range(0, 1440) if W.dp_band_at(b, a / 4)[1] > 0
           and not W.dp_holds(TWO_AZ, eo(a / 4, W.dp_band_at(b, a / 4)[1]), "intact")]
    assert len(bad) <= 1440 * 0.01, f"published limits that do not hold: {len(bad)} of 1440 ({bad[:5]})"
    print(f"      (c09: {len(bad)} of 1440 published limits do not hold)")


# ------------------------------------------------------------------------------- auditoría V1.9 (una por punto)
def _say_capture(fn):
    said, orig = [], W.dp_notify
    try:
        W.dp_notify = lambda app, msg, col: said.append(msg)
        fn()
    finally:
        W.dp_notify = orig
    return said


class _App:
    pass


@test
def d01_rose_from_almost_same_inputs_is_verified():
    W._DP_POOL["off"] = True
    c = {"on": True, "vessel": TWO_AZ, "mode": "model", "case": "intact", "warn": 99.9, "alarm": 100}
    d1 = _flat(T0, wind=(0.0, 0), cur=(2.11, 90.0), wave=(0.0, 0.0, 0))
    d2 = _flat(T0, wind=(0.0, 0), cur=(2.14, 90.0), wave=(0.0, 0.0, 0))
    e1, e2 = W.dp_env_at(d1, T0 + 1800, 0.0)[0], W.dp_env_at(d2, T0 + 1800, 0.0)[0]
    assert W._dp_env_qsig(e1) == W._dp_env_qsig(e2), "the case must be inside one cell"
    band1 = W._dp_proc_job("band", (TWO_AZ, ("grow", e1), "intact", 15, 11))
    W._DP_ENV[("env", W._dp_env_qsig(e2), W.dp_ckey(c, levels=False))] = band1
    sd = W.dp_state(_St(c), d2, T0 + 1800, 0.0)
    band2 = W._dp_proc_job("band", (TWO_AZ, ("grow", e2), "intact", 15, 11))
    ok_new = W.dp_band_at(band2, e2["wind"][1])[1]
    assert not (sd.get("lim") and sd["lim"] > ok_new + 0.05 and not sd.get("stale")), \
        f"old rose (max {sd.get('lim')} kn) shown as current, new one says {ok_new} kn (u {sd['u']:.0f} %)"


@test
def d02_future_alarm_inside_the_heading_cell():
    now = time.time()
    c = {"on": True, "mode": "plot", "case": "intact", "warn": 99.9, "alarm": 100, "notify": True, "notify_h": 3,
         "plot": {"intact": _plot_notch(lo=10.0, hi=40.0)}}
    d = dict(_flat(now - 1800, wind=(10.04, 0), n=6), off=0)
    for i in range(2, 6):
        d["wind_series"][i] = (d["wind_series"][i][0], 10.04, 15.0, None)
    tt = W.dp_series_times(d, c, 0.0)
    direct = max(W.dp_plot_utilization(c["plot"]["intact"], *W.dp_env_at(d, t, h)[0]["wind"])
                 for t in tt for h in (0.0, 0.04) if W.dp_env_at(d, t, h)[0].get("wind"))
    ser = W._dp_series_calc(c, d, 0.0, tt)
    assert max(u for _, u, _ in ser if u is not None) >= direct - 1e-9, "the cell series must cover 0.00° and 0.04°"
    st = _St(c)
    st.data = d
    W._DP_SER["cache"][(id(d), 0.0, W.dp_ckey(c, levels=False))] = ser
    a = _App()
    a.st = st
    a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=0.0)
    a._dp_alert = None
    said = _say_capture(lambda: W.dp_alert_check(a))
    assert any("DP RED from" in m for m in said), f"future 100.8 % must warn even with now low ({said})"
    assert W.dp_series.__code__ and round(round(359.99 / W.DP_HDG_CELL) * W.DP_HDG_CELL % 360, 1) == 0.0


@test
def d03_forecast_starting_later_warns():
    for start_h, horizon, word in ((2, 3, "starts only at"), (4, 3, "starts at")):
        now = time.time()
        a = _App()
        a.st = _St({"on": True, "mode": "plot", "case": "intact", "notify": True, "notify_h": horizon,
                    "plot": {"intact": [[x, 30.0] for x in range(0, 360, 15)]}})
        a.st.data = dict(_flat(now + start_h * 3600, wind=(5, 0), n=4), off=0)
        a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=10)
        said = _say_capture(lambda: W.dp_alert_check(a))
        assert any(word in m for m in said), (start_h, said)


@test
def d04_invalid_now_warns_while_band_is_pending():
    now = time.time()
    a = _App()
    a.st = _St({"on": True, "mode": "plot", "case": "intact", "notify": True, "notify_h": 3,
                "plot": {"intact": [[x, 30.0] for x in range(0, 360, 15)]}})
    d = dict(_flat(now - 3600, wind=(5, 0), n=6), off=0)
    d["wind_series"][1] = (d["wind_series"][1][0], NAN, 0.0, None)
    a.st.data = d
    a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=10)
    orig = W.dp_series
    try:
        W.dp_series = lambda st, d_, h: None              # (la banda aún calculándose)
        said = _say_capture(lambda: W.dp_alert_check(a))
    finally:
        W.dp_series = orig
    assert any("could not be calculated now" in m for m in said), said


@test
def d05_manual_heading_must_be_a_number():
    a = _App()
    a.st = _St({})
    for bad in (NAN, INF, "abc"):
        a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=bad)
        assert W.dp_heading(a) is None, bad
    c = {"on": True, "mode": "plot", "case": "intact", "plot": {"intact": _plot_notch()}}
    assert W.dp_state(_St(c), _flat(T0, wind=(15, 15)), T0, NAN) is None
    assert math.isnan(W.dp_plot_utilization(c["plot"]["intact"], 15, NAN))


@test
def d06_power_written_twice_is_refused():
    for txt in ("A=0, A=1000, B=1000", "A: 5, B=1, A=2"):
        try:
            W.dp_parse_pwcf(txt)
            raise AssertionError(f"«{txt}» must be refused")
        except ValueError as ex:
            assert "twice" in str(ex)
    try:
        json.loads('{"power_kw_wcf": {"A": 0, "A": 1000}}', object_pairs_hook=W._json_no_dupes)
        raise AssertionError("duplicate key in a file must be refused")
    except ValueError as ex:
        assert "twice" in str(ex)


@test
def d07_limits_written_inwards():
    assert W.dp_kn_down(10.6) == "10.6" and W.dp_kn_down(10.66) == "10.6" and W.dp_kn_down(10.6 - 1e-12) == "10.6"
    assert W.dp_kn_up(3.04) == "3.1" and W.dp_kn_up(3.0) == "3.0"
    pl = [[a, 10.6] for a in range(0, 360, 15)]
    assert W.dp_plot_utilization(pl, float(W.dp_kn_down(10.6)), 0) <= 100.0


# ------------------------------------------------------------------------------ auditoría V1.10 (una por punto)
def _wait(cond, secs=90):
    for _ in range(int(secs / 0.05)):
        if cond():
            return True
        time.sleep(0.05)
    return False


@test
def e01_reused_rose_from_zero_is_checked_point_by_point():
    W._DP_POOL["off"] = True
    c = {"on": True, "vessel": TWO_AZ, "mode": "model", "case": "intact", "warn": 99.9, "alarm": 100}
    d1 = _flat(T0, wind=(10.0, 90), cur=(2.11, 90.0), wave=(0.0, 0.0, 0))
    d2 = _flat(T0, wind=(10.0, 90), cur=(2.14, 90.0), wave=(0.0, 0.0, 0))
    e1, e2 = W.dp_env_at(d1, T0 + 1800, 0.0)[0], W.dp_env_at(d2, T0 + 1800, 0.0)[0]
    assert W._dp_env_qsig(e1) == W._dp_env_qsig(e2), "the case must be inside one cell"
    b1 = W._dp_proc_job("band", (TWO_AZ, ("grow", e1), "intact", 15, 11))
    b2 = W._dp_proc_job("band", (TWO_AZ, ("grow", e2), "intact", 15, 11))
    assert W.dp_band_verify(TWO_AZ, b1, e1, "intact") and not W.dp_band_verify(TWO_AZ, b1, e2, "intact"), \
        "the old rose is right for its own conditions and wrong for the new ones (other directions too)"
    ck = W.dp_ckey(c, levels=False)
    W._DP_ENV[("env", W._dp_env_qsig(e2), ck)] = b1
    st = _St(c)
    sd = W.dp_state(st, d2, T0 + 1800, 0.0)
    assert sd["u"] < 100 and (sd.get("stale") or sd.get("lim") is None), \
        f"old rose from 0 kn shown as current (lo {sd.get('lim_lo')}, max {sd.get('lim')}, u {sd['u']:.1f} %)"
    xk = ("envx", W._dp_env_qsig(e2), W._dp_env_sig(e2), ck)

    def done():
        W._DP_MEMO.clear()
        s_ = W.dp_state(st, d2, T0 + 1800, 0.0)
        return not s_.get("stale") and s_.get("lim") is not None
    assert _wait(done), "the exact rose must arrive"
    sd = W.dp_state(st, d2, T0 + 1800, 0.0)
    lo_new = W.dp_band_at(b2, 90)[0]
    assert abs(sd["lim_lo"] - lo_new) < 0.05 and lo_new > 4, f"now «from {lo_new:.1f} kn» (shown {sd['lim_lo']})"
    assert isinstance(W._DP_ENV.get(xk), list)


@test
def e02_cell_edge_crossing_is_sampled():
    now = time.time()
    t0 = math.floor(now / 900) * 900
    c = {"on": True, "mode": "plot", "case": "intact", "warn": 99.9, "alarm": 100, "notify": True, "notify_h": 3,
         "plot": {"intact": _plot_notch(lo=10.0, hi=40.0)}}
    d = {"wind_series": [(t0, 9.955, 14.90, None), (t0 + 3600, 10.085, 15.24, None)], "cur_series": [],
         "wave_series": [], "off": 0}
    tt = W.dp_series_times(d, c, 0.0)
    ser = W._dp_series_calc(c, d, 0.0, tt)
    mx = max(u for _, u, _ in ser if u is not None)
    assert mx > 100.2, f"heading 0.049° meets the 15° minimum at ~t0+1578 s: the cell must see > 100 % (max {mx:.2f})"
    st = _St(c)
    st.data = d
    W._DP_SER["cache"][(id(d), 0.0, W.dp_ckey(c, levels=False))] = ser
    a = _App()
    a.st = st
    a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=0.049)
    a._dp_alert = None
    said = _say_capture(lambda: W.dp_alert_check(a))
    assert any("DP RED" in m for m in said), said


@test
def e03_manual_without_value_says_gyro():
    a = _App()
    a.st = _St({})
    a.st.cfg.update(map_hdg_mode="manual", map_hdg_manual=None)
    a.inst = type("I", (), {"_get": lambda self, k, now: 123.4})()
    assert W.dp_heading_src(a) == (123.4, "NMEA (manual not set)")
    a.st.cfg["map_hdg_mode"] = "auto"
    assert W.dp_heading_src(a) == (123.4, "NMEA")


# ------------------------------------------------------------------------------ auditoría V1.11 (una por punto)
def _fc(ts, currents):
    """Pronóstico sintético del auditor: viento 10 kn de 090°, sin olas, corriente hacia 090° (de 270°)."""
    return {"wind_series": [(t, 10.0, 90.0, 10.0) for t in ts],
            "cur_series": [(t, (cu, 90.0), None) for t, cu in currents],
            "wave_series": [[t, 0, 0, 0, 0, 0, 0, 0, 0, 0] for t in ts], "pos": (0, 0), "off": 0, "wind_z": 10}


def _rose(c, d, t):
    e = W.dp_env_at(d, t, 0.0)[0]
    b = W._dp_proc_job("band", (TWO_AZ, ("grow", e), "intact", 15, 11))
    ck = W.dp_ckey(c, levels=False)
    q = W._dp_env_qsig(e)
    return e, b, ("envx", q, W._dp_env_sig(e), ck), ("env", q, ck)


def _drawn(sd, deg):
    return [kn for a, kn in sd.get("env") or [] if abs(a - deg) < 1e-6]


def _reset_dp():
    for k_ in ("queue",):
        W._DP_VER[k_].clear()
    W._DP_VER["failed"].clear()
    W._DP_VER.get("pin", {}).clear()
    W._DP_ENV.clear()
    W._DP_MEMO.clear()
    W._DP_JOB["last"] = None


@test
def f01_rose_reference_must_have_the_same_data_as_now():
    W._DP_POOL["off"] = True
    _reset_dp()
    c = {"on": True, "vessel": TWO_AZ, "mode": "model", "case": "intact", "warn": 99.9, "alarm": 100}
    ts = (T0 + 3600, T0 + 7200, T0 + 10800)
    d = _fc(ts, [(t + 20, 2.0) for t in ts])
    e0, b0, k0, a0 = _rose(c, d, T0 + 3600)
    e1, b1, k1, a1 = _rose(c, d, T0 + 3620)
    assert "current" in (e0.get("_missing") or []) and e1.get("current"), "current appears inside the minute"
    W._DP_ENV[k0] = W._DP_ENV[a0] = b0
    st = _St(c)
    sd = W.dp_state(st, d, T0 + 3620, 0.0)
    dr = _drawn(sd, 270)
    assert sd.get("stale") or not dr or max(dr) <= W.dp_band_at(b1, 270)[1] + 1e-6, \
        f"rose without the current shown as current: {max(dr) if dr else None} kn at 270° (u {sd['u']:.1f} %)"
    W._DP_ENV[k1] = b1                                    # (la buena ya está; los datos de ahora no cambian)
    sd2 = W.dp_state(st, d, T0 + 3660, 0.0)
    dr2 = _drawn(sd2, 270)
    assert not sd2.get("stale") and dr2 and max(dr2) <= W.dp_band_at(b1, 270)[1] + 1e-6, \
        f"next minute must use the right rose without clearing anything ({sd2.get('stale')}, {dr2})"


@test
def f02_rejected_rose_asks_for_the_exact_one():
    W._DP_POOL["off"] = True
    _reset_dp()
    c = {"on": True, "vessel": TWO_AZ, "mode": "model", "case": "intact", "warn": 99.9, "alarm": 100}
    ts = (T0 + 3600, T0 + 3630, T0 + 3660)
    d = _fc(ts, list(zip(ts, (2.11, 2.14, 2.14))))
    e0, b0, k0, a0 = _rose(c, d, T0 + 3600)
    e1, b1, k1, a1 = _rose(c, d, T0 + 3630)
    W._DP_ENV[k0] = W._DP_ENV[a0] = b0
    st = _St(c)
    sd = W.dp_state(st, d, T0 + 3630, 0.0)
    assert sd.get("lim") is None or sd.get("lim_lo", 0) > 4, "the false «from 0» must not be published"

    def ready():
        s_ = W.dp_state(st, d, T0 + 3630, 0.0)                # (SIEMPRE en el mismo instante: cursor quieto)
        return not s_.get("stale") and not s_.get("pending")
    assert _wait(ready), "with the cursor fixed, the right rose must arrive (no endless «updating»)"
    sd = W.dp_state(st, d, T0 + 3630, 0.0)
    want = W.dp_band_at(b1, 90)
    assert sd.get("lim_lo") is not None and sd["lim_lo"] > 4 and abs(sd["lim_lo"] - want[0]) < 0.11, (sd, want)
    assert sd["u"] < 100 and sd["lim_lo"] <= 10 <= (sd.get("lim") or 0), "the % and the band must agree"


@test
def f03_real_worker_flow_settles():
    W._DP_POOL["off"] = True
    _reset_dp()
    c = {"on": True, "vessel": TWO_AZ, "mode": "model", "case": "intact", "warn": 99.9, "alarm": 100}
    ts = (T0 + 3600, T0 + 7200, T0 + 10800)
    d = _fc(ts, list(zip(ts, (2.0, 2.3, 2.6))))
    st = _St(c)
    for t in (T0 + 3630, T0 + 3690, T0 + 3750):              # (tres minutos, sin rosas precargadas)
        assert _wait(lambda: not W.dp_state(st, d, t, 0.0).get("stale")), f"rose for t={t - T0} never settles"
        sd = W.dp_state(st, d, t, 0.0)
        e_ = W.dp_env_at(d, t, 0.0)[0]
        if sd.get("lim") is not None:                         # lo publicado aguanta con las condiciones de ESE
            eo = W.dp_grow_env(e_)                            #  instante, y no contradice el %
            assert W.dp_holds(TWO_AZ, eo(90, sd["lim"]), "intact"), (t - T0, sd["lim"])
            assert W.dp_holds(TWO_AZ, eo(90, sd.get("lim_lo") or 0.0), "intact"), (t - T0, sd.get("lim_lo"))
            assert not (sd["u"] >= 100 and sd.get("lim_lo", 0) <= 10 <= sd["lim"]), sd

def main():
    t0, bad = time.time(), 0
    for fn in RESULTS:
        try:
            fn()
            print(f"OK    {fn.__name__}")
        except Exception as e:                       # noqa: BLE001  (también un error: falla esa regla)
            bad += 1
            print(f"FAIL  {fn.__name__}: {type(e).__name__ if not isinstance(e, AssertionError) else ''} {e}")
    print(f"\n{len(RESULTS) - bad}/{len(RESULTS)} OK in {time.time() - t0:.1f} s")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
