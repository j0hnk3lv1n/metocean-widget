"""Capacidad DP (posicionamiento dinámico) — cálculo estático, solo Python estándar.

Dos formas de saber cuánto del DP hace falta en unas condiciones:

  1. «plot»: la capability plot del barco (viento límite por dirección, todos los propulsores y tras la peor falla).
     Uso ≈ (viento / viento límite)², porque la fuerza del viento crece con el cuadrado de la velocidad. Solo es fiable
     cuando la corriente y las olas se parecen a las que supone la plot.

  2. «model»: equilibrio estático de fuerzas (como el nivel 1/2 de DNV-ST-0111, pero con el pronóstico real):
       viento  — Blendermann (1994), coeficientes según el tipo de barco;
       corriente — arrastre sobre la obra viva (avance, deriva y momento de Munk);
       olas    — fuerza media de deriva de cada mar (swell y mar de viento por separado), 1/16·ρ·g·Hs²·L·R(λ);
       propulsores — reparto de empuje por programación lineal: el mayor múltiplo «s» de la carga que los propulsores
                     pueden contrarrestar. Uso = 1/s (100 % = justo en el límite).
     Con todos los propulsores y quitando cada grupo de redundancia (la peor falla = el grupo que deja el uso más alto).

Convenios: ejes del barco X a proa, Y a estribor; momento N positivo = la proa cae a estribor. Los ángulos son
DE DONDE VIENE cada cosa, relativos a la proa y en sentido horario (0 = por la proa, 90 = por estribor).
Unidades: m, m/s, kN, kW. Las velocidades de entrada en nudos se convierten con KN.

Todo lo estimado (áreas, coeficientes, empuje por kW) es aproximado: el resultado de un perfil sin documentación debe
mostrarse como «Estimated». Con la plot del barco, `calibrate()` ajusta el modelo para que la reproduzca.
"""
from __future__ import annotations

import json
import math

KN = 0.514444            # m/s por nudo
RHO_AIR = 1.226          # kg/m³
RHO_SEA = 1025.0         # kg/m³
G = 9.81

# Blendermann (1994), tal como los recoge Fossen (Handbook of Marine Craft Hydrodynamics, 2011, tabla 8.1):
#   CDt, CDl_AF(proa), CDl_AF(popa), δ, κ — valores típicos de cada tipo de barco.
# Áreas laterales típicas (A_L / Lpp²): buques de suministro 2·A_L/Lpp² ≈ 0.17–0.19, de perforación ≈ 0.10–0.16
# (AVEVA, datos por defecto de BMT); el resto, estimación propia por semejanza.
TYPES = {
    "supply":       dict(name="Offshore supply vessel", cdt=0.90, cdl0=0.55, cdlpi=0.80, delta=0.55, kappa=1.2, aL=0.090, aF=1.00, sL=0.10),
    "dsv":          dict(name="Diving / construction",  cdt=0.90, cdl0=0.60, cdlpi=0.80, delta=0.55, kappa=1.7, aL=0.095, aF=1.10, sL=0.05),
    "drill":        dict(name="Drilling vessel",        cdt=1.00, cdl0=0.85, cdlpi=0.90, delta=0.10, kappa=1.7, aL=0.065, aF=1.10, sL=0.00),
    "research":     dict(name="Research / survey",      cdt=0.85, cdl0=0.55, cdlpi=0.65, delta=0.60, kappa=1.4, aL=0.100, aF=1.00, sL=0.05),
    "cargo":        dict(name="Cargo vessel",           cdt=0.85, cdl0=0.65, cdlpi=0.55, delta=0.40, kappa=1.7, aL=0.060, aF=0.80, sL=-0.05),
    "tanker":       dict(name="Tanker (loaded)",        cdt=0.70, cdl0=0.90, cdlpi=0.55, delta=0.40, kappa=3.1, aL=0.040, aF=0.60, sL=-0.10),
}

# Empuje a punto fijo por kW (estimación típica; el del fabricante, si se conoce, va en "thrust_kn")
KN_PER_KW = {"tunnel": 0.11, "azimuth": 0.15, "main": 0.13}
REVERSE = {"tunnel": 0.90, "main": 0.60}           # empuje hacia atrás / al otro lado, fracción del máximo


# ---------------------------------------------------------------------------------------------------------- perfil
def load_profile(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def vessel_geometry(v):
    """Medidas que usa el modelo; lo que falte se estima según el tipo y queda anotado en «estimated»."""
    t = TYPES.get(v.get("type", "supply"), TYPES["supply"])
    lpp = float(v.get("lpp") or 0.93 * float(v["loa"]))
    loa = float(v.get("loa") or lpp / 0.93)
    est = []
    AL = v.get("wind_area_side")
    if not AL:
        AL = t["aL"] * lpp * lpp; est.append("wind_area_side")
    AF = v.get("wind_area_front")
    if not AF:
        AF = t["aF"] * float(v["beam"]) ** 2; est.append("wind_area_front")
    sL = v.get("wind_centroid_x")                     # m a proa de la cuaderna maestra
    if sL is None:
        sL = t["sL"] * loa; est.append("wind_centroid_x")
    return dict(t=t, loa=loa, lpp=lpp, B=float(v["beam"]), T=float(v["draft"]),
                AL=float(AL), AF=float(AF), sL=float(sL), estimated=est)


def thruster_limits(th):
    """(tipo, empuje máximo hacia delante/estribor kN, hacia atrás/babor kN)"""
    k = th.get("kind", "azimuth")
    T = th.get("thrust_kn") or KN_PER_KW[k] * float(th["power_kw"])
    T *= float(th.get("efficiency", 1.0))
    return k, float(T), float(th.get("reverse_kn") or T * REVERSE.get(k, 1.0))


# ---------------------------------------------------------------------------------------------- fuerzas del entorno
def wind_force(g, speed, frm):
    """Blendermann. speed m/s a 10 m, frm = de dónde viene (° relativos a proa). → (X, Y, N) en kN, kN, kN·m"""
    if speed <= 0:
        return 0.0, 0.0, 0.0
    t = g["t"]
    gam = math.radians(frm % 360)
    side = 1.0
    if gam > math.pi:                                   # por babor: simétrico
        gam, side = 2 * math.pi - gam, -1.0
    q = 0.5 * RHO_AIR * speed ** 2
    cdl_af = t["cdl0"] if gam <= math.pi / 2 else t["cdlpi"]
    cdl = cdl_af * g["AF"] / g["AL"]
    den = 1 - t["delta"] / 2 * (1 - cdl / t["cdt"]) * math.sin(2 * gam) ** 2
    cx = -cdl * math.cos(gam) / den
    cy = -t["cdt"] * math.sin(gam) / den               # de estribor empuja a babor (Y negativo)
    cn = (g["sL"] / g["loa"] - 0.18 * (gam - math.pi / 2)) * cy
    X = q * cx * g["AL"]
    Y = q * cy * g["AL"] * side
    N = q * cn * g["AL"] * g["loa"] * side
    return X / 1000, Y / 1000, N / 1000


def current_force(g, speed, frm, cx0=0.5, cy0=0.7, cn0=0.05):
    """Arrastre de la corriente sobre la obra viva (agua profunda). speed m/s, frm de dónde viene."""
    if speed <= 0:
        return 0.0, 0.0, 0.0
    gam = math.radians(frm % 360)
    q = 0.5 * RHO_SEA * speed ** 2
    c, s = math.cos(gam), math.sin(gam)
    X = -q * cx0 * g["B"] * g["T"] * c * abs(c)
    Y = -q * cy0 * g["lpp"] * g["T"] * s * abs(s)
    N = -q * cn0 * g["lpp"] * g["T"] * g["lpp"] * math.sin(2 * gam)    # momento de Munk: tiende a atravesar el barco
    return X / 1000, Y / 1000, N / 1000


def wave_drift(g, hs, tp, frm):
    """Fuerza media de deriva de un mar irregular (Hs m, Tp s). Reflexión R(λ): casi total con olas cortas frente a la
    manga y cada vez menor con olas largas, que pasan por debajo del casco."""
    if hs <= 0 or tp <= 0:
        return 0.0, 0.0, 0.0
    lam = G * tp * tp / (2 * math.pi)
    R = 1.0 / (1.0 + (lam / (4 * g["B"])) ** 2)
    f0 = RHO_SEA * G * hs * hs / 16 * R
    gam = math.radians(frm % 360)
    X = -f0 * g["B"] * math.cos(gam)
    Y = -f0 * g["lpp"] * math.sin(gam)
    return X / 1000, Y / 1000, 0.0


def env_load(g, env):
    """env = {"wind": (kn, from°), "current": (kn, from°), "waves": [(Hs, Tp, from°), …]} → (X, Y, N) total."""
    X = Y = N = 0.0
    if env.get("wind"):
        a = wind_force(g, env["wind"][0] * KN, env["wind"][1]); X += a[0]; Y += a[1]; N += a[2]
    if env.get("current"):
        a = current_force(g, env["current"][0] * KN, env["current"][1]); X += a[0]; Y += a[1]; N += a[2]
    for hs, tp, frm in env.get("waves") or ():
        a = wave_drift(g, hs, tp, frm); X += a[0]; Y += a[1]; N += a[2]
    return X, Y, N


# ------------------------------------------------------------------------------------- programación lineal (símplex)
def _simplex_max(c, rows, tol=1e-9):
    """max c·x con x ≥ 0 y filas (a, tipo, b) de tipo '<=', '>=' o '='. Símplex de dos fases con regla de Bland.
    Devuelve (valor, x) o None si no hay solución."""
    n = len(c)
    norm = []
    for a, kind, b in rows:                       # b ≥ 0 en todas las filas
        if b < 0:
            a, b = [-v for v in a], -b
            kind = {"<=": ">=", ">=": "<=", "=": "="}[kind]
        norm.append((list(a), kind, b))
    m = len(norm)
    n_slack = sum(1 for _, k, _ in norm if k != "=")
    n_art = sum(1 for _, k, _ in norm if k != "<=")
    W = n + n_slack + n_art
    T = []
    basis = []
    si, ai = n, n + n_slack
    arts = []
    for a, kind, b in norm:
        row = a + [0.0] * (n_slack + n_art) + [b]
        if kind == "<=":
            row[si] = 1.0; basis.append(si); si += 1
        elif kind == ">=":
            row[si] = -1.0; si += 1
            row[ai] = 1.0; basis.append(ai); arts.append(ai); ai += 1
        else:
            row[ai] = 1.0; basis.append(ai); arts.append(ai); ai += 1
        T.append(row)

    def pivot(r, col):
        pr = T[r]; pv = pr[col]
        T[r] = pr = [v / pv for v in pr]
        for i in range(m):
            if i != r and abs(T[i][col]) > tol:
                f = T[i][col]; ri = T[i]
                T[i] = [ri[j] - f * pr[j] for j in range(W + 1)]
        basis[r] = col

    def run(cost, allowed):
        while True:
            # costes reducidos: cost_j - Σ cost_B · T[i][j]
            red = []
            for j in range(W):
                if j not in allowed:
                    red.append(0.0); continue
                red.append(cost[j] - sum(cost[basis[i]] * T[i][j] for i in range(m)))
            col = next((j for j in range(W) if j in allowed and red[j] > tol), None)
            if col is None:
                return True
            best, r = None, None
            for i in range(m):
                if T[i][col] > tol:
                    ratio = T[i][W] / T[i][col]
                    if best is None or ratio < best - 1e-12 or (abs(ratio - best) <= 1e-12 and basis[i] < basis[r]):
                        best, r = ratio, i
            if r is None:
                return False                           # no acotado
            pivot(r, col)

    allowed = set(range(W))
    if arts:
        cost1 = [0.0] * W
        for j in arts:
            cost1[j] = -1.0
        run(cost1, allowed)
        if sum(T[i][W] for i in range(m) if basis[i] in arts) > 1e-6:
            return None                                # sin solución
        for i in range(m):                             # sacar de la base las artificiales que queden (a valor 0)
            if basis[i] in arts:
                col = next((j for j in range(n + n_slack) if abs(T[i][j]) > tol), None)
                if col is not None:
                    pivot(i, col)
        allowed = set(range(n + n_slack))
    cost2 = list(c) + [0.0] * (W - n)
    if not run(cost2, allowed):
        return float("inf"), None
    x = [0.0] * n
    for i in range(m):
        if basis[i] < n:
            x[basis[i]] = T[i][W]
    return sum(c[j] * x[j] for j in range(n)), x


POLY = 16          # el círculo de un azimutal como polígono inscrito (conservador: nunca más empuje que el real)


RUDDER_LIFT = 0.4  # fuerza lateral máxima de un timón detrás de la hélice, fracción del empuje avante (estimación)


def max_scale(thrusters, load, failed=frozenset()):
    """Mayor s tal que los propulsores (sin los del grupo `failed`) dan -s·load. → (s, fuerzas por propulsor)
    Una hélice con timón da fuerza lateral solo yendo avante: su conjunto de fuerzas no es convexo, así que se prueban
    sus dos modos (avante con timón / avante-atrás sin timón) y se queda el mejor."""
    if abs(load[0]) + abs(load[1]) + abs(load[2]) / 50 < 1e-9:
        return float("inf"), []
    rud = [th for th in thrusters if th.get("kind") == "main" and th.get("rudder") and th.get("group") not in failed]
    best = (-1.0, [])
    for mask in range(1 << len(rud)):
        on = {id(th): bool(mask >> i & 1) for i, th in enumerate(rud)}
        r = _max_scale(thrusters, load, failed, on)
        if r[0] > best[0]:
            best = r
    return best


def _max_scale(thrusters, load, failed, rudder_on):
    X, Y, N = load
    cols, bnds, polys, tris, names = [], [], [], [], []   # cols: (bx, by, bn) por variable
    for th in thrusters:
        if th.get("group") in failed:
            continue
        k, Tf, Tr = thruster_limits(th)
        x, y = float(th.get("x", 0)), float(th.get("y", 0))
        if k == "tunnel":
            cols.append((0.0, 1.0, x)); bnds.append((-Tr, Tf)); names.append((th, "y"))
        elif k == "main" and rudder_on.get(id(th)):  # avante con timón: |Fy| ≤ lift·Fx (triángulo)
            i = len(cols)
            cols.append((1.0, 0.0, -y)); bnds.append((0.0, Tf)); names.append((th, "x"))
            cols.append((0.0, 1.0, x)); bnds.append((-Tf, Tf)); names.append((th, "y"))
            lift = float(th.get("rudder_lift", RUDDER_LIFT))
            tris.append((i, lift))
        elif k == "main":
            cols.append((1.0, 0.0, -y)); bnds.append((-Tr, Tf)); names.append((th, "x"))
        else:                                       # azimutal: Fx y Fy dentro de un círculo de radio Tf
            i = len(cols)
            cols.append((1.0, 0.0, -y)); bnds.append((-Tf, Tf)); names.append((th, "x"))
            cols.append((0.0, 1.0, x)); bnds.append((-Tf, Tf)); names.append((th, "y"))
            polys.append((i, Tf))
    nv = len(cols)
    if nv == 0:
        return 0.0, []
    # variables: u_j = f_j - lo_j ≥ 0  (j < nv)  y  s ≥ 0 (la última)
    lo = [b[0] for b in bnds]
    rows = []
    target = (-X, -Y, -N)
    for d in range(3):                               # Σ b_dj·f_j = s·target_d
        a = [cols[j][d] for j in range(nv)] + [-target[d]]
        rows.append((a, "=", -sum(cols[j][d] * lo[j] for j in range(nv))))
    for j in range(nv):                              # f_j ≤ hi_j
        a = [0.0] * (nv + 1); a[j] = 1.0
        rows.append((a, "<=", bnds[j][1] - lo[j]))
    r_in = math.cos(math.pi / POLY)
    for i, Tf in polys:
        for k in range(POLY):
            ph = 2 * math.pi * (k + 0.5) / POLY
            a = [0.0] * (nv + 1); a[i] = math.cos(ph); a[i + 1] = math.sin(ph)
            rows.append((a, "<=", Tf * r_in - math.cos(ph) * lo[i] - math.sin(ph) * lo[i + 1]))
    for i, lift in tris:                             # timón: Fy ≤ lift·Fx y -Fy ≤ lift·Fx
        for sg in (1.0, -1.0):
            a = [0.0] * (nv + 1); a[i + 1] = sg; a[i] = -lift
            rows.append((a, "<=", -(sg * lo[i + 1] - lift * lo[i])))
    c = [0.0] * nv + [1.0]
    res = _simplex_max(c, rows)
    if res is None:
        return 0.0, []
    s, xs = res
    if xs is None:
        return float("inf"), []
    forces = [(names[j][0].get("name", "?"), names[j][1], xs[j] + lo[j]) for j in range(nv)]
    return s, forces


# --------------------------------------------------------------------------------------------- uso y envolvente
def groups(vessel):
    return sorted({th.get("group") for th in vessel.get("thrusters", []) if th.get("group") is not None}, key=str)


def utilization(vessel, env, case="intact"):
    """% de uso del DP con el modelo. case: "intact" o "wcf" (peor falla de un grupo). → (uso %, detalle)"""
    g = vessel_geometry(vessel)
    load = env_load(g, env)
    ths = vessel.get("thrusters", [])
    if case == "intact":
        s, _ = max_scale(ths, load)
        return (0.0 if s == float("inf") else (100.0 / s if s > 0 else float("inf"))), {"load": load}
    worst, wg = -1.0, None
    for grp in groups(vessel):
        s, _ = max_scale(ths, load, frozenset([grp]))
        u = 0.0 if s == float("inf") else (100.0 / s if s > 0 else float("inf"))
        if u > worst:
            worst, wg = u, grp
    return worst, {"load": load, "worst_group": wg}


def envelope(vessel, env_fixed=None, case="intact", step=10, vmax_kn=120.0):
    """Viento máximo (kn) que aguanta el DP para cada dirección relativa, con la corriente y las olas de env_fixed
    (las de la hora, o las supuestas). → [(dirección°, viento kn), …]; 0 si ni sin viento llega."""
    env_fixed = dict(env_fixed or {})
    out = []
    for d in range(0, 360, step):
        def u(v):
            e = dict(env_fixed); e["wind"] = (v, d)
            return utilization(vessel, e, case)[0]
        if u(0.0) >= 100:
            out.append((d, 0.0)); continue
        if u(vmax_kn) < 100:
            out.append((d, vmax_kn)); continue
        a, b = 0.0, vmax_kn
        for _ in range(22):
            m = (a + b) / 2
            if u(m) < 100:
                a = m
            else:
                b = m
        out.append((d, round(a, 1)))
    return out


# ------------------------------------------------------------------------------------------------- modo «plot»
def plot_limit(plot, frm):
    """Viento límite (kn) de la plot para una dirección, interpolando (la tabla da la vuelta a 360°)."""
    pts = sorted((float(d) % 360, float(v)) for d, v in plot)
    f = frm % 360
    for i in range(len(pts)):
        d0, v0 = pts[i]
        d1, v1 = pts[(i + 1) % len(pts)]
        span = (d1 - d0) % 360 or 360
        off = (f - d0) % 360
        if off <= span:
            return v0 + (v1 - v0) * off / span
    return pts[0][1]


def plot_utilization(plot, wind_kn, frm):
    lim = plot_limit(plot, frm)
    return float("inf") if lim <= 0 else 100.0 * (wind_kn / lim) ** 2


# ---------------------------------------------------------------------------------------------------- calibración
def calibrate(vessel, plot, env_assumed=None, case="intact"):
    """Un factor sobre el empuje de todos los propulsores para que el modelo reproduzca la plot del barco (mínimos
    cuadrados en el viento límite). Devuelve (factor, error medio kn). No cambia el perfil: el factor se guarda aparte."""
    def err(f):
        v = json.loads(json.dumps(vessel))
        for th in v["thrusters"]:
            th["efficiency"] = th.get("efficiency", 1.0) * f
        env = dict(envelope(v, env_assumed, case, step=30))
        e = [(env[int(d) % 360] - lim) for d, lim in plot if int(d) % 30 == 0 and int(d) % 360 in env]
        return sum(x * x for x in e) / max(1, len(e)), (sum(abs(x) for x in e) / max(1, len(e)))
    lo, hi = 0.3, 3.0
    for _ in range(30):                                # sección áurea
        m1, m2 = lo + (hi - lo) * 0.382, lo + (hi - lo) * 0.618
        if err(m1)[0] < err(m2)[0]:
            hi = m2
        else:
            lo = m1
    f = (lo + hi) / 2
    return round(f, 3), round(err(f)[1], 1)
