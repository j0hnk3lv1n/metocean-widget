#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Metocean Widget (Qt) — wind, current, waves and tide for a point at sea, always at hand.

Same data and features as the Tk version, with a Qt interface: each window is drawn off-screen and
shown complete (no flicker), smooth animations, and sections that can be popped out, docked back and
swapped without rebuilding anything.

Requires:  pip install PySide6
Optional:  pip install copernicusmarine   (Copernicus currents)

WARNING: model data, not to be used as the sole source for coastal navigation.
"""

# ======================================================================= NÚCLEO ===

# ====================================================================== core_base.py ===
import faulthandler
import http.server
import json
import math
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

CONFIG_FILE = os.path.join(os.path.expanduser("~"), ".widget_marino.json")
LOG_FILE = os.path.join(os.path.expanduser("~"), ".widget_marino.log")
APP_NAME = "Metocean Widget"
OLD_APP_NAMES = ("Marine Widget",)       # nombres anteriores (accesos directos que se renombran)
NO_WINDOW = 0x08000000           # CREATE_NO_WINDOW (Windows)
FROZEN = bool(getattr(sys, "frozen", False))      # True cuando corre como .exe (PyInstaller)


# ------------------------------------------------- sin ventana de consola ---
def _pythonw():
    exe = sys.executable or ""
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return pyw if os.path.exists(pyw) else None


def detach_from_console():
    """En Windows, si se abrió con python.exe (consola/PowerShell), se vuelve a lanzar
    con pythonw.exe —que no tiene ventana— y la consola se cierra o queda libre.
    Para ver la consola a propósito:  python widget_marino.py --console"""
    if FROZEN or os.name != "nt" or "--console" in sys.argv or os.environ.get("WIDGET_MARINO_CHILD"):
        return                                       # el .exe ya se construye sin consola
    if os.path.basename(sys.executable or "").lower() != "python.exe":
        return                                       # ya es pythonw.exe
    pyw = _pythonw()
    if not pyw:
        return
    main = sys.modules.get("__main__")
    script = os.path.abspath(getattr(main, "__file__", None) or __file__)
    flags = 0x00000008 | 0x00000200 | NO_WINDOW     # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen([pyw, script, *sys.argv[1:]], creationflags=flags, close_fds=True,
                         cwd=os.path.dirname(script), env=dict(os.environ, WIDGET_MARINO_CHILD="1"))
    except OSError:
        return                                       # si falla, sigue con consola
    sys.exit(0)


def _console_is_ours():
    """¿La consola se abrió solo para este programa (doble clic en el .py)? Si la comparte con una
    terminal (cmd, PowerShell…) que abrió el usuario, no es nuestra y no se toca."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    arr = (wintypes.DWORD * 32)()
    n = k32.GetConsoleProcessList(arr, 32)
    if not n:
        return False
    shells = {"cmd.exe", "powershell.exe", "pwsh.exe", "bash.exe", "wsl.exe", "windowsterminal.exe",
              "openconsole.exe", "code.exe", "far.exe", "conemu64.exe", "conemuc64.exe"}
    k32.OpenProcess.restype = wintypes.HANDLE
    for pid in list(arr)[:min(n, 32)]:
        h = k32.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        k32.CloseHandle(h)
        if ok and os.path.basename(buf.value).lower() in shells:
            return False
    return True


def early_no_console():
    """Lo primero al arrancar (antes de cargar Qt, que tarda): si Windows abrió una consola solo para el
    widget (doble clic en el .py), se esconde al instante y el widget se relanza sin consola."""
    if FROZEN or os.name != "nt" or "--console" in sys.argv or os.environ.get("WIDGET_MARINO_CHILD"):
        return
    if os.path.basename(sys.executable or "").lower() != "python.exe":
        return
    try:
        if _console_is_ours():
            import ctypes
            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 0)     # SW_HIDE
    except Exception:                                    # noqa: BLE001
        pass
    detach_from_console()


if __name__ == "__main__" or os.path.basename(getattr(sys.modules.get("__main__"), "__file__", "") or "") \
        .lower().startswith("widget_marino"):
    early_no_console()


# ------------------------------------------------------- que nunca falle en silencio ---
def _fatal_startup(exc_type, exc, tb):
    """Error sin atrapar (también al cargar, antes de abrir ninguna ventana: falta PySide6, un Python nuevo
    sin las librerías…). Sin consola nadie lo vería: se escribe en el log y se enseña en un aviso de Windows."""
    import traceback as _tb
    text = "".join(_tb.format_exception(exc_type, exc, tb))
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"\n--- {APP_NAME} could not start {datetime.now():%Y-%m-%d %H:%M:%S} ---\n"
                    f"Python {sys.version.split()[0]} · {sys.executable}\n{text}")
    except OSError:
        pass
    if sys.stderr is not None and not os.environ.get("WIDGET_MARINO_CHILD"):
        sys.__excepthook__(exc_type, exc, tb)                 # con consola: como siempre
    if os.name != "nt":
        return
    name = getattr(exc, "name", "") or ""
    if issubclass(exc_type, ImportError) and (name.startswith("PySide6") or "PySide6" in str(exc)):
        py = (sys.executable or "python").replace("pythonw.exe", "python.exe")
        msg = (f"{APP_NAME} needs PySide6, and it is not installed (or is broken) for this Python:\n\n{py}\n"
               f"(Python {sys.version.split()[0]})\n\nOpen PowerShell and run:\n\n"
               f"\"{py}\" -m pip install --upgrade PySide6\n\nThen start the widget again.\n\n"
               f"Detail: {exc}")
    else:
        msg = (f"{APP_NAME} could not start.\n\n{exc_type.__name__}: {exc}\n\n"
               f"Python {sys.version.split()[0]} · {sys.executable}\n\n"
               f"The full report is in:\n{LOG_FILE}")
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, msg, APP_NAME, 0x10 | 0x40000)   # MB_ICONERROR | MB_TOPMOST
    except Exception:                                    # noqa: BLE001
        pass


sys.excepthook = _fatal_startup
if sys.stderr is None or os.environ.get("WIDGET_MARINO_CHILD"):          # sin consola: desde el primer instante,
    try:                                                                 # también un cierre brusco queda en el log
        _early_log = open(LOG_FILE, "a", encoding="utf-8")
        _early_log.write(f"\n--- {APP_NAME} starting {datetime.now():%Y-%m-%d %H:%M:%S} · Python "
                         f"{sys.version.split()[0]} · {sys.executable} ---\n")
        _early_log.flush()
        faulthandler.enable(_early_log)
    except OSError:
        pass


_T0 = time.time()


def dlog(msg):
    """Diagnóstico: qué se rehace o repinta y cuándo (va al log; útil para cazar pestañeos)."""
    try:
        print(f"[{time.time() - _T0:9.3f}] {msg}", flush=True)
    except Exception:                                     # noqa: BLE001
        pass


class _CappedLog:
    """El archivo de log con tope: encendido semanas seguidas, un error que se repitiera muchas veces por
    segundo no puede llenar el disco. Al pasar de LOG_CAP se guarda como .old y se empieza otro."""
    LOG_CAP = 5_000_000

    def __init__(self, path):
        self.path, self._n = path, 0
        self._open()

    def _open(self):
        self.f = open(self.path, "a", encoding="utf-8", buffering=1)
        try:
            faulthandler.enable(self.f)              # también registra cierres bruscos de Python
        except Exception:                            # noqa: BLE001
            pass

    def write(self, s):
        try:
            n = self.f.write(s)
        except (OSError, ValueError):
            return 0
        self._n += 1
        if self._n % 200 == 0:
            self._check()
        return n

    def _check(self):
        try:
            if self.f.tell() < self.LOG_CAP:
                return
            self.f.close()
            os.replace(self.path, self.path + ".old")
        except (OSError, ValueError):
            pass
        try:
            self._open()
        except OSError:
            self.f = open(os.devnull, "w", encoding="utf-8")

    def flush(self):
        try:
            self.f.flush()
        except (OSError, ValueError):
            pass

    def isatty(self):
        return False

    def __getattr__(self, name):                     # encoding, fileno, errors… del archivo de verdad
        return getattr(self.f, name)


def setup_log():
    """Sin consola, los mensajes y errores van a ~/.widget_marino.log."""
    if "--console" in sys.argv and sys.stderr is not None:
        return
    if sys.stderr is not None and not os.environ.get("WIDGET_MARINO_CHILD"):
        return                                       # se ejecuta con consola: no tocar
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 1_000_000:
            os.replace(LOG_FILE, LOG_FILE + ".old")
        f = _CappedLog(LOG_FILE)
    except OSError:
        f = open(os.devnull, "w", encoding="utf-8")
    sys.stdout = sys.stderr = f
    print(f"--- {APP_NAME} started {datetime.now():%Y-%m-%d %H:%M:%S} ---")


# ---------------------------------------------- accesos directos (Windows) ---
def _ps_quote(x):
    return "'" + str(x).replace("'", "''") + "'"


def make_shortcut(folder_kind):
    """Crea «Metocean Widget.lnk» en el Escritorio ('Desktop') o en Inicio de Windows ('Startup')."""
    if FROZEN:                                       # .exe: el acceso directo apunta al propio .exe
        pyw, args, wd = sys.executable, "", os.path.dirname(sys.executable)
    else:
        pyw = _pythonw() or sys.executable
        script = os.path.abspath(__file__)
        args, wd = '"' + script + '"', os.path.dirname(script)
    ps = ("$d=[Environment]::GetFolderPath(" + _ps_quote(folder_kind) + ");"
          "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d " + _ps_quote(APP_NAME + ".lnk") + "));"
          "$s.TargetPath=" + _ps_quote(pyw) + ";"
          "$s.Arguments=" + _ps_quote(args) + ";"
          "$s.WorkingDirectory=" + _ps_quote(wd) + ";"
          + ("$s.IconLocation=" + _ps_quote(pyw + ",0") + ";" if FROZEN else "") +
          "$s.Description=" + _ps_quote(APP_NAME) + ";"
          "$s.Save(); Write-Output $d")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise OSError((r.stderr or r.stdout or "PowerShell error").strip()[:200])
    return (r.stdout or "").strip()


def startup_link(name=None):
    return os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu",
                        "Programs", "Startup", (name or APP_NAME) + ".lnk")


def rename_old_links():
    """La app se llamaba «Marine Widget»: sus accesos directos (Inicio de Windows y Escritorio) pasan a
    llamarse como ahora; siguen abriendo lo mismo. Devuelve cuántos renombró."""
    home = os.path.expanduser("~")
    desks = [os.path.join(home, "Desktop")] + [os.path.join(home, d, "Desktop") for d in os.listdir(home)
                                               if d.lower().startswith("onedrive")] if os.path.isdir(home) else []
    folders = [os.path.dirname(startup_link())] + desks
    n = 0
    for folder in folders:
        for old in OLD_APP_NAMES:
            a, b = os.path.join(folder, old + ".lnk"), os.path.join(folder, APP_NAME + ".lnk")
            try:
                if os.path.exists(a) and not os.path.exists(b):
                    os.replace(a, b)
                    n += 1
            except OSError:
                pass
    return n
REFRESH_MIN = 30                 # cada cuánto se descarga el pronóstico (menú «Download new forecast every»)
REFRESH_CHOICES = (15, 30, 60, 180)  # los modelos salen pocas veces al día: más a menudo solo gasta satélite
FULL_EVERY_MIN = 10              # (mínimo entre descargas automáticas; «ahora» se recalcula cada minuto
                                 #  con lo ya descargado)
CM_EVERY_S = 3 * 3600            # Copernicus SMOC se publica una vez al día: se vuelve a pedir cada 3 h
CM_TIMEOUT_S = 120               # …y si no contesta en 2 min se sigue con lo que había
CM_RETRY_S = 3600                # tras un fallo de Copernicus no se vuelve a probar hasta pasada 1 h
KEEP_PART_S = 12 * 3600          # si un servidor falla, su parte anterior se mantiene (y se avisa) hasta 12 h
LOAD_HANG_S = 300                # una descarga que lleva 5 min sin terminar se da por colgada
KMH_TO_KN = 1 / 1.852
BASE_WIDTH = 360
WIDTH = BASE_WIDTH
SCALE = 1.0                      # tamaño de letra/elementos (menú «Text size»)
SIZES = (("Small", 0.85), ("Medium", 1.0), ("Large", 1.2))
TEXT_K = 1.0                     # tamaño del texto elegido en el menú (no cambia gráficos ni ventana)


def set_scale(k):
    global SCALE, WIDTH
    SCALE = float(k)
    WIDTH = round(BASE_WIDTH * SCALE)


FONT_PLUS = 4                    # +1 punto a todas las letras


def fs(n):
    """Tamaño de fuente escalado (escala de la ventana × tamaño de texto elegido)."""
    return max(5, round((n + FONT_PLUS) * SCALE * TEXT_K))

# Tres paletas, como las pantallas de navegación (ECDIS): DÍA (fondo claro: con sol o mucha luz se lee
# mejor), CREPÚSCULO (la oscura de siempre) y NOCHE (poco brillo, sin blancos: no deslumbra en el puente).
# Además de los colores de siempre:  hi = máximo contraste con el fondo (blanco en las oscuras) · shade =
# sombras · panel2/hover/sel/border/scroll = campos, listas y botones de las ventanas · ink = texto sobre el
# botón principal · live/amber/gps = «ahora», aviso y GPS · sea/land/coast/track/hull = el mapa.
THEMES = {
    "dusk": {
        "bg": "#0b1622", "panel": "#10202f", "line": "#1c3550",
        "fg": "#e6f1ff", "dim": "#7f9bb5",
        # Un color por elemento, bien separados entre sí:
        "wind": "#4dd0c8",     # viento     → turquesa
        "cur": "#ffa040",      # corriente  → naranja
        "tidecur": "#ffd54f",  #   (componente de marea de la corriente → amarillo)
        "wave": "#5aa9ff",     # oleaje     → azul
        "swell": "#c792ea",    #   (swell → violeta)
        "tide": "#8bd46a",     # marea      → verde
        "ok": "#66bb6a", "err": "#ef5350",
        "hi": "#ffffff", "shade": "#000000",
        "panel2": "#13263a", "hover": "#1a3047", "sel": "#24486b", "border": "#3a5876", "scroll": "#2a4560",
        "ink": "#06121d", "live": "#3ecf8e", "amber": "#f4b740", "gps": "#5aa9ff",
        "sea": "#0b3a5c", "land": "#6b5b45", "coast": "#c9b48a", "track": "#d8ecff",
        "hull": "#dfe7ee", "hull_edge": "#ffffff", "term": "#050c14", "axis": "#7f9bb5",
    },
    "day": {                   # limpia: secciones blancas; el color, solo en franjas, títulos y curvas
        "bg": "#f4f6f9", "panel": "#ffffff", "line": "#d5dde6",
        "fg": "#0d1b2a", "dim": "#4a5d70",
        "wind": "#0097a7", "cur": "#f26b00", "tidecur": "#d99100", "wave": "#1877f2",
        "swell": "#9b3de0", "tide": "#22a33a",
        "ok": "#1f9d48", "err": "#e53935",
        "hi": "#08121c", "shade": "#5f7184",
        "panel2": "#ffffff", "hover": "#e6eef6", "sel": "#cde0f3", "border": "#b3c3d3", "scroll": "#c2cfdc",
        "ink": "#ffffff", "live": "#0fa968", "amber": "#e08e00", "gps": "#1877f2",
        "sea": "#7fb5e4", "land": "#c9ab73", "coast": "#7d6233", "track": "#174a7a",
        "hull": "#2b3d50", "hull_edge": "#0c1825", "term": "#ffffff", "axis": "#1b2e40",
    },
    "night": {
        "bg": "#03070b", "panel": "#060c12", "line": "#13202d",
        "fg": "#93a2b0", "dim": "#566573",
        "wind": "#2f8680", "cur": "#a9692a", "tidecur": "#9c8536", "wave": "#3a6ca5",
        "swell": "#7c5c96", "tide": "#5a8745",
        "ok": "#468049", "err": "#a8403d",
        "hi": "#aebbc7", "shade": "#000000",
        "panel2": "#08111a", "hover": "#0d1925", "sel": "#142b42", "border": "#1f3447", "scroll": "#172839",
        "ink": "#03070b", "live": "#2a8a60", "amber": "#a37b2a", "gps": "#3a6ca5",
        "sea": "#05223a", "land": "#3a3125", "coast": "#6a5f4b", "track": "#73879a",
        "hull": "#7f8b96", "hull_edge": "#aebbc7", "term": "#020509", "axis": "#566573",
    },
}
THEME_NAMES = (("day", "Day (light glass)"), ("dusk", "Dusk (dark)"), ("night", "Night (dim)"))
# cuánto se tiñe el fondo de cada sección con su color, y la fuerza del relleno bajo las curvas
# «glass»: efecto cristal (como el iPhone): fondo esmerilado que deja ver, desenfocado, lo que hay detrás
THEME_K = {"dusk": {"tint": 0.13, "fill": 1.0, "glass": False}, "night": {"tint": 0.13, "fill": 1.0, "glass": False},
           "day": {"tint": 0.0, "fill": 0.7, "glass": True}}
COL = dict(THEMES["dusk"])
THEME = {"name": "dusk", **THEME_K["dusk"]}


def set_theme(name):
    """Cambia la paleta (los módulos usan COL: se actualiza en su sitio)."""
    name = name if name in THEMES else "dusk"
    COL.update(THEMES[name])
    THEME.update(name=name, **THEME_K[name])
    return name


def theme_color(c):
    """Un color elegido a mano (sobre fondo oscuro) llevado a la paleta actual: más oscuro de día para que
    se lea sobre blanco, más apagado de noche."""
    n = THEME["name"]
    if n == "day":
        return mix(c, "#000000", 0.30)
    if n == "night":
        return mix(c, COL["bg"], 0.40)
    return c


def sun_altitude(lat, lon, t=None):
    """Altura del sol (grados) en ese punto y momento (algoritmo de la NOAA, de sobra para día/noche)."""
    t = time.time() if t is None else t
    d = t / 86400.0 + 2440587.5 - 2451545.0               # días desde J2000
    g = math.radians((357.529 + 0.98560028 * d) % 360)
    q = (280.459 + 0.98564736 * d) % 360
    L = math.radians((q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) % 360)
    e = math.radians(23.439 - 0.00000036 * d)
    ra = math.atan2(math.cos(e) * math.sin(L), math.cos(L))
    dec = math.asin(math.sin(e) * math.sin(L))
    gmst = (18.697374558 + 24.06570982441908 * d) % 24
    ha = math.radians(((gmst * 15 + lon) - math.degrees(ra)) % 360)
    la = math.radians(lat)
    alt = math.asin(math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha))
    return math.degrees(alt)


def auto_theme(lat, lon, t=None):
    """Por la altura del sol: de día DÍA, en el crepúsculo civil CREPÚSCULO y después NOCHE."""
    a = sun_altitude(lat, lon, t)
    return "day" if a > 0 else "dusk" if a > -6 else "night"


def mix(c1, c2, t):
    """Mezcla dos colores #rrggbb: t=0 → c1, t=1 → c2."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def tint(color):
    """Fondo oscuro teñido con el color del elemento."""
    return mix(COL["panel"], color, THEME.get("tint", 0.13))


ARROW_GLYPH = "\u279e"          # ➞ punta triangular, trazo entre ➝ (fino) y ➜ (grueso); la letra se suaviza


from bisect import bisect_right as _bisect_right   # noqa: E402


def smooth_at(T, V, t):
    """Curva suave tipo Catmull-Rom: pasa EXACTAMENTE por cada dato y queda redondeada y natural.
    La usan la curva dibujada, el cursor, el punto de «ahora» y el «max», así que todo coincide.
    Si todos los datos son ≥ 0 (velocidades, alturas), la curva tampoco baja de 0."""
    n = len(T)
    if n < 2 or t < T[0] or t > T[-1]:
        return None
    i = min(max(_bisect_right(T, t) - 1, 0), n - 2)
    h = T[i + 1] - T[i]
    if h <= 0:
        return V[i]

    def slope(k):                                   # pendiente centrada en el punto k
        a, b = max(0, k - 1), min(n - 1, k + 1)
        return (V[b] - V[a]) / (T[b] - T[a]) if T[b] != T[a] else 0.0
    m0, m1 = slope(i), slope(i + 1)
    u = (t - T[i]) / h
    h00, h10 = 2 * u ** 3 - 3 * u ** 2 + 1, u ** 3 - 2 * u ** 2 + u
    h01, h11 = -2 * u ** 3 + 3 * u ** 2, u ** 3 - u ** 2
    v = h00 * V[i] + h10 * h * m0 + h01 * V[i + 1] + h11 * h * m1
    if v < 0 <= min(V[max(0, i - 1):i + 3]):
        v = 0.0
    return v


def densify(series, t0, t1, step=600):
    """Puntos cada «step» segundos sobre la curva suave, entre t0 y t1 (para dibujar sin aproximar).
    Misma curva que smooth_at, pero recorriendo los tramos en orden (mucho más rápido)."""
    p = [(a, b) for a, b in series if b is not None]
    if len(p) < 2:
        return p
    T, V = [a for a, _ in p], [b for _, b in p]
    n = len(T)
    a, b = max(t0, T[0]), min(t1, T[-1])
    if b <= a:
        return []
    ts = []
    t = a
    while t < b:
        ts.append(t)
        t += step
    ts.append(b)
    out = []
    i = min(max(_bisect_right(T, a) - 1, 0), n - 2)
    seg = None
    for t in ts:
        while i < n - 2 and t >= T[i + 1]:
            i += 1
        if seg != i:
            seg = i
            h = T[i + 1] - T[i]
            a0, b0 = max(0, i - 1), min(n - 1, i + 1)
            a1, b1 = max(0, i), min(n - 1, i + 2)
            m0 = (V[b0] - V[a0]) / (T[b0] - T[a0]) if T[b0] != T[a0] else 0.0
            m1 = (V[b1] - V[a1]) / (T[b1] - T[a1]) if T[b1] != T[a1] else 0.0
            nonneg = min(V[max(0, i - 1):i + 3]) >= 0
            v0, v1 = V[i], V[i + 1]
        if h <= 0:
            out.append((t, v0))
            continue
        u = (t - T[i]) / h
        u2 = u * u
        u3 = u2 * u
        v = (2 * u3 - 3 * u2 + 1) * v0 + (u3 - 2 * u2 + u) * h * m0 + (-2 * u3 + 3 * u2) * v1 + (u3 - u2) * h * m1
        if v < 0 and nonneg:
            v = 0.0
        out.append((t, v))
    return out


FONT = "Segoe UI"
CARD = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
DIAS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MESES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def load_cfg():
    """La configuración; si el archivo quedó dañado (un corte de luz a mitad de guardar en una versión
    anterior), la copia de seguridad del último guardado bueno."""
    for path in (CONFIG_FILE, CONFIG_FILE + ".bak"):
        try:
            with open(path, encoding="utf-8") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict):
                if path != CONFIG_FILE:
                    print(f"config file damaged: using the backup {path}", flush=True)
                return cfg
        except FileNotFoundError:
            continue
        except Exception as e:                           # noqa: BLE001
            print(f"config file {path} unreadable: {e}", flush=True)
    return {}


_SAVE_LOCK = threading.Lock()


def save_cfg(cfg):
    """Guarda sin riesgo: se escribe un archivo nuevo y solo cuando está completo sustituye al anterior
    (un corte de luz o un cierre brusco nunca deja la configuración a medias). El anterior bueno queda
    como copia (.bak). Si Windows tiene el archivo un instante bloqueado (antivirus, OneDrive), reintenta."""
    with _SAVE_LOCK:
        try:
            txt = json.dumps(cfg, indent=2)
        except Exception as e:                           # noqa: BLE001
            print(f"config not saved: {e}", flush=True)
            return False
        tmp = f"{CONFIG_FILE}.{os.getpid()}.tmp"
        for i in range(4):
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(txt)
                    f.flush()
                    os.fsync(f.fileno())
                if os.path.exists(CONFIG_FILE):
                    try:
                        if os.path.getsize(CONFIG_FILE) > 2:
                            shutil.copyfile(CONFIG_FILE, CONFIG_FILE + ".bak")
                    except OSError:
                        pass
                os.replace(tmp, CONFIG_FILE)
                return True
            except OSError as e:
                if i == 3:
                    print(f"config not saved: {e}", flush=True)
                time.sleep(0.05 * (i + 1))
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


CACHE_FILE = os.path.join(os.path.expanduser("~"), ".widget_marino_cache.json")
CACHE_MAX_H = 24 * 7              # sin señal se siguen mostrando (con su antigüedad) hasta 7 días
GPS_MOVE_KM = 1.0                # distancia a partir de la cual los datos guardados son «de otro punto»
REFETCH_KM = 3.0                 # siguiendo al barco: datos nuevos al moverse esto (las celdas son de 5–9 km)


def save_cache(raw, metar=None):
    """Guarda en disco los últimos datos descargados: al abrir el widget se ven al instante."""
    def conv(o):
        try:
            return float(o)                         # números de numpy
        except (TypeError, ValueError):
            return str(o)
    with _CACHE_LOCK:                               # (dos descargas seguidas: una detrás de otra)
        try:
            tmp = f"{CACHE_FILE}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"v": 1, "raw": raw, "metar": metar}, f, default=conv)
            os.replace(tmp, CACHE_FILE)
        except Exception:                           # noqa: BLE001
            pass


_CACHE_LOCK = threading.Lock()


def load_cache(lat, lon, max_km=None):
    """Datos guardados si son de este mismo punto (o a menos de max_km) y no demasiado viejos; si no, None."""
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            c = json.load(f)
        raw = c["raw"]
        if time.time() - raw["t"] > CACHE_MAX_H * 3600:
            return None, None
        if km(raw["pos"][0], raw["pos"][1], lat, lon) >= (max_km or GPS_MOVE_KM):
            return None, None
        raw["pos"] = tuple(raw["pos"])
        return raw, c.get("metar")
    except Exception:
        return None, None


# ----------------------------------------------------------- utilidades ---
def cardinal(d):
    return CARD[int((d % 360) / 22.5 + 0.5) % 16]


def fdir(d):
    return "—" if d is None else f"{cardinal(d)} {d:03.0f}°"


def fnum(v, nd=1, unit=""):
    return "n/a" if v is None else f"{v:.{nd}f}{unit}"


def pc_utc_offset(t=None):
    """Diferencia con UTC (s) de la hora del PC (su zona horaria, con su horario de verano). Es la «hora
    local» del widget: la del reloj del barco/PC. (La que da el modelo para un punto en el mar es la zona
    náutica por longitud —p. ej. UTC+5 a 72.5°E— y no la del país: frente a Mumbai saldría media hora menos.)"""
    try:
        t = time.time() if t is None else t
        return int(datetime.fromtimestamp(t).astimezone().utcoffset().total_seconds())
    except (OSError, OverflowError, ValueError, AttributeError):
        return -time.timezone


def local(t, off, fmt="%H:%M"):
    return datetime.fromtimestamp(t + off, timezone.utc).strftime(fmt)


def fdate(t, off, with_time=True):
    """«Fri 06 Nov 23:59» (independiente del idioma de Windows)."""
    dt = datetime.fromtimestamp(t + off, timezone.utc)
    s = f"{DIAS[dt.weekday()]} {dt.day:02d} {MESES[dt.month - 1]}"
    return f"{s} {dt:%H:%M}" if with_time else s


def axis_label(t, off):
    """Etiqueta del eje: la medianoche muestra el día («Sun 08»), el resto la hora («06h»)."""
    dt = datetime.fromtimestamp(t + off, timezone.utc)
    return f"{DIAS[dt.weekday()]} {dt.day:02d}" if dt.hour == 0 else f"{dt.hour:02d}h"


def local_day(t, off):
    dt = datetime.fromtimestamp(t + off, timezone.utc)
    return f"{DIAS[dt.weekday()]} {dt:%H:%M}"


def vec(s, d):
    """velocidad + dirección (hacia donde va) -> (u, v)"""
    if s is None or d is None:
        return None
    r = math.radians(d)
    return (s * math.sin(r), s * math.cos(r))


def to_sd(u, v):
    return math.hypot(u, v), (math.degrees(math.atan2(u, v)) + 360) % 360


def interp(T, vals, t):
    for i in range(len(T) - 1):
        if T[i] <= t <= T[i + 1]:
            a, b = vals[i], vals[i + 1]
            if a is None or b is None:
                return a if a is not None else b
            f = (t - T[i]) / (T[i + 1] - T[i])
            return a + f * (b - a)
    return None


def get_json(url, params, timeout=20, tries=2):
    """GET que devuelve JSON. Con conexiones de satélite un corte suelto es normal: se reintenta una vez
    (tras 3 s) si no hay respuesta, llega cortada o el servidor está ocupado (429 / 5xx). Un error del
    propio servidor (400…) se devuelve con su explicación, no solo «Bad Request»."""
    import urllib.error
    q = urllib.parse.urlencode(params)
    host = urllib.parse.urlparse(url).netloc
    req = urllib.request.Request(f"{url}?{q}", headers={"User-Agent": "metocean-widget/2.0"})
    for k in range(tries):
        last = k + 1 >= tries
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            reason = ""
            try:
                reason = str(json.loads(e.read().decode("utf-8", "replace")).get("reason") or "")
            except Exception:                            # noqa: BLE001
                pass
            if e.code in (429, 500, 502, 503, 504) and not last:
                time.sleep(3 * (k + 1))
                continue
            raise OSError(f"{host}: HTTP {e.code}" + (f" — {reason[:120]}" if reason else "")) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, ValueError) as e:
            if not last:
                time.sleep(3)
                continue
            why = getattr(e, "reason", None) or e
            raise OSError(f"{host}: {str(why)[:120] or 'no answer'}") from None


def fdm(v, pos, neg, degw):
    """Grados y minutos náuticos: 19°03.96'N"""
    h = pos if v >= 0 else neg
    v = abs(v)
    d = int(v)
    m = (v - d) * 60
    if round(m, 2) >= 60:
        d, m = d + 1, 0.0
    return f"{d:0{degw}d}°{m:05.2f}'{h}"


def fpos(lat, lon):
    return f"{fdm(lat, 'N', 'S', 2)}  {fdm(lon, 'E', 'W', 3)}"


def km(lat1, lon1, lat2, lon2):
    dlon = ((lon2 - lon1 + 180) % 360) - 180
    x = math.radians(dlon) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6371.0 * math.hypot(x, y)


# ------------------------------------------- precisión de la ubicación ---
# Los modelos dan un valor por celda (de ~5 a ~25 km según la variable). En
# vez de tomar solo la celda donde cae el punto, se piden también las celdas
# vecinas y se interpola por distancia inversa al punto exacto (como hace
# Windy). Las celdas de tierra (sin datos marinos) se descartan.
SAMPLE_OFF = 0.07      # grados alrededor del punto para alcanzar las celdas vecinas


def sample_points(lat, lon):
    pts = [(lat, lon)]
    for dy in (-SAMPLE_OFF, SAMPLE_OFF):
        for dx in (-SAMPLE_OFF, SAMPLE_OFF):
            pts.append((max(-89.9, min(89.9, lat + dy)), ((lon + dx + 180) % 360) - 180))
    return pts


def get_multi(url, params, pts):
    p = dict(params)
    p["latitude"] = ",".join(f"{a:.5f}" for a, _ in pts)
    p["longitude"] = ",".join(f"{b:.5f}" for _, b in pts)
    r = get_json(url, p)
    return r if isinstance(r, list) else [r]


def _wavg(items):
    items = [(w, v) for w, v in items if isinstance(v, (int, float))]
    if not items:
        return None
    sw = sum(w for w, _ in items)
    return sum(w * v for w, v in items) / sw


def merge_series(series, weights, pairs):
    """series: lista de dicts {variable: [valores]} de igual longitud.
    pairs: (magnitud, dirección, modo). modo 'vector' promedia el vector
    (corrientes); modo 'dir' promedia solo la dirección (olas, viento)."""
    n = len(series[0].get("time", [])) or max(len(v) for v in series[0].values())
    dir_keys = {dk for _, dk, _ in pairs}
    keys = set().union(*series) - dir_keys - {"time"}
    out = {}
    for k in keys:
        cols = [(w, s.get(k) or [None] * n) for s, w in zip(series, weights)]
        out[k] = [_wavg([(w, c[i]) for w, c in cols]) for i in range(n)]
    for mag, dk, mode in pairs:
        mags, dirs = [], []
        for i in range(n):
            u = v = sw = 0.0
            for s, w in zip(series, weights):
                m_ = (s.get(mag) or [None] * n)[i]
                d_ = (s.get(dk) or [None] * n)[i]
                if m_ is None or d_ is None:
                    continue
                r = math.radians(d_)
                k_ = w * (m_ if mode == "vector" else max(m_, 1e-6))
                u += k_ * math.sin(r)
                v += k_ * math.cos(r)
                sw += w
            if sw == 0:
                mags.append(None if mode == "vector" else out.get(mag, [None] * n)[i])
                dirs.append(None)
                continue
            dirs.append((math.degrees(math.atan2(u, v)) + 360) % 360)
            mags.append(math.hypot(u, v) / sw if mode == "vector" else out[mag][i])
        out[mag], out[dk] = mags, dirs
    if "time" in series[0]:
        out["time"] = series[0]["time"]
    return out


def combine(results, lat, lon, block, pairs, presence=()):
    seen, cells = set(), []
    for r in results:
        glat, glon = r.get("latitude", lat), r.get("longitude", lon)
        key = (round(glat, 3), round(glon, 3))
        if key in seen:
            continue
        seen.add(key)
        b = dict(r.get(block) or {})
        if block == "current":
            b = {k: [v] for k, v in b.items()}
        if presence and not any(x is not None for k in presence for x in (b.get(k) or [])):
            continue                                  # celda de tierra
        dist = km(lat, lon, glat, glon)
        cells.append((b, 1.0 / max(dist, 0.3) ** 2, dist))
    base = dict(results[0])
    if not cells:
        base[block] = {}
        return base, {"n": 0, "near": None}
    merged = merge_series([c[0] for c in cells], [c[1] for c in cells], pairs)
    if block == "current":
        merged = {k: (v[0] if isinstance(v, list) and v else None) for k, v in merged.items()}
    base[block] = merged
    return base, {"n": len(cells), "near": min(c[2] for c in cells)}



# ====================================================================== core_tide.py ===
import faulthandler
import http.server
import json
import math
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

# ------------------------------------------- calibración con la tabla ---
_RE_DATE = re.compile(r"(\d{1,2})[/.\-](\d{1,2})(?:[/.\-](\d{2,4}))?")
# (después de la hora: con / o -, o con puntos y año; «1.6» a secas es una altura, no una fecha)
_RE_DATE_AFTER = re.compile(r"(?<![\d.,])(?:(\d{1,2})[/\-](\d{1,2})(?:[/\-](\d{2,4}))?|(\d{1,2})\.(\d{1,2})\.(\d{2,4}))(?![\d])")
_RE_TIME = re.compile(r"(?<![\d.,])(\d{1,2})[:h](\d{2})(?![\d])")
_RE_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")


def parse_tide_table(text, off, t_min, t_max):
    """Lee líneas como «11/6/2026 03:58 1.6 m», «06/11 03:58 1,6» o «03:58 1.6».
    Acepta día/mes o mes/día: elige la fecha que cae dentro de los datos.
    Las horas se toman en la hora local del punto. Sin fecha = hoy (y si la
    hora retrocede respecto a la línea anterior, se pasa al día siguiente)."""
    today = datetime.fromtimestamp(time.time() + off, timezone.utc).date()
    out, cur_day, last_min, dated = [], None, None, False
    for line in text.splitlines():
        tm = _RE_TIME.search(line)
        if not tm:
            # TotalTide (HWLW): la fecha va sola en una línea y debajo «High 00:54 4.3 m»
            dm = re.fullmatch(r"\s*(?:[A-Za-z]{3,9}\.?,?\s+)?(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\s*", line)
            if dm:
                a, b, y = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
                y += 2000 if y < 100 else 0
                for dd, mo in ((a, b), (b, a)):
                    try:
                        cand = datetime(y, mo, dd, 12, tzinfo=timezone.utc).timestamp() - off
                    except ValueError:
                        continue
                    if t_min - 86400 <= cand <= t_max + 86400:
                        cur_day, last_min, dated = datetime(y, mo, dd).date(), None, True
                        break
            continue
        hh, mm = int(tm.group(1)), int(tm.group(2))
        rest = line[tm.end():]
        dm = _RE_DATE.search(line[:tm.start()])
        if not dm:                                   # la fecha DESPUÉS de la hora («03:58 30/11/2026 1.6 m»):
            dm = _RE_DATE_AFTER.search(rest)         #  se quita del resto, para no leer el día como altura
            if dm:
                rest = rest[:dm.start()] + " " + rest[dm.end():]
        nums = [n for n in _RE_NUM.findall(rest)]
        if not nums or hh > 23 or mm > 59:
            continue
        h = float(nums[0].replace(",", "."))
        day = None
        if dm:
            g = [x for x in dm.groups() if x is not None]
            a, b = int(g[0]), int(g[1])
            y = int(g[2]) if len(g) > 2 else today.year
            if y < 100:
                y += 2000
            for dd, mo in ((a, b), (b, a)):          # día/mes o mes/día
                try:
                    cand = datetime(y, mo, dd, hh, mm, tzinfo=timezone.utc).timestamp() - off
                except ValueError:
                    continue
                if t_min - 86400 <= cand <= t_max + 86400:
                    day = datetime(y, mo, dd).date()
                    break
            if day is None:
                continue
            cur_day = day
        else:
            cur_day = cur_day or today
            if not dated and last_min is not None and hh * 60 + mm < last_min:
                cur_day = cur_day + timedelta(days=1)
            day = cur_day
        last_min = hh * 60 + mm
        t = datetime(day.year, day.month, day.day, hh, mm, tzinfo=timezone.utc).timestamp() - off
        out.append((t, h))
    return out


def fit_tide(model_ext, obs):
    """Empareja cada PM/BM de la tabla con la del modelo más cercana (±4 h) y
    calcula: desfase horario (mediana), amplitud y nivel (regresión lineal)."""
    pairs = []
    for t_o, h_o in obs:
        best = min(model_ext, key=lambda e: abs(e[0] - t_o), default=None)
        if best and abs(best[0] - t_o) <= 4 * 3600:
            pairs.append((t_o, h_o, best[0], best[1], best[2]))
    if len(pairs) < 2:
        return None
    dts = sorted((p[0] - p[2]) / 60 for p in pairs)
    n = len(dts)
    dt = dts[n // 2] if n % 2 else (dts[n // 2 - 1] + dts[n // 2]) / 2
    hm = [p[3] for p in pairs]
    ho = [p[1] for p in pairs]
    mm, mo = sum(hm) / n, sum(ho) / n
    var = sum((x - mm) ** 2 for x in hm)
    kinds = {p[4] for p in pairs}
    if len(kinds) == 2 and var > 0.05:
        a = sum((x - mm) * (y - mo) for x, y in zip(hm, ho)) / var
        a = max(0.3, min(3.0, a))
    else:
        a = 1.0                                     # solo PM o solo BM: no se puede saber la amplitud
    b = mo - a * mm
    err_t = sum(abs((p[0] - p[2]) / 60 - dt) for p in pairs) / n
    err_h = sum(abs(p[1] - (a * p[3] + b)) for p in pairs) / n
    return {"dt": dt, "scale": a, "dz": b, "n": n, "err_t": err_t, "err_h": err_h,
            "amp_ok": a != 1.0 or len(kinds) == 2}


# ------------------------------------------- marea: análisis armónico ---
# Con las alturas horarias de TotalTide (pestaña Heights, 15-30 días) se calculan las constantes
# armónicas del puerto y la marea se predice para cualquier fecha con la misma forma de curva.
# Convenciones de Doodson/Foreman: V = Σ n·(τ, s, h, p, N', p1) + fase; correcciones nodales f, u
# (Schureman). Las fases g son de Greenwich, así que valen para cualquier año.
_HC = {   # nombre: (τ, s, h, p, N', p1), fase en ciclos, tipo de corrección nodal
    "M2": ((2, 0, 0, 0, 0, 0), 0.0, "M2"),
    "S2": ((2, 2, -2, 0, 0, 0), 0.0, ""),
    "N2": ((2, -1, 0, 1, 0, 0), 0.0, "M2"),
    "K2": ((2, 2, 0, 0, 0, 0), 0.0, "K2"),
    "K1": ((1, 1, 0, 0, 0, 0), 0.25, "K1"),
    "O1": ((1, -1, 0, 0, 0, 0), -0.25, "O1"),
    "P1": ((1, 1, -2, 0, 0, 0), -0.25, ""),
    "Q1": ((1, -2, 0, 1, 0, 0), -0.25, "O1"),
    "2N2": ((2, -2, 0, 2, 0, 0), 0.0, "M2"),
    "MU2": ((2, -2, 2, 0, 0, 0), 0.0, "M2"),
    "NU2": ((2, -1, 2, -1, 0, 0), 0.0, "M2"),
    "L2": ((2, 1, 0, -1, 0, 0), 0.5, "M2"),
    "T2": ((2, 2, -3, 0, 0, 1), 0.0, ""),
    "J1": ((1, 2, 0, -1, 0, 0), 0.25, "J1"),
    "OO1": ((1, 3, 0, 0, 0, 0), 0.25, "OO1"),
    "2Q1": ((1, -3, 0, 2, 0, 0), -0.25, "O1"),
    "M3": ((3, 0, 0, 0, 0, 0), 0.5, "M3"),
    "MK3": ((3, 1, 0, 0, 0, 0), 0.25, "MK3"),
    "M4": ((4, 0, 0, 0, 0, 0), 0.0, "M4"),
    "MS4": ((4, 2, -2, 0, 0, 0), 0.0, "M2"),
    "MN4": ((4, -1, 0, 1, 0, 0), 0.0, "M4"),
    "S4": ((4, 4, -4, 0, 0, 0), 0.0, ""),
    "M6": ((6, 0, 0, 0, 0, 0), 0.0, "M6"),
    "2MS6": ((6, 2, -2, 0, 0, 0), 0.0, "M4"),
    "2MN6": ((6, -1, 0, 1, 0, 0), 0.0, "M6"),
    "M8": ((8, 0, 0, 0, 0, 0), 0.0, "M8"),
    # largo periodo y más aguas someras (puertos con mareas deformadas, como Mumbai)
    "MSF": ((0, 2, -2, 0, 0, 0), 0.0, "MSF"),
    "MM": ((0, 1, 0, -1, 0, 0), 0.0, "MM"),
    "MO3": ((3, -1, 0, 0, 0, 0), -0.25, "MO3"),
    "SO3": ((3, 1, -2, 0, 0, 0), -0.25, "O1"),
    "SK3": ((3, 3, -2, 0, 0, 0), 0.25, "K1"),
    "2SM6": ((6, 4, -4, 0, 0, 0), 0.0, "M2"),
    "MSN6": ((6, 1, -2, 1, 0, 0), 0.0, "M4"),
    "3MS8": ((8, 2, -2, 0, 0, 0), 0.0, "M6"),
}
# orden de importancia: se añaden mientras la duración de los datos permita separarlas (Rayleigh)
_HC_ORDER = ["M2", "K1", "S2", "O1", "N2", "M4", "MS4", "MN4", "M6", "Q1", "2N2", "MU2", "NU2",
             "L2", "J1", "OO1", "2MS6", "MK3", "M3", "2Q1", "2MN6", "S4", "M8", "MSF", "MO3", "SO3",
             "2SM6", "3MS8", "MM", "SK3", "MSN6", "P1", "K2", "T2"]
# si no hay días suficientes para separarlas, van atadas a su vecina (relación de equilibrio)
_HC_TIES = {"P1": ("K1", 0.331), "K2": ("S2", 0.272), "T2": ("S2", 0.059), "N2": ("M2", 0.194),
            "Q1": ("O1", 0.194), "2N2": ("M2", 0.026), "NU2": ("M2", 0.038), "MN4": ("M4", 0.33)}
_J2000 = 946728000.0                      # 2000-01-01 12:00 UTC


def _astro(t):
    """Argumentos astronómicos (grados) en el instante t (unix)."""
    dh = (t - _J2000) / 3600.0
    T = dh / 876600.0                     # siglos julianos
    s = 218.3164477 + 481267.88123421 * T
    h = 280.46646 + 36000.76983 * T
    p = 83.3532465 + 4069.0137287 * T
    N = 125.04452 - 1934.136261 * T
    p1 = 282.94 + 1.7192 * T
    tau = 15.0 * dh + h - s
    return tau, s, h, p, N, p1


def _nodal(kind, N):
    """Factor f y fase u (grados) por el ciclo nodal de 18,6 años."""
    if not kind:
        return 1.0, 0.0
    r = math.radians
    c1, c2, c3 = math.cos(r(N)), math.cos(r(2 * N)), math.cos(r(3 * N))
    s1, s2, s3 = math.sin(r(N)), math.sin(r(2 * N)), math.sin(r(3 * N))
    fM2, uM2 = 1.0004 - 0.0373 * c1 + 0.0002 * c2, -2.14 * s1
    if kind == "M2":
        return fM2, uM2
    if kind == "M3":
        return fM2 ** 1.5, 1.5 * uM2
    if kind == "M4":
        return fM2 ** 2, 2 * uM2
    if kind == "M6":
        return fM2 ** 3, 3 * uM2
    if kind == "M8":
        return fM2 ** 4, 4 * uM2
    fK1 = 1.0060 + 0.1150 * c1 - 0.0088 * c2 + 0.0006 * c3
    uK1 = -8.86 * s1 + 0.68 * s2 - 0.07 * s3
    if kind == "K1":
        return fK1, uK1
    if kind == "MK3":
        return fM2 * fK1, uM2 + uK1
    if kind == "MSF":
        return fM2, -uM2
    if kind == "MM":
        return 1.0 - 0.1300 * c1 + 0.0013 * c2, 0.0
    fO1 = 1.0089 + 0.1871 * c1 - 0.0147 * c2 + 0.0014 * c3
    uO1 = 10.80 * s1 - 1.34 * s2 + 0.19 * s3
    if kind == "O1":
        return fO1, uO1
    if kind == "MO3":
        return fM2 * fO1, uM2 + uO1
    if kind == "K2":
        return 1.0241 + 0.2863 * c1 + 0.0083 * c2 - 0.0015 * c3, -17.74 * s1 + 0.68 * s2 - 0.04 * s3
    if kind == "J1":
        return 1.1029 + 0.1676 * c1 - 0.0170 * c2 + 0.0016 * c3, -12.94 * s1 + 1.34 * s2 - 0.19 * s3
    if kind == "OO1":
        return 1.1027 + 0.6504 * c1 + 0.0317 * c2 - 0.0014 * c3, -36.68 * s1 + 4.02 * s2 - 0.57 * s3
    return 1.0, 0.0


def _speed(name):
    """Velocidad angular (grados/hora) de una componente."""
    n = _HC[name][0]
    rates = (14.4920521, 0.5490165, 0.0410686, 0.0046418, 0.0022064, 0.0000020)
    return sum(a * b for a, b in zip(n, rates))


def _harm_terms(t, names):
    """Para cada componente: (f·cos(V+u), f·sin(V+u)) en el instante t."""
    tau, s, h, p, N, p1 = _astro(t)
    args = (tau, s, h, p, -N, p1)
    out = {}
    for nm in names:
        n, ph, kind = _HC[nm]
        V = sum(a * b for a, b in zip(n, args)) + 360.0 * ph
        f, u = _nodal(kind, N)
        a = math.radians(V + u)
        out[nm] = (f * math.cos(a), f * math.sin(a))
    return out


def _solve(A, b):
    """Sistema lineal pequeño por eliminación de Gauss con pivote."""
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[piv][c]) < 1e-12:
            return None
        M[c], M[piv] = M[piv], M[c]
        for r in range(c + 1, n):
            k = M[r][c] / M[c][c]
            if k:
                for j in range(c, n + 1):
                    M[r][j] -= k * M[c][j]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (M[r][n] - sum(M[r][j] * x[j] for j in range(r + 1, n))) / M[r][r]
    return x


def harm_fit(obs):
    """Mínimos cuadrados: alturas (t, h) → constantes {nombre: (amplitud, fase g)} + nivel medio."""
    obs = sorted(obs)
    if len(obs) < 24:
        return None
    span_h = (obs[-1][0] - obs[0][0]) / 3600.0
    if span_h < 24:
        return None
    dt_h = sorted((b[0] - a[0]) / 3600.0 for a, b in zip(obs, obs[1:]))[len(obs) // 2] or 1.0
    nyq = 180.0 / dt_h                                   # no se puede resolver más rápido que esto
    chosen = []
    for k, nm in enumerate(_HC_ORDER):
        w = _speed(nm)
        if w >= nyq * 0.95:
            continue
        ray = 1.0 if k < 9 or span_h >= 25 * 24 else 1.3                    # las menores piden más días (si no, se confunden)
        if all(abs(w - _speed(o)) * span_h / 360.0 >= ray for o in chosen):
            chosen.append(nm)
    tied = {nm: _HC_TIES[nm] for nm in _HC_TIES if nm not in chosen and _HC_TIES[nm][0] in chosen
            and _speed(nm) < nyq * 0.95}
    names = chosen + list(tied)
    m = 1 + 2 * len(chosen)
    ATA = [[0.0] * m for _ in range(m)]
    ATy = [0.0] * m
    rows = []
    for t, y in obs:
        tr = _harm_terms(t, names)
        row = [1.0]
        for nm in chosen:
            c, s = tr[nm]
            for tn, (base, ratio) in tied.items():     # la atada suma con la misma fase de Greenwich
                if base == nm:
                    c += ratio * tr[tn][0]
                    s += ratio * tr[tn][1]
            row += [c, s]
        rows.append((row, y))
        for i in range(m):
            ri = row[i]
            if ri:
                ATy[i] += ri * y
                Ai = ATA[i]
                for j in range(i, m):
                    Ai[j] += ri * row[j]
    for i in range(m):
        for j in range(i):
            ATA[i][j] = ATA[j][i]
        ATA[i][i] += 1e-9
    x = _solve(ATA, ATy)
    if x is None:
        return None
    const = {}
    for k, nm in enumerate(chosen):
        a, b = x[1 + 2 * k], x[2 + 2 * k]
        const[nm] = [math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360]
    for tn, (base, ratio) in tied.items():
        const[tn] = [const[base][0] * ratio, const[base][1]]
    res = [y - sum(r * xx for r, xx in zip(row, x)) for row, y in rows]
    rms = math.sqrt(sum(e * e for e in res) / len(res))
    return {"z0": x[0], "const": const, "span_d": span_h / 24.0, "n": len(obs), "rms": rms,
            "maxerr": max(abs(e) for e in res), "t0": obs[0][0], "t1": obs[-1][0],
            "fitted": chosen, "tied": list(tied)}


def harm_predict(H, t):
    tr = _harm_terms(t, list(H["const"]))
    v = H["z0"]
    for nm, (A, g) in H["const"].items():
        c, s = tr[nm]
        gr = math.radians(g)
        v += A * (c * math.cos(gr) + s * math.sin(gr))     # A·f·cos(V + u − g)
    return v


def harm_shift(H, dt_min, scale, dz, name=None):
    """Puerto secundario: las constantes de H desplazadas dt_min, con la amplitud × scale y el nivel
    corregido (h' = scale·h(t − dt) + dz). Sirve para crear un puerto solo con pleamares y bajamares."""
    const = {nm: (A * scale, (g + _speed(nm) * dt_min / 60.0) % 360.0) for nm, (A, g) in H["const"].items()}
    out = dict(H, const=const, z0=H["z0"] * scale + dz)
    if name:
        out["name"] = name
    return out


def extremes_of(pts):
    """Pleamares y bajamares (t, h, tipo) de una serie regular, con ajuste parabólico."""
    ext = []
    for k in range(1, len(pts) - 1):
        a, b, c = pts[k - 1][1], pts[k][1], pts[k + 1][1]
        if (b > a and b >= c) or (b < a and b <= c):
            den = a - 2 * b + c
            x = 0.5 * (a - c) / den if den else 0.0
            step = pts[k + 1][0] - pts[k][0]
            ext.append((pts[k][0] + x * step, b - 0.25 * (a - c) * x, "H" if b > a else "L"))
    return ext


def secondary_fit(H, obs):
    """Ajusta el puerto H a una tabla de pleamares/bajamares (t, h). Devuelve el ajuste de fit_tide o None."""
    if len(obs) < 4:
        return None
    a, b = int(min(t for t, _ in obs)) - 6 * 3600, int(max(t for t, _ in obs)) + 6 * 3600
    pts = [(t, harm_predict(H, t)) for t in range(a, b + 1, 600)]
    return fit_tide(extremes_of(pts), obs)


def parse_heights(text, off):
    """Alturas de TotalTide (pestaña Heights): una línea de fecha y debajo «HH:MM  altura».
    También vale «fecha hora altura» en la misma línea. Decide solo si la fecha es día/mes o mes/día."""
    lines = text.splitlines()
    dates = [_RE_DATE.search(ln) for ln in lines]
    pairs = [(int(m.group(1)), int(m.group(2))) for m in dates if m]
    order = None
    if any(a > 12 for a, _ in pairs):
        order = "dm"
    elif any(b > 12 for _, b in pairs):
        order = "md"
    else:                                   # ambiguo: la que avance de día en día
        def steps(o):
            ds = []
            for m in dates:
                if not m:
                    continue
                a, b = int(m.group(1)), int(m.group(2))
                y = int(m.group(3)) if m.group(3) else datetime.now().year
                y += 2000 if y < 100 else 0
                try:
                    ds.append(datetime(y, b, a) if o == "dm" else datetime(y, a, b))
                except ValueError:
                    return 99
            return sum(1 for x, z in zip(ds, ds[1:]) if (z - x).days not in (0, 1))
        order = "md" if steps("md") <= steps("dm") else "dm"
    out, day = [], None
    for ln, dm in zip(lines, dates):
        tm = _RE_TIME.search(ln)
        if dm and (not tm or dm.start() < tm.start()):
            a, b = int(dm.group(1)), int(dm.group(2))
            y = int(dm.group(3)) if dm.group(3) else datetime.now().year
            y += 2000 if y < 100 else 0
            try:
                day = datetime(y, b, a) if order == "dm" else datetime(y, a, b)
            except ValueError:
                day = None
        if not tm or day is None:
            continue
        hh, mi = int(tm.group(1)), int(tm.group(2))
        nums = _RE_NUM.findall(ln[tm.end():])
        if not nums or hh > 23 or mi > 59:
            continue
        t = datetime(day.year, day.month, day.day, hh, mi, tzinfo=timezone.utc).timestamp() - off
        out.append((t, float(nums[0].replace(",", "."))))
    out.sort()
    return [p for k, p in enumerate(out) if k == 0 or p[0] != out[k - 1][0]]


def tt_header(text):
    """Nombre y posición del puerto de la cabecera de TotalTide: «4358A Bandra» / «19°02'N 72°49'E»."""
    name = pos = None
    for ln in text.splitlines()[:8]:
        m = re.match(r"\s*\d{3,5}[A-Z]?\s+([^\d].*?)\s*$", ln)
        if m and not name:
            name = m.group(1)
        m = re.search(r"(\d{1,2})\s*[^\d\s]{1,3}\s*(\d{1,2}(?:\.\d+)?)\s*'?\s*([NS])\s+"
                      r"(\d{1,3})\s*[^\d\s]{1,3}\s*(\d{1,2}(?:\.\d+)?)\s*'?\s*([EW])", ln)
        if m and not pos:
            la = (int(m.group(1)) + float(m.group(2)) / 60) * (1 if m.group(3) == "N" else -1)
            lo = (int(m.group(4)) + float(m.group(5)) / 60) * (1 if m.group(6) == "E" else -1)
            pos = (round(la, 4), round(lo, 4))
    return name, pos


def looks_like_heights(obs):
    """¿Son alturas a intervalos regulares (no solo pleamares y bajamares)?"""
    if len(obs) < 36:
        return False
    gaps = sorted(b[0] - a[0] for a, b in zip(obs, obs[1:]))
    return gaps[len(gaps) // 2] <= 3 * 3600


PORT_RADIUS_KM = 30                       # radio del modo automático de puertos de marea


def nearest_port(ports, lat, lon, radius_km=30):
    best = None
    for p in ports or []:
        try:
            dkm = km(lat, lon, p["lat"], p["lon"])
        except (KeyError, TypeError):
            continue
        if dkm <= radius_km and (best is None or dkm < best[0]):
            best = (dkm, p)
    return best[1] if best else None




# ------------------------------------------------- marea llevada a la posición del barco
# La marea no viaja en línea recta desde la estación hasta el barco: llega del océano y avanza por la
# plataforma según las líneas cotidales, y su amplitud cambia. Por eso no se calcula con distancia ÷
# velocidad: se compara el MODELO (Open-Meteo / SMOC) en la estación y en el barco y de ahí salen, por
# especies (semidiurna y diurna), el desfase y el factor de amplitud, que se aplican a las constantes
# armónicas de la estación (que son las buenas). Los errores del modelo se cancelan en buena parte porque
# se compara el modelo consigo mismo.
#
# Y la estación de referencia no es la más cercana sino la que representa el mar abierto: se compara su
# marea con el modelo en el agua de al lado; en una bahía, un estuario o junto a un río la marea llega
# amplificada (o amortiguada), con retraso y deformada (armónicos de aguas someras: M4, MS4…).

W_K1, W_M2, W_M4 = 15.0410686, 28.9841042, 57.9682084     # °/h
TIDE_REF_KM = 400                    # estaciones que se tienen en cuenta alrededor del punto
XFER_MIN_KM = 3.0                    # más cerca que esto: la de la estación tal cual
OPEN_RATIO = (0.70, 1.40)            # amplitud estación / modelo al lado: fuera de esto, abrigada
OPEN_LAG_MIN = 40.0                  # retraso de la pleamar respecto al modelo al lado
OPEN_DISTORT = 0.10                  # armónicos de aguas someras (M4+MS4+…) / M2


def _wrap180(a):
    return (a + 180.0) % 360.0 - 180.0


def band_fit(pts):
    """Ajuste por especies de una serie horaria [(t, h)]: nivel medio + onda diurna (K1) + semidiurna (M2)
    + cuartodiurna (M4). Fases referidas al mismo origen para todas las series (comparables entre sí).
    Devuelve {"z0", 1: (A, φ°), 2: (A, φ°), 4: (A, φ°), "rms", "std", "t0", "t1"} o None."""
    pts = [(t, v) for t, v in pts if v is not None]
    if len(pts) < 48:
        return None
    rows = []
    for t, v in pts:
        h = (t - _J2000) / 3600.0
        r = [1.0]
        for w in (W_K1, W_M2, W_M4):
            a = math.radians((w * h) % 360.0)
            r += [math.cos(a), math.sin(a)]
        rows.append((r, v))
    n = 7
    A = [[sum(r[i] * r[j] for r, _ in rows) for j in range(n)] for i in range(n)]
    b = [sum(r[i] * v for r, v in rows) for i in range(n)]
    x = _solve(A, b)
    if x is None:
        return None
    out = {"z0": x[0], "t0": pts[0][0], "t1": pts[-1][0]}
    for k, i in ((1, 1), (2, 3), (4, 5)):
        c, s = x[i], x[i + 1]
        out[k] = (math.hypot(c, s), math.degrees(math.atan2(s, c)) % 360.0)
    res = [v - sum(xi * ri for xi, ri in zip(x, r)) for r, v in rows]
    mean = sum(v for _, v in rows) / len(rows)
    out["rms"] = math.sqrt(sum(e * e for e in res) / len(res))
    out["std"] = math.sqrt(sum((v - mean) ** 2 for _, v in rows) / len(rows))
    return out


def _common(a, b):
    """Las dos series recortadas al tramo de tiempo que tienen en común."""
    a = [(t, v) for t, v in a if v is not None]
    b = [(t, v) for t, v in b if v is not None]
    if not a or not b:
        return [], []
    t0, t1 = max(a[0][0], b[0][0]), min(a[-1][0], b[-1][0])
    return [p for p in a if t0 <= p[0] <= t1], [p for p in b if t0 <= p[0] <= t1]


def _overtides(H):
    """Armónicos de aguas someras (especie 3 o más) respecto a M2: marea deformada por el poco fondo."""
    c = H.get("const") or {}
    m2 = (c.get("M2") or (0.0, 0.0))[0]
    if m2 < 0.05:
        return 0.0
    return sum(A for nm, (A, _g) in c.items() if nm in _HC and _HC[nm][0][0] >= 3) / m2


def station_check(H, model_pts, near_km=None):
    """Cómo es la marea de la estación frente al modelo en el agua de al lado: {"ratio" (amplitud estación /
    modelo), "lag" (min, + = la estación va retrasada), "distort" (armónicos de aguas someras / M2), "near"}.
    El veredicto (costa abierta o abrigada) lo da judge_stations, comparando las estaciones entre sí."""
    times = [t for t, v in model_pts if v is not None]
    ms = band_fit(model_pts)
    if ms is None or ms[2][0] < 0.02 or not times:
        return None
    sf = band_fit([(t, harm_predict(H, t)) for t in times])
    if sf is None:
        return None
    return {"ratio": sf[2][0] / ms[2][0], "lag": _wrap180(sf[2][1] - ms[2][1]) / W_M2 * 60.0,
            "distort": _overtides(H), "near": near_km}


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return None if not n else xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def judge_stations(checks):
    """Veredicto de cada estación. Cerca de la costa el modelo suele quedarse corto (o ir algo retrasado)
    en TODAS las estaciones por igual: por eso la amplitud y la hora se miden respecto a las demás estaciones
    de la zona (las de curva limpia), no respecto al modelo. La deformación por poco fondo (M4, MS4…) sí es
    propia de cada estación: una curva deformada es de bahía, estuario o río."""
    clean = [c for c in checks.values() if c["distort"] <= OPEN_DISTORT] or list(checks.values())
    r_ref = _median([c["ratio"] for c in clean]) or 1.0
    l_ref = _median([c["lag"] for c in clean]) or 0.0
    for c in checks.values():
        rel, dl = c["ratio"] / r_ref, c["lag"] - l_ref
        why = []
        if rel > OPEN_RATIO[1]:
            why.append(f"tide amplified ×{rel:.1f} vs the other stations (bay, estuary or river mouth)")
        elif rel < OPEN_RATIO[0]:
            why.append(f"tide damped ×{rel:.1f} vs the other stations (sheltered)")
        if abs(dl) > OPEN_LAG_MIN:
            why.append(f"high water {abs(dl):.0f} min {'later' if dl > 0 else 'earlier'} than the other stations")
        if c["distort"] > OPEN_DISTORT:
            why.append(f"curve distorted by shallow water ({c['distort'] * 100:.0f} % overtides)")
        q = (math.exp(-(math.log(max(rel, 1e-3)) / 0.40) ** 2) * math.exp(-(dl / 50.0) ** 2)
             * math.exp(-(c["distort"] / 0.12) ** 2))
        if c.get("near") is not None and c["near"] > 25:      # el agua «de al lado» está lejos
            q *= 0.7
        c.update(open=not why, q=q, why=why, rel=rel, dlag=dl)
    return checks


def assess_stations(ports, lat, lon, refs, max_km=TIDE_REF_KM):
    """Todas las estaciones con constantes a menos de max_km, medidas y juzgadas: {nombre: comprobación}."""
    checks = {}
    for p in ports or []:
        try:
            d = km(lat, lon, p["lat"], p["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not p.get("const") or d > max_km:
            continue
        ref = (refs or {}).get(p.get("name"))
        chk = station_check(p, ref["series"], ref.get("near")) if ref and ref.get("series") else None
        if chk is not None:
            chk["km"] = d
            checks[p["name"]] = chk
    return judge_stations(checks) if checks else {}


def carry_to(H, model_st, model_here):
    """Constantes de la estación llevadas al punto: por especies, el desfase y el factor de amplitud que
    da el modelo entre los dos sitios. Devuelve (H nuevo, info) o (None, motivo)."""
    a, b = _common(model_st, model_here)
    ms, mv = band_fit(a), band_fit(b)
    if ms is None or mv is None:
        return None, "no model tide at one of the two points"
    if ms[2][0] < 0.02 or mv[2][0] < 0.02:
        return None, "model tide too small to compare"
    for f in (ms, mv):
        if f["std"] > 0 and f["rms"] / f["std"] > 0.45:
            return None, "model tide too irregular to compare"
    r2 = max(0.3, min(3.0, mv[2][0] / ms[2][0]))
    dg2 = _wrap180(mv[2][1] - ms[2][1])
    if ms[1][0] > 0.03 and mv[1][0] > 0.03:
        r1 = max(0.3, min(3.0, mv[1][0] / ms[1][0]))
        dg1 = _wrap180(mv[1][1] - ms[1][1])
    else:                                                       # diurna casi nula: misma hora que la semidiurna
        r1, dg1 = r2, dg2 * W_K1 / W_M2
    const = {}
    for nm, (A, g) in (H.get("const") or {}).items():
        sp = _HC[nm][0][0] if nm in _HC else 2
        if sp == 0:
            const[nm] = (A, g)
        elif sp == 1:
            const[nm] = (A * r1, (g + dg1) % 360.0)
        else:                                                   # semidiurnas y sus armónicos: mismo retraso
            const[nm] = (A * r2, (g + dg2 * sp / 2.0) % 360.0)
    rz = (mv[1][0] + mv[2][0]) / max(1e-6, ms[1][0] + ms[2][0])
    out = dict(H, const=const, z0=H.get("z0", 0.0) * rz)
    return out, {"lag2": dg2 / W_M2 * 60.0, "lag1": dg1 / W_K1 * 60.0, "r2": r2, "r1": r1, "rz": rz}


def pick_station(ports, lat, lon, refs, max_km=TIDE_REF_KM):
    """La estación de referencia en automático: la más cercana de las de costa abierta; si no hay ninguna,
    la menos abrigada (llevada al punto con el modelo sigue siendo mucho mejor que el modelo solo, que cerca
    de la costa se queda corto). Devuelve (puerto o None, {nombre: comprobación})."""
    checks = assess_stations(ports, lat, lon, refs, max_km)
    best = None
    for p in ports or []:
        chk = checks.get(p.get("name"))
        if chk is None:
            continue
        cost = (0 if chk["open"] else 1e6) + chk["km"] * (1.0 + 1.5 * (1.0 - chk["q"]))
        if best is None or cost < best[0]:
            best = (cost, p)
    return (best[1] if best else None), checks


def tide_reference(ports, mode, lat, lon, raw, xfer=True, fallback_km=30):
    """Qué marea se usa en el punto: (H para predecir o None = modelo, info para mostrar).
    mode: "auto" (mejor estación de costa abierta), "model" o el nombre de una estación."""
    ports = [p for p in (ports or []) if p.get("const")]
    refs = (raw or {}).get("tide_refs") or {}
    info = {"mode": mode, "checks": {}}
    if mode == "model" or not ports:
        return None, info
    near = []
    for p in ports:
        try:
            near.append((km(lat, lon, p["lat"], p["lon"]), p))
        except (KeyError, TypeError, ValueError):
            continue
    near.sort(key=lambda x: x[0])
    if mode == "auto":
        port, info["checks"] = pick_station(ports, lat, lon, refs) if refs else (None, {})
        if port is None:                                        # (aún sin el modelo junto a las estaciones)
            port = next((p for d, p in near if d <= TIDE_REF_KM), None)
            if port is None:
                info["none"] = f"no analysed station within {TIDE_REF_KM} km"
                return None, info
    else:
        port = next((p for p in ports if p.get("name") == mode), None)
        if port is None:
            return None, info
        info["checks"] = assess_stations(ports, lat, lon, refs) if refs else {}
    info["from"] = port.get("name")
    try:
        info["km"] = km(lat, lon, port["lat"], port["lon"])
    except (KeyError, TypeError, ValueError):
        info["km"] = None
    info["check"] = info["checks"].get(port.get("name"))
    here = _model_here(raw)
    ref = refs.get(port.get("name"))
    if not xfer:
        info["xfer_off"] = True
        return port, info
    if info["km"] is not None and info["km"] < XFER_MIN_KM:
        return port, info
    if not here or not ref or not ref.get("series"):
        info["xfer_err"] = "model tide not available yet at both points"
        return port, info
    H2, x = carry_to(port, ref["series"], here)
    if H2 is None:
        info["xfer_err"] = x
        return port, info
    info["xfer"] = x
    return H2, info


def _model_here(raw):
    """Marea del modelo en el punto (la misma serie que se descarga con el oleaje)."""
    h = ((raw or {}).get("marine") or {}).get("hourly") or {}
    T, V = h.get("time") or [], h.get("sea_level_height_msl") or []
    return [(t, v) for t, v in zip(T, V) if v is not None]

# ====================================================================== core_data.py ===
import faulthandler
import http.server
import json
import math
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

# --------------------------------------------------------------- datos ---
MARINE_PAIRS = [("wave_height", "wave_direction", "dir"),
                ("wind_wave_height", "wind_wave_direction", "dir"),
                ("swell_wave_height", "swell_wave_direction", "dir"),
                ("ocean_current_velocity", "ocean_current_direction", "vector")]
WIND_PAIRS = [("wind_speed_10m", "wind_direction_10m", "dir")]

MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
# Modelos de olas que se pueden elegir (nombre en la API de Open-Meteo → nombre, detalle). La corriente del
# modelo, el nivel del mar (marea del modelo) y la temperatura del agua vienen siempre de MeteoFrance SMOC.
WAVE_MODELS = {
    "meteofrance_wave": ("MeteoFrance MFWAM", "8 km · swell and wind sea"),
    "ecmwf_wam": ("ECMWF WAM", "9 km · same family as the ECMWF wind · total sea (swell / wind sea from MFWAM)"),
    "ncep_gfswave025": ("NOAA GFS Wave", "25 km · swell and wind sea"),
}
WAVE_MODEL_DEFAULT = "meteofrance_wave"
PART_VARS = ["wind_wave_height", "wind_wave_period", "wind_wave_direction",
             "swell_wave_height", "swell_wave_period", "swell_wave_direction"]
SEA_MODEL = "meteofrance_currents"
WAVE_VARS = ["wave_height", "wave_period", "wave_direction", "wind_wave_height", "wind_wave_period",
             "wind_wave_direction", "swell_wave_height", "swell_wave_period", "swell_wave_direction"]
SEA_VARS = ["ocean_current_velocity", "ocean_current_direction", "sea_level_height_msl", "sea_surface_temperature"]
MARINE_VARS = [
    "wave_height", "wave_period", "wave_direction",
    "wind_wave_height", "wind_wave_period", "wind_wave_direction",
    "swell_wave_height", "swell_wave_period", "swell_wave_direction",
    "ocean_current_velocity", "ocean_current_direction",
    "sea_level_height_msl", "sea_surface_temperature",
]


# ------------------------------------------------ Copernicus Marine ---
# Corrientes superficiales SMOC (Mercator / Copernicus, 1/12°, horario), la
# misma familia de datos que usa Windy. Da por separado:
#   utotal/vtotal = total (circulación + marea + deriva de las olas)
#   utide/vtide   = corriente de marea (modelo FES2014)
#   uo/vo         = circulación general (sin marea)
# Requiere: pip install copernicusmarine  y una vez:  copernicusmarine login
CMEMS_DS = "cmems_mod_glo_phy_anfc_merged-uv_PT1H-i"
CHART_PAST_H, CHART_NEXT_H = 3, 24      # ventana común de todos los gráficos (horas)
CHART_RANGES = (24, 48, 72, 168)       # 1, 2, 3 días o la semana entera
CHART_DAYS = 7                           # días de pronóstico navegables con ‹ › y ← →
DAY_S = 86400
CHART_L = 54                             # margen izquierdo común: las horas quedan alineadas
HEAD_HOT = 22                            # px desde arriba que hacen aparecer el encabezado


def set_chart_hours(h):
    global CHART_NEXT_H
    CHART_NEXT_H = h if h in CHART_RANGES else 24
MS_TO_KN = 1 / 0.514444


def fetch_cmems(lat, lon):
    import numpy as np
    import copernicusmarine
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    box = 0.13
    ds = copernicusmarine.open_dataset(
        dataset_id=CMEMS_DS,
        variables=["utotal", "vtotal", "utide", "vtide", "uo", "vo"],
        minimum_longitude=lon - box, maximum_longitude=lon + box,
        minimum_latitude=lat - box, maximum_latitude=lat + box,
        start_datetime=(now - timedelta(hours=CHART_PAST_H + 3)).strftime("%Y-%m-%dT%H:%M:%S"),
        end_datetime=(now + timedelta(hours=24 * CHART_DAYS + 3)).strftime("%Y-%m-%dT%H:%M:%S"),
    )
    try:
        if "depth" in ds.dims:
            ds = ds.isel(depth=0)
        times = ds["time"].values
        tsec = [float((t - np.datetime64("1970-01-01T00:00:00")) / np.timedelta64(1, "s")) for t in times]
        lats = [float(x) for x in ds["latitude"].values]
        lons = [float(x) for x in ds["longitude"].values]
        comp = {k: (np.asarray(ds[u].values, dtype=float), np.asarray(ds[v].values, dtype=float))
                for k, (u, v) in {"total": ("utotal", "vtotal"), "tide": ("utide", "vtide"),
                                  "res": ("uo", "vo")}.items()}
    finally:
        try:
            ds.close()
        except Exception:
            pass
    if not tsec:
        return {"ok": False, "msg": "Copernicus: no data for these hours"}
    it = min(range(len(tsec)), key=lambda i: abs(tsec[i] - time.time()))
    when = datetime.fromtimestamp(tsec[it], timezone.utc).strftime("%Y-%m-%d %H:%M")
    # Celdas con dato (mar), ordenadas por distancia; se interpolan las 4 más cercanas
    U0, V0 = comp["total"][0][it], comp["total"][1][it]
    cells = sorted((km(lat, lon, la, lo), i, j)
                   for i, la in enumerate(lats) for j, lo in enumerate(lons)
                   if np.isfinite(U0[i, j]) and np.isfinite(V0[i, j]))[:4]
    if not cells:
        return {"ok": False, "msg": "Copernicus: no sea cells near the point"}

    def at(U, V, ti):
        su = sv = sw = 0.0
        for dist, i, j in cells:
            u, v = U[ti, i, j], V[ti, i, j]
            if not (np.isfinite(u) and np.isfinite(v)):
                continue
            w = 1.0 / max(dist, 0.3) ** 2
            su += w * u
            sv += w * v
            sw += w
        return to_sd(su / sw * MS_TO_KN, sv / sw * MS_TO_KN) if sw else None

    out = {"ok": True, "n": len(cells), "near": cells[0][0], "when": when}
    for k, (U, V) in comp.items():
        out[k] = at(U, V, it)
    out["series"] = [(tsec[ti], at(*comp["total"], ti), at(*comp["tide"], ti)) for ti in range(len(tsec))]
    return out


# ---------------------------------------------- viento medido (METAR) ---
# Observaciones reales de las estaciones meteorológicas de aeropuertos de
# todo el mundo (NOAA Aviation Weather Center, gratis y sin clave).
def fetch_metar(lat, lon, r=1.5):
    bbox = f"{lat - r:.2f},{lon - r:.2f},{lat + r:.2f},{lon + r:.2f}"
    data = get_json("https://aviationweather.gov/api/data/metar",
                    {"bbox": bbox, "format": "json", "hours": 3})
    best = None
    for m in data if isinstance(data, list) else []:
        try:
            mlat, mlon, wspd = float(m["lat"]), float(m["lon"]), m.get("wspd")
        except (KeyError, TypeError, ValueError):
            continue
        if wspd is None:
            continue
        dist = km(lat, lon, mlat, mlon)
        if best is None or dist < best[0]:
            best = (dist, m)
    if not best:
        return None
    dist, m = best
    wdir = m.get("wdir")
    try:
        wdir = float(wdir)
    except (TypeError, ValueError):
        wdir = None                                   # "VRB" = variable
    age = None
    try:
        age = (time.time() - float(m.get("obsTime"))) / 60
    except (TypeError, ValueError):
        pass
    name = (m.get("name") or "").split(",")[0]
    return {"id": m.get("icaoId", "?"), "name": name, "dist": dist, "wdir": wdir,
            "wspd": float(m["wspd"]), "wgst": m.get("wgst"), "age": age}


def fetch_wind_upper(pts, lat, lon):
    """Viento más alto del modelo (100 m de ECMWF o, si no, 80 m) para estimar el de 50 m.
    Petición aparte: si falla, el viento de 10 m no se ve afectado."""
    for z, model in ((100, "ecmwf_ifs"), (80, None)):
        var = f"wind_speed_{z}m"
        try:
            p = {"hourly": var, "past_days": 1, "forecast_days": CHART_DAYS + 1,
                 "wind_speed_unit": "kn", "timeformat": "unixtime", "timezone": "auto"}
            if model:
                p["models"] = model
            res = get_multi("https://api.open-meteo.com/v1/forecast", p, pts)
            times = (res[0].get("hourly") or {}).get("time") or []
            uh, _ = combine(res, lat, lon, "hourly", [], presence=(var,))
            sp = (uh.get("hourly") or {}).get(var) or []
            if times and any(v is not None for v in sp):
                return {"z": z, "time": times, "speed": sp}
        except Exception:                                  # noqa: BLE001
            continue
    return None


WIND_ALPHA = 0.11          # perfil del viento sobre el mar (ley potencial, aire neutro) si no hay datos altos


def wind_ratio_series(d, z_target):
    """Factor 10 m → z_target para cada hora: perfil logarítmico entre 10 m y la altura del modelo
    (100 m / 80 m); sin datos altos, ley potencial sobre el mar."""
    up = d.get("wind_upper")
    pw = (z_target / 10.0) ** WIND_ALPHA
    if not up:
        return lambda t: pw
    T, S = up["time"], up["speed"]
    U10 = {t: s for t, s, _, _ in d.get("wind_series") or []}
    zf = math.log(z_target / 10.0) / math.log(up["z"] / 10.0)
    ratios = {}
    for t, s2 in zip(T, S):
        s1 = U10.get(t)
        if s1 is None or s2 is None or s1 < 1.0:
            continue
        r = (s1 + (s2 - s1) * zf) / s1
        ratios[t] = min(max(r, 0.9), 1.6)                  # sin valores absurdos
    if not ratios:
        return lambda t: pw
    ts = sorted(ratios)

    def f(t):
        i = _bisect_right(ts, t)
        if i == 0:
            return ratios[ts[0]]
        if i >= len(ts):
            return ratios[ts[-1]]
        a, b = ts[i - 1], ts[i]
        u = (t - a) / (b - a) if b > a else 0
        return ratios[a] + (ratios[b] - ratios[a]) * u
    return f


def apply_wind_height(d, z):
    """Pasa el viento (ahora y serie, medio y rachas) de 10 m a z metros. La dirección no cambia.
    Guarda antes el viento a 10 m (wind10_series): la escala Beaufort es siempre a 10 m."""
    d["wind10_series"] = [(r[0], r[1]) for r in d.get("wind_series") or []]
    if z == 10 or not d.get("wind_series"):
        return d
    f = wind_ratio_series(d, z)
    d["wind_series"] = [(t, None if s is None else s * f(t), dr, None if g is None else g * f(t))
                        for t, s, dr, g in d["wind_series"]]
    ws, wd, wg = d["wind"]
    r = f(d["now"])
    d["wind"] = (None if ws is None else ws * r, wd, None if wg is None else wg * r)
    d["wind_z"] = z
    return d


def wind_cells_log(wres, lat, lon, model):
    """Diagnóstico: escribe en el registro, celda por celda, el viento y las rachas que da el modelo
    (ahora y cada 3 h durante 24 h), para comprobar de dónde sale cada número."""
    try:
        now = time.time()
        out = [f"--- WIND CELLS {time.strftime('%Y-%m-%d %H:%M:%S')} local · point {lat:.4f},{lon:.4f} · {model}"]
        seen = set()
        for r in wres:
            key = (round(r.get("latitude", 0), 3), round(r.get("longitude", 0), 3))
            if key in seen:
                continue
            seen.add(key)
            h, cur = r.get("hourly") or {}, r.get("current") or {}
            T = h.get("time") or []
            S, G = h.get("wind_speed_10m") or [], h.get("wind_gusts_10m") or []
            off = r.get("utc_offset_seconds", 0)
            rows = [f"{time.strftime('%Hh', time.gmtime(t + off))} {s:.0f}/{g:.0f}"
                    for t, s, g in zip(T, S, G) if s is not None and g is not None
                    and now - 3600 <= t <= now + 86400 and int((t + off) // 3600) % 3 == 0]
            out.append(f"cell {key[0]:.3f},{key[1]:.3f} · {km(lat, lon, *key):.1f} km · elev {r.get('elevation')} m · "
                       f"now {cur.get('wind_speed_10m')}/{cur.get('wind_gusts_10m')} kn · wind/gust: " + "  ".join(rows))
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write("\n".join(out) + "\n")
    except Exception:                                    # noqa: BLE001  (solo diagnóstico)
        pass


def call_with_timeout(fn, args, timeout, holder=None):
    """Llama a fn(*args) en otro hilo; si no termina a tiempo, TimeoutError (el hilo se abandona).
    Sirve para Copernicus: su librería puede quedarse esperando a la red sin límite. En «holder» queda
    el hilo, para no lanzar otro mientras el abandonado siga colgado."""
    box = {}

    def run():
        try:
            box["v"] = fn(*args)
        except BaseException as e:                        # noqa: BLE001
            box["e"] = e
    th = threading.Thread(target=run, daemon=True)
    if holder is not None:
        holder["thread"] = th
    th.start()
    th.join(timeout)
    if th.is_alive():
        raise TimeoutError(f"no answer in {timeout:.0f} s")
    if "e" in box:
        raise box["e"]
    return box["v"]


# Copernicus caído: sin esto se volvía a probar en cada descarga (cada 30 min), con 2 min de espera para
# todo el pronóstico y un hilo colgado más cada vez. Ahora: un intento, y si falla, el siguiente en 1 h
# (o antes con «Refresh now»); nunca dos a la vez.
_CM = {"thread": None, "fail_t": 0.0}


def _hm(t):
    return time.strftime("%H:%M", time.localtime(t))


def merge_hourly(a, b, keys):
    """Une a las horas de `a` las columnas `keys` de `b` (alineadas por la hora)."""
    out = dict(a)
    ha, hb = dict(a.get("hourly") or {}), b.get("hourly") or {}
    if not ha.get("time"):
        ha = {"time": list(hb.get("time") or [])}
        out["utc_offset_seconds"] = b.get("utc_offset_seconds", 0)
    idx = {t: i for i, t in enumerate(hb.get("time") or [])}
    for k in keys:
        col = hb.get(k) or []
        ha[k] = [col[idx[t]] if t in idx and idx[t] < len(col) else None for t in ha["time"]]
    out["hourly"] = ha
    return out


def fetch_run(host, model):
    """Pasada más reciente de un modelo en Open-Meteo: {"init": t (inicio de la pasada), "avail": t,
    "every": s}. Su consulta de metadatos no cuenta para los límites de uso."""
    j = get_json(f"{host}/data/{model}/static/meta.json", {}, timeout=10, tries=1)
    init = j.get("last_run_initialisation_time") if isinstance(j, dict) else None
    if not isinstance(init, (int, float)):
        return None
    return {"model": model, "init": float(init), "avail": j.get("last_run_availability_time"),
            "every": j.get("update_interval_seconds")}


def fetch_runs(models):
    """{parte: pasada} de los modelos usados (lo que falle se omite: es solo informativo)."""
    out = {}
    for part, (host, model) in models.items():
        try:
            r = fetch_run(host, model)
            if r:
                out[part] = r
        except Exception:                                 # noqa: BLE001
            pass
    return out


TIDE_REF_EVERY_S = 6 * 3600         # la marea del modelo en las estaciones: se vuelve a pedir cada 6 h


def tide_ref_points(lat, lon):
    """La estación y 8 puntos alrededor (a una y dos celdas): suele estar en tierra o dentro de un puerto,
    y lo que interesa es el agua de al lado."""
    pts = [(lat, lon)]
    for r in (SAMPLE_OFF, 2 * SAMPLE_OFF):
        for dy, dx in ((-r, 0.0), (r, 0.0), (0.0, -r), (0.0, r)):
            pts.append((max(-89.9, min(89.9, lat + dy)), ((lon + dx + 180) % 360) - 180))
    return pts


def fetch_tide_refs(stations, mp):
    """Marea del modelo (SMOC) en el agua junto a cada estación, en una sola petición.
    stations: [{"name", "lat", "lon"}] → {nombre: {"series": [(t, h)], "near": km, "lat", "lon"}}"""
    pts, owner = [], []
    for s in stations:
        for q in tide_ref_points(s["lat"], s["lon"]):
            pts.append(q)
            owner.append(s)
    if not pts:
        return {}
    res = get_multi(MARINE_URL, dict(mp, hourly="sea_level_height_msl", models=SEA_MODEL), pts)
    out = {}
    for s, r in zip(owner, res):
        h = r.get("hourly") or {}
        ser = [(t, v) for t, v in zip(h.get("time") or [], h.get("sea_level_height_msl") or []) if v is not None]
        if len(ser) < 48:
            continue                                      # celda de tierra
        d = km(s["lat"], s["lon"], r.get("latitude", s["lat"]), r.get("longitude", s["lon"]))
        if s["name"] not in out or d < out[s["name"]]["near"]:
            out[s["name"]] = {"series": ser, "near": d, "lat": r.get("latitude"), "lon": r.get("longitude")}
    return out


def _cm_usable(cm_prev, now):
    """¿Sirven aún las corrientes de Copernicus de la descarga anterior? (llegan al futuro y tienen < 36 h)"""
    ser = (cm_prev or {}).get("series") or []
    return bool(cm_prev and ser and ser[-1][0] > now and now - cm_prev.get("fetched", 0) < 36 * 3600)


def _cm_download(raw, lat, lon, cm_prev, now, kept):
    """Baja las corrientes de Copernicus y las deja en «raw» (si falla, sigue con las anteriores)."""
    try:
        cm = call_with_timeout(fetch_cmems, (lat, lon), CM_TIMEOUT_S, holder=_CM)
        _CM["fail_t"] = 0.0
        if cm.get("ok"):
            cm["fetched"] = now
            raw["cm"] = cm
            raw["parts"]["cm"] = now
            raw["cm_note"] = (f"Copernicus SMOC · {cm['n']} cells, nearest at "
                              f"{cm['near']:.1f} km · {cm['when']} UTC")
        else:
            raw["cm_note"] = cm.get("msg", "")
    except ImportError:
        raw["cm_note"] = "For Copernicus currents: pip install copernicusmarine"
    except Exception as e:                        # noqa: BLE001
        msg = str(e).lower()
        _CM["fail_t"] = now
        if any(k in msg for k in ("credential", "login", "password", "username", "unauthor", "401")):
            raw["cm_note"] = "Copernicus: not logged in → run  copernicusmarine login"
        else:
            raw["cm_note"] = f"Copernicus unavailable ({str(e)[:70]})"
        ser = (cm_prev or {}).get("series") or []
        if cm_prev and ser and ser[-1][0] > now and now - cm_prev.get("fetched", 0) < 36 * 3600:
            raw["cm"] = cm_prev                   # se sigue con la última descarga buena
            raw["parts"]["cm"] = cm_prev.get("fetched")
            kept["cm"] = cm_prev.get("fetched")
            raw["cm_note"] = (f"Copernicus didn't answer · using data downloaded "
                              f"{_hm(cm_prev.get('fetched', now))}")
        dlog(f"fetch Copernicus failed: {e}")


def fetch_cm_part(raw, prev=None):
    """Segunda parte de una descarga hecha con cm_later=True: baja SOLO Copernicus (puede tardar hasta 2 min)
    y devuelve lo que hay que poner en los datos: {"pos", "cm"|None, "cm_note", "fetched"|None, "kept"|None}.
    No toca «raw» (lo usa la interfaz mientras tanto)."""
    lat, lon = raw["pos"]
    now = time.time()
    same = bool(prev) and km(prev["pos"][0], prev["pos"][1], lat, lon) < 5.0
    cm_prev = (prev or {}).get("cm") if same else None
    tmp, kept = {"parts": {}}, {}
    _cm_download(tmp, lat, lon, cm_prev, now, kept)
    return {"pos": (lat, lon), "cm": tmp.get("cm"), "cm_note": tmp.get("cm_note", ""),
            "fetched": tmp["parts"].get("cm"), "kept": kept.get("cm")}


def apply_cm_part(raw, part):
    """Pone en «raw» el resultado de fetch_cm_part (si es del mismo sitio). Devuelve si lo aplicó."""
    if not raw or not part or km(raw["pos"][0], raw["pos"][1], part["pos"][0], part["pos"][1]) >= 5.0:
        return False
    raw.pop("cm_pending", None)
    raw["cm_note"] = part.get("cm_note", "")
    raw.setdefault("parts", {})
    raw.setdefault("kept", {})
    if part.get("cm"):
        raw["cm"] = part["cm"]
        raw["parts"]["cm"] = part.get("fetched")
    else:
        raw["cm"] = None
        raw["parts"].pop("cm", None)
    if part.get("kept"):
        raw["kept"]["cm"] = part["kept"]
    else:
        raw["kept"].pop("cm", None)
    return True


def fetch_raw(lat, lon, use_cmems=True, prev=None, force=False, wave_model=WAVE_MODEL_DEFAULT, progress=None,
              tide_refs=None, cm_later=False):
    """Descarga los datos de los modelos (lo pesado). Se guarda en caché.

    Fiabilidad: cada fuente va por separado. Si una falla (oleaje/marea, viento o Copernicus), se
    mantiene lo que había de esa fuente —si es del mismo sitio y de menos de 12 h— y se anota en
    raw["kept"]; solo si no queda nada de viento NI de oleaje se da la descarga por fallida.
    Copernicus (se publica una vez al día) solo se vuelve a pedir cada 3 h o al moverse >5 km."""
    now = time.time()
    pts = sample_points(lat, lon)
    same = bool(prev) and km(prev["pos"][0], prev["pos"][1], lat, lon) < 5.0
    pparts = (prev or {}).get("parts") or {}
    kept, errs = {}, {}

    def can_keep(part):
        t = pparts.get(part, (prev or {}).get("t", 0))
        return same and t and now - t < KEEP_PART_S, t

    def say(s):
        if progress:
            try:
                progress(s)
            except Exception:                             # noqa: BLE001
                pass

    # --- oleaje (el modelo elegido) + corriente del modelo, marea y agua (MeteoFrance SMOC)
    say("waves & tide")
    t_m = now
    wave_model = wave_model if wave_model in WAVE_MODELS else WAVE_MODEL_DEFAULT
    wave_used = wave_model
    mp = {"past_days": 2, "forecast_days": CHART_DAYS + 1, "timeformat": "unixtime", "timezone": "auto"}
    parts_from = None
    try:
        wv = get_multi(MARINE_URL, dict(mp, hourly=",".join(WAVE_VARS), models=wave_model), pts)
        waves, wgrid = combine(wv, lat, lon, "hourly", MARINE_PAIRS[:3], presence=("wave_height",))
        if not any(v is not None for v in (waves.get("hourly") or {}).get("wave_height") or []):
            wv = get_multi(MARINE_URL, dict(mp, hourly=",".join(WAVE_VARS)), pts)    # sin datos aquí: el
            waves, wgrid = combine(wv, lat, lon, "hourly", MARINE_PAIRS[:3],       # que elija Open-Meteo
                                   presence=("wave_height",))
            wave_used = "best_match"
        # el modelo elegido no separa swell y mar de viento (ECMWF WAM: solo el total): se toman de MFWAM
        # (mismo punto, mismas horas) y se dice de dónde salen; el total sigue siendo el del modelo elegido
        hw = waves.get("hourly") or {}
        if not any(v is not None for k in ("swell_wave_height", "wind_wave_height") for v in hw.get(k) or []):
            try:
                pv = get_multi(MARINE_URL, dict(mp, hourly=",".join(PART_VARS), models=WAVE_MODEL_DEFAULT), pts)
                pw, _ = combine(pv, lat, lon, "hourly", MARINE_PAIRS[1:3], presence=("swell_wave_height",))
                if any(v is not None for v in (pw.get("hourly") or {}).get("swell_wave_height") or []):
                    waves = merge_hourly(waves, pw, PART_VARS)
                    parts_from = WAVE_MODEL_DEFAULT
            except Exception as e:                        # noqa: BLE001  (sin ellas: solo el total)
                dlog(f"fetch swell / wind sea from MFWAM failed: {e}")
        sea = get_multi(MARINE_URL, dict(mp, hourly=",".join(SEA_VARS), models=SEA_MODEL), pts)
        seac, sgrid = combine(sea, lat, lon, "hourly", MARINE_PAIRS[3:], presence=("sea_level_height_msl",))
        marine = merge_hourly(waves, seac, SEA_VARS)
        marine["parts_from"] = parts_from                # (swell y mar de viento de otro modelo)
        minfo = wgrid if wgrid.get("n") else sgrid
    except Exception as e:                                # noqa: BLE001
        errs["marine"] = e
        ok, t_m = can_keep("marine")
        if ok and prev.get("marine"):
            marine, minfo, kept["marine"] = prev["marine"], prev["minfo"], t_m
            wave_used = prev.get("wave_model", wave_used)
            parts_from = prev.get("wave_parts_from")
        else:
            marine, minfo, t_m = {"hourly": {}}, {"n": 0, "near": None}, None

    # --- marea del modelo junto a las estaciones de marea (para elegir la de mar abierto y llevarla al punto)
    want = {s["name"]: s for s in (tide_refs or []) if s.get("name")}
    prev_refs = (prev or {}).get("tide_refs") or {}
    refs, refs_t = {}, now
    if want:
        reuse = (not force and set(want) <= set(prev_refs)
                 and now - (prev or {}).get("tide_refs_t", 0) < TIDE_REF_EVERY_S)
        if reuse:
            refs, refs_t = {n: prev_refs[n] for n in want}, (prev or {}).get("tide_refs_t", now)
        else:
            say("tide stations")
            try:
                refs = fetch_tide_refs(list(want.values()), mp)
            except Exception as e:                        # noqa: BLE001  (se sigue con lo que había)
                dlog(f"fetch tide stations failed: {e}")
                refs = {n: prev_refs[n] for n in want if n in prev_refs}
                refs_t = (prev or {}).get("tide_refs_t", now)

    # --- viento (ECMWF por Open-Meteo)
    wparams = {
        "current": "wind_speed_10m,wind_direction_10m,wind_gusts_10m",
        "hourly": "wind_speed_10m,wind_direction_10m,wind_gusts_10m",
        "past_days": 1, "forecast_days": CHART_DAYS + 1,
        "wind_speed_unit": "kn", "timeformat": "unixtime", "timezone": "auto",
    }
    wind_model = "ECMWF IFS 9 km"
    wres = None
    t_w = now
    say("wind")
    # Para un barco: primero las celdas de MAR del modelo (cerca de la costa, las de tierra frenan el
    # viento medio e inflan las rachas de la tarde); si la API no lo admite, las celdas normales.
    for extra in ({"cell_selection": "sea"}, {}):
        try:
            wres = get_multi("https://api.open-meteo.com/v1/forecast",
                             dict(wparams, models="ecmwf_ifs", **extra), pts)
            if all((r.get("current") or {}).get("wind_speed_10m") is None for r in wres):
                raise ValueError("no ECMWF data")
            if extra:
                wind_model += " · sea cells"
            break
        except Exception as e:                            # noqa: BLE001
            errs["wind"] = e
            wres = None
    if wres is None:
        try:
            wres = get_multi("https://api.open-meteo.com/v1/forecast", wparams, pts)
            wind_model = "best available model"
            errs.pop("wind", None)
        except Exception as e:                            # noqa: BLE001
            errs["wind"] = e
    if wres is not None:
        errs.pop("wind", None)
        wind_cells_log(wres, lat, lon, wind_model)
        wx, winfo = combine(wres, lat, lon, "current", WIND_PAIRS)
        try:
            wh, _ = combine(wres, lat, lon, "hourly", WIND_PAIRS, presence=("wind_speed_10m",))
            wind_hourly = wh.get("hourly") or {}
        except Exception:                                 # noqa: BLE001
            wind_hourly = {}
        upper = fetch_wind_upper(pts, lat, lon)
    else:
        ok, t_w = can_keep("wind")
        if ok and prev.get("wind_hourly"):
            wx, winfo, wind_hourly = prev["wx"], prev["winfo"], prev["wind_hourly"]
            wind_model, upper, kept["wind"] = prev.get("wind_model", wind_model), prev.get("wind_upper"), t_w
        else:
            wx, winfo, wind_hourly, upper, t_w = {"current": {}}, {"n": 0, "near": None}, {}, None, None
    if t_m is None and t_w is None:                       # nada de nada: sin conexión
        e = errs.get("marine") or errs.get("wind") or OSError("no data")
        raise e if isinstance(e, Exception) else OSError(str(e))
    for part, e in errs.items():
        dlog(f"fetch {part} failed: {e}" + (" · kept previous data" if part in kept else ""))

    raw = {"marine": marine, "wx": wx, "wind_hourly": wind_hourly, "minfo": minfo, "winfo": winfo,
           "wind_model": wind_model, "cm": None, "cm_note": "", "pos": (lat, lon), "t": now,
           "days": CHART_DAYS + 1, "wind_upper": upper, "kept": kept,
           "errs": {k: str(v)[:160] for k, v in errs.items() if k not in kept},
           "parts": {"marine": t_m, "wind": t_w}, "wave_model": wave_used, "wave_req": wave_model,
           "wave_parts_from": parts_from,
           "tide_refs": refs, "tide_refs_t": refs_t, "tide_refs_req": sorted(want)}

    # --- pasada de cada modelo (de cuándo es el pronóstico, no solo cuándo se descargó)
    runs = dict((prev or {}).get("runs") or {}) if kept else {}
    want = {}
    if "wind" not in kept and wind_model.startswith("ECMWF"):
        want["wind"] = ("https://api.open-meteo.com", "ecmwf_ifs")
    if "marine" not in kept and t_m is not None:
        if wave_used in WAVE_MODELS:
            want["waves"] = (MARINE_URL.split("/v1/")[0], wave_used)
        want["sea"] = (MARINE_URL.split("/v1/")[0], SEA_MODEL)
    for part in ("wind", "waves", "sea"):
        if part in want:
            runs.pop(part, None)
    runs.update(fetch_runs(want))
    raw["runs"] = runs

    # --- corrientes de Copernicus (si está instalado y con sesión iniciada)
    if use_cmems:
        cm_prev = (prev or {}).get("cm") if same else None
        fresh = cm_prev and now - cm_prev.get("fetched", 0) < CM_EVERY_S
        hung = _CM["thread"] is not None and _CM["thread"].is_alive()
        resting = not force and now - _CM["fail_t"] < CM_RETRY_S
        if fresh and not force:
            raw["cm"], raw["cm_note"] = cm_prev, (prev or {}).get("cm_note", "")
            raw["parts"]["cm"] = cm_prev.get("fetched")
        elif hung or resting:                             # (falló hace poco o sigue colgado: no se insiste)
            why = "still busy with the previous request" if hung else \
                f"didn't answer at {_hm(_CM['fail_t'])} · next try {_hm(_CM['fail_t'] + CM_RETRY_S)}"
            raw["cm_note"] = f"Copernicus {why}"
            ser = (cm_prev or {}).get("series") or []
            if cm_prev and ser and ser[-1][0] > now and now - cm_prev.get("fetched", 0) < 36 * 3600:
                raw["cm"] = cm_prev
                raw["parts"]["cm"] = cm_prev.get("fetched")
                kept["cm"] = cm_prev.get("fetched")
                raw["cm_note"] += f" · using data downloaded {_hm(cm_prev.get('fetched', now))}"
        else:
            if cm_later:                                  # se baja aparte: el resto no espera por él
                raw["cm_pending"] = True
                raw["cm_note"] = "Copernicus currents: downloading…"
                if _cm_usable(cm_prev, now):              # mientras tanto, las últimas que había
                    raw["cm"] = cm_prev
                    raw["parts"]["cm"] = cm_prev.get("fetched")
                    kept["cm"] = cm_prev.get("fetched")
                    raw["cm_note"] += f" (showing those downloaded {_hm(cm_prev.get('fetched', now))})"
            else:
                say("Copernicus currents (can take a minute)")
                _cm_download(raw, lat, lon, cm_prev, now, kept)
    return raw


def build(raw, dz=0.0, dt_min=0.0, scale=1.0, metar=None, harm=None):
    """Calcula los valores de «ahora» a partir de los datos descargados (ligero)."""
    d = process(raw["marine"], raw["wx"], dz, dt_min, scale, harm)
    d["grid"], d["wgrid"], d["wind_model"] = raw["minfo"], raw["winfo"], raw["wind_model"]
    d["metar"], d["pos"], d["data_t"] = metar, raw["pos"], raw["t"]
    d["parts"], d["kept"], d["errs"] = raw.get("parts") or {}, raw.get("kept") or {}, raw.get("errs") or {}
    d["runs"], d["wave_model"] = raw.get("runs") or {}, raw.get("wave_model")
    d["wave_parts_from"] = raw.get("wave_parts_from")
    d["cur_src"], d["cur_note"] = "openmeteo", raw["cm_note"]
    d["wind_upper"] = raw.get("wind_upper")
    cm = raw.get("cm")
    if cm:
        d["cur_total"], d["cur_tide"], d["cur_res"] = cm["total"], cm["tide"], cm["res"]
        d["cur_src"] = "cmems"
        d["cur_near"] = cm.get("near")

    # Series horarias para los gráficos de viento y corriente
    wh = raw.get("wind_hourly") or {}
    wt = wh.get("time") or []
    col_ = lambda k: wh.get(k) or [None] * len(wt)
    d["wind_series"] = [(t, s, dr, g) for t, s, dr, g in zip(wt, col_("wind_speed_10m"),
                                                             col_("wind_direction_10m"), col_("wind_gusts_10m"))]
    # El valor «actual» del modelo (cada 15 min) entra en la serie horaria: así la curva, el cursor y el
    # cuadro del cursor pasan justo por el valor principal en ese momento (antes iban por libre)
    ws_, wd_, wg_ = d["wind"]
    ser = d["wind_series"]
    if ws_ is not None and ser:
        tc = (raw.get("wx") or {}).get("current", {}).get("time") or raw["t"]
        fresh = abs(d["now"] - tc) <= 1800
        if fresh:
            tc = d["now"]                                  # el valor principal es el de «ahora»: ahí se ancla
        if fresh and ser[0][0] <= tc <= ser[-1][0]:
            ser = [r for r in ser if abs(r[0] - tc) > 1200] + [(tc, ws_, wd_, wg_)]
            ser.sort(key=lambda r: r[0])
            d["wind_series"] = ser
        if abs(d["now"] - tc) > 1800:                      # datos de hace rato: «ahora» = la serie en ese instante
            T = [r[0] for r in ser if r[1] is not None]
            v = smooth_at(T, [r[1] for r in ser if r[1] is not None], d["now"])
            gs = [(r[0], r[3]) for r in ser if r[3] is not None]
            g = smooth_at([a for a, _ in gs], [b for _, b in gs], d["now"]) if len(gs) > 1 else None
            near = min(ser, key=lambda r: abs(r[0] - d["now"]))
            if v is not None:
                d["wind"] = (v, near[2], g if g is not None else wg_)
    if cm and cm.get("series"):
        d["cur_series"] = [(t, tot, tid) for t, tot, tid in cm["series"]]
    else:
        d["cur_series"] = None
    mh = raw["marine"].get("hourly") or {}
    mt = mh.get("time") or []
    mc = lambda k: mh.get(k) or [None] * len(mt)
    own = not raw["marine"].get("parts_from")
    d["wave_series"] = list(zip(mt, hs_total(mc("wave_height"), mc("swell_wave_height"), mc("wind_wave_height"),
                                             own),
                                mc("wave_direction"), mc("wave_period"),
                                mc("wind_wave_height"), mc("wind_wave_direction"),
                                mc("swell_wave_height"), mc("swell_wave_direction"), mc("swell_wave_period"),
                                mc("wind_wave_period")))          # (9: periodo del mar de viento)
    if d["cur_series"] is None:
        sp = mh.get("ocean_current_velocity") or [None] * len(mt)
        dr = mh.get("ocean_current_direction") or [None] * len(mt)
        # parte de marea estimada como en el valor actual: total − media móvil de 25 h del vector
        U = [vec(v * KMH_TO_KN, dd) if v is not None and dd is not None else None for v, dd in zip(sp, dr)]
        tid = []
        for j in range(len(U)):
            w = [U[k] for k in range(j - 12, j + 13) if 0 <= k < len(U) and U[k] is not None]
            if U[j] is None or len(w) < 23:
                tid.append(None)
                continue
            mu, mv = sum(x[0] for x in w) / len(w), sum(x[1] for x in w) / len(w)
            tid.append(to_sd(U[j][0] - mu, U[j][1] - mv))
        d["cur_series"] = [(t, (v * KMH_TO_KN, dd) if v is not None and dd is not None else None, td)
                           for t, v, dd, td in zip(mt, sp, dr, tid)]
    return d


def fetch(lat, lon, dz=0.0, dt_min=0.0, use_cmems=True, scale=1.0):
    """Descarga y calcula todo de una vez."""
    try:
        metar = fetch_metar(lat, lon)
    except Exception:
        metar = None
    return build(fetch_raw(lat, lon, use_cmems), dz, dt_min, scale, metar)


def find_extremes(pts):
    """Pleamares y bajamares con interpolación parabólica entre horas."""
    ext = []
    for k in range(1, len(pts) - 1):
        a, b, c = pts[k - 1][1], pts[k][1], pts[k + 1][1]
        if (b > a and b >= c) or (b < a and b <= c):
            den = a - 2 * b + c
            o = 0.5 * (a - c) / den if den else 0.0
            step = pts[k + 1][0] - pts[k][0]
            ext.append((pts[k][0] + o * step, b - 0.25 * (a - c) * o, "HW" if b > a else "LW"))
    return ext


def hs_total(model, swell, wind, combine=True):
    """Altura total coherente con sus componentes: √(mar de fondo² + mar de viento²).
    Si falta alguna componente —o vienen de OTRO modelo (ECMWF WAM + MFWAM)— se deja la del modelo."""
    if not combine:
        return list(model)
    out = []
    for m, sw, ww in zip(model, swell, wind):
        out.append(math.hypot(sw, ww) if sw is not None and ww is not None else m)
    return out


def process(marine, wx, dz=0.0, dt_min=0.0, scale=1.0, harm=None):
    now = time.time()
    h = marine.get("hourly", {}) or {}
    T = h.get("time", []) or []
    n = len(T)
    i0 = min(range(n), key=lambda i: abs(T[i] - now)) if n else None

    def col(k):
        return h.get(k) or [None] * n

    def g(k):
        return col(k)[i0] if i0 is not None else None

    d = {"now": now, "off": pc_utc_offset(now),                  # hora local = la del PC
         "off_point": marine.get("utc_offset_seconds", 0)}       # (la del modelo en el punto, por si acaso)
    cw = wx.get("current", {}) or {}
    d["wind"] = (cw.get("wind_speed_10m"), cw.get("wind_direction_10m"), cw.get("wind_gusts_10m"))
    d["sea"] = (hs_total([g("wave_height")], [g("swell_wave_height")], [g("wind_wave_height")],
                         not marine.get("parts_from"))[0],
                g("wave_period"), g("wave_direction"))
    d["wind_wave"] = (g("wind_wave_height"), g("wind_wave_period"), g("wind_wave_direction"))
    d["swell"] = (g("swell_wave_height"), g("swell_wave_period"), g("swell_wave_direction"))
    d["sst"] = g("sea_surface_temperature")

    # --- Corrientes. Open-Meteo entrega la corriente TOTAL (general + marea
    # + deriva de Stokes). Separación: la media móvil de 25 h del vector
    # elimina las componentes semidiurna y diurna -> corriente general;
    # total - general = corriente de marea (estimada).
    spd = [s * KMH_TO_KN if s is not None else None for s in col("ocean_current_velocity")]
    U = [vec(s, dd) for s, dd in zip(spd, col("ocean_current_direction"))]
    tot = U[i0] if i0 is not None else None
    res = None
    if i0 is not None:
        win = [U[j] for j in range(i0 - 12, i0 + 13) if 0 <= j < n and U[j] is not None]
        if len(win) >= 23:
            res = (sum(w[0] for w in win) / len(win), sum(w[1] for w in win) / len(win))
    d["cur_total"] = to_sd(*tot) if tot else None
    d["cur_res"] = to_sd(*res) if res else None
    d["cur_tide"] = to_sd(tot[0] - res[0], tot[1] - res[1]) if tot and res else None

    # --- Marea
    # Corrección local, como un puerto secundario de las tablas oficiales:
    #   scale  = factor de amplitud (el modelo global suele quedarse corto en costa)
    #   dz     = pasa del nivel medio del modelo al datum de tu carta/tabla
    #   dt_min = desfase horario
    raw = col("sea_level_height_msl")
    d["tide_raw"] = [(t, v) for t, v in zip(T, raw) if v is not None]
    SL = [v * scale + dz if v is not None else None for v in raw]
    TT = [t + dt_min * 60 for t in T]
    pts = [(t, v) for t, v in zip(TT, SL) if v is not None]
    d["tide_series"] = pts
    d["tide_now"] = interp(TT, SL, now)
    t2 = interp(TT, SL, now + 1800)
    d["tide_rate"] = None if d["tide_now"] is None or t2 is None else (t2 - d["tide_now"]) * 2
    d["tide_ext"] = find_extremes(pts)
    d["tide_port"] = None
    if harm and harm.get("const"):
        # Puerto con análisis armónico: la marea sale de sus constantes (cada 10 min, misma forma
        # de curva que TotalTide). La calibración por desfase/escala no se aplica.
        try:
            a = T[0] if T else now - 2 * 86400
            b = max(T[-1] if T else now, now + (CHART_DAYS + 1) * 86400)    # la semana completa
            a, b = int(a // 600 * 600), int(b)
            pts = [(t, harm_predict(harm, t)) for t in range(a, b + 1, 600)]
            d["tide_series"] = pts
            d["tide_now"] = harm_predict(harm, now)
            d["tide_rate"] = (harm_predict(harm, now + 1800) - d["tide_now"]) * 2
            d["tide_ext"] = find_extremes(pts)
            d["tide_port"] = harm.get("name") or "port"
        except Exception:                               # noqa: BLE001
            pass
    d["has_marine"] = any(v is not None for v in (d["sea"][0], d["tide_now"], d["cur_total"]))
    return d



# ====================================================================== core_picker.py ===
import faulthandler
import http.server
import json
import math
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

# ------------------------------------------------------ selector web ---
# Mapa Leaflet con fondos ArcGIS (satélite, océano/batimetría, topográfico),
# cartas náuticas OpenSeaMap, buscador, marcador arrastrable y vista previa
# en vivo de las condiciones del punto. Se sirve desde 127.0.0.1 y devuelve
# la ubicación elegida al widget por POST.
PICKER_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Choose point · Metocean Widget</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
:root{--bg:rgba(8,19,31,.88);--line:rgba(120,170,210,.20);--fg:#e6f1ff;--dim:#8aa6bf;
      --acc:#4fc3f7;--ok:#66bb6a;--warn:#ffb74d;--err:#ef5350}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:#06101a;color:var(--fg);
  font-family:"Segoe UI",system-ui,-apple-system,sans-serif}
#map{position:absolute;inset:0}
.leaflet-container{background:#06101a;cursor:crosshair}
.panel{position:absolute;z-index:1000;top:14px;left:14px;width:350px;max-height:calc(100% - 28px);
  overflow:auto;background:var(--bg);backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);
  border:1px solid var(--line);border-radius:16px;padding:16px;box-shadow:0 12px 40px rgba(0,0,0,.55)}
h1{font-size:16px;margin:0;letter-spacing:.3px;display:flex;align-items:center;gap:8px}
h1 i{font-style:normal;color:var(--acc)}
.sub{color:var(--dim);font-size:12px;margin:3px 0 14px}
.lbl{font-size:10px;color:var(--dim);text-transform:uppercase;letter-spacing:1.2px;margin-bottom:6px}
.row{display:flex;gap:6px}
input{width:100%;background:rgba(255,255,255,.06);border:1px solid var(--line);color:var(--fg);
  border-radius:9px;padding:9px 11px;font:inherit;font-size:13px;outline:none}
input:focus{border-color:var(--acc)}
.btn{background:rgba(255,255,255,.07);border:1px solid var(--line);color:var(--fg);border-radius:9px;
  padding:0 12px;cursor:pointer;font-size:14px;white-space:nowrap}
.btn:hover{border-color:var(--acc)}
.results{margin-top:6px;border:1px solid var(--line);border-radius:9px;overflow:hidden;display:none}
.results div{padding:8px 11px;font-size:12px;cursor:pointer;border-bottom:1px solid var(--line)}
.results div:last-child{border:0}
.results div:hover{background:rgba(79,195,247,.12)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:14px 0 4px}
.chip{padding:6px 11px;border-radius:999px;border:1px solid var(--line);font-size:12px;cursor:pointer;
  color:var(--dim);user-select:none}
.chip.on{background:var(--acc);border-color:var(--acc);color:#04121d;font-weight:600}
.chip.tog.on{background:#ffb74d;border-color:#ffb74d}
.card{border:1px solid var(--line);border-radius:12px;padding:12px;margin-top:12px;background:rgba(255,255,255,.025)}
.coords{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.coords input{font-family:ui-monospace,Consolas,monospace;font-size:14px;font-weight:600}
.dms{font:12px ui-monospace,Consolas,monospace;color:var(--dim);margin-top:6px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px 12px;margin-top:4px}
.kv span{font-size:10px;color:var(--dim);text-transform:uppercase;letter-spacing:1px}
.kv b{display:block;font-size:16px;margin-top:1px}
.kv small{color:var(--dim);font-size:11px}
.status{font-size:12px;margin-top:10px;line-height:1.4}
.ok{color:var(--ok)} .warn{color:var(--warn)} .err{color:var(--err)}
button.primary{width:100%;padding:13px;border:0;border-radius:11px;margin-top:14px;cursor:pointer;
  background:linear-gradient(135deg,#29b6f6,#0277bd);color:#fff;font-weight:600;font-size:14px;letter-spacing:.3px}
button.primary:disabled{opacity:.35;cursor:default}
.hint{font-size:11px;color:var(--dim);margin-top:8px;text-align:center}
#mouse{position:absolute;z-index:1000;bottom:22px;right:12px;background:var(--bg);border:1px solid var(--line);
  border-radius:8px;padding:6px 10px;font:12px ui-monospace,Consolas,monospace;color:var(--dim)}
.pin{position:relative;width:22px;height:22px}
.pin b{position:absolute;inset:5px;border-radius:50%;background:#ffb74d;border:2px solid #fff;box-shadow:0 0 8px rgba(0,0,0,.6)}
.pin i{position:absolute;inset:0;border-radius:50%;border:2px solid #ffb74d;animation:pulse 1.8s infinite}
@keyframes pulse{0%{transform:scale(.6);opacity:1}100%{transform:scale(2.4);opacity:0}}
.link{margin-left:auto;font-size:11px;font-weight:500;color:var(--dim)}
.link.on{color:var(--ok)} .link.off{color:var(--err)}
.done{text-align:center;padding:30px 10px}
.done b{font-size:40px;color:var(--ok);display:block}
@media (max-width:640px){.panel{width:auto;right:14px;max-height:55%}}
</style>
</head>
<body>
<div id="map"></div>
<div class="panel" id="panel">
  <h1><i>⚓</i> Choose point <span id="link" class="link">●</span></h1>
  <div class="sub">Click on the sea or drag the marker. Scroll to zoom.</div>

  <div class="lbl">Search a place or type coordinates</div>
  <div class="row">
    <input id="q" placeholder="Place, or 19°02.5'N 72°49'E, or 19.04, 72.82">
    <button class="btn" id="go" title="Search">⌕</button>
    <button class="btn" id="me" title="My location">◎</button>
  </div>
  <div class="results" id="res"></div>

  <div class="chips" id="chips"></div>

  <div class="card">
    <div class="lbl">Coordinates (WGS84)</div>
    <div class="coords">
      <input id="lat" placeholder="Latitude">
      <input id="lon" placeholder="Longitude">
    </div>
    <div class="dms" id="dms">—</div>
  </div>

  <div class="card">
    <div class="lbl">Conditions now at the point</div>
    <div class="grid" id="prev">
      <div class="kv"><span>Wind</span><b id="p_w">—</b><small id="p_wd"></small></div>
      <div class="kv"><span>Gusts</span><b id="p_g">—</b></div>
      <div class="kv"><span>Total sea</span><b id="p_hs">—</b><small id="p_ww"></small></div>
      <div class="kv"><span>Swell</span><b id="p_sw">—</b><small id="p_swd"></small></div>
      <div class="kv"><span>Current</span><b id="p_c">—</b><small id="p_cd"></small></div>
      <div class="kv"><span>Water · Level</span><b id="p_t">—</b><small id="p_sl"></small></div>
    </div>
    <div class="status" id="st">Choose a point on the map.</div>
  </div>

  <div class="card">
    <div class="lbl">Name shown in the widget</div>
    <input id="name" placeholder="E.g.: Bandra offshore">
  </div>

  <button class="primary" id="ok" disabled>Use this location</button>
  <div class="hint">Basemaps: Esri ArcGIS · Charts: OpenSeaMap · Data: Open-Meteo</div>
</div>
<div id="mouse">—</div>

<script>
const INIT = __INIT__;
const $ = id => document.getElementById(id);
const esri = s => `https://server.arcgisonline.com/ArcGIS/rest/services/${s}/MapServer/tile/{z}/{y}/{x}`;
const AE = 'Tiles © Esri — Maxar, Earthstar Geographics, GEBCO, NOAA, Garmin';
const BASES = {
  sat:   {name:'Satellite',    layers:[L.tileLayer(esri('World_Imagery'),{maxZoom:19,attribution:AE}),
                                      L.tileLayer(esri('Reference/World_Boundaries_and_Places'),{maxZoom:19})]},
  ocean: {name:'Ocean',         layers:[L.tileLayer(esri('Ocean/World_Ocean_Base'),{maxNativeZoom:13,maxZoom:19,attribution:AE}),
                                      L.tileLayer(esri('Ocean/World_Ocean_Reference'),{maxNativeZoom:13,maxZoom:19})]},
  topo:  {name:'Topographic', layers:[L.tileLayer(esri('World_Topo_Map'),{maxZoom:19,attribution:AE})]},
  dark:  {name:'Dark',      layers:[L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png',
                                      {maxZoom:19,attribution:'© OpenStreetMap © CARTO'})]},
};
const seamarks = L.tileLayer('https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png',
                             {maxZoom:18,attribution:'© OpenSeaMap'});

const map = L.map('map',{zoomControl:false,worldCopyJump:true})
             .setView([INIT.lat, INIT.lon], INIT.zoom);
L.control.zoom({position:'topright'}).addTo(map);
L.control.scale({imperial:false,position:'bottomright'}).addTo(map);

let pref = {}; try { pref = JSON.parse(localStorage.getItem('wm_pref')||'{}'); } catch(e) {}
let current = null;
function savePref(){ try { localStorage.setItem('wm_pref', JSON.stringify(pref)); } catch(e) {} }
function setBase(k){
  if (current) BASES[current].layers.forEach(l => map.removeLayer(l));
  current = k; BASES[k].layers.forEach(l => l.addTo(map));
  if (map.hasLayer(seamarks)) seamarks.bringToFront();
  document.querySelectorAll('.chip[data-b]').forEach(c => c.classList.toggle('on', c.dataset.b===k));
  pref.base = k; savePref();
}
const chips = $('chips');
for (const [k,b] of Object.entries(BASES)) {
  const c = document.createElement('div'); c.className='chip'; c.dataset.b=k; c.textContent=b.name;
  c.onclick = () => setBase(k); chips.appendChild(c);
}
const tog = document.createElement('div'); tog.className='chip tog'; tog.textContent='⚓ Nautical charts';
tog.onclick = () => {
  if (map.hasLayer(seamarks)) map.removeLayer(seamarks); else seamarks.addTo(map);
  tog.classList.toggle('on', map.hasLayer(seamarks)); pref.sea = map.hasLayer(seamarks); savePref();
};
chips.appendChild(tog);
setBase(pref.base && BASES[pref.base] ? pref.base : 'sat');
if (pref.sea !== false) { seamarks.addTo(map); tog.classList.add('on'); }

// ---- marcador
const icon = L.divIcon({className:'', html:'<div class="pin"><i></i><b></b></div>', iconSize:[22,22], iconAnchor:[11,11]});
let marker = null;
const CARD = ['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW'];
const card = d => d==null ? '' : `${CARD[Math.round((d%360)/22.5)%16]} ${Math.round(d)}°`;
function dms(v, pos, neg){
  const s = v<0?neg:pos; v=Math.abs(v); const d=Math.floor(v); const m=(v-d)*60;
  return `${d}° ${m.toFixed(3)}' ${s}`;
}
function setPoint(ll, pan){
  ll = L.latLng(ll).wrap();
  const lat = +ll.lat.toFixed(5), lon = +ll.lng.toFixed(5);
  if (!marker) {
    marker = L.marker([lat,lon],{draggable:true,icon}).addTo(map);
    marker.on('dragend', () => setPoint(marker.getLatLng(), false));
  } else marker.setLatLng([lat,lon]);
  if (pan) map.panTo([lat,lon]);
  $('lat').value = lat; $('lon').value = lon;
  $('dms').textContent = `${dms(lat,'N','S')}   ${dms(lon,'E','W')}`;
  $('ok').disabled = false;
  clearTimeout(setPoint.t); setPoint.t = setTimeout(() => preview(lat,lon), 250);
}
map.on('click', e => setPoint(e.latlng, false));
map.on('mousemove', e => { const l=e.latlng.wrap(); $('mouse').textContent = `${l.lat.toFixed(4)}, ${l.lng.toFixed(4)}`; });
['lat','lon'].forEach(id => $(id).addEventListener('change', () => {
  const a = parseFloat($('lat').value), b = parseFloat($('lon').value);
  if (!isNaN(a) && !isNaN(b) && Math.abs(a)<=90 && Math.abs(b)<=180) setPoint([a,b], true);
}));

// ---- vista previa en vivo (misma interpolación entre celdas que el widget)
const OFF = 0.07;
function samplePts(lat, lon){
  const p = [[lat, lon]];
  for (const dy of [-OFF, OFF]) for (const dx of [-OFF, OFF])
    p.push([Math.max(-89.9, Math.min(89.9, lat + dy)), ((lon + dx + 540) % 360) - 180]);
  return p;
}
function kmDist(a, b, c, d){
  const dl = ((d - b + 540) % 360) - 180;
  const x = dl * Math.PI / 180 * Math.cos((a + c) / 2 * Math.PI / 180), y = (c - a) * Math.PI / 180;
  return 6371 * Math.hypot(x, y);
}
function combine(res, lat, lon, presence){
  res = Array.isArray(res) ? res : [res];
  const seen = new Set(), cells = [];
  for (const r of res) {
    const k = r.latitude.toFixed(3) + ',' + r.longitude.toFixed(3);
    if (seen.has(k)) continue; seen.add(k);
    const c = r.current || {};
    if (presence && !presence.some(p => c[p] != null)) continue;
    const dist = kmDist(lat, lon, r.latitude, r.longitude);
    cells.push({c, w: 1 / Math.max(dist, 0.3) ** 2, dist});
  }
  const avg = k => { let s = 0, sw = 0; for (const x of cells) if (x.c[k] != null) { s += x.w * x.c[k]; sw += x.w; } return sw ? s / sw : null; };
  const dir = (mk, dk, vector) => {
    let u = 0, v = 0, sw = 0;
    for (const x of cells) {
      const m = x.c[mk], d = x.c[dk]; if (m == null || d == null) continue;
      const r = d * Math.PI / 180, k = x.w * (vector ? m : Math.max(m, 1e-6));
      u += k * Math.sin(r); v += k * Math.cos(r); sw += x.w;
    }
    if (!sw) return [vector ? null : avg(mk), null];
    return [vector ? Math.hypot(u, v) / sw : avg(mk), (Math.atan2(u, v) * 180 / Math.PI + 360) % 360];
  };
  return {n: cells.length, avg, dir, near: cells.length ? Math.min(...cells.map(c => c.dist)) : null};
}
let tok = 0;
async function preview(lat, lon){
  const my = ++tok; const st = $('st');
  st.className='status'; st.textContent='Querying models…';
  const pts = samplePts(lat, lon);
  const LA = pts.map(p => p[0].toFixed(5)).join(','), LO = pts.map(p => p[1].toFixed(5)).join(',');
  const mq = new URLSearchParams({latitude:LA,longitude:LO,timezone:'auto',
    current:'wave_height,wave_direction,wind_wave_height,wind_wave_period,wind_wave_direction,swell_wave_height,swell_wave_period,swell_wave_direction,ocean_current_velocity,ocean_current_direction,sea_level_height_msl,sea_surface_temperature'});
  const wq = new URLSearchParams({latitude:LA,longitude:LO,timezone:'auto',wind_speed_unit:'kn',
    current:'wind_speed_10m,wind_direction_10m,wind_gusts_10m'});
  try {
    const [mr, wr] = await Promise.all([
      fetch('https://marine-api.open-meteo.com/v1/marine?'+mq).then(r=>r.json()),
      fetch('https://api.open-meteo.com/v1/forecast?'+wq).then(r=>r.json())]);
    if (my !== tok) return;
    const M = combine(mr, lat, lon, ['wave_height','sea_level_height_msl']), W = combine(wr, lat, lon, null);
    const f = (v,n=1,u='') => v==null ? '—' : v.toFixed(n)+u;
    const [ws, wd] = W.dir('wind_speed_10m','wind_direction_10m', false);
    $('p_w').textContent = f(ws,1,' kn'); $('p_wd').textContent = wd!=null ? 'from '+card(wd) : '';
    $('p_g').textContent = f(W.avg('wind_gusts_10m'),1,' kn');
    const [hs] = M.dir('wave_height','wave_direction', false), [wwh] = M.dir('wind_wave_height','wind_wave_direction', false);
    $('p_hs').textContent = f(hs,1,' m'); $('p_ww').textContent = wwh!=null ? `wind sea ${f(wwh,1,' m')} · ${f(M.avg('wind_wave_period'),0,' s')}` : '';
    const [swh, swd] = M.dir('swell_wave_height','swell_wave_direction', false);
    $('p_sw').textContent = f(swh,1,' m'); $('p_swd').textContent = swh!=null ? `${f(M.avg('swell_wave_period'),0,' s')} · from ${card(swd)}` : '';
    const [cvk, cd] = M.dir('ocean_current_velocity','ocean_current_direction', true);
    const cv = cvk!=null ? cvk/1.852 : null;
    $('p_c').textContent = f(cv,2,' kn'); $('p_cd').textContent = cv!=null ? 'setting '+card(cd) : '';
    const sl = M.avg('sea_level_height_msl');
    $('p_t').textContent = f(M.avg('sea_surface_temperature'),1,' °C'); $('p_sl').textContent = sl!=null ? `level ${sl>=0?'+':''}${sl.toFixed(2)} m (MSL)` : '';
    const grid = M.n ? ` Interpolated from ${M.n} cell${M.n>1?'s':''}; nearest at ${M.near.toFixed(1)} km.` : '';
    if (!M.n) {
      st.className='status warn';
      st.textContent='⚠ No marine data here: looks like land or a very enclosed coast. Move the point out to sea.';
    } else if (cv==null) {
      st.className='status warn';
      st.textContent='Waves and tide available, but no currents at this point. Move a little away from the coast.' + grid;
    } else if (M.near > 6) {
      st.className='status warn';
      st.textContent='Complete data, but the nearest model cell is somewhat far: treat it as indicative.' + grid;
    } else { st.className='status ok'; st.textContent='✓ Point with complete data.' + grid; }
  } catch(e) {
    if (my !== tok) return;
    st.className='status err'; st.textContent='Preview unavailable (no connection). You can still use the point.';
  }
}

// ---- coordenadas escritas: decimales o náuticas (19°02.5'N 72°49'E, N19 02.5 E072 49, 33 27 S 70 40 O)
function parseCoords(q){
  let m = q.match(/^\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*$/);
  if (m) return [+m[1], +m[2]];
  const H = 'NSEWOnsewo';
  const s = q.trim();
  const re = H.includes(s[0]) ? /([NSEWO])([^NSEWO]+)/gi : /([^NSEWO]+)([NSEWO])/gi;
  let lat = null, lon = null;
  for (const g of s.matchAll(re)) {
    const [chunk, h] = H.includes(s[0]) ? [g[2], g[1]] : [g[1], g[2]];
    const nums = (chunk.match(/\d+(?:\.\d+)?/g) || []).map(Number);
    if (!nums.length || nums.length > 3) return null;
    let v = nums[0] + (nums[1] || 0) / 60 + (nums[2] || 0) / 3600;
    const hu = h.toUpperCase();
    if (hu === 'S' || hu === 'W' || hu === 'O') v = -v;
    if (hu === 'N' || hu === 'S') lat = v; else lon = v;
  }
  if (lat == null || lon == null || Math.abs(lat) > 90 || Math.abs(lon) > 180) return null;
  return [lat, lon];
}

// ---- búsqueda
async function search(){
  const q = $('q').value.trim(); const box = $('res'); box.innerHTML=''; box.style.display='none';
  if (!q) return;
  const pc = parseCoords(q);
  if (pc) { setPoint(pc, true); map.setZoom(Math.max(map.getZoom(), 11)); return; }
  try {
    const r = await fetch('https://nominatim.openstreetmap.org/search?format=json&limit=6&accept-language=en&q='+encodeURIComponent(q)).then(r=>r.json());
    if (!r.length) { box.innerHTML='<div>No results</div>'; box.style.display='block'; return; }
    r.forEach(p => {
      const d = document.createElement('div'); d.textContent = p.display_name;
      d.onclick = () => {
        box.style.display='none';
        if (p.boundingbox) { const b = p.boundingbox.map(Number); map.fitBounds([[b[0],b[2]],[b[1],b[3]]], {maxZoom:12}); }
        else map.setView([+p.lat, +p.lon], 11);
        $('st').className='status'; $('st').textContent='Now click on the water to set the point.';
      };
      box.appendChild(d);
    });
    box.style.display='block';
  } catch(e) { box.innerHTML='<div>Search error</div>'; box.style.display='block'; }
}
$('go').onclick = search;
$('q').addEventListener('keydown', e => { if (e.key==='Enter') search(); });
$('me').onclick = () => {
  if (!navigator.geolocation) return;
  navigator.geolocation.getCurrentPosition(p => map.setView([p.coords.latitude, p.coords.longitude], 10));
};

// ---- confirmar
$('name').value = INIT.name || '';
if (INIT.has) setPoint([INIT.lat, INIT.lon], false);
$('ok').onclick = async () => {
  const body = {lat: parseFloat($('lat').value), lon: parseFloat($('lon').value), name: $('name').value.trim()};
  $('ok').disabled = true; $('ok').textContent = 'Sending…';
  try {
    const r = await fetch('/select', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
    if (!r.ok) throw 0;
    setLink(true);
    $('ok').textContent = '✓ Sent to the widget';
    $('ok').style.background = 'linear-gradient(135deg,#66bb6a,#2e7d32)';
    setTimeout(() => { $('ok').disabled = false; $('ok').textContent = 'Use this location'; $('ok').style.background = ''; }, 2200);
  } catch(e) {
    setLink(false);
    $('ok').disabled = false; $('ok').textContent = 'Use this location';
    $('st').className='status err';
    $('st').textContent='The widget is closed. Open it again (no need to close this tab) and press the button again.';
  }
};

// ---- estado de conexión con el widget
function setLink(on){
  $('link').className = 'link ' + (on ? 'on' : 'off');
  $('link').textContent = on ? '● Widget connected' : '● Widget closed';
}
async function ping(){
  try { const r = await fetch('/ping', {cache:'no-store'}); setLink(r.ok); } catch(e) { setLink(false); }
}
ping(); setInterval(ping, 4000);
</script>
</body>
</html>
"""


class _PickerServer(http.server.ThreadingHTTPServer):
    """Puerto en exclusiva: en Windows, sin esto, dos copias del widget pueden escuchar a la vez
    en el mismo puerto y el punto elegido en el mapa le llega a la copia equivocada."""
    allow_reuse_address = os.name != "nt"     # Linux/mac: no permite dos a la vez; Windows sí, por eso no
    daemon_threads = True

    def server_bind(self):
        excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if excl is not None:
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, excl, 1)
            except OSError:
                pass
        super().server_bind()


def _ask_old_widget_to_quit(port):
    """Si ya hay otro widget abierto (por ejemplo, una versión anterior), se le pide que se cierre."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=0.6) as r:
            info = json.loads(r.read().decode("utf-8") or "{}")
    except Exception:
        return False
    if info.get("pid") == os.getpid():
        return False
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/quit", data=b"{}", method="POST")
        urllib.request.urlopen(req, timeout=1.5).read()
    except Exception:
        pass
    for _ in range(20):                                   # esperar a que libere el puerto
        time.sleep(0.15)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                pass
        except OSError:
            return True
    return True


class _PickerHandler(http.server.BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _local_ok(self, post=False):
        """Seguridad: el servidor solo atiende a su propia página y al propio widget, no a cualquier web abierta
        en el navegador. «Host» tiene que ser este PC con este puerto (una dirección de internet que apunte a
        127.0.0.1 no sirve) y una orden POST de un navegador tiene que venir de esta misma página (el navegador
        pone «Origin» y «Sec-Fetch-Site»; el widget nuevo que pide cerrar al viejo no los pone)."""
        port = self.server.server_address[1]
        mine = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if (self.headers.get("Host") or "").strip().lower() not in mine:
            return False
        if not post:
            return True
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin and origin not in {"http://" + h for h in mine}:
            return False
        return (self.headers.get("Sec-Fetch-Site") or "").strip().lower() in ("", "same-origin", "none")

    def do_GET(self):
        if not self._local_ok():
            return self._send(403, "forbidden", "text/plain")
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            self._send(200, self.server.page, "text/html; charset=utf-8")
        elif path == "/ping":
            self._send(200, json.dumps({"ok": True, "app": "marine-widget", "pid": os.getpid()}),
                       "application/json")
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        if not self._local_ok(post=True):
            return self._send(403, '{"ok":false}', "application/json")
        if self.path == "/quit":                       # otra copia del widget toma el relevo
            self._send(200, '{"ok":true}', "application/json")
            self.server.on_quit()
            return
        if self.path != "/select":
            return self._send(404, "not found", "text/plain")
        if "application/json" not in (self.headers.get("Content-Type") or "").lower():
            return self._send(415, '{"ok":false}', "application/json")   # (un formulario de otra web no vale)
        try:
            n = int(self.headers.get("Content-Length", 0))
            d = json.loads(self.rfile.read(n).decode("utf-8"))
            la, lo = float(d["lat"]), float(d["lon"])
            assert -90 <= la <= 90 and -180 <= lo <= 180
        except Exception:
            return self._send(400, '{"ok":false}', "application/json")
        self.server.on_select({"lat": la, "lon": lo, "name": str(d.get("name", ""))[:60]})
        self._send(200, '{"ok":true}', "application/json")

    def log_message(self, *a):
        pass



# ====================================================================== core_nmea.py ===
import bisect
import faulthandler
import http.server
import json
import math
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

# ------------------------------------------------------- GPS (NMEA UDP) ---
# Lee la posición del barco de cualquier salida NMEA 0183 por UDP (NaviPac,
# QINSy, Hypack, OpenCPN, un multiplexor...). Acepta GGA, RNS/RMC y GLL de
# cualquier talker (GP, GN, GL, IN...), con o sin bloque de etiquetas NMEA 4.
NMEA_PORT = 10110                # puerto estándar NMEA por red; se cambia en el menú
GPS_MIN_GAP_S = 60               # ...pero como mucho una vez por minuto
CAL_WARN_KM = 25                 # aviso si estás lejos de donde calibraste la marea


def _nmea_ok(sentence):
    if "*" not in sentence:
        return True
    body, _, cs = sentence[1:].partition("*")
    try:
        x = 0
        for ch in body:
            x ^= ord(ch)
        return x == int(cs[:2], 16)
    except ValueError:
        return False


def _nmea_coord(v, h, degw):
    if not v or not h:
        return None
    try:
        d = int(v[:degw])
        m = float(v[degw:])
    except ValueError:
        return None
    if not 0 <= m < 60:                             # (frase dañada: minutos imposibles)
        return None
    x = d + m / 60
    return -x if h in "SW" else x


def parse_nmea(line):
    """Devuelve dict con lat/lon (y sog/cog si hay) o None."""
    line = line.strip()
    if line.startswith("\\"):                       # bloque de etiquetas NMEA 4.0
        parts = line.split("\\")
        line = parts[2] if len(parts) > 2 else ""
    if not line.startswith("$") or not _nmea_ok(line):
        return None
    f = line.split("*")[0].split(",")
    kind = f[0][-3:]
    try:
        if kind == "GGA" and len(f) > 6 and f[6] not in ("", "0"):
            lat, lon = _nmea_coord(f[2], f[3], 2), _nmea_coord(f[4], f[5], 3)
            out = {"lat": lat, "lon": lon, "fix": f[6]}
        elif kind == "RMC" and len(f) > 8 and f[2] == "A":
            lat, lon = _nmea_coord(f[3], f[4], 2), _nmea_coord(f[5], f[6], 3)
            out = {"lat": lat, "lon": lon}
            if f[7]:
                out["sog"] = float(f[7])
            if f[8]:
                out["cog"] = float(f[8])
        elif kind == "GLL" and len(f) > 6 and f[6] == "A":
            lat, lon = _nmea_coord(f[1], f[2], 2), _nmea_coord(f[3], f[4], 3)
            out = {"lat": lat, "lon": lon}
        elif kind == "VTG" and len(f) > 5:
            out = {}
            if f[1]:
                out["cog"] = float(f[1])
            if f[5]:
                out["sog"] = float(f[5])
            return out or None
        elif kind in INST_KINDS:                      # instrumentos: viento, rumbo, corredera
            return parse_instrument(kind, f)
        else:
            return None
    except (ValueError, IndexError):
        return None
    if out.get("lat") is None or out.get("lon") is None:
        return None
    if not (-90 <= out["lat"] <= 90 and -180 <= out["lon"] <= 180):
        return None
    return out


# ------------------------------------------------- instrumentos del barco ---
# Además de la posición, del mismo NMEA se leen (si el barco los envía):
#   MWD  viento verdadero (dirección desde el norte verdadero y velocidad)
#   MWV  viento relativo a la proa: aparente (R) o verdadero (T)
#   HDT / HDG  rumbo de proa (verdadero; HDG con variación magnética)
#   VHW  velocidad en el agua (corredera) y rumbo
#   RMC / VTG  rumbo y velocidad sobre el fondo (ya se leían)
# Con eso se calcula el viento verdadero sobre el fondo (el que da el pronóstico) y la corriente
# medida = velocidad sobre el fondo − velocidad en el agua (sin abatimiento por viento).
INST_KINDS = {"MWD", "MWV", "HDT", "HDG", "THS", "VHW", "VDR", "CUR"}
#   THS  rumbo verdadero con estado (girocompás / GNSS de doble antena)
#   VDR  corriente medida (rumbo y velocidad)  ·  CUR  corriente por capas (ADCP): se usa la 1.ª capa
AUX_PORTS = {"anm": 10111, "adcp": 10112, "hdg": 10113}   # puertos UDP por defecto: anemómetro, ADCP, girocompás
INST_FRESH_S = 5                 # un dato de rumbo/velocidad vale para calcular durante estos segundos
INST_KEEP_S = 48 * 3600          # historia en memoria
_KN = {"N": 1.0, "K": 1 / 1.852, "M": 1.943844, "S": 0.868976}     # nudos, km/h, m/s, mph → nudos


def parse_instrument(kind, f):
    """Frases de instrumentos → dict (claves: twd/tws, mwv, hdg, var, stw) o None."""
    fl = lambda x: float(x) if x not in ("", None) else None
    if kind == "MWD" and len(f) > 5:
        d = fl(f[1]) if len(f) > 2 and f[2] == "T" else None
        kn = fl(f[5]) if len(f) > 6 and f[6] == "N" else (fl(f[7]) * 1.943844 if len(f) > 8 and f[7] else None)
        if d is not None and kn is not None:
            return {"twd": d % 360, "tws": kn}
        return None
    if kind == "MWV" and len(f) > 5:
        if f[5][:1] != "A" or not f[1] or not f[3]:
            return None
        return {"mwv": (float(f[1]) % 360, f[2], float(f[3]) * _KN.get(f[4], 1.0))}
    if kind == "HDT" and len(f) > 1 and f[1]:
        return {"hdg": float(f[1]) % 360}
    if kind == "THS" and len(f) > 2 and f[1] and f[2][:1] not in ("V", "S"):   # V no válido · S simulador
        return {"hdg": float(f[1]) % 360}
    if kind == "HDG" and len(f) > 5 and f[1]:
        h = float(f[1])
        dev = (fl(f[2]) or 0.0) * (-1 if f[3] == "W" else 1)
        if f[4]:
            var = float(f[4]) * (-1 if f[5] == "W" else 1)
            return {"hdg": (h + dev + var) % 360}
        return None                                       # magnético sin variación: no se puede usar
    if kind == "VDR" and len(f) > 5 and f[1] and f[5]:
        return {"cur_set": float(f[1]) % 360, "cur_drift": float(f[5])}
    if kind == "CUR" and len(f) > 7:
        if f[1][:1] == "V" or not f[5] or not f[7] or f[6] not in ("T", "") or f[3] not in ("", "1", "01"):
            return None
        return {"cur_set": float(f[5]) % 360, "cur_drift": float(f[7])}
    if kind == "VHW" and len(f) > 5:
        out = {}
        if f[1] and f[2] == "T":
            out["hdg"] = float(f[1]) % 360
        if f[5]:
            out["stw"] = float(f[5])
        elif len(f) > 7 and f[7]:
            out["stw"] = float(f[7]) / 1.852
        return out or None
    return None


def _uv(speed, to_deg):
    r = math.radians(to_deg)
    return speed * math.sin(r), speed * math.cos(r)


def _sd(u, v):
    """(velocidad, dirección HACIA) de un vector este/norte."""
    return math.hypot(u, v), (math.degrees(math.atan2(u, v)) + 360) % 360


def _T0KEY(x):
    return x[0]


class Instruments:
    """Junta lo que mandan los instrumentos y guarda muestras de viento y corriente medidos.
    Viento: dirección DESDE (como el pronóstico). Corriente: dirección HACIA."""
    def __init__(self):
        self.lock = threading.Lock()
        self.last = {}                                    # clave → (valor, t)
        self.samples = {"wind": [], "cur": []}           # (t, u, v) vectores HACIA
        self._t_sample = {"wind": 0.0, "cur": 0.0}

    def _get(self, key, now):
        v = self.last.get(key)
        return v[0] if v and now - v[1] <= INST_FRESH_S else None

    def feed(self, r, now=None):
        now = time.time() if now is None else now
        with self.lock:
            for key in ("hdg", "stw", "sog", "cog", "twd", "tws", "mwv"):
                if key in r and r[key] is not None:
                    self.last[key] = (r[key], now)
            if "cur_set" in r:                           # corriente medida directamente (VDR / ADCP)
                self._t_direct = now
                self._add("cur", now, *_uv(r["cur_drift"], r["cur_set"]))
                return
            if "twd" in r or "mwv" in r:
                self._sample_wind(now)
            if any(k in r for k in ("sog", "cog", "stw", "hdg")):
                self._sample_cur(now)

    def _add(self, kind, now, u, v):
        if now - self._t_sample[kind] < 1.0:             # como mucho una muestra por segundo
            return
        self._t_sample[kind] = now
        s = self.samples[kind]
        s.append((now, u, v))
        if len(s) > 10 and now - s[0][0] > INST_KEEP_S:
            del s[:len(s) // 10]

    def _sample_wind(self, now):
        twd, tws = self._get("twd", now), self._get("tws", now)
        if twd is not None and tws is not None:          # MWD: ya es verdadero sobre el fondo
            self._add("wind", now, *_uv(tws, twd + 180))
            return
        mwv, hdg = self._get("mwv", now), self._get("hdg", now)
        if mwv is None or hdg is None:
            return
        ang, ref, spd = mwv
        u, v = _uv(spd, hdg + ang + 180)                 # viento que se siente, hacia dónde va
        if ref == "R":                                   # aparente → verdadero: + velocidad del barco
            sog, cog = self._get("sog", now), self._get("cog", now)
            if sog is None or (cog is None and sog > 0.3):
                return
            bu, bv = _uv(sog, cog or 0.0)
            u, v = u + bu, v + bv
        self._add("wind", now, u, v)

    def _sample_cur(self, now):
        if now - getattr(self, "_t_direct", 0) < 60:     # hay correntímetro: no se calcula por diferencia
            return
        sog, cog = self._get("sog", now), self._get("cog", now)
        stw, hdg = self._get("stw", now), self._get("hdg", now)
        if None in (sog, stw, hdg) or (cog is None and sog > 0.3):
            return
        gu, gv = _uv(sog, cog or 0.0)
        wu, wv = _uv(stw, hdg)
        self._add("cur", now, gu - wu, gv - wv)

    def mean(self, kind, t_end=None, window_s=600):
        """Media vectorial (velocidad, dirección) de la ventana que acaba en t_end, y la racha (máx. 3 s)
        para el viento. None si no hay muestras."""
        t_end = time.time() if t_end is None else t_end
        with self.lock:                                  # (muestras en orden: se corta la ventana sin
            s = self.samples[kind]                       #  recorrer las 48 h de historia cada segundo)
            i = bisect.bisect_right(s, t_end - window_s, key=_T0KEY)
            j = bisect.bisect_right(s, t_end, key=_T0KEY)
            pts = [x for x in s[i:j] if t_end - window_s < x[0] <= t_end]
        if not pts:
            return None
        u = sum(p[1] for p in pts) / len(pts)
        v = sum(p[2] for p in pts) / len(pts)
        spd, to = _sd(u, v)
        mean_s = sum(math.hypot(p[1], p[2]) for p in pts) / len(pts)      # media escalar (como un anemómetro)
        d = (to + 180) % 360 if kind == "wind" else to
        gust = None
        if kind == "wind":
            sp = [math.hypot(p[1], p[2]) for p in pts]
            gust = max(sum(sp[i:i + 3]) / len(sp[i:i + 3]) for i in range(len(sp)))
        return {"speed": mean_s, "dir": d, "gust": gust, "n": len(pts), "t": pts[-1][0]}

    def history(self, kind, step=600, since=None):
        """Medias cada «step» segundos: [(t_centro, velocidad, dirección)] (para los puntos del gráfico)."""
        with self.lock:
            pts = list(self.samples[kind])
        if since is not None:
            pts = [p for p in pts if p[0] >= since]
        out, bucket, b0 = [], [], None
        for p in pts:
            b = int(p[0] // step)
            if b0 is not None and b != b0 and bucket:
                out.append(self._bucket(kind, b0, step, bucket))
                bucket = []
            b0 = b
            bucket.append(p)
        if bucket:
            out.append(self._bucket(kind, b0, step, bucket))
        return out

    @staticmethod
    def _bucket(kind, b, step, pts):
        u = sum(p[1] for p in pts) / len(pts)
        v = sum(p[2] for p in pts) / len(pts)
        _, to = _sd(u, v)
        spd = sum(math.hypot(p[1], p[2]) for p in pts) / len(pts)
        return (b * step + step / 2, spd, (to + 180) % 360 if kind == "wind" else to)

    def fresh(self, kind, max_age=60):
        with self.lock:
            s = self.samples[kind]
            return bool(s) and time.time() - s[-1][0] <= max_age


def _split_lines(pend):
    """(líneas completas, resto): vale el fin de línea CR+LF, solo LF o solo CR (algunos girocompases)."""
    i = max(pend.rfind("\n"), pend.rfind("\r"))
    if i < 0:
        return "", pend
    return pend[:i], pend[i + 1:]


class NmeaSource:
    """Lee NMEA 0183 en segundo plano por UDP, TCP (cliente o servidor) o puerto serie,
    y deja las posiciones en la cola del widget. «status» y «err» describen el estado."""
    MODES = {"udp": "UDP", "tcp_client": "TCP client", "tcp_server": "TCP server", "serial": "Serial"}

    def __init__(self, cfg, q, px="gps", inst=None):
        self.q, self.run, self.px = q, True, px
        self.mode = cfg.get(px + "_mode", "udp")
        self.cfg = dict(cfg)
        self.cfg.setdefault(px + "_port", AUX_PORTS.get(px, NMEA_PORT))
        self.last_rx, self.last_line = 0.0, ""
        self.err, self.status = "", ""
        self._last_put, self._buf, self._extra = 0.0, {}, {}
        self._new_fix = False                                  # ¿llegó una posición nueva desde la última?
        self.inst = inst or Instruments()                      # viento, rumbo y corredera del barco (si llegan)
        self._closers = []
        if self.mode == "udp":                        # se abre ya: si el puerto está ocupado, error inmediato
            port = int(self.cfg.get(px + "_port", NMEA_PORT))
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:
                pass
            s.bind(("", port))                         # todas las interfaces, también broadcast
            s.settimeout(1.0)
            self.sock = s
            self._closers.append(s)
            self.status = f"UDP {port}"
        target = {"udp": self._udp, "tcp_client": self._tcp_client, "tcp_server": self._tcp_server,
                  "serial": self._serial}[self.mode]
        threading.Thread(target=target, daemon=True).start()

    def describe(self):
        c = {"gps" + k[len(self.px):]: v for k, v in self.cfg.items() if k.startswith(self.px + "_")}
        if self.mode == "tcp_client":
            return f"TCP {c.get('gps_tcp_host', '127.0.0.1')}:{c.get('gps_tcp_port', 4001)}"
        if self.mode == "tcp_server":
            return f"TCP server :{c.get('gps_tcp_listen', 4001)}"
        if self.mode == "serial":
            return f"{c.get('gps_serial', 'COM1')} {c.get('gps_baud', 4800)} bd"
        return f"UDP {c.get('gps_port', NMEA_PORT)}"

    # --- frases recibidas (de cualquier fuente)
    def _feed(self, text, src):
        for line in text.splitlines():
            r = parse_nmea(line)
            if not r:
                continue
            self.last_rx, self.last_line = time.time(), line.strip()[:80]
            self.inst.feed(r)
            if "lat" in r:
                self._buf = r
                self._new_fix = True
            self._extra.update({k: r[k] for k in ("sog", "cog") if k in r})
            if self._buf:
                self._buf["src"] = src
        # Solo posiciones NUEVAS: si el GPS pierde el «fix» pero sigue mandando frases (GGA con calidad 0,
        # RMC «V») o llegan solo las de rumbo/viento, la última posición no se reenvía como si fuera de ahora
        # (el widget mostraría «GPS ● live» con el barco congelado).
        if self.q is not None and self._new_fix and time.time() - self._last_put >= 1.0:
            self.q.put(("gps", dict(self._buf, **self._extra, t=time.time())))
            self._last_put = time.time()
            self._new_fix = False

    def _udp(self):
        port = int(self.cfg.get(self.px + "_port", NMEA_PORT))
        while self.run:
            try:
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError as e:
                if not self.run:                       # (se cerró a propósito)
                    break
                # Windows: tras suspender el PC o cambiar de red el socket puede fallar (o dar
                # «conexión restablecida» en UDP). Antes el hilo se acababa en silencio y el GPS dejaba
                # de llegar hasta reiniciar el widget: ahora se reabre y se sigue escuchando.
                self.err = f"UDP {port}: {e.strerror or e}; listening again…"
                time.sleep(1)
                if not self.run:
                    break
                if getattr(e, "winerror", None) == 10054 or isinstance(e, ConnectionResetError):
                    continue                           # (aviso de Windows sin importancia: mismo socket)
                try:
                    self.sock.close()
                except OSError:
                    pass
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    try:
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    except OSError:
                        pass
                    s.bind(("", port))
                    s.settimeout(1.0)
                except OSError as e2:
                    self.err = f"cannot listen on UDP {port}: {e2.strerror or e2}; retrying…"
                    time.sleep(4)
                    continue
                self.sock = s
                self._closers.append(s)
                continue
            if self.err:
                self.err = ""
            self._feed(data.decode("ascii", "ignore"), f"{addr[0]} UDP {port}")

    def _read_stream(self, conn, src):
        """Lee líneas de una conexión TCP hasta que se corta."""
        conn.settimeout(1.0)
        pend = ""
        while self.run:
            try:
                data = conn.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            if not data:
                return
            pend += data.decode("ascii", "ignore")
            done, pend = _split_lines(pend)
            if done:
                self._feed(done, src)
            if len(pend) > 4096:
                pend = ""

    def _tcp_client(self):
        host = self.cfg.get(self.px + "_tcp_host", "127.0.0.1")
        port = int(self.cfg.get(self.px + "_tcp_port", 4001))
        while self.run:
            try:
                conn = socket.create_connection((host, port), timeout=4)
            except OSError as e:
                self.err = f"cannot connect to {host}:{port} ({e.strerror or e}); retrying…"
                for _ in range(5):
                    if not self.run:
                        return
                    time.sleep(1)
                continue
            self.err, self.status = "", f"connected to {host}:{port}"
            self._closers.append(conn)
            self._read_stream(conn, f"TCP {host}:{port}")
            try:
                conn.close()
            except OSError:
                pass
            self._forget(conn)
            if self.run:
                self.err = f"connection to {host}:{port} lost; retrying…"
                time.sleep(2)

    def _tcp_server(self):
        port = int(self.cfg.get(self.px + "_tcp_listen", 4001))
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("", port))
            srv.listen(4)
            srv.settimeout(1.0)
        except OSError as e:
            self.err = f"cannot listen on TCP {port}: {e.strerror or e}"
            return
        self._closers.append(srv)
        self.status = f"listening on TCP {port}"
        while self.run:
            try:
                conn, addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self._closers.append(conn)
            self.status = f"client {addr[0]} on TCP {port}"
            threading.Thread(target=self._serve_client, args=(conn, f"{addr[0]} TCP {port}"),
                             daemon=True).start()

    def _serve_client(self, conn, src):
        try:
            self._read_stream(conn, src)
        finally:
            try:
                conn.close()
            except OSError:
                pass
            self._forget(conn)

    def _serial(self):
        name = self.cfg.get(self.px + "_serial", "COM1")
        baud = int(self.cfg.get(self.px + "_baud", 4800))
        try:
            import serial                              # pyserial
        except ImportError:
            self.err = "serial support missing: open GPS settings and press Apply to install it"
            return
        while self.run:
            try:
                ser = serial.Serial(name, baud, timeout=1)
            except Exception as e:                     # noqa: BLE001
                self.err = f"cannot open {name}: {str(e)[:80]}; retrying…"
                for _ in range(5):
                    if not self.run:
                        return
                    time.sleep(1)
                continue
            self.err, self.status = "", f"{name} open at {baud} bd"
            self._closers.append(ser)
            pend = ""
            while self.run:
                try:
                    data = ser.read(ser.in_waiting or 1)
                except Exception:                      # noqa: BLE001
                    break
                if not data:
                    continue
                pend += data.decode("ascii", "ignore")
                done, pend = _split_lines(pend)
                if done:
                    self._feed(done, f"{name} {baud} bd")
                if len(pend) > 4096:
                    pend = ""
            try:
                ser.close()
            except Exception:                          # noqa: BLE001
                pass
            self._forget(ser)
            if self.run:
                self.err = f"{name} closed; retrying…"
                time.sleep(2)

    def _forget(self, c):
        """Una conexión ya cerrada sale de la lista (si no, crece con cada reconexión durante semanas)."""
        try:
            self._closers.remove(c)
        except ValueError:
            pass

    def stop(self):
        self.run = False
        for c in list(self._closers):
            try:
                c.close()
            except Exception:                          # noqa: BLE001
                pass


def serial_ports():
    """Puertos serie disponibles (necesita pyserial); lista vacía si no está."""
    try:
        from serial.tools import list_ports
        return [(p.device, p.description or "") for p in list_ports.comports()]
    except Exception:                                  # noqa: BLE001
        return []



# ====================================================================== core_export.py ===
import faulthandler
import http.server
import json
import math
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

# ------------------------------------------------------------- widget ---

# ------------------------------------------------------ exportar datos ---
EXPORT_KINDS = (("wind", "Wind"), ("cur", "Current"), ("wave", "Waves"), ("tide", "Tide"))
# colores más oscuros que los del widget: se leen sobre el fondo blanco de Excel
XL_COL = {"wind": "0F8B84", "gust": "6E8496", "cur": "E07B12", "tidecur": "B89200", "general": "7A5230",
          "wave": "1F6FD1", "swell": "8E44AD", "windsea": "4A9BD6", "tide": "3E9B2E"}


def _lin(series, t):
    """Valor interpolado (lineal) de [(t, v)] en t; None fuera del rango."""
    p = [(a, b) for a, b in series if b is not None]
    if not p or t < p[0][0] - 1800 or t > p[-1][0] + 1800:
        return None
    if t <= p[0][0]:
        return p[0][1]
    if t >= p[-1][0]:
        return p[-1][1]
    return interp([a for a, _ in p], [b for _, b in p], t)


def _near(series, t, tol=5400):
    """Valor de la muestra más cercana (para direcciones: no se interpolan)."""
    p = [(a, b) for a, b in series if b is not None]
    if not p:
        return None
    a, b = min(p, key=lambda x: abs(x[0] - t))
    return b if abs(a - t) <= tol else None


def _rnd(v, nd):
    return None if v is None else round(v, nd)


def export_range(d):
    """Primer y último instante con datos (UTC epoch)."""
    ts = [r[0] for k in ("wind_series", "cur_series", "wave_series", "tide_series") for r in (d.get(k) or [])]
    return (min(ts), max(ts)) if ts else (None, None)


def export_tables(d, kinds, t0, t1, step_h, tide_ref="MSL"):
    """Tablas listas para escribir: una por tipo de dato, en hora local del punto."""
    off = d["off"]
    step = int(step_h * 3600)
    start = math.ceil((t0 + off) / step) * step - off          # horas en punto (locales)
    times = list(range(int(start), int(t1) + 1, step))
    loc = lambda t: datetime.fromtimestamp(t + off, timezone.utc).replace(tzinfo=None)
    out = []
    if "wind" in kinds:
        s = d.get("wind_series") or []
        sp, gu, dr = [(r[0], r[1]) for r in s], [(r[0], r[3]) for r in s], [(r[0], r[2]) for r in s]
        rows = []
        for t in times:
            dd = _near(dr, t)
            rows.append([loc(t), _rnd(_lin(sp, t), 1), _rnd(_lin(gu, t), 1), _rnd(dd, 0),
                         cardinal(dd) if dd is not None else None])
        out.append({"kind": "wind", "title": "Wind", "rows": rows,
                    "headers": ["Date / Time", "Speed (kn)", "Gusts (kn)", "From (°)", "From"],
                    "nd": [None, 1, 1, 0, None],
                    "chart": {"title": "Wind (kn)", "y": "kn",
                              "series": [(1, XL_COL["wind"], None), (2, XL_COL["gust"], "dash")]}})
    if "cur" in kinds:
        s = d.get("cur_series") or []
        tot = [(r[0], r[1][0] if r[1] else None) for r in s]
        totd = [(r[0], r[1][1] if r[1] else None) for r in s]
        tid = [(r[0], r[2][0] if r[2] else None) for r in s]
        tidd = [(r[0], r[2][1] if r[2] else None) for r in s]
        rows = []
        for t in times:
            v, vd, w, wd = _lin(tot, t), _near(totd, t), _lin(tid, t), _near(tidd, t)
            gs = gd = None
            if None not in (v, vd, w, wd):
                a, b = vec(v, vd), vec(w, wd)
                gs, gd = to_sd(a[0] - b[0], a[1] - b[1])
            rows.append([loc(t), _rnd(v, 2), _rnd(vd, 0), cardinal(vd) if vd is not None else None,
                         _rnd(w, 2), _rnd(wd, 0), _rnd(gs, 2), _rnd(gd, 0)])
        has_tide = any(r[4] is not None for r in rows)
        series = [(1, XL_COL["cur"], None)] + ([(4, XL_COL["tidecur"], "dash"), (6, XL_COL["general"], "sysDot")]
                                              if has_tide else [])
        out.append({"kind": "cur", "title": "Current", "rows": rows,
                    "headers": ["Date / Time", "Total (kn)", "Setting to (°)", "To",
                                "Tidal (kn)", "Tidal to (°)", "General (kn)", "General to (°)"],
                    "nd": [None, 2, 0, None, 2, 0, 2, 0],
                    "chart": {"title": "Current (kn)", "y": "kn", "series": series}})
    if "wave" in kinds:
        s = d.get("wave_series") or []
        col = lambda i: [(r[0], r[i]) for r in s]
        hs, hd, tp, ww, wwd, sw, swd, swp = (col(i) for i in (1, 2, 3, 4, 5, 6, 7, 8))
        rows = []
        for t in times:
            rows.append([loc(t), _rnd(_lin(hs, t), 2), _rnd(_lin(tp, t), 1), _rnd(_near(hd, t), 0),
                         _rnd(_lin(sw, t), 2), _rnd(_lin(swp, t), 1), _rnd(_near(swd, t), 0),
                         _rnd(_lin(ww, t), 2), _rnd(_near(wwd, t), 0)])
        out.append({"kind": "wave", "title": "Waves", "rows": rows,
                    "headers": ["Date / Time", "Hs (m)", "Period (s)", "From (°)", "Swell (m)", "Swell T (s)",
                                "Swell from (°)", "Wind Sea (m)", "Wind Sea from (°)"],
                    "nd": [None, 2, 1, 0, 2, 1, 0, 2, 0],
                    "chart": {"title": "Waves (m)", "y": "m",
                              "series": [(1, XL_COL["wave"], None), (4, XL_COL["swell"], "dash"),
                                         (7, XL_COL["windsea"], "sysDot")]}})
    if "tide" in kinds:
        s = d.get("tide_series") or []
        rows = [[loc(t), _rnd(_lin(s, t), 2)] for t in times]
        ext = [[loc(t), k, round(v, 2)] for t, v, k in (d.get("tide_ext") or []) if t0 <= t <= t1]
        out.append({"kind": "tide", "title": "Tide", "rows": rows, "ext": ext,
                    "headers": ["Date / Time", f"Height (m, {tide_ref})"], "nd": [None, 2],
                    "chart": {"title": f"Tide (m, {tide_ref})", "y": "m",
                              "series": [(1, XL_COL["tide"], None)]}})
    return out


def write_xlsx(path, tables, meta):
    from openpyxl import Workbook
    from openpyxl.chart import Reference, ScatterChart, Series
    from openpyxl.chart.axis import ChartLines
    from openpyxl.chart.data_source import NumFmt
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "Marine data export"
    ws["A1"].font = Font(bold=True, size=16, color="1F3B57")
    for r, (k, v) in enumerate(meta, start=3):
        ws.cell(r, 1, k).font = Font(bold=True)
        ws.cell(r, 2, v)
    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 60

    thin = Side(style="thin", color="C9D3DD")
    for tb in tables:
        sh = wb.create_sheet(tb["title"])
        color = XL_COL[tb["kind"]]
        sh["A1"] = tb["title"] + " — " + meta[0][1]
        sh["A1"].font = Font(bold=True, size=13, color=color)
        sh.append([])
        sh.append(tb["headers"])
        for c in range(1, len(tb["headers"]) + 1):
            cell = sh.cell(3, c)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor=color)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = Border(bottom=thin)
            sh.column_dimensions[get_column_letter(c)].width = 19 if c == 1 else 13
        sh.row_dimensions[3].height = 32
        for row in tb["rows"]:
            sh.append(row)
        n = len(tb["rows"])
        for r in range(4, 4 + n):
            sh.cell(r, 1).number_format = "ddd dd mmm hh:mm"
            for c in range(2, len(tb["headers"]) + 1):
                cell = sh.cell(r, c)
                cell.alignment = Alignment(horizontal="center")
                nd = tb["nd"][c - 1]
                if nd is not None:
                    cell.number_format = "0" if nd == 0 else "0." + "0" * nd
        sh.freeze_panes = "B4"

        # gráfico nativo de Excel (se puede editar allí). De dispersión con líneas: el eje de tiempo
        # es continuo (un gráfico de líneas con fechas agrupa las horas por días y sale mal).
        ch = ScatterChart()
        ch.title = tb["chart"]["title"]
        ch.style = 13
        ch.height, ch.width = 10, 28
        ch.legend.position = "b"
        ch.y_axis.title = tb["chart"]["y"]
        ch.x_axis.delete = False
        ch.y_axis.delete = False
        ch.x_axis.numFmt = NumFmt(formatCode="ddd dd hh:mm", sourceLinked=False)
        ch.y_axis.numFmt = NumFmt(formatCode="0.0", sourceLinked=False)
        ch.y_axis.majorGridlines = ChartLines()
        ch.x_axis.crosses = "min"                      # eje de horas siempre abajo (aunque haya negativos)
        ch.y_axis.crosses = "min"
        ch.x_axis.majorGridlines = ChartLines()
        if n:
            serial = lambda dt: (dt - datetime(1899, 12, 30)).total_seconds() / 86400
            x0, x1 = serial(tb["rows"][0][0]), serial(tb["rows"][-1][0])
            span = max(x1 - x0, 1 / 24)
            unit = next(u for u in (1 / 8, 0.25, 0.5, 1, 2, 7) if span / u <= 12)
            ch.x_axis.scaling.min = math.floor(x0 / unit) * unit
            ch.x_axis.scaling.max = math.ceil(x1 / unit) * unit
            ch.x_axis.majorUnit = unit
        xref = Reference(sh, min_col=1, min_row=4, max_row=3 + n)
        for ci, col, dash in tb["chart"]["series"]:
            yref = Reference(sh, min_col=ci + 1, min_row=3, max_row=3 + n)
            s = Series(yref, xref, title_from_data=True)
            s.smooth = True
            s.marker.symbol = "none"
            s.graphicalProperties.line.solidFill = col
            s.graphicalProperties.line.width = 28000 if dash is None else 19000
            if dash:
                s.graphicalProperties.line.dashStyle = dash
            ch.series.append(s)
        anchor_col = get_column_letter(len(tb["headers"]) + 2)
        sh.add_chart(ch, f"{anchor_col}3")

        if tb.get("ext"):                              # pleamares y bajamares
            c0 = len(tb["headers"]) + 2
            r0 = 25
            sh.cell(r0, c0, "High & low water").font = Font(bold=True, size=12, color=color)
            for j, h in enumerate(("Date / Time", "Type", "Height (m)")):
                cell = sh.cell(r0 + 1, c0 + j, h)
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor=color)
                cell.alignment = Alignment(horizontal="center")
            for i, (dt, k, v) in enumerate(tb["ext"], start=r0 + 2):
                sh.cell(i, c0, dt).number_format = "ddd dd mmm hh:mm"
                sh.cell(i, c0 + 1, k).alignment = Alignment(horizontal="center")
                sh.cell(i, c0 + 2, v).alignment = Alignment(horizontal="center")
                sh.cell(i, c0 + 2).number_format = "0.00"
            sh.column_dimensions[get_column_letter(c0)].width = 19
    wb.save(path)


def write_txt(path, tables, meta):
    lines = ["MARINE DATA EXPORT", "=" * 18]
    lines += [f"{k:<12}{v}" for k, v in meta]
    for tb in tables:
        lines += ["", "", tb["title"].upper(), "-" * len(tb["title"])]
        heads = tb["headers"]
        w = [max(len(h), 16 if i == 0 else 6) for i, h in enumerate(heads)]
        lines.append("  ".join(h.rjust(w[i]) if i else h.ljust(w[i]) for i, h in enumerate(heads)))
        for row in tb["rows"]:
            cells = []
            for i, v in enumerate(row):
                if i == 0:
                    cells.append(v.strftime("%a %d %b %H:%M").ljust(w[0]))
                else:
                    nd = tb["nd"][i]
                    if v is None:
                        txt = "-"
                    elif isinstance(v, (int, float)) and nd is not None:
                        txt = f"{v:.{nd}f}"
                    else:
                        txt = str(v)
                    cells.append(txt.rjust(w[i]))
            lines.append("  ".join(cells))
        if tb.get("ext"):
            lines += ["", "High & low water:"]
            lines += [f"  {dt.strftime('%a %d %b %H:%M')}  {k}  {v:+.2f} m" for dt, k, v in tb["ext"]]
    with open(path, "w", encoding="utf-8", newline="\r\n" if os.name == "nt" else "\n") as f:
        f.write("\n".join(lines) + "\n")



# ====================================================================== core_obs.py ===
import csv
import math
import os
import time

OBS_FILE = os.path.join(os.path.expanduser("~"), ".widget_marino_obs.csv")
OBS_STEP_S = 600                 # una fila cada 10 min (la media de esos 10 min)
OBS_FIELDS = ["t", "lat", "lon", "kind", "meas_kn", "meas_dir", "fc_kn", "fc_dir", "source", "z", "how"]


def angle_diff(a, b):
    """Diferencia a − b en grados, entre −180 y 180."""
    return (a - b + 180) % 360 - 180


def obs_append(rows, path=None):
    """Añade filas (dicts con OBS_FIELDS) al registro."""
    path = path or OBS_FILE
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=OBS_FIELDS)
        if new:
            w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in OBS_FIELDS})


def obs_load(since=None, path=None):
    """Filas del registro (con números ya convertidos), desde «since» (unix) si se da."""
    path = path or OBS_FILE
    out = []
    try:
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                try:
                    row = {"t": float(r["t"]), "lat": float(r["lat"] or "nan"), "lon": float(r["lon"] or "nan"),
                           "kind": r["kind"], "source": r.get("source", ""), "z": r.get("z", ""),
                           "how": r.get("how") or "nmea"}
                    for k in ("meas_kn", "meas_dir", "fc_kn", "fc_dir"):
                        row[k] = float(r[k]) if r.get(k) not in ("", None) else None
                except (ValueError, KeyError):
                    continue
                if since is None or row["t"] >= since:
                    out.append(row)
    except OSError:
        pass
    return out


def obs_stats(rows, kind):
    """Sesgo y error de un tipo («wind» o «cur»): velocidad (kn) y dirección (°)."""
    rs = [r for r in rows if r["kind"] == kind and r["meas_kn"] is not None and r["fc_kn"] is not None]
    if not rs:
        return None
    ds = [r["meas_kn"] - r["fc_kn"] for r in rs]
    rel = [(r["meas_kn"] - r["fc_kn"]) / r["fc_kn"] for r in rs if r["fc_kn"] > 0.5]
    dd = [angle_diff(r["meas_dir"], r["fc_dir"]) for r in rs
          if r["meas_dir"] is not None and r["fc_dir"] is not None and r["meas_kn"] > (3 if kind == "wind" else 0.2)]
    return {
        "n": len(rs), "t0": rs[0]["t"], "t1": rs[-1]["t"],
        "bias": sum(ds) / len(ds),
        "rms": math.sqrt(sum(x * x for x in ds) / len(ds)),
        "rel_bias": (sum(rel) / len(rel)) if rel else None,
        "dir_bias": (sum(dd) / len(dd)) if dd else None,
        "dir_mae": (sum(abs(x) for x in dd) / len(dd)) if dd else None,
        "meas_mean": sum(r["meas_kn"] for r in rs) / len(rs),
        "fc_mean": sum(r["fc_kn"] for r in rs) / len(rs),
    }

# ====================================================================== core_dtn.py ===
import json
import math
import os
import re
import time
from datetime import datetime, timezone

DTN_FILE = os.path.join(os.path.expanduser("~"), ".widget_marino_dtn.json")
DTN_STALE_H = 24                 # a partir de aquí se avisa de que el pronóstico es viejo
_COMPASS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
_DEG = {c: i * 22.5 for i, c in enumerate(_COMPASS)}
_MONTHS = {m: i + 1 for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july",
                                           "august", "september", "october", "november", "december"))}
_RE_DAY = re.compile(r"^\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})\s*$")
_RE_ISSUED = re.compile(r"Issued on\s+(\d{1,2})\s+([A-Za-z]+)\s+(\d{4}),\s*(\d{1,2}):(\d{2})\s*UTC")
_RE_POS = re.compile(r"^\s*(.*?)\s*\(\s*(\d{1,2})\s*[º°]\s*(\d{1,2}(?:\.\d+)?)\s*'\s*([NS])\s+"
                     r"(\d{1,3})\s*[º°]\s*(\d{1,2}(?:\.\d+)?)\s*'\s*([EW])\s*\)", re.M)


def pdf_text(path):
    """Texto del PDF (necesita el paquete «pypdf»)."""
    import pypdf
    return "\n".join((pg.extract_text() or "") for pg in pypdf.PdfReader(path).pages)


def _row(tok):
    """Una fila de la tabla (ya troceada) → dict, o None si no cuadra. Las direcciones pueden faltar."""
    i = 1

    def num():
        nonlocal i
        v = float(tok[i])
        i += 1
        return v

    def direc():
        nonlocal i
        if i < len(tok) and tok[i] in _DEG:
            i += 1
            return _DEG[tok[i - 1]]
        return None
    try:
        d10 = direc(); s10 = num(); risk = num(); g10 = num()
        d50 = direc(); s50 = num(); g50 = num()
        wwh = num(); wwd = direc(); wwt = num()
        swh = num(); swd = direc(); swt = num()
        num(); num()                                     # Hs1, Hs2 (dos trenes de mar de fondo)
        td = direc(); hs = num(); hmax = num(); tm = num()
        cs = num(); cd = direc()
    except (ValueError, IndexError):
        return None
    return {"w10": [d10, s10, g10], "w50": [d50, s50, g50], "risk": risk, "ww": [wwh, wwd, wwt],
            "sw": [swh, swd, swt], "sea": [hs, td, tm, hmax], "cur": [cs, cd]}


def parse_dtn(text):
    """Texto del PDF → {"name", "lat", "lon", "issued", "project", "situation", "rows": [...]} o None."""
    out = {"name": "", "lat": None, "lon": None, "issued": None, "project": "", "situation": "", "rows": []}
    m = _RE_POS.search(text)
    if m:
        la = (int(m.group(2)) + float(m.group(3)) / 60) * (1 if m.group(4) == "N" else -1)
        lo = (int(m.group(5)) + float(m.group(6)) / 60) * (1 if m.group(7) == "E" else -1)
        out.update(name=m.group(1).strip()[:40], lat=round(la, 4), lon=round(lo, 4))
    m = _RE_ISSUED.search(text)
    if m and m.group(2).lower() in _MONTHS:
        out["issued"] = datetime(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)),
                                 int(m.group(4)), int(m.group(5)), tzinfo=timezone.utc).timestamp()
    m = re.search(r"^\s*(Project .+?)\s*$", text, re.M)
    if m:
        out["project"] = m.group(1)[:80]
    m = re.search(r"Meteorological Situation\s*(.+?)\s*(?:Warnings|Winds\s+Waves)", text, re.S)
    if m:
        out["situation"] = " ".join(m.group(1).split())[:1500]
    day, seen = None, set()
    for ln in text.splitlines():
        m = _RE_DAY.match(ln)
        if m and m.group(2).lower() in _MONTHS:
            day = (int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)))
            continue
        tok = ln.split()
        if day is None or len(tok) < 18 or not re.fullmatch(r"\d{2}", tok[0]) or int(tok[0]) > 23:
            continue
        r = _row(tok)
        if not r:
            continue
        r["t"] = datetime(day[0], day[1], day[2], int(tok[0]), tzinfo=timezone.utc).timestamp()
        if r["t"] not in seen:
            seen.add(r["t"])
            out["rows"].append(r)
    out["rows"].sort(key=lambda r: r["t"])
    return out if len(out["rows"]) >= 6 else None


def dtn_save(F, path=None):
    with open(path or DTN_FILE, "w", encoding="utf-8") as f:
        json.dump(F, f)


def dtn_load(path=None):
    try:
        with open(path or DTN_FILE, encoding="utf-8") as f:
            F = json.load(f)
        return F if F.get("rows") else None
    except (OSError, ValueError):
        return None


def _vi(a, b, f):
    """Interpola (velocidad, dirección) entre a y b como vector; la velocidad, lineal."""
    (sa, da), (sb, db) = a, b
    s = None if sa is None or sb is None else sa + (sb - sa) * f
    if da is None or db is None:
        return s, (da if f < 0.5 else db) if (da is not None or db is not None) else None
    u = math.sin(math.radians(da)) * (1 - f) + math.sin(math.radians(db)) * f
    v = math.cos(math.radians(da)) * (1 - f) + math.cos(math.radians(db)) * f
    return s, (math.degrees(math.atan2(u, v)) % 360 if (abs(u) + abs(v)) > 1e-9 else da)


def dtn_at(F, t):
    """Fila interpolada en el instante t (None fuera del pronóstico)."""
    rows = F["rows"]
    if not rows or t < rows[0]["t"] - 3600 or t > rows[-1]["t"]:
        return None
    t = max(t, rows[0]["t"])
    b = next(i for i, r in enumerate(rows) if r["t"] >= t)
    a = max(0, b - 1)
    ra, rb = rows[a], rows[b]
    f = 0.0 if rb["t"] == ra["t"] else (t - ra["t"]) / (rb["t"] - ra["t"])
    lin = lambda x, y: None if x is None or y is None else x + (y - x) * f
    out = {"t": t}
    for k in ("w10", "w50"):
        s, d_ = _vi((ra[k][1], ra[k][0]), (rb[k][1], rb[k][0]), f)
        out[k] = [d_, s, lin(ra[k][2], rb[k][2])]
    for k in ("ww", "sw"):
        s, d_ = _vi((ra[k][0], ra[k][1]), (rb[k][0], rb[k][1]), f)
        out[k] = [s, d_, lin(ra[k][2], rb[k][2])]
    s, d_ = _vi((ra["sea"][0], ra["sea"][1]), (rb["sea"][0], rb["sea"][1]), f)
    out["sea"] = [s, d_, lin(ra["sea"][2], rb["sea"][2]), lin(ra["sea"][3], rb["sea"][3])]
    s, d_ = _vi((ra["cur"][0], ra["cur"][1]), (rb["cur"][0], rb["cur"][1]), f)
    out["cur"] = [s, d_]
    return out


def dtn_series(F, z=10):
    """Series con la misma forma que las del widget: viento, corriente y olas."""
    wk = "w50" if z >= 30 else "w10"
    rows = F["rows"]
    return {"wind": [(r["t"], r[wk][1], r[wk][0], r[wk][2]) for r in rows],
            "cur": [(r["t"], (r["cur"][0], r["cur"][1]), None) for r in rows],
            "wave": [(r["t"], r["sea"][0], r["sea"][1], r["sea"][2], r["ww"][0], r["ww"][1],
                      r["sw"][0], r["sw"][1], r["sw"][2]) for r in rows]}


def dtn_overlay(d, F, src="dtn", compare=False, z=10):
    """Aplica el pronóstico importado a los datos ya calculados «d».
    src «dtn»: viento, corriente y olas pasan a ser los de DTN (la marea no cambia).
    compare: la otra fuente queda en d["alt"] para dibujarla como línea fina."""
    d["dtn"] = None
    if not F or not F.get("rows"):
        return d
    now = d["now"]
    age_h = (now - F["issued"]) / 3600 if F.get("issued") else None
    info = {"name": F.get("name") or "DTN", "issued": F.get("issued"), "age_h": age_h,
            "lat": F.get("lat"), "lon": F.get("lon"), "on": False, "z": 50 if z >= 30 else 10,
            "stale": age_h is not None and age_h > DTN_STALE_H, "ended": now > F["rows"][-1]["t"]}
    d["dtn"] = info
    d["model_names"] = {"wind": "ECMWF" if str(d.get("wind_model", "")).upper().startswith("ECMWF") else "Open-Meteo",
                        "cur": "Copernicus" if d.get("cur_src") == "cmems" else "Open-Meteo",
                        "wave": "Open-Meteo"}
    ser = dtn_series(F, z)
    model = {"wind": d.get("wind_series") or [], "cur": d.get("cur_series") or [], "wave": d.get("wave_series") or []}
    cur = dtn_at(F, now)
    if src == "dtn" and cur:
        wk = "w50" if z >= 30 else "w10"
        info["on"] = True
        d["wind_series"], d["cur_series"], d["wave_series"] = ser["wind"], ser["cur"], ser["wave"]
        d["wind"] = (cur[wk][1], cur[wk][0], cur[wk][2])
        d["wind_z"] = info["z"]
        d["cur_total"] = (cur["cur"][0], cur["cur"][1]) if cur["cur"][1] is not None else None
        d["cur_tide"], d["cur_res"], d["cur_src"] = None, None, "dtn"
        d["sea"] = (cur["sea"][0], cur["sea"][2], cur["sea"][1])
        d["hmax"] = cur["sea"][3]
        d["wind_wave"] = (cur["ww"][0], cur["ww"][2], cur["ww"][1])
        d["swell"] = (cur["sw"][0], cur["sw"][2], cur["sw"][1])
        if compare:
            d["alt"] = dict(model, label="Model")
    elif compare:
        d["alt"] = dict(ser, label="DTN")
    return d

# ====================================================================== core_coast.py ===
COAST_DIR = os.path.join(os.path.expanduser("~"), ".widget_marino_coast")
OVERPASS = ("https://overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter")
COAST_GRID = 0.25          # las zonas se alinean a esta rejilla (grados)…
COAST_HALF = 0.55          # …y cubren ± esto alrededor (≈ 60 km: más que lo que enseña el mapa)
COAST_TOL = 0.00012        # simplificación (~13 m): de sobra para un mapa de pocos km


def coast_key(lat, lon):
    """Zona (centro en la rejilla) que corresponde a un punto."""
    g = COAST_GRID
    return round(round(lat / g) * g, 2), round(round(lon / g) * g, 2)


def coast_bbox(key):
    la, lo = key
    return la - COAST_HALF, lo - COAST_HALF, la + COAST_HALF, lo + COAST_HALF     # S, W, N, E


def coast_path(key):
    return os.path.join(COAST_DIR, f"coast_{key[0]:+07.2f}_{key[1]:+08.2f}.json")


def simplify(pts, tol=COAST_TOL):
    """Douglas-Peucker (sin recursión) sobre [(lat, lon)], conservando los extremos."""
    n = len(pts)
    if n < 3:
        return list(pts)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        (ya, xa), (yb, xb) = pts[a], pts[b]
        dx, dy = xb - xa, yb - ya
        L = math.hypot(dx, dy) or 1e-12
        best, bi = -1.0, -1
        for i in range(a + 1, b):
            y, x = pts[i]
            d = abs(dy * (x - xa) - dx * (y - ya)) / L
            if d > best:
                best, bi = d, i
        if best > tol and bi > 0:
            keep[bi] = True
            stack.append((a, bi))
            stack.append((bi, b))
    return [p for p, k in zip(pts, keep) if k]


def parse_overpass(js):
    """Respuesta de Overpass («out geom») → líneas [[(lat, lon), …], …] en el sentido de OSM."""
    lines = []
    for el in (js or {}).get("elements") or []:
        if el.get("type") != "way":
            continue
        g = [(p["lat"], p["lon"]) for p in el.get("geometry") or [] if p and "lat" in p]
        if len(g) >= 2:
            lines.append(simplify(g))
    return lines


def coast_load(lat, lon):
    """Costa guardada de la zona del punto, o None si aún no se descargó."""
    key = coast_key(lat, lon)
    try:
        with open(coast_path(key), encoding="utf-8") as f:
            d = json.load(f)
        d["lines"] = [[tuple(p) for p in ln] for ln in d.get("lines") or []]
        return d
    except (OSError, ValueError):
        return None


def coast_fetch(lat, lon, timeout=70):
    """Descarga la costa de la zona (prueba varios servidores Overpass) y la guarda. Lanza si no puede."""
    key = coast_key(lat, lon)
    s, w, n, e = coast_bbox(key)
    q = f'[out:json][timeout:60];way["natural"="coastline"]({s:.4f},{w:.4f},{n:.4f},{e:.4f});out geom;'
    data = urllib.parse.urlencode({"data": q}).encode()
    err = None
    for url in OVERPASS:
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": "metocean-widget/2.0 (coastline)"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                js = json.loads(r.read().decode("utf-8"))
            out = {"key": list(key), "bbox": [s, w, n, e], "t": time.time(), "src": "OpenStreetMap",
                   "lines": parse_overpass(js)}
            os.makedirs(COAST_DIR, exist_ok=True)
            tmp = coast_path(key) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({**out, "lines": [[[round(a, 6), round(b, 6)] for a, b in ln] for ln in out["lines"]]}, f)
            os.replace(tmp, coast_path(key))
            return out
        except Exception as ex:                          # noqa: BLE001  (siguiente servidor)
            err = ex
    raise err or OSError("no Overpass server")

core = sys.modules[__name__]      # (núcleo incluido arriba en este mismo archivo)

# ====================================================================== ui_base.py ===
import html
import math
import os
import queue
import sys
import threading
import time
import webbrowser


from PySide6.QtCore import (Qt, QTimer, QPointF, QRectF, QRect, QPoint, QSize, Signal, QObject,
                            QPropertyAnimation, QVariantAnimation, QEasingCurve, QEvent, QUrl)
from PySide6.QtGui import (QColor, QPainter, QPen, QBrush, QFont, QFontMetricsF, QPainterPath,
                           QLinearGradient, QRadialGradient, QPolygonF, QPixmap, QImage, QTextDocument, QAction, QActionGroup, QCursor, QGuiApplication, QIcon,
                           QFontDatabase, QRegion, QTransform, QPainterPathStroker)
from PySide6.QtWidgets import (QApplication, QWidget, QFrame, QLabel, QVBoxLayout, QHBoxLayout,
                               QSizePolicy, QMenu, QToolTip, QGraphicsOpacityEffect, QDialog, QPushButton,
                               QCheckBox, QRadioButton, QButtonGroup, QLineEdit, QPlainTextEdit, QComboBox,
                               QGridLayout, QFileDialog, QColorDialog, QProxyStyle, QStyle,
                               QListWidget, QListWidgetItem, QAbstractItemView, QTextBrowser, QGraphicsEffect)
import json                       # noqa: E402
import subprocess                 # noqa: E402
from datetime import datetime, timezone   # noqa: E402

APP_NAME = "Metocean Widget"
TS = "\u2009"                     # espacio fino entre valor y unidad (igual en todo el widget)

# Escala tipográfica única (pt × escala de la caja). Todo el widget usa SOLO estos tamaños:
TYPE = {
    "value": 19,      # valor principal de cada sección (12.0 kn WSW 250°, +4.18 m…)
    "line": 14,       # líneas secundarias: Gusts/Tidal/Swell, valores del cursor, Next HW, UTC
    "title": 14,      # barra de la sección: título, fecha, hora local
    "icon": 13,       # ⓘ y ⧉ de la barra
    "chart": 10.5,    # textos del gráfico: ejes, horas de pleamar, valores del cursor en la curva
    "chart_em": 11.5, # máximo del gráfico (algo más destacado)
}
UI_FONT = "Segoe UI" if os.name == "nt" else "DejaVu Sans"
# Letra: «ui» para los textos y «num» para los números grandes y los títulos (se elige en Appearance ▸ Font)
FONTS = {"ui": UI_FONT, "num": UI_FONT, "tnum": False, "choice": "classic"}
FONT_CHOICES = (("classic", "Segoe UI (classic)"),
                ("variable", "Segoe UI Variable (Windows 11)"),
                ("bridge", "Bahnschrift numbers + Segoe UI Variable"))
SECTION_ORDER = ("wind", "cur", "wave", "tide")
TITLES = {"wind": "WIND", "cur": "CURRENT", "wave": "WAVES", "tide": "TIDE"}
SIZES = (("Small", 0.88), ("Medium", 1.0), ("Large", 1.14))
# Nombres comunes de cada dato: los mismos en la caja, el gráfico, el mapa, la tira y el cursor
COMP_NAMES = {("wind", "wind"): "Wind", ("wind", "gusts"): "Gusts", ("cur", "total"): "Current",
              ("cur", "tidal"): "Tidal", ("wave", "total"): "Waves", ("wave", "swell"): "Swell",
              ("wave", "windsea"): "Wind sea"}
MAIN_COMP = {"wind": "wind", "cur": "total", "wave": "total"}
SHOW_COMPS = {"wind": (("wind", "Wind (mean)"), ("gusts", "Gusts")),
              "cur": (("total", "Total current"), ("tidal", "Tidal current")),
              "wave": (("total", "Total sea"), ("swell", "Swell"), ("windsea", "Wind sea"))}
TIPS = {
    "wind": "Wind at 10 m height. The arrow points where the wind blows TO; the direction in degrees is "
            "where it comes FROM (meteorological convention).",
    "cur": "Surface current. Arrows point where the water flows TO.\nTotal = tidal + general circulation.",
    "wave": "Significant wave height Hs, peak period and direction (arrows point where the waves travel).",
    "tide": "Tide height above the chart datum and its rate of change. HW/LW = next high and low waters.",
}


def qc(hexcolor, alpha=None):
    c = QColor(hexcolor)
    if alpha is not None:
        c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


# ------------------------------------------------------------ transparencia
# Una sola opacidad para todo (caja, secciones sueltas, tira compacta, cuadro del cursor). Solo se hace
# transparente el FONDO; los números y letras siguen enteros y, para leerse sobre lo que haya detrás,
# llevan un halo de su color («neón»).
GLASS = {"a": 1.0, "strip": 1.0}        # «a»: caja, secciones y cuadro del cursor · «strip»: tira compacta


def glass_on():
    return GLASS["a"] < 0.995


def glow_on():
    """¿Los textos pintados (mapa) llevan halo? Con el fondo transparente (no en la paleta de cristal)."""
    return glass_on() and not glass_theme()


def crystal(a=None):
    """Fondo transparente en las paletas oscuras: aspecto de CRISTAL (fondo casi sin color y filos de luz
    marcados). Opaco, o en la paleta de día (que ya es esmerilada), todo queda como siempre."""
    a = GLASS["a"] if a is None else a
    return a < 0.995 and not glass_theme()


def crystal_fill():
    """Cuánto color lleva el relleno bajo las curvas: entero en opaco; de cristal, la mitad, y aún menos
    hacia el máximo de transparencia (allí solo un toque, para seguir viendo la forma)."""
    if not crystal():
        return 1.0
    return 0.22 + 0.28 * min(1.0, GLASS["a"] / CLEAR_FROM)


def neutral(color, t=0.8):
    """El mismo color casi sin tinte: un gris de su misma luminosidad (t = cuánto se quita el color)."""
    c = QColor(color)
    g = round(0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue())
    return mix(color, f"#{g:02x}{g:02x}{g:02x}", t)


def veil(a=None):
    """Color del fondo de las ventanas: el de la paleta, o casi gris si es de cristal."""
    return neutral(COL["bg"]) if crystal(a) else COL["bg"]


def crystal_rim(p, r, k=1.0, radius=0.0):
    """Filo de cristal alrededor de un rectángulo: luz fina por fuera y sombra fina por dentro (se ve
    nítido sobre un fondo claro y sobre uno oscuro), más un brillo suave arriba."""
    r = QRectF(r)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    sh = QLinearGradient(0, r.top(), 0, r.top() + min(70.0 * k, r.height() * 0.25))
    sh.setColorAt(0.0, qc("#ffffff", 0.10))
    sh.setColorAt(1.0, qc("#ffffff", 0.0))
    p.setPen(Qt.NoPen)
    p.setBrush(sh)
    p.drawRoundedRect(r, radius, radius)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(qc("#000000", 0.40), 1))
    p.drawRoundedRect(r.adjusted(1.5, 1.5, -1.5, -1.5), max(0.0, radius - 1), max(0.0, radius - 1))
    p.setPen(QPen(qc("#ffffff", 0.62), 1))
    p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.restore()


def draw_glow_text(p, rect, flags, text, color, k=1.0):
    """drawText (las etiquetas llevan su propio fondo: sin halo, que en letra pequeña emborrona)."""
    p.setPen(qc(color))
    p.drawText(rect, flags, text)


def _blur_possible():
    """¿Puede Windows desenfocar lo que hay detrás de la ventana? (Windows 10 y 11)"""
    try:
        return sys.platform == "win32" and sys.getwindowsversion().major >= 10
    except Exception:                                    # noqa: BLE001
        return False


BACKDROP = {"ok": _blur_possible()}     # (las pruebas lo fuerzan para ver el aspecto final)
GLASS_THEME_A = 0.80                    # opacidad del esmerilado sobre el escritorio desenfocado
CLEAR_FROM = 0.6                        # paletas oscuras: por debajo, el fondo se aclara hasta desaparecer…
CLEAR_MIN = 0.02                        # …en el máximo (0.3). Un mínimo invisible: si no, Windows dejaría pasar
                                        #  los clics a lo que hay detrás


def glass_theme():
    """Paleta con efecto cristal (la de día)."""
    return bool(THEME.get("glass"))


def glass_alpha(user_a):
    """Opacidad del fondo con la paleta actual: en cristal, esmerilado (o casi opaco si Windows no puede
    desenfocar: transparente sin desenfoque se vería todo lo de detrás nítido y no se leería)."""
    if glass_theme():
        if not BACKDROP["ok"]:                  # sin desenfoque: transparencia apagada = opaco de verdad
            return user_a if user_a >= 0.995 else min(user_a, 0.92)
        return min(user_a, GLASS_THEME_A)
    if user_a >= CLEAR_FROM:
        return user_a
    s = max(0.0, (user_a - 0.3) / (CLEAR_FROM - 0.3))      # paletas oscuras: hacia el máximo de transparencia el
    return max(CLEAR_MIN, user_a * s)                       #  fondo se va del todo (cristal limpio, sin color)


def bga(color, layers=2, a=None):
    """Color de fondo para una hoja de estilo, con la opacidad elegida. Los fondos van en «layers»
    capas una sobre otra (ventana + panel): cada una lleva la parte que le toca."""
    a = GLASS["a"] if a is None else a
    if layers > 1:
        a = 1.0 - (1.0 - a) ** (1.0 / layers)
    c = QColor(color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{max(0.0, min(1.0, a)):.3f})"


def bgq(color, layers=2, a=None):
    """Lo mismo, como QColor (para lo que se pinta a mano)."""
    a = GLASS["a"] if a is None else a
    if layers > 1:
        a = 1.0 - (1.0 - a) ** (1.0 / layers)
    return qc(color, a)


def _glass_strength(a=None):
    a = GLASS["a"] if a is None else a
    return min(1.0, (1.0 - a) / 0.45)                        # más transparente → más halo


class NeonEffect(QGraphicsEffect):
    """Texto legible sobre un fondo transparente: un borde oscuro pegado a las letras (para leerse
    sobre algo claro) y, por fuera, un halo difuso de su color («neón»)."""
    PAD = 7

    def __init__(self, color, parent=None):
        super().__init__(parent)
        self.color = QColor(color)

    def set_color(self, color):
        c = QColor(color)
        if c != self.color:
            self.color = c
            self.update()

    def boundingRectFor(self, rect):
        return rect.adjusted(-self.PAD, -self.PAD, self.PAD, self.PAD)

    def draw(self, painter):
        st = _glass_strength()
        lab = self.parent()
        P = self.PAD
        if isinstance(lab, QLabel):                      # el halo solo depende de la forma de las letras:
            dev = painter.device()                       #  texto, letra y tamaño. Se compone una vez (40
            dpr = dev.devicePixelRatioF() if dev is not None else 1.0   # copias) y se reutiliza aunque la
            key = (lab.text(), lab.font().key(), int(lab.alignment()), lab.wordWrap(), lab.width(),
                   lab.height(), dpr, self.color.rgba(), round(st, 2), COL["bg"])   # etiqueta se repinte
            if getattr(self, "_ck", None) == key:        #  (p. ej. en cada paso al cambiar de tamaño)
                painter.drawPixmap(QPointF(self._coff.x() - P, self._coff.y() - P), self._cpm)
                self.drawSource(painter)
                return
        else:
            key = None
        res = self.sourcePixmap(Qt.LogicalCoordinates, mode=QGraphicsEffect.NoPad)
        pm, off = res if isinstance(res, tuple) else (res, QPoint(0, 0))
        if pm.isNull():
            return
        off = QPointF(off)
        if key is None:
            key = (pm.cacheKey(), self.color.rgba(), round(st, 2), COL["bg"])
        if getattr(self, "_ck", None) != key:
            self._ck, self._cpm, self._coff = key, self._compose(pm, st), off
        painter.drawPixmap(QPointF(off.x() - P, off.y() - P), self._cpm)
        painter.drawPixmap(off, pm)

    def _compose(self, pm, st):
        dpr = pm.devicePixelRatio()
        P = self.PAD

        def silhouette(col):
            im = QPixmap(pm.size())
            im.setDevicePixelRatio(dpr)
            im.fill(Qt.transparent)
            q = QPainter(im)
            q.drawPixmap(0, 0, pm)
            q.setCompositionMode(QPainter.CompositionMode_SourceIn)
            q.fillRect(im.rect(), col)
            q.end()
            return im

        ring = [(math.cos(math.pi * i / 4), math.sin(math.pi * i / 4)) for i in range(8)]
        glow, dark = silhouette(self.color), silhouette(QColor(COL["bg"]))
        out = QPixmap(pm.width() + int(2 * P * dpr), pm.height() + int(2 * P * dpr))
        out.setDevicePixelRatio(dpr)
        out.fill(Qt.transparent)
        q = QPainter(out)
        for rad, al in ((5.0, 0.05), (3.6, 0.08), (2.4, 0.12)):          # halo de color, difuso
            q.setOpacity(al * (0.55 + 0.45 * st))
            for cx, sy in ring:
                q.drawPixmap(QPointF(P + rad * cx, P + rad * sy), glow)
        for rad, al in ((1.6, 0.30), (0.9, 0.55)):                       # borde oscuro, pegado
            q.setOpacity(al * (0.5 + 0.5 * st))
            for cx, sy in ring:
                q.drawPixmap(QPointF(P + rad * cx, P + rad * sy), dark)
        q.end()                                          # (las letras las pone draw(), encima)
        return out


def set_glow(widget, color):
    """Halo «neón» en los textos de «widget» (QLabel) cuando el fondo es transparente; sin él, nada."""
    for lab in widget.findChildren(QLabel):
        eff = lab.graphicsEffect()
        if not glass_on() or glass_theme():          # (cristal: letras limpias, sin halo ni sombra)
            if eff is not None:
                lab.setGraphicsEffect(None)
            continue
        if eff is None:
            lab.setGraphicsEffect(NeonEffect(color, lab))
        else:
            eff.set_color(color)
            eff.update()


def glow_text(p, x, base, txt, color, r=1.6, a=None):
    """Lo mismo para texto pintado a mano: halo de color y borde oscuro, antes del texto."""
    a = GLASS["a"] if a is None else a
    if a >= 0.995 or not txt:
        return
    if glass_theme():                                    # cristal: letras limpias
        return
    st = _glass_strength(a)
    ring = [(math.cos(math.pi * i / 4), math.sin(math.pi * i / 4)) for i in range(8)]
    p.save()
    for rad, al in ((r * 3.0, 0.05), (r * 2.2, 0.08), (r * 1.5, 0.12)):
        p.setPen(qc(color, al * (0.55 + 0.45 * st)))
        for cx, sy in ring:
            p.drawText(QPointF(x + rad * cx, base + rad * sy), txt)
    for rad, al in ((1.6, 0.30), (0.9, 0.55)):
        p.setPen(qc(COL["bg"], al * (0.5 + 0.5 * st)))
        for cx, sy in ring:
            p.drawText(QPointF(x + rad * cx, base + rad * sy), txt)
    p.restore()


def set_css(w, css):
    """setStyleSheet solo si cambia (es caro: recalcula estilo y tamaño; al mover el cursor se llama mucho)."""
    if w.styleSheet() != css:
        w.setStyleSheet(css)


def font(px, bold=False, num=False):
    """Letra de los textos o —num— la de los números grandes y títulos (con cifras de ancho fijo si la
    letra las tiene: los valores no «bailan» al cambiar)."""
    f = QFont(FONTS["num"] if num else FONTS["ui"])
    f.setPixelSize(max(6, int(round(px))))
    f.setBold(bold)
    if num and FONTS["tnum"]:
        try:
            f.setFeature(QFont.Tag("tnum"), 1)
        except Exception:                                # (Qt < 6.7: sin esa opción)
            pass
    return f


def font_families():
    try:
        return set(QFontDatabase.families())
    except Exception:
        return set()


def font_choice_ok(choice):
    """¿Está instalada en este PC la letra de esa opción?"""
    fam = font_families()
    if choice == "variable":
        return any(f.startswith("Segoe UI Variable") for f in fam)
    if choice == "bridge":
        return "Bahnschrift" in fam
    return True


def set_fonts(choice):
    """Aplica la opción de letra (si no está instalada, la clásica)."""
    fam = font_families()
    first = lambda *names: next((n for n in names if n in fam), UI_FONT)   # noqa: E731
    var_txt = first("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI Variable Small")
    var_big = first("Segoe UI Variable Display", "Segoe UI Variable", "Segoe UI Variable Text")
    if choice == "variable" and font_choice_ok("variable"):
        FONTS.update(ui=var_txt, num=var_big, tnum=True, choice="variable")
    elif choice == "bridge" and font_choice_ok("bridge"):
        FONTS.update(ui=var_txt, num="Bahnschrift", tnum=True, choice="bridge")
    else:
        FONTS.update(ui=UI_FONT, num=UI_FONT, tnum=False, choice="classic")


def paint_arc_text(p, cx, cy, r, mid_deg, text, fnt, color, bottom=False, span_deg=80.0):
    """Texto en arco, centrado en el rumbo mid_deg (0 = arriba, sentido horario), con la línea base en el
    radio r. Arriba se lee por fuera; abajo (bottom) va derecho, de izquierda a derecha. «text» puede ser
    una lista de (texto, color): van seguidos, separados por « · ». Si no cabe en span_deg, la letra se
    achica (hasta el 75 %) y, si aún no cabe, se acorta el trozo más largo con «…»."""
    segs = [(t, c) for t, c in text if t] if isinstance(text, (list, tuple)) else [(text, color)]
    if not segs or r <= 0:
        return
    sep = " · "
    fm = QFontMetricsF(fnt)
    room = math.radians(span_deg) * r
    full = lambda sg: sep.join(t for t, _c in sg)               # noqa: E731
    if fm.horizontalAdvance(full(segs)) > room:
        f2 = QFont(fnt)
        px = fnt.pixelSize()
        while px > 6 and px > fnt.pixelSize() * 0.75 and QFontMetricsF(f2).horizontalAdvance(full(segs)) > room:
            px -= 1
            f2.setPixelSize(px)
        fnt, fm = f2, QFontMetricsF(f2)
        guard = 200
        while fm.horizontalAdvance(full(segs)) > room and guard:  # el trozo más largo, con «…»
            guard -= 1
            i_ = max(range(len(segs)), key=lambda n: len(segs[n][0]))
            t_, c_ = segs[i_]
            base = t_[:-1] if t_.endswith("…") else t_
            if len(base) <= 2:
                break
            segs[i_] = (base[:-1].rstrip() + "…", c_)
    glow = glow_on()
    dev = p.device()
    dpr = dev.devicePixelRatioF() if dev is not None else 1.0
    simple = p.transform().type() in (QTransform.TxNone, QTransform.TxTranslate)
    key = (tuple(segs), round(cx, 1), round(cy, 1), round(r, 1), round(mid_deg, 2), fnt.key(), bottom,
           glow, COL["bg"], COL["dim"], dpr, simple)
    hit = _ARC_CACHE.get(key)
    if hit is None:
        layers = _arc_layers(cx, cy, r, mid_deg, segs, sep, fnt, bottom, glow)
        hit = layers
        if simple and layers:                           # ya pintado en una imagen: repintar es copiarla
            br = layers[0][1].boundingRect()
            for _b, pa in layers[1:]:
                br = br.united(pa.boundingRect())
            x0, y0 = math.floor(br.left()) - 1, math.floor(br.top()) - 1
            w, h = math.ceil(br.right()) + 1 - x0, math.ceil(br.bottom()) + 1 - y0
            pm = QPixmap(max(1, int(math.ceil(w * dpr))), max(1, int(math.ceil(h * dpr))))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.Antialiasing)
            q.translate(-x0, -y0)
            for brush, path in layers:
                q.fillPath(path, brush)
            q.end()
            hit = (pm, QPointF(x0, y0))
        if len(_ARC_CACHE) > 400:
            _ARC_CACHE.clear()
        _ARC_CACHE[key] = hit
    if isinstance(hit, tuple):
        p.drawPixmap(hit[1], hit[0])
        return
    p.save()
    p.setPen(Qt.NoPen)
    for brush, path in hit:
        p.fillPath(path, brush)
    p.restore()


_ARC_CACHE = {}     # textos en arco ya convertidos en figuras: el bisel se repinta sin rehacer las letras
_GLYPHS = {}        # cada letra, como figura, por tipo de letra


def _arc_layers(cx, cy, r, mid_deg, segs, sep, fnt, bottom, glow):
    """Las capas (relleno, figura) de un texto en arco: opcionalmente el halo y, encima, las letras."""
    chars = []
    for n, (t_, c_) in enumerate(segs):
        if n:
            chars += [(ch, COL["dim"]) for ch in sep]
        chars += [(ch, c_) for ch in t_]
    fnt = QFont(fnt)                                    # sin «hinting»: anchos exactos (con decimales) y
    fnt.setHintingPreference(QFont.PreferNoHinting)     #  cada letra en su sitio, sin saltos de píxel
    fnt.setKerning(True)
    fm = QFontMetricsF(fnt)
    full_t = "".join(ch for ch, _c in chars)
    xs = [fm.horizontalAdvance(full_t[:i]) for i in range(len(full_t) + 1)]   # (con el «kerning»)
    w = xs[-1]
    sgn = -1.0 if bottom else 1.0
    a0 = math.radians(mid_deg) - sgn * w / 2 / r
    fk = fnt.key()
    paths = {}                                          # una figura por color: se pinta de una vez (rápido)
    for i, (ch, c_) in enumerate(chars):
        if ch == " ":
            continue
        cw = xs[i + 1] - xs[i]
        am = a0 + sgn * (xs[i] + cw / 2) / r            # el centro de cada letra, sobre el arco
        g = _GLYPHS.get((fk, ch))
        if g is None:
            g = QPainterPath()
            g.addText(QPointF(0, 0), fnt, ch)           # (como trazo: nítido en cualquier ángulo)
            if len(_GLYPHS) > 3000:
                _GLYPHS.clear()
            _GLYPHS[(fk, ch)] = g
        tr = QTransform()
        tr.translate(cx + r * math.sin(am), cy - r * math.cos(am))
        tr.rotate(math.degrees(am) + (180 if bottom else 0))
        tr.translate(-cw / 2, 0)
        paths.setdefault(c_, QPainterPath()).addPath(tr.map(g))
    layers = []
    if glow and fnt.pixelSize() >= 15:                  # fondo transparente: solo los textos grandes
        st = QPainterPathStroker()                      #  brillan (un halo suave de su color); los
        st.setWidth(4.0)                                #  pequeños van limpios, sin halo (se leen mejor)
        st.setJoinStyle(Qt.RoundJoin)
        for c_, path in paths.items():
            layers.append((qc(c_, .18), st.createStroke(path)))
    for c_, path in paths.items():
        layers.append((qc(c_), path))
    return layers


def paint_arrow(p, cx, cy, towards, length, color, width=2.0):
    """Flecha centrada en (cx, cy) que apunta hacia «towards» (grados, 0 = norte = arriba)."""
    if towards is None:
        return
    a = math.radians(towards)
    dx, dy = math.sin(a), -math.cos(a)
    hx, hy = cx + dx * length / 2, cy + dy * length / 2          # punta
    tx, ty = cx - dx * length / 2, cy - dy * length / 2          # cola
    head = max(4.0, length * 0.38)
    bx, by = hx - dx * head, hy - dy * head
    px_, py_ = -dy, dx
    w = head * 0.55
    p.save()
    pen = QPen(qc(color), width)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(QPointF(tx, ty), QPointF(bx, by))
    p.setPen(Qt.NoPen)
    p.setBrush(qc(color))
    p.drawPolygon(QPolygonF([QPointF(hx, hy), QPointF(bx + px_ * w, by + py_ * w),
                             QPointF(bx - px_ * w, by - py_ * w)]))
    p.restore()


def paint_icon(p, kind, color, x, y, s):
    """Icono de cada sección dibujado a mano (sin imágenes)."""
    p.save()
    pen = QPen(qc(color), max(1.4, s * 0.09))
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    k = s / 20.0
    P = lambda a, b: QPointF(x + a * k, y + b * k)
    if kind == "map":                                     # mapa de fuerzas: círculo y tres flechas
        p.drawEllipse(P(10, 10), 8.2 * k, 8.2 * k)
        for ang, ln in ((35, 7.4), (150, 5.2), (255, 6.2)):
            a = math.radians(ang)
            ex, ey = 10 + ln * math.sin(a), 10 - ln * math.cos(a)
            p.drawLine(P(10, 10), P(ex, ey))
            for da in (150, -150):
                b = a + math.radians(da)
                p.drawLine(P(ex, ey), P(ex + 2.4 * math.sin(b), ey - 2.4 * math.cos(b)))
        p.restore()
        return
    if kind == "wind":
        path = QPainterPath(P(2, 6)); path.lineTo(P(13, 6))
        path.cubicTo(P(18, 6), P(18, 1), P(14, 1))
        path.moveTo(P(2, 11)); path.lineTo(P(17, 11))
        path.moveTo(P(2, 16)); path.lineTo(P(11, 16))
        path.cubicTo(P(16, 16), P(16, 20), P(12, 20))
        p.drawPath(path)
    elif kind == "cur":
        path = QPainterPath(P(2, 13)); path.cubicTo(P(5, 8), P(8, 8), P(10, 12))
        path.cubicTo(P(12, 15), P(15, 14), P(19, 9))
        p.drawPath(path)
        paint_arrow(p, x + 18 * k, y + 9.5 * k, 50, 6 * k, color, pen.widthF())
        path2 = QPainterPath(P(2, 18)); path2.cubicTo(P(6, 15), P(10, 19), P(18, 16))
        p.drawPath(path2)
    elif kind == "wave":
        path = QPainterPath(P(1, 16)); path.cubicTo(P(4, 10), P(7, 3), P(13, 3))
        path.cubicTo(P(18, 3), P(18, 8), P(13, 8))
        path.moveTo(P(8, 6)); path.cubicTo(P(10, 12), P(14, 16), P(21, 16))
        p.drawPath(path)
    else:
        p.drawLine(P(11, 2), P(11, 15))
        paint_arrow(p, x + 11 * k, y + 4 * k, 0, 5 * k, color, pen.widthF())
        paint_arrow(p, x + 11 * k, y + 13 * k, 180, 5 * k, color, pen.widthF())
        path = QPainterPath(P(2, 18))
        for i in range(6):
            path.quadTo(P(3.5 + i * 3, 16 if i % 2 == 0 else 20), P(5 + i * 3, 18))
        p.drawPath(path)
    p.restore()


# ============================================================ estado común ===
class Bus(QObject):
    """Señales entre los hilos de descarga y la interfaz (Qt las entrega en el hilo de la interfaz)."""
    data = Signal(object, object)      # (d, raw o None)
    cm = Signal(object)                # Copernicus, que llega aparte (resultado de fetch_cm_part)
    server = Signal(object)            # el servidor local, ya abierto (se prepara en otro hilo)
    error = Signal(str)
    loc = Signal(object)
    quit = Signal()
    note = Signal(str, str)
    gps = Signal(object)
    call = Signal(object)              # ejecutar algo en el hilo de la interfaz (desde un hilo de fondo)


class View:
    """Lo que enseña un gráfico: un día del pronóstico o un zoom (t0, t1). Con animación entre los dos."""
    MIN_ZOOM = 1800                        # 30 min: el zoom más cerrado

    def __init__(self):
        self.day = 0                       # 0 = hoy, 1.., CHART_DAYS-1
        self.zoom = None                   # (t0, t1) absolutos, o None = el día entero
        self.anim = None                   # (desde_t0, desde_t1, u) mientras se desliza

    def base(self, now):
        if self.zoom:
            return self.zoom
        sh = self.day * DAY_S
        return now - core.CHART_PAST_H * 3600 + sh, now + core.CHART_NEXT_H * 3600 + sh

    def window(self, now):
        a, b = self.base(now)
        if self.anim:
            f0, f1, u = self.anim
            return f0 + (a - f0) * u, f1 + (b - f1) * u
        return a, b

    def copy_from(self, o):
        self.day, self.zoom, self.anim = o.day, o.zoom, None


class State:
    """Lo que comparten todas las secciones: datos, día visible, instante del cursor, escala."""
    def __init__(self, cfg):
        self.cfg = cfg
        self.data = None
        self.views = {"all": View(), **{k: View() for k in SECTION_ORDER}}   # «all»: secciones enlazadas
        self.rev = 0                       # sube cuando cambia algo que obliga a repintar los gráficos
        self.hover_t = None
        self.hover_kind = None             # sección donde está el ratón
        self.k = 1.0                       # escala de letra (según ancho de la caja y «Text size»)
        self.pulse = 0.0

    def plotted(self, kind, comp):
        """¿Está encendido este dato? UN SOLO interruptor para todo: clic en su valor (o Menú ▸ Sections)
        lo apaga a la vez en el gráfico, en el mapa, en la tira y en el cuadro del cursor. Su valor en la
        caja se queda, atenuado: es el propio interruptor para volver a encenderlo."""
        if kind == "tide":                     # la marea es una sola curva: siempre se dibuja
            return True
        return not ((self.cfg.get("plot_off") or {}).get(kind) or {}).get(comp, False)

    def shown(self, kind, comp):
        """(Antes había un segundo interruptor que quitaba la línea de la caja; ahora todas las líneas se
        ven siempre y lo apagado se atenúa: ver plotted.)"""
        return True

    @property
    def linked(self):
        return bool(self.cfg.get("linked", True))

    def vw(self, kind=None):
        """Vista de una sección: la común si están enlazadas, la suya si no."""
        return self.views["all"] if self.linked or kind not in self.views else self.views[kind]

    @property
    def day(self):
        return self.vw().day

    def view(self, now, kind=None):
        return self.vw(kind).window(now)

    def hover(self, kind):
        """Instante del cursor para esta sección (desenlazadas: solo la sección donde está el ratón)."""
        if self.hover_t is None or self.linked or self.hover_kind in (None, kind):
            return self.hover_t
        return None

    def full(self, now):
        return now - core.CHART_PAST_H * 3600, now + CHART_DAYS * DAY_S

    def max_day(self):
        """Último día al que se puede avanzar sin salirse de los 7 días de pronóstico."""
        return max(0, CHART_DAYS - math.ceil(core.CHART_NEXT_H / 24))


def at(series, t):
    p = [(a, b) for a, b in series if b is not None]
    return smooth_at([a for a, _ in p], [b for _, b in p], t) if len(p) > 1 else None


def dir_at(series, t):
    p = [(a, b) for a, b in series if b is not None]
    if not p:
        return None
    a, b = min(p, key=lambda x: abs(x[0] - t))
    return b if abs(a - t) <= 5400 else None


# Escala Beaufort (OMM, viento medio a 10 m en nudos): fuerza n mientras el viento esté por debajo de su tope.
BEAUFORT = ((0, "Calm", 0.5), (1, "Light air", 3.5), (2, "Light breeze", 6.5), (3, "Gentle breeze", 10.5),
            (4, "Moderate breeze", 16.5), (5, "Fresh breeze", 21.5), (6, "Strong breeze", 27.5), (7, "Near gale", 33.5),
            (8, "Gale", 40.5), (9, "Strong gale", 47.5), (10, "Storm", 55.5), (11, "Violent storm", 63.5),
            (12, "Hurricane force", math.inf))
# Estado de la mar (OMM código 3700, escala Douglas): número 0–9 por la altura significativa total (tope, m).
SEA_STATES = ((0, "Calm (glassy)", 0.0), (1, "Calm (rippled)", 0.1), (2, "Smooth", 0.5), (3, "Slight", 1.25),
              (4, "Moderate", 2.5), (5, "Rough", 4.0), (6, "Very rough", 6.0), (7, "High", 9.0), (8, "Very high", 14.0),
              (9, "Phenomenal", math.inf))


def beaufort(kn):
    """(fuerza, nombre) del viento medio a 10 m, o None."""
    if kn is None:
        return None
    return next(((n, nm) for n, nm, top in BEAUFORT if kn < top), BEAUFORT[-1][:2])


def sea_state(hs):
    """(código 0–9, nombre) de la altura significativa total, o None."""
    if hs is None:
        return None
    return next(((n, nm) for n, nm, top in SEA_STATES if hs <= top), SEA_STATES[-1][:2])


def wind10_at(d, t):
    """Viento medio a 10 m en t (aunque se muestre a 50 m): para la escala Beaufort."""
    ser = d.get("wind10_series") or [(r[0], r[1]) for r in d.get("wind_series") or []]
    return at(ser, t)


# Límites de seguridad del proyecto: (sección, dato, nombre, unidad). La marea tiene máximo y mínimo.
# «bft» y «ss» son escalas: el límite es la fuerza / el estado máximo permitido.
LIMIT_ITEMS = {"wind": (("wind", "Wind (mean)", "kn"), ("gusts", "Gusts", "kn"), ("bft", "Beaufort", "0–12")),
               "cur": (("total", "Total current", "kn"), ("tidal", "Tidal current", "kn")),
               "wave": (("total", "Hs total sea", "m"), ("ss", "Sea state", "0–9"), ("swell", "Swell", "m"),
                        ("windsea", "Wind sea", "m")),
               "tide": (("high", "Tide higher than", "m"), ("low", "Tide lower than", "m"))}


def limit_of(st, kind, comp):
    v = ((st.cfg.get("limits") or {}).get(kind) or {}).get(comp)
    try:
        f = None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None
    return None if f == 0 else f                       # 0 = apagado


def over(st, kind, comp, v):
    """¿Pasa el valor el límite de seguridad? (la marea «low»: por debajo)."""
    if v is None:
        return False
    if kind == "tide" and comp is None:
        return over(st, "tide", "high", v) or over(st, "tide", "low", v)
    if kind == "wind" and comp == "bft":             # v = viento a 10 m
        L = limit_of(st, "wind", "bft")
        return L is not None and beaufort(v)[0] > L
    if kind == "wave" and comp == "ss":              # v = Hs total
        L = limit_of(st, "wave", "ss")
        return L is not None and sea_state(v)[0] > L
    if kind == "wave" and comp == "total" and over(st, "wave", "ss", v):
        return True                                  # (el Hs también se pinta en rojo si pasa el estado de la mar)
    L = limit_of(st, kind, comp)
    if L is None:
        return False
    return v < L if (kind == "tide" and comp == "low") else v > L


def span_text(sec):
    """Duración corta: «45 min», «6 h», «1.5 d»."""
    h = sec / 3600
    if h < 1:
        return f"{round(sec / 60)} min"
    if h < 48:
        return f"{h:.1f}".rstrip("0").rstrip(".") + " h"
    return f"{h / 24:.1f}".rstrip("0").rstrip(".") + " d"


def dir_interp(series, t):
    """Dirección (°) en el instante t, interpolada por el camino más corto entre las horas vecinas."""
    import bisect
    p = [(a, b) for a, b in series if b is not None]
    if not p:
        return None
    T = [a for a, _ in p]
    i = bisect.bisect_right(T, t)
    if i == 0 or i == len(p):
        a, b = p[0] if i == 0 else p[-1]
        return b % 360 if abs(a - t) <= 5400 else None
    (ta, da), (tb, db) = p[i - 1], p[i]
    if tb - ta > 3 * 3600:
        return None
    u = (t - ta) / (tb - ta) if tb > ta else 0
    diff = (db - da + 180) % 360 - 180
    return (da + diff * u) % 360


def sync_now_values(d):
    """Valores principales (corriente y olas) en el instante «ahora» sacados de las MISMAS curvas que usan
    el gráfico, el cursor y el mapa. Antes eran el dato de la hora más cercana: cambiaban de golpe cada
    hora y no coincidían con el mapa, que va por la curva."""
    t = d.get("now")
    if t is None:
        return d
    ser = d.get("cur_series") or []
    for key, idx, name in (("cur_total", 1, "total"), ("cur_tide", 2, "tidal")):
        v = at([(r[0], r[idx][0]) for r in ser if len(r) > idx and r[idx]], t)
        dr = dir_interp([(r[0], r[idx][1]) for r in ser if len(r) > idx and r[idx]], t)
        if v is not None and dr is not None:
            d[key] = (v, dr)
    ser = d.get("wave_series") or []
    for key, iv, idr in (("sea", 1, 2), ("wind_wave", 4, 5), ("swell", 6, 7)):
        old = d.get(key) or (None, None, None)
        v = at([(r[0], r[iv]) for r in ser if len(r) > idr], t)
        dr = dir_interp([(r[0], r[idr]) for r in ser if len(r) > idr], t)
        if v is None:
            continue
        ip = {"sea": 3, "swell": 8}.get(key)
        tp = at([(r[0], r[ip]) for r in ser if len(r) > ip], t) if ip else None
        d[key] = (v, tp if tp is not None else old[1], dr if dr is not None else old[2])
    return d


def values_at(d, t):
    """Copia de los datos con los valores «de ahora» calculados en el instante t (el del cursor): viento,
    corriente, olas y marea, de las mismas curvas que el gráfico. d["now"] pasa a ser t."""
    v = dict(d)
    v["now"] = t
    sync_now_values(v)
    ws = d.get("wind_series") or []
    s = at([(r[0], r[1]) for r in ws if r[1] is not None], t)
    if s is not None:
        g = at([(r[0], r[3]) for r in ws if len(r) > 3 and r[3] is not None], t)
        v["wind"] = (s, dir_interp([(r[0], r[2]) for r in ws], t), g)
    ts = d.get("tide_series") or []
    h = at(ts, t)
    if h is not None:
        h2 = at(ts, t + 1800)
        v["tide_now"], v["tide_rate"] = h, (None if h2 is None else (h2 - h) * 2)
    return v


def hover_dirs(kind, d):
    """Series de dirección para los valores del cursor (viento y olas: DESDE; corriente: HACIA)."""
    if kind == "wind":
        return {"wind": [(t, dr) for t, _, dr, _ in d.get("wind_series") or []]}
    if kind == "cur":
        ser = d.get("cur_series") or []
        return {"total": [(t, tt[1]) for t, tt, _ in ser if tt],
                "tidal": [(t, td[1]) for t, _, td in ser if td]}
    if kind == "wave":
        ser = d.get("wave_series") or []
        return {"total": [(r[0], r[2]) for r in ser], "swell": [(r[0], r[7]) for r in ser],
                "windsea": [(r[0], r[5]) for r in ser]}
    return {}


# Mar cruzada: swell y mar de viento, los dos importantes y de direcciones distintas. Entonces la dirección y el
# periodo MEDIOS del total no son los de ninguna ola real: se dice «crossed» y se enseñan los dos por separado.
# (el usuario los elige en el menú «Crossed sea»; se guardan en la configuración)
CROSS = {"on": True,                # avisar de mar cruzada
         "deg": 45.0,               # más de 45° entre las dos direcciones…
         "min": 0.2,                # …los dos de 0.2 m o más…
         "ratio": 0.5}              # …y el menor, al menos la mitad del mayor (≥ 25 % de su energía)
CROSS_DEFAULT = dict(CROSS)
CROSS_DEG_CHOICES = (30, 45, 60, 90)
CROSS_RATIO_CHOICES = ((0.33, "a third"), (0.5, "half"), (0.67, "two thirds"))
CROSS_MIN_CHOICES = (0.1, 0.2, 0.3, 0.5, 1.0)


def set_cross(cfg):
    """Umbrales de la mar cruzada desde la configuración (lo que no valga, el valor por defecto)."""
    g = cfg.get("crossed") if isinstance(cfg.get("crossed"), dict) else {}
    CROSS.update(CROSS_DEFAULT)
    try:
        CROSS["on"] = bool(g.get("on", True))
        CROSS["deg"] = min(170.0, max(10.0, float(g.get("deg", CROSS_DEFAULT["deg"]))))
        CROSS["min"] = min(5.0, max(0.0, float(g.get("min", CROSS_DEFAULT["min"]))))
        CROSS["ratio"] = min(1.0, max(0.0, float(g.get("ratio", CROSS_DEFAULT["ratio"]))))
    except (TypeError, ValueError):
        CROSS.update(CROSS_DEFAULT)
_WCOLS = {"ser": None, "n": -1, "cols": None}


def _wave_cols(d):
    """Columnas (t, valor) del swell y del mar de viento (se guardan mientras no cambien los datos)."""
    ser = d.get("wave_series") or []
    if _WCOLS["ser"] is not ser or _WCOLS["n"] != len(ser):
        col = lambda i: [(r[0], r[i]) for r in ser if len(r) > i and r[i] is not None]   # noqa: E731
        _WCOLS.update(ser=ser, n=len(ser), cols=(col(6), col(7), col(4), col(5)))
    return _WCOLS["cols"]


def crossed(sh, sd, wh, wd):
    """¿Mar cruzada? (alturas y direcciones DESDE del swell y del mar de viento)
    → {"ang": grados entre ellos, "swell": (h, desde), "windsea": (h, desde)} o None."""
    if not CROSS["on"] or None in (sh, sd, wh, wd):
        return None
    lo, hi = sorted((sh, wh))
    if lo < CROSS["min"] or lo < CROSS["ratio"] * hi:
        return None
    ang = abs((sd - wd + 180) % 360 - 180)
    return {"ang": ang, "swell": (sh, sd % 360), "windsea": (wh, wd % 360)} if ang > CROSS["deg"] else None


def crossed_at(d, t):
    """¿Mar cruzada en el instante t? (de las mismas curvas que el gráfico, el cursor y el mapa)"""
    if not d or t is None or not CROSS["on"]:
        return None
    sh_, sd_, wh_, wd_ = _wave_cols(d)
    sh, wh = at(sh_, t), at(wh_, t)
    if sh is None or wh is None or min(sh, wh) < CROSS["min"]:     # (lo barato, primero)
        return None
    return crossed(sh, dir_interp(sd_, t), wh, dir_interp(wd_, t))


def cross_arrows(cx):
    """«Flecha» de la mar cruzada: ("cross", hacia donde va el swell, hacia donde va el mar de viento)."""
    return ("cross", (cx["swell"][1] + 180) % 360, (cx["windsea"][1] + 180) % 360)


def paint_dir(p, x, y, towards, length, color, width=2.0):
    """Una flecha, o —mar cruzada— las dos en aspa, con los colores del swell y del mar de viento."""
    if isinstance(towards, tuple):
        for a, comp in zip(towards[1:], ("swell", "windsea")):
            paint_arrow(p, x, y, a, length * 0.92, comp_color("wave", comp), width * 0.9)
    else:
        paint_arrow(p, x, y, towards, length, color, width)


HMAX_HOURS = 3                      # ola máxima esperable: en un mar estable de 3 h (la práctica habitual)


def hmax(hs, tp=None, hours=HMAX_HOURS):
    """Ola máxima más probable en «hours» horas de mar con esa Hs (Rayleigh): Hs·√(½·ln N), con N = olas
    en ese tiempo (por el periodo; si no se sabe, 1000 → ≈ 1.86·Hs)."""
    if hs is None:
        return None
    n = hours * 3600.0 / tp if tp and tp > 0.5 else 1000.0
    return hs * math.sqrt(0.5 * math.log(max(n, 10.0)))


def hmax_tip(hs, hm):
    return (f"<b>Expected maximum wave ≈ {hm:.1f} m</b><br>"
            f"Hs {hs:.1f} m is the significant height: about the mean of the highest third of the waves."
            f"<br>In {HMAX_HOURS} hours of this sea, single waves about {hm / hs:.1f} × Hs are normal "
            "(Rayleigh statistics);<br>"
            "<span style='color:#8aa'>an even higher one is possible, but rare.</span>") if hs else ""


def crossed_tip(cx):
    """Explicación corta de la mar cruzada (tooltip)."""
    return (f"<b>Crossed sea</b>: swell {cx['swell'][0]:.1f} m from {cardinal(cx['swell'][1])} and wind sea "
            f"{cx['windsea'][0]:.1f} m from {cardinal(cx['windsea'][1])}, {cx['ang']:.0f}° apart "
            f"(menu ▸ Crossed sea: over {CROSS['deg']:.0f}°).<br>"
            "<span style='color:#8aa'>The mean direction and period of the total would not match any real "
            "wave: look at the two lines below.</span>")


def comp_color(kind, comp):
    """El color de cada dato: el mismo en su curva, en su valor y en su marca del mapa."""
    if kind == "wind":
        return COL["wind"] if comp != "gusts" else mix(COL["wind"], COL["fg"], 0.55)
    if kind == "cur":
        return COL["tidecur"] if comp == "tidal" else COL["cur"]
    if kind == "wave":
        return {"swell": COL["swell"], "windsea": mix(COL["wave"], COL["fg"], 0.45)}.get(comp, COL["wave"])
    return COL.get(kind, COL["fg"])


def chart_spec(kind, d, st):
    """Qué se dibuja en el gráfico de cada sección: curvas visibles, flechas, unidad, decimales."""
    cross = False
    if kind == "wind":
        ser = d.get("wind_series") or []
        comps = [("wind", [(t, s) for t, s, _, _ in ser], comp_color("wind", "wind"), "Wind"),
                 ("gusts", [(t, g) for t, _, _, g in ser if g is not None], comp_color("wind", "gusts"),
                  "Gusts")]
        arrows = [(t, dr + 180) for t, _, dr, _ in ser if dr is not None]
        unit, nd, floor = "kn", 1, 2
    elif kind == "cur":
        ser = d.get("cur_series") or []
        comps = [("total", [(t, tt[0] if tt else None) for t, tt, _ in ser], comp_color("cur", "total"), "Total"),
                 ("tidal", [(t, td[0]) for t, _, td in ser if td], comp_color("cur", "tidal"), "Tidal")]
        if st.plotted("cur", "total") or not st.plotted("cur", "tidal"):   # flechas: las del dato encendido
            arrows = [(t, tt[1]) for t, tt, _ in ser if tt and tt[1] is not None]
        else:
            arrows = [(t, td[1]) for t, _, td in ser if td and td[1] is not None]
        unit, nd, floor = "kn", 2, 0.2
    else:
        ser = d.get("wave_series") or []
        comps = [("total", [(r[0], r[1]) for r in ser], comp_color("wave", "total"), "Hs"),
                 ("swell", [(r[0], r[6]) for r in ser if r[6] is not None], comp_color("wave", "swell"), "Sw"),
                 ("windsea", [(r[0], r[4]) for r in ser if r[4] is not None], comp_color("wave", "windsea"),
                  "WS")]
        col = 2                                              # flechas: las del dato encendido
        if not st.plotted("wave", "total"):
            col = 5 if st.plotted("wave", "windsea") else 7 if st.plotted("wave", "swell") else 2
        arrows = [(r[0], r[col] + 180) for r in ser if len(r) > col and r[col] is not None]
        unit, nd, floor = "m", 1, 0.2
        cross = col == 2 and not d.get("alt")   # flechas del total: con mar cruzada, las dos en aspa
    vis = [c for c in comps if st.shown(kind, c[0])] or comps[:1]
    if d.get("alt"):                    # comparando dos fuentes: solo la magnitud principal de cada una
        vis = comps[:1]
        if kind == "cur":
            arrows = [(t, tt[1]) for t, tt, _ in ser if tt and tt[1] is not None]
    return {"vis": vis, "arrows": arrows, "unit": unit, "nd": nd, "floor": floor, "cross": cross}


def compare_at(kind, d, t):
    """Comparación de fuentes en el instante t: [(etiqueta, valor, dirección)] (principal, la otra) o None.
    La dirección es la de la serie (viento y olas: DESDE; corriente: HACIA)."""
    alt = d.get("alt")
    if not alt or kind not in ("wind", "cur", "wave"):
        return None
    other = alt.get("label", "")
    mine = "DTN" if other == "Model" else "Model"
    key = {"wind": "wind", "cur": "total", "wave": "total"}[kind]
    out = []
    for lab, src in ((mine, d), (other, {kind_ + "_series": alt.get(kind_) for kind_ in ("wind", "cur", "wave")})):
        if kind == "wind":
            pts = [(r[0], r[1]) for r in src.get("wind_series") or []]
        elif kind == "cur":
            pts = [(r[0], r[1][0]) for r in src.get("cur_series") or [] if r[1]]
        else:
            pts = [(r[0], r[1]) for r in src.get("wave_series") or []]
        v = at([q for q in pts if q[1] is not None], t)
        dirs = hover_dirs(kind, src).get(key) or []
        dd = dir_interp([q for q in dirs if q[1] is not None], t) if v is not None and dirs else None
        out.append((lab, v, dd))
    return out


def alt_points(kind, d):
    """Curva principal de la otra fuente (comparación DTN ↔ modelo): [(t, valor)]."""
    alt = d.get("alt") or {}
    ser = alt.get(kind) or []
    if kind == "wind":
        return [(r[0], r[1]) for r in ser if r[1] is not None]
    if kind == "cur":
        return [(r[0], r[1][0]) for r in ser if r[1] and r[1][0] is not None]
    if kind == "wave":
        return [(r[0], r[1]) for r in ser if r[1] is not None]
    return []


DATE_SHIFT = 22                     # px (×escala) que la fecha y los valores del cursor van a la derecha del centro


# ================================================================ diálogos ===
DEFAULT_COLORS = {k: COL[k] for k in ("wind", "cur", "wave", "tide")}
COLOR_PRESETS = ["#4dd0c8", "#26c6da", "#5aa9ff", "#7986cb", "#b388ff", "#f48fb1", "#ef5350",
                 "#ff8a65", "#ffa040", "#ffd54f", "#d4e157", "#8bd46a", "#66bb6a", "#b0bec5"]


# ============================================================ ayuda y autor ===
APP_VERSION = "1.1"
APP_AUTHOR = "John Urrecheaga"
APP_COMPANY = "Gaeaquatic"

HELP_UI = {"en": ("Help", "Close", "Topics"), "es": ("Ayuda", "Cerrar", "Temas")}


def left_button_down():
    """Botón izquierdo pulsado ahora mismo (en Windows se pregunta al sistema: durante un
    arrastre o cambio de tamaño de ventana Qt no se entera de cuándo se suelta)."""
    if os.name == "nt":
        try:
            import ctypes
            return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:                                      # noqa: BLE001
            pass
    return bool(QGuiApplication.mouseButtons() & Qt.LeftButton)


class QuickTips(QProxyStyle):
    """Las ayudas aparecen antes (0,35 s) y se quedan hasta que se mueve el ratón."""
    def styleHint(self, hint, opt=None, widget=None, ret=None):
        if hint == QStyle.SH_ToolTip_WakeUpDelay:
            return 350
        if hint == QStyle.SH_ToolTip_FallAsleepDelay:
            return 2000
        return super().styleHint(hint, opt, widget, ret)


def tooltip_css():
    return (f"QToolTip {{ background: {COL['panel']}; color: {COL['fg']}; "
            f"border: 1px solid {COL['line']}; padding: 6px; font-family: '{FONTS['ui']}'; }}")


def menu_css():
    hi = mix(COL["panel"], COL["wave"], 0.45)
    return (f"QMenu {{ background: {COL['panel']}; color: {COL['fg']}; border: 1px solid {COL['line']};"
            f" padding: 4px; font-family: '{FONTS['ui']}'; font-size: 13px; }}"
            f"QMenu::item {{ padding: 5px 26px 5px 18px; border-radius: 4px; }}"
            f"QMenu::item:selected {{ background: {hi}; }}"
            f"QMenu::item:disabled {{ color: {mix(COL['dim'], COL['bg'], 0.15)}; font-size: 10.5px; font-weight: bold;"
            f" padding: 7px 26px 2px 10px; letter-spacing: 1px; }}"
            f"QMenu::separator {{ height: 1px; background: {COL['line']}; margin: 4px 8px; }}"
            f"QMenu::indicator {{ width: 12px; height: 12px; left: 4px; }}")


# --------------------------------------------------------------------- icono de la aplicación
ICON_COLS = ("#4dd0c8", "#ffa040", "#9b7cf0", "#8bd46a")     # viento, corriente, olas, marea


def paint_app_icon(p, s):
    """Icono «Rosa»: sin fondo cuadrado; la rosa con los cuatro colores de las secciones, grande, alrededor
    de un disco azul con el barco blanco en el centro, y la N (roja, como en una brújula) en el hueco de arriba."""
    c = s / 2
    R, pw = s * .456, s * .082                        # rosa: radio y grosor (llena casi todo el icono)
    rd = R - pw / 2 - s * .012                        # disco azul, por dentro de la rosa
    g = QLinearGradient(0, c - rd, 0, c + rd)
    g.setColorAt(0, QColor("#6aaee8"))
    g.setColorAt(1, QColor("#2c6cab"))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawEllipse(QPointF(c, c), rd, rd)
    for i, col in enumerate(ICON_COLS):
        pen = QPen(QColor(col), pw)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(c - R, c - R, 2 * R, 2 * R), int((82 - i * 90) * 16), int(-74 * 16))
    L = s * .50
    w = L * .25
    path = QPainterPath()
    path.moveTo(c, c - L / 2)
    path.cubicTo(c + w * .55, c - L * .38, c + w, c - L * .16, c + w, c + L * .08)
    path.lineTo(c + w * .92, c + L / 2)
    path.quadTo(c, c + L * .54, c - w * .92, c + L / 2)
    path.lineTo(c - w, c + L * .08)
    path.cubicTo(c - w, c - L * .16, c - w * .55, c - L * .38, c, c - L / 2)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffffff"))
    p.drawPath(path)
    top = c - R - pw / 2                              # N: en el hueco de arriba de la rosa
    p.setBrush(QColor("#e53935"))
    p.drawPolygon([QPointF(c, top + s * .004), QPointF(c - s * .058, top + pw + s * .034),
                   QPointF(c + s * .058, top + pw + s * .034)])


def icon_image(size):
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    paint_app_icon(p, size)
    p.end()
    return img


def app_icon():
    """El icono de la ventana y de la barra de tareas (dibujado aquí: no hace falta ningún archivo)."""
    ic = QIcon()
    for n in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        ic.addPixmap(QPixmap.fromImage(icon_image(n)))
    return ic

# ====================================================================== ui_chart.py ===
# ================================================================ gráfico ===
class Chart(QWidget):
    """Gráfico de una sección. Todo se pinta en paintEvent (Qt lo hace fuera de pantalla)."""
    def __init__(self, kind, app):
        super().__init__()
        self.kind, self.app, self.st = kind, app, app.st
        self.setMouseTracking(True)
        self.setMinimumHeight(60)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._map = None                   # (t0, t1, L, R) para pasar de x a tiempo
        self._nav_hot = None               # "l" / "r" cuando el ratón está en una columna lateral
        self._cache, self._ckey, self._geo = None, None, None
        self.setCursor(Qt.CrossCursor)

    # --- interacción
    NAV_W = 16
    EDGE_IN = 5                                       # px entre el borde y el primer/último dato

    def _can(self, side):
        v = self.st.vw(self.kind)
        if v.zoom and self.st.data:
            f0, f1 = self.st.full(self.st.data["now"])
            return v.zoom[0] > f0 + 60 if side == "l" else v.zoom[1] < f1 - 60
        return (v.day > 0) if side == "l" else (v.day < self.st.max_day())

    def _nav_zone(self, x):
        """Franja estrecha en cada borde, encima del gráfico (solo si se puede ir hacia ese lado)."""
        zw = self.NAV_W * max(1.0, self.st.k)
        if x < zw and self._can("l"):
            return "l"
        if x > self.width() - zw and self._can("r"):
            return "r"
        return None

    def enterEvent(self, e):
        self._inside = True
        self.update()

    def _win(self, now):
        """Ventana de tiempo del gráfico: la de la sección (día / zoom) o una fija (informe PDF)."""
        fw = getattr(self, "_force_win", None)
        return fw if fw else self.st.view(now, self.kind)

    def _t_at(self, x):
        t0, t1, L, R = self._map
        return t0 + (min(max(x, L), R) - L) / max(1, R - L) * (t1 - t0)

    def mouseMoveEvent(self, e):
        x = e.position().x()
        pr = getattr(self, "_press", None)
        if pr is not None and (e.buttons() & Qt.LeftButton):
            gp = e.globalPosition().toPoint()
            if pr["mode"] is None and (gp - pr["gp"]).manhattanLength() >= 6:
                dx, dy = abs(gp.x() - pr["gp"].x()), abs(gp.y() - pr["gp"].y())
                if dx >= dy and self._map:                # en horizontal: seleccionar una franja (zoom)
                    pr["mode"] = "sel"
                else:                                     # en vertical: mover la sección, como siempre
                    pr["mode"] = "drag"
                    sec = self._section()
                    if sec is not None:
                        self.app.start_drag(sec, e)
                        self.app._drag["p0"] = pr["gp"]
            if pr["mode"] == "sel":
                pos = e.position()
                MY, MX = 18, 70                      # de lado se tolera pasarse (seleccionar hasta el final)
                if pos.y() < -MY or pos.y() > self.height() + MY or pos.x() < -MX or pos.x() > self.width() + MX:
                    # el ratón salió del gráfico: no era un zoom, es mover la sección (o la ventana suelta)
                    self._sel = None
                    pr["mode"] = "drag"
                    sec = self._section()
                    if sec is not None:
                        self.app.start_drag(sec, e)
                        self.app._drag["p0"] = pr["gp"]
                    self.update()
                else:
                    self._sel = (pr["x"], x)
                    self.update()
        z = None if getattr(self, "_sel", None) else self._nav_zone(x)
        arrows = (not getattr(self, "_sel", None) and pr is None and not z
                  and e.position().y() < getattr(self, "_arrow_b", 0))
        cur = Qt.PointingHandCursor if z else Qt.ArrowCursor if arrows else Qt.CrossCursor
        if cur != getattr(self, "_cur", None):
            self._cur = cur
            self.setCursor(cur)
        if z != self._nav_hot:
            self._nav_hot = z
            self.update()
        if self._map and not z:
            t0, t1, L, R = self._map
            if L <= x <= R:
                self.app.set_hover(self._t_at(x), self.kind)
                return
        self.app.set_hover(None)

    def leaveEvent(self, e):
        self._nav_hot = None
        self._inside = False
        self.app.set_hover(None)
        self.update()

    def _section(self):
        sec = self.parent()
        while sec is not None and not getattr(sec, "IS_SECTION", False):
            sec = sec.parent()
        return sec

    def mousePressEvent(self, e):
        z = self._nav_zone(e.position().x())
        if z and e.button() == Qt.LeftButton:
            self.app.pan(self.kind, 1 if z == "r" else -1)
            e.accept()
            return
        if e.button() == Qt.LeftButton and e.position().y() < getattr(self, "_arrow_b", 0):
            e.ignore()                             # franja de las flechas: mueve la sección (puntero normal)
            return
        if e.button() == Qt.LeftButton:            # arrastrar en horizontal = zoom; en vertical = mover
            self._press = {"x": e.position().x(), "gp": e.globalPosition().toPoint(), "mode": None}
            self._sel = None
            e.accept()
            return
        e.ignore()                         # el resto: lo maneja la sección (menú)

    def mouseReleaseEvent(self, e):
        pr, self._press = getattr(self, "_press", None), None
        sel, self._sel = getattr(self, "_sel", None), None
        if pr is not None and pr["mode"] == "sel" and sel and self._map and abs(sel[1] - sel[0]) >= 6:
            ta, tb = sorted((self._t_at(sel[0]), self._t_at(sel[1])))
            self.app.set_zoom(self.kind, ta, tb)
        self.update()
        e.accept()

    def mouseDoubleClickEvent(self, e):
        if self.st.vw(self.kind).zoom:             # doble clic con zoom: vuelve al día entero
            self.app.reset_zoom(self.kind)
            e.accept()
            return
        e.ignore()

    def wheelEvent(self, e):
        """Rueda (o deslizar de lado en el touchpad): corre el gráfico por los 7 días, de forma continua.
        Ctrl o Shift + rueda: acerca / aleja alrededor del cursor."""
        if not self._map or not self.st.data:
            return e.ignore()
        ad = e.angleDelta()
        if e.modifiers() & Qt.ControlModifier:           # Ctrl + rueda: avanza por horas
            raw = ad.y() or ad.x()
            if raw:
                self.app.scroll_time(self.kind, -raw / 120.0)
            e.accept()
            return
        zoom_mod = bool(e.modifiers() & Qt.ShiftModifier)
        if zoom_mod and not ad.y() and ad.x():           # Shift + rueda llega a veces como rueda lateral
            ad = QPoint(0, ad.x())
        if not zoom_mod:                                  # de día en día (el touchpad suma hasta un «golpe»)
            raw = ad.x() if abs(ad.x()) > abs(ad.y()) else ad.y()
            if not raw:
                return e.ignore()
            self._wacc = getattr(self, "_wacc", 0) + raw
            now_ms = time.monotonic()
            if abs(self._wacc) >= 120 and now_ms - getattr(self, "_wlast", 0) > 0.22:
                self.app.scroll_day(self.kind, -1 if self._wacc > 0 else 1)
                self._wlast = now_ms
                self._wacc = 0
            elif abs(self._wacc) >= 120:
                self._wacc = 0                            # demasiado seguido: un golpe = un día
            e.accept()
            return
        n = ad.y() / 120.0
        if not n:
            return e.ignore()
        tc = self._t_at(e.position().x())               # lo que hay bajo el cursor (lo que se ve)
        v = self.st.vw(self.kind)
        t0, t1 = v.zoom or v.base(self.st.data["now"])  # y la ventana de destino: ruedas rápidas se suman
        f = 0.8 ** n
        self.app.set_zoom(self.kind, tc - (tc - t0) * f, tc + (t1 - tc) * f, ms=160, wheel=True)
        e.accept()

    def _paint_sel(self, p, H, k):
        """Franja que se está seleccionando para el zoom, con su duración."""
        sel = getattr(self, "_sel", None)
        if not sel or not self._map:
            return
        t0, t1, L, R = self._map
        xa, xb = sorted(min(max(x, L), R) for x in sel)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["fg"], 0.10))
        p.drawRect(QRectF(xa, 0, xb - xa, H))
        p.setPen(QPen(qc(COL["fg"], 0.55), 1))
        p.drawLine(QPointF(xa, 0), QPointF(xa, H))
        p.drawLine(QPointF(xb, 0), QPointF(xb, H))
        if xb - xa >= 6 and self.st.data:
            off = self.st.data["off"]
            ta, tb = self._t_at(xa), self._t_at(xb)
            txt = f"{local(ta, off)} – {local(tb, off)} · {span_text(tb - ta)}"
            p.setFont(font(TYPE["chart"] * k, True))
            fm = QFontMetricsF(p.font())
            w, h = fm.horizontalAdvance(txt) + 10 * k, fm.height() + 4 * k
            cx = min(max((xa + xb) / 2, w / 2 + 2), self.width() - w / 2 - 2)
            r = QRectF(cx - w / 2, H - h - 20 * k, w, h)
            p.setPen(Qt.NoPen)
            p.setBrush(qc(COL["bg"], 0.88))
            p.drawRoundedRect(r, 3 * k, 3 * k)
            p.setPen(qc(COL["fg"]))
            p.drawText(r, Qt.AlignCenter, txt)

    # --- dibujo
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        d = self.st.data
        W, H = self.width(), self.height()
        k = self.st.k
        if not d:
            p.setPen(qc(COL["dim"]))
            p.setFont(font(12 * k))
            p.drawText(self.rect(), Qt.AlignCenter, "Loading…")
            return
        t0, t1 = self._win(d["now"])
        dpr = self.devicePixelRatioF()
        key = (W, H, round(k, 4), round(t0), round(t1), id(d), self.st.rev, dpr)
        now_ = time.perf_counter()
        ck = self._ckey
        if (self._cache is not None and ck is not None and key != ck and key[3:] == ck[3:]   # solo cambió el
                and now_ - getattr(self, "_rz_at", 0.0) < 0.2                                 #  tamaño, ahora
                and now_ - getattr(self, "_render_at", 0.0) < 0.45 + 0.06 * self._rz_slot()):  #  mismo
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(QRectF(0, 0, W, H), self._cache, QRectF(self._cache.rect()))
            self._rz_timer().start()                          # (al parar: nítida, a su tamaño)
            return
        if key != self._ckey or self._cache is None:          # capa fija: solo se rehace si algo cambia
            self._render_at = now_
            pm = QPixmap(max(1, round(W * dpr)), max(1, round(H * dpr)))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.Antialiasing)
            q.setRenderHint(QPainter.TextAntialiasing)
            if self.kind == "tide":
                self._paint_tide(q, d, W, H, k)
            else:
                self._paint_series(q, d, W, H, k)
            q.end()
            self._cache, self._ckey = pm, key
            lk = (round(t0), round(t1), W, H, round(k, 4))
            if lk != getattr(self, "_lkey", None):          # las líneas de día (en la sección) se mueven
                self._lkey = lk
                sec = self._section()
                if sec is not None:
                    sec.body.update()
        p.drawPixmap(0, 0, self._cache)
        if self.kind == "tide":
            self._tide_dynamic(p, d, k)
        else:
            self._series_dynamic(p, d, k)
        self._paint_nav(p, W, H, k)
        self._paint_sel(p, H, k)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._rz_at = time.perf_counter()                     # (cambiando de tamaño: ver paintEvent)

    def _rz_timer(self):
        t = getattr(self, "_rz_t", None)
        if t is None:
            t = self._rz_t = QTimer(self, singleShot=True, interval=140, timeout=self.update)
        return t

    def _rz_slot(self):
        """Turno de este gráfico para rehacerse durante un arrastre largo (no todos en el mismo cuadro)."""
        return {"cur": 0, "wind": 1, "wave": 2, "tide": 3}.get(self.kind, 0)

    def _day_lines(self, p, t0, t1, off, L, R, TP, B, k, X):
        """Líneas finas y elegantes en cada medianoche (cuando se ve más de un día)."""
        if t1 - t0 <= DAY_S * 1.2:
            return
        c = mix(COL["line"], COL[self.kind], 0.35)
        t = math.ceil((t0 + off) / DAY_S) * DAY_S - off
        while t < t1:
            x = X(t)
            if L + 4 < x < R - 4:
                g = QLinearGradient(0, TP, 0, B)
                g.setColorAt(0, qc(c, 0.0))
                g.setColorAt(0.25, qc(c, 0.75))
                g.setColorAt(1, qc(c, 0.9))
                p.fillRect(QRectF(round(x), TP, 1, B - TP + 3 * k), g)
            t += DAY_S

    def _paint_nav(self, p, W, H, k):
        """Columnas laterales: ‹ › para cambiar de día (se ven al acercar el ratón) y puntos del día."""
        # ‹ › encima del gráfico: solo aparecen con el ratón sobre el gráfico (y se marcan al acercarse)
        if not getattr(self, "_inside", False):
            return
        color = COL[self.kind]
        bg = mix(COL["bg"], tint(color), 0.7)
        zw = self.NAV_W * max(1.0, k)
        for side in ("l", "r"):
            if not self._can(side):
                continue
            hot = self._nav_hot == side
            w = zw * 1.9
            x0 = 0 if side == "l" else W - w
            g = QLinearGradient(x0, 0, x0 + w, 0)
            a_edge, a_in = (0.85, 0.0) if hot else (0.55, 0.0)
            g.setColorAt(0 if side == "l" else 1, qc(bg, a_edge))
            g.setColorAt(1 if side == "l" else 0, qc(bg, a_in))
            p.fillRect(QRectF(x0, 0, w, H), g)
            pen = QPen(qc(COL["fg"] if hot else mix(COL["dim"], COL["fg"], 0.3), 1.0 if hot else 0.8),
                       (2.0 if hot else 1.6) * max(1, k))
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            cx = zw * 0.5 if side == "l" else W - zw * 0.5
            cy, s = H / 2, (6 if hot else 5) * k
            dx = -s / 2 if side == "l" else s / 2
            p.drawLine(QPointF(cx - dx, cy - s), QPointF(cx + dx, cy))
            p.drawLine(QPointF(cx + dx, cy), QPointF(cx - dx, cy + s))

    def _frame(self, W, H, k, arrows=False):
        L, R = self._frame_lr()                       # casi todo el ancho (‹ › van encima); margen mínimo
                                                      # para que los puntos de los extremos se vean enteros
        AR = 19 * k if arrows else 0                  # franja de flechas (algo más baja: más gráfico)
        TP = 5 * k + AR + 4 * k if arrows else 12 * k
        B = H - 16 * k
        if B - TP < 20:
            TP = B - 20
        return L, R, TP, B, AR

    @staticmethod
    def _axis_font(k):
        """Letras de los ejes: de día, en negrita (sobre fondo claro las finas casi no se ven)."""
        return font(TYPE["chart"] * k, THEME["name"] == "day")

    def _xlabels(self, p, t0, t1, off, L, R, B, k, X):
        p.setFont(self._axis_font(k))
        fm = QFontMetricsF(p.font())
        p.setPen(qc(COL["axis"]))
        rng = core.CHART_NEXT_H
        if t1 - t0 >= rng * 3600 * 0.98:                  # el día (o los días) enteros: como siempre
            step = 21600                                  # cada 6 h (si caben; si no, cada 12 h o cada día)
            while step < DAY_S and (R - L) / ((t1 - t0) / step) < 46 * k:      # que no se amontonen
                step *= 2
        else:                                             # con zoom: las horas se adaptan
            step = next((s_ for s_ in (900, 1800, 3600, 7200, 10800, 21600, 43200)
                         if (R - L) / ((t1 - t0) / s_) >= (54 if s_ < 3600 else 46) * k), DAY_S)
        if self.st.cfg.get("grid_x", False):            # rejilla vertical en cada hora del eje: fina y
            gc = self._grid_col()                        # desvanecida hacia arriba (como las de los días)
            top_y = self._arrow_b if self.kind != "tide" else 0
            tg = math.ceil((t0 + off) / step) * step - off
            while tg <= t1:
                xg = X(tg)
                if L + 2 < xg < R - 2:
                    g = QLinearGradient(0, top_y, 0, B)
                    g.setColorAt(0, qc(gc, 0.0))
                    g.setColorAt(0.35, qc(gc, 0.55))
                    g.setColorAt(1, qc(gc, 0.8))
                    p.fillRect(QRectF(round(xg), top_y, 1, B - top_y), g)
                tg += step
        t = math.ceil((t0 + off) / step) * step - off
        while t <= t1:
            x = X(t)
            txt = axis_label(t, off)
            if step < 3600 and txt.endswith("h"):
                txt = datetime.fromtimestamp(t + off, timezone.utc).strftime("%H:%M")
            w = fm.horizontalAdvance(txt)
            x0 = min(max(x - w / 2, L), R - w)
            p.drawText(QPointF(x0, B + 12.5 * k), txt)
            t += step

    def _limit_line(self, p, y, W):
        """Línea del límite de seguridad: roja, fina, discontinua (su valor va en la escala, en rojo)."""
        pen = QPen(qc(COL["err"], 0.75), 1)
        pen.setDashPattern([5, 4])
        p.setPen(pen)
        p.drawLine(QPointF(0, y), QPointF(W, y))

    def _grid_col(self):
        """Color de las líneas guía: el de las líneas, con un toque del color de la sección."""
        return mix(mix(COL["line"], COL["fg"], 0.18), COL[self.kind], 0.30)

    def _ylx(self, k):
        """x de las etiquetas del eje: su texto empieza en la misma columna que el icono de la sección."""
        return 10 * k - 1 - 3 * k

    def _ylabel(self, p, x, y, txt, k, bg, fg=None):
        p.setFont(self._axis_font(k))
        fm = QFontMetricsF(p.font())
        w, h = fm.horizontalAdvance(txt), fm.height()
        r = QRectF(x, y - h / 2, w + 6 * k, h)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(bg, 0.78))
        p.drawRoundedRect(r, 3 * k, 3 * k)
        p.setPen(qc(fg or COL["axis"]))
        p.drawText(r.adjusted(3 * k, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, txt)
        return r.right()

    @staticmethod
    def _edge(p, path, w):
        """Borde oscuro fino pegado a una curva (la marca sobre cualquier fondo, claro u oscuro)."""
        e = QPen(qc("#000000", 0.55), w + 2.4)
        e.setJoinStyle(Qt.RoundJoin)
        e.setCapStyle(Qt.RoundCap)
        p.setPen(e)
        p.drawPath(path)

    def _path(self, pts, X, Y, edges=True):
        """Curva; si toca los extremos del periodo, se prolonga plana unos píxeles hasta el borde del
        gráfico (así se ve de borde a borde aunque el área útil tenga un pequeño margen)."""
        path = QPainterPath()
        W = self.width()
        L, R = self._frame_lr()
        for i, (t, v) in enumerate(pts):
            pt = QPointF(X(t), Y(v))
            if i == 0 and edges and pt.x() <= L + 1:
                path.moveTo(QPointF(0, pt.y()))
                path.lineTo(pt)
            else:
                path.moveTo(pt) if i == 0 else path.lineTo(pt)
        if edges and pts:
            last = QPointF(X(pts[-1][0]), Y(pts[-1][1]))
            if last.x() >= R - 1:
                path.lineTo(QPointF(W, last.y()))
        return path

    def _frame_lr(self):
        return self.EDGE_IN, self.width() - 1 - self.EDGE_IN

    def _max_mark(self, p, x, y, vtxt, ttxt, color, bg, k, L, R, TP, B):
        """Máximo resaltado sin globo: un «▲» con halo del color de la sección en el punto y el valor
        encima («17 kn  08:59»). Devuelve la zona ocupada para que los valores del cursor no la pisen."""
        glow = QRadialGradient(QPointF(x, y), 14 * k)
        glow.setColorAt(0, qc(color, 0.55))
        glow.setColorAt(1, qc(color, 0.0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(x, y), 14 * k, 14 * k)
        def tri(r):                                      # triángulo «▲» centrado en el punto
            return QPolygonF([QPointF(x, y - r), QPointF(x + r * 0.92, y + r * 0.62),
                              QPointF(x - r * 0.92, y + r * 0.62)])
        pen = QPen(qc(color), 1.6 * max(0.9, k))
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(qc(COL["bg"]))
        p.drawPolygon(tri(8.4 * k))
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["hi"]))
        p.drawPolygon(tri(3.9 * k))
        fv, ft = font(TYPE["chart_em"] * k, True), font(TYPE["chart"] * k, True)
        mv, mt = QFontMetricsF(fv), QFontMetricsF(ft)
        head = ""                                        # (el «▲» ya es el propio punto)
        wv = mv.horizontalAdvance(head + vtxt)
        gap = 5 * k
        wt = mt.horizontalAdvance(ttxt)
        w, h = wv + gap + wt, mv.height()
        x0 = min(max(x - w / 2, L + 2), R - w - 2)
        above = y - 12 * k - h >= TP - 14 * k           # encima del punto si cabe; si no, debajo
        top = y - 12 * k - h if above else y + 11 * k
        base = top + mv.ascent()
        col_v = mix(color, COL["hi"], 0.35)
        for txt, f, xx, c in ((head + vtxt, fv, x0, col_v), (ttxt, ft, x0 + wv + gap, mix(color, COL["dim"], 0.45))):
            p.setFont(f)
            p.setPen(qc(bg, 0.92))                       # contorno del color del fondo: se lee sobre la curva
            for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
                p.drawText(QPointF(xx + ox, base + oy), txt)
            p.setPen(qc(c))
            p.drawText(QPointF(xx, base), txt)
        r = QRectF(x0 - 2, top - 1, w + 4, h + 2)
        return r.united(QRectF(x - 6 * k, y - 6 * k, 12 * k, 12 * k))

    def _pill(self, p, cx, y, txt, color, bg, k, L, R, B, below=True):
        p.setFont(font(TYPE["chart"] * k, True))
        fm = QFontMetricsF(p.font())
        w, h = fm.horizontalAdvance(txt) + 12 * k, fm.height() + 4 * k
        gap = 7 * k
        top = y + gap if below and y + gap + h < B - 2 else y - gap - h
        x0 = min(max(cx - w / 2, L + 2), R - w - 2)
        r = QRectF(x0, top, w, h)
        p.setPen(QPen(qc(mix(color, COL["fg"], 0.35)), 1))
        p.setBrush(qc(mix(bg, color, 0.55)))
        p.drawRoundedRect(r, h / 2, h / 2)
        p.setPen(qc(COL["hi"]))
        p.drawText(r, Qt.AlignCenter, txt)
        return r

    @staticmethod
    def _place_label(xh, y, w, fm, k, L, R, TP, B, avoid):
        """Sitio para un valor del cursor que no pise la píldora del máximo ni otros valores:
        a la derecha o a la izquierda de la línea, por encima o por debajo del punto."""
        h, asc = fm.height(), fm.ascent()
        cands = []
        for side in (1, -1):
            x = xh + 7 * k if side > 0 else xh - 7 * k - w
            for base in (y - 6 * k, y + 8 * k + asc):
                cands.append((x, base))
        best, best_ov = None, None
        for x, base in cands:
            r = QRectF(x - 1, base - asc - 1, w + 2, h + 2)
            if r.left() < L or r.right() > R or r.top() < TP - 8 * k or r.bottom() > B:
                continue
            ov = sum((r.intersected(a).width() * r.intersected(a).height()) for a in avoid if r.intersects(a))
            if ov == 0:
                return x, base, r
            if best_ov is None or ov < best_ov:
                best, best_ov = (x, base, r), ov
        if best is None:
            x = xh + 7 * k if xh + 7 * k + w < R else xh - 7 * k - w
            base = y - 6 * k
            best = (x, base, QRectF(x, base - asc, w, h))
        return best

    def _now_line(self, p, xn, B, bg):
        """Línea discontinua de «ahora» desde arriba del gráfico (sigue el tramo que la sección pinta
        desde la línea divisoria, con los trazos en fase para que se vea como una sola)."""
        pen = QPen(qc(mix(bg, COL["fg"], 0.55)), 1)
        pen.setDashPattern([3, 3])
        pen.setDashOffset(getattr(self, "_now_phase", 0))
        p.save()
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setPen(pen)
        p.drawLine(round(xn), 0, round(xn), round(B))
        p.restore()

    def _now_marker(self, p, x, y, color, k):
        ph = self.st.pulse
        rr = (7 + 11 * ph) * k                         # onda de «ahora»: algo más amplia
        p.setPen(QPen(qc(color, 0.65 * (1 - ph)), 1.7))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(x, y), rr, rr)
        p.setPen(QPen(qc(color), 2.0))
        p.setBrush(qc(COL["bg"]))
        p.drawEllipse(QPointF(x, y), 5.8 * k, 5.8 * k)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["hi"]))
        p.drawEllipse(QPointF(x, y), 2.9 * k, 2.9 * k)

    def _paint_series(self, p, d, W, H, k):
        self._geo = None
        spec = chart_spec(self.kind, d, self.st)
        now, off = d["now"], d["off"]
        t0, t1 = self._win(now)
        f0, f1 = self.st.full(now)
        vis = spec["vis"]
        main_pts, color = vis[0][1], vis[0][2]
        inview = [(t, v) for t, v in main_pts if v is not None and t0 - 3600 <= t <= t1 + 3600]
        L, R, TP, B, AR = self._frame(W, H, k, arrows=bool(spec["arrows"]))
        self._arrow_b = 5 * k + AR + 2 * k if AR else 0       # franja de las flechas (puntero normal)
        bg = mix(COL["bg"], tint(COL[self.kind]), 0.7)
        if len(inview) < 3:
            self._map = None
            p.setPen(qc(COL["dim"]))
            p.setFont(font(12 * k))
            p.drawText(self.rect(), Qt.AlignCenter, "No data")
            return
        alt = alt_points(self.kind, d)                       # la otra fuente (DTN o modelo), para comparar
        # escala según lo que se VE (1 día, varios, zoom): lo que hay en pantalla llena el alto. El límite
        # entra en la escala solo si los datos se le acercan (≥ 2/3 de él); si no, su línea queda fuera
        w0, w1 = t0 - 1800, t1 + 1800
        vdat = max([v for c in vis for t, v in c[1] if v is not None and w0 <= t <= w1]
                   + [v for t, v in alt if v is not None and w0 <= t <= w1] + [0.0])
        vmax = max([vdat, spec["floor"]]
                   + [lm for c in vis for lm in [limit_of(self.st, self.kind, c[0])] if lm and vdat >= lm / 1.5])
        top = next((n for n in (0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1, 1.2, 1.4, 1.6, 2, 2.5, 3, 3.5, 4, 5, 6, 7, 8,
                                10, 12, 14, 16, 18, 20, 25, 30, 35, 40, 50, 60, 70, 80, 100, 150)
                    if n >= vmax * 1.04), vmax * 1.05)
        X = lambda t: L + (min(max(t, t0), t1) - t0) / (t1 - t0) * (R - L)
        Y = lambda v: B - min(max(v, 0), top) / top * (B - TP)
        self._map = (t0, t1, L, R)
        unit = spec["unit"]
        num = lambda v: f"{v:.1f}".rstrip("0").rstrip(".") if v < 10 else f"{v:.0f}"

        # rejilla y etiquetas (dentro del gráfico, sobre su línea)
        gy = self.st.cfg.get("grid_y", True)
        for v in (0, top / 2, top):
            if v and not gy:                            # sin rejilla horizontal: solo la línea del cero
                continue
            y = Y(v)
            pen = QPen(qc(COL["line"]), 1)
            if v:                                       # guía horizontal: mismo tono que las verticales
                pen = QPen(qc(self._grid_col(), 0.85), 1)
                pen.setDashPattern([3, 3])
            p.setPen(pen)
            p.drawLine(QPointF(0, y), QPointF(W, y))
        self._xlabels(p, t0, t1, off, L, R, B, k, X)

        # área y curva principal; secundarias discontinuas
        stp = max(300, (t1 - t0) / max(1, R - L) * 1.5)        # ~1 punto cada 1,5 px
        # la curva sigue con sus datos reales hasta los bordes (sin tramos planos ni quiebres)
        te0 = t0 - L / (R - L) * (t1 - t0)
        te1 = t1 + (W - R) / (R - L) * (t1 - t0)
        Xu = lambda t: L + (t - t0) / (t1 - t0) * (R - L)
        p.save()
        p.setClipRect(QRectF(0, 0, W, H))
        pl = lambda c: self.st.plotted(self.kind, c[0])      # curvas apagadas con un clic en su valor
        mc = next((c for c in vis if pl(c)), None)          # la que hace de principal (relleno, línea llena)
        main_on = mc is not None                             # si la principal está apagada, la 1.ª que quede
        eff_pts, ecol = (mc[1], mc[2]) if mc else (main_pts, color)
        dense = densify(eff_pts, te0, te1, stp) or inview
        path = self._path(dense, Xu, Y, edges=False)
        area = QPainterPath(path)
        area.lineTo(QPointF(area.currentPosition().x(), B))
        area.lineTo(QPointF(area.elementAt(0).x, B))
        area.closeSubpath()
        g = QLinearGradient(0, TP, 0, B)
        fk = THEME.get("fill", 1.0) * crystal_fill()                  # (cristal: menos color de fondo)
        g.setColorAt(0, qc(ecol, 0.42 * fk))
        g.setColorAt(1, qc(ecol, 0.10 * fk))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        if main_on:
            p.drawPath(area)
        for c in vis:
            if c is mc or not pl(c):
                continue
            dp = densify(c[1], te0, te1, stp)
            if len(dp) >= 2:
                pen = QPen(qc(c[2], 0.9), 1.2)
                pen.setDashPattern([4, 3])
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawPath(self._path(dp, Xu, Y, edges=False))
        ap = densify(alt, te0, te1, stp) if len(alt) >= 2 else []
        if len(ap) >= 2:                                     # comparación: una sola línea fina de puntos
            pen = QPen(qc(COL["fg"], 0.75), 1.3 * max(0.9, k))
            pen.setDashPattern([1, 3])
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPath(self._path(ap, Xu, Y, edges=False))
            inside = [q for q in ap if t0 <= q[0] <= t1]
            if inside:
                tl, vl = inside[-1]
                p.setFont(font(8.5 * k, True))
                fm = QFontMetricsF(p.font())
                txt = (d.get("alt") or {}).get("label", "")
                p.setPen(qc(COL["fg"], 0.8))
                p.drawText(QPointF(min(Xu(tl), R) - fm.horizontalAdvance(txt) - 3 * k,
                                   max(TP + fm.ascent(), Y(vl) - 4 * k)), txt)
        pen = QPen(qc(ecol), 2.2 * max(0.9, k))
        pen.setJoinStyle(Qt.RoundJoin)
        p.setBrush(Qt.NoBrush)
        if main_on and crystal():                            # cristal: la curva con su borde marcado
            self._edge(p, path, pen.widthF())
        p.setPen(pen)
        if main_on:
            p.drawPath(path)
        # límites de seguridad: lo que pasa del límite, en rojo (curva y relleno)
        lims = [(i, c, limit_of(self.st, self.kind, c[0])) for i, c in enumerate(vis) if pl(c)]
        lims = [(i, c, Lm) for i, c, Lm in lims if Lm is not None and Lm < top]
        red = COL["err"]
        for i, c, Lm in lims:
            yl = Y(Lm)
            p.save()
            p.setClipRect(QRectF(0, 0, W, yl), Qt.IntersectClip)
            if c is mc:
                gr = QLinearGradient(0, TP, 0, yl)
                gr.setColorAt(0, qc(red, 0.42))
                gr.setColorAt(1, qc(red, 0.22))
                p.setPen(Qt.NoPen)
                p.setBrush(gr)
                p.drawPath(area)
                rp = QPen(qc(red), 2.2 * max(0.9, k))
                rp.setJoinStyle(Qt.RoundJoin)
                p.setPen(rp)
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            else:
                dp = densify(c[1], te0, te1, stp)
                if len(dp) >= 2:
                    rp = QPen(qc(red, 0.95), 1.5)
                    rp.setDashPattern([4, 3])
                    p.setPen(rp)
                    p.setBrush(Qt.NoBrush)
                    p.drawPath(self._path(dp, Xu, Y, edges=False))
            p.restore()
        p.restore()
        for i, c, Lm in lims:                           # la línea del límite, fina y discontinua
            self._limit_line(p, Y(Lm), W)
        lim_y = [Y(Lm) for _, _, Lm in lims]
        for v in (0, top / 2, top):                     # etiquetas del eje encima de la curva (se leen)
            if not any(abs(Y(v) - yl) < 13 * k for yl in lim_y):     # el límite tiene prioridad
                self._ylabel(p, self._ylx(k), Y(v), f"{num(v)}{TS}{unit}", k, bg)
        for i, c, Lm in lims:                           # el valor del límite, en la escala y en rojo
            self._ylabel(p, self._ylx(k), Y(Lm), f"{num(Lm)}{TS}{unit}" + ("" if c is vis[0] else f" {c[3]}"),
                         k, bg, COL["err"])

        # todo apagado en esta sección: el gráfico vacío (con su escala) y cómo volver a encenderlo
        if mc is None and not alt:
            p.setFont(font(TYPE["chart"] * k))
            p.setPen(qc(COL["dim"], 0.85))
            p.drawText(QRectF(L, TP, R - L, B - TP), Qt.AlignCenter, "All off · click a value above to show it")
        # flechas de dirección, repartidas por igual de borde a borde (si hay algo encendido)
        if spec["arrows"] and mc is not None:
            la = AR * 0.92
            ya = 5 * k + AR / 2
            rng = core.CHART_NEXT_H
            every = 10800 if rng <= 24 else 21600 if rng <= 48 else 32400 if rng <= 72 else 43200
            # paso = divisor de 24 h: así, en cualquier día elegido las flechas quedan repartidas de borde a
            # borde (centradas) y, al deslizar, viajan con el gráfico sin saltos
            span = t1 - t0
            nfit = max(2, int((R - L) / (AR * 1.9)))
            zoomed = span < rng * 3600 * 0.98
            need = span / (nfit - 1) if zoomed else max(every, span / (nfit - 1))
            every = next((round(hh * 3600) for hh in (0.25, 0.5, 1, 2, 3, 4, 6, 8, 12, 24)
                          if hh * 3600 >= need * 0.999), DAY_S)
            n = int((span - every * 0.4) // every) + 1
            if zoomed:                                    # con zoom: en las horas en punto (locales)
                base = -off
            else:
                base = now - core.CHART_PAST_H * 3600 + (span - (n - 1) * every) / 2
            x0a, x1a = L + la * 0.5, R - la * 0.5
            acol = mix(color, COL["fg"], 0.25)
            i = math.floor((t0 - base) / every)
            while True:
                ta = base + i * every
                if ta > t1:
                    break
                xa = L + (ta - t0) / span * (R - L)
                if x0a - 0.5 <= xa <= x1a + 0.5:
                    cx_ = crossed_at(d, ta) if spec.get("cross") else None   # mar cruzada: swell y mar de
                    paint_dir(p, xa, ya, cross_arrows(cx_) if cx_ else dir_at(spec["arrows"], ta),   # viento
                              la, acol, 2.0 * max(0.9, k))                                # en aspa
                i += 1

        # máximo del periodo visible (desde ahora o desde el inicio del día que se ve)
        fut = densify(mc[1], max(now, t0), t1, min(300, stp)) if mc else []
        if fut:
            tm, vm = max(fut, key=lambda x: x[1])
            xm, ym = X(tm), Y(vm)
            pill = self._max_mark(p, xm, ym, f"{vm:.{spec['nd'] if vm < 10 else 0}f}{TS}{unit}", local(tm, off),
                                  COL["err"] if over(self.st, self.kind, mc[0], vm) else mc[2],
                                  bg, k, L, R, TP, B)
        else:
            pill = None
        self._geo = dict(t0=t0, t1=t1, L=L, R=R, TP=TP, B=B, top=top, vis=[c for c in vis if pl(c)],
                         color=mc[2] if mc else color, bg=bg, spec=spec, unit=unit, pill=pill, now=now,
                         vn=at(mc[1], now) if (mc and t0 <= now <= t1) else None)

    def _paint_measured(self, p, X, Y, t0, t1, k):
        """Puntos de lo medido a bordo (medias de 10 min o tecleado): solo si hay datos."""
        app = self.app
        if not getattr(app, "obs_pts", None) or not self.st.cfg.get("meas_show", True):
            return
        pts = [q for q in app.obs_pts.get(self.kind) or [] if t0 <= q[0] <= t1]
        if not pts:
            return
        if len(pts) > 400:
            pts = pts[::len(pts) // 400 + 1]
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        r = 2.1 * k
        for t, v, _dr, how in pts:
            c = QPointF(X(t), Y(v))
            p.setPen(QPen(qc(COL["bg"]), 1))
            p.setBrush(qc(COL["fg"]))
            if how == "manual":
                p.drawRect(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r))
            else:
                p.drawEllipse(c, r, r)
        p.restore()

    def _series_dynamic(self, p, d, k):
        """Lo que cambia a menudo (encima de la imagen guardada): «ahora» que late y el cursor."""
        g = self._geo
        if not g:
            return
        t0, t1, L, R, TP, B, top = g["t0"], g["t1"], g["L"], g["R"], g["TP"], g["B"], g["top"]
        vis, color, bg, spec, unit, pill, now = g["vis"], g["color"], g["bg"], g["spec"], g["unit"], g["pill"], g["now"]
        self._paint_measured(p, lambda t: L + (t - t0) / (t1 - t0) * (R - L),
                             lambda v: B - min(max(v, 0), top) / top * (B - TP), t0, t1, k)
        X = lambda t: L + (min(max(t, t0), t1) - t0) / (t1 - t0) * (R - L)
        Y = lambda v: B - min(max(v, 0), top) / top * (B - TP)
        # «ahora»
        if t0 <= now <= t1:
            xn = X(now)
            self._now_line(p, xn, B, bg)
            vn = g["vn"]
            if vn is not None:
                self._now_marker(p, xn, Y(vn), color, k)

        # cursor
        ht = self.st.hover(self.kind)
        if ht is not None and t0 <= ht <= t1:
            xh = X(ht)
            p.setPen(QPen(qc(COL["fg"], 0.6), 1))
            p.save()                                    # línea nítida, en el mismo píxel que el tramo de arriba
            p.setRenderHint(QPainter.Antialiasing, False)
            p.setPen(QPen(qc(mix(bg, COL["fg"], 0.6)), 1))
            if pill is not None and pill.left() <= xh <= pill.right():   # no cruza el texto del máximo
                p.drawLine(round(xh), 0, round(xh), round(pill.top()) - 1)
                p.drawLine(round(xh), round(pill.bottom()) + 1, round(xh), round(B))
            else:
                p.drawLine(round(xh), 0, round(xh), round(B))
            p.restore()
            avoid = [pill] if pill is not None else []
            pts_h = []
            for c in vis:
                v = at(c[1], ht)
                if v is not None:
                    pts_h.append((c, v, Y(v)))
            alt_h = alt_points(self.kind, d)             # comparación: también el valor de la otra fuente
            va = at(alt_h, ht) if len(alt_h) >= 2 else None
            if va is not None:
                pts_h.append((("alt", alt_h, mix(COL["fg"], bg, 0.12), ""), va, Y(va)))
            for c, v, y in pts_h:
                p.setPen(QPen(qc(c[2]), 1.5))
                p.setBrush(qc(COL["bg"]))
                p.drawEllipse(QPointF(xh, y), 3.6 * k, 3.6 * k)
            p.setFont(font(TYPE["chart"] * k, True))
            fm = QFontMetricsF(p.font())
            for c, v, y in sorted(pts_h, key=lambda x: x[2]):     # de arriba abajo
                txt = f"{v:.{spec['nd']}f}{TS}{unit}"
                w = fm.horizontalAdvance(txt)
                tx, ty, r = self._place_label(xh, y, w, fm, k, L, R, TP, B, avoid)
                avoid.append(r)
                p.setPen(qc(bg, 0.9))
                for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    p.drawText(QPointF(tx + ox, ty + oy), txt)
                p.setPen(qc(c[2]))
                p.drawText(QPointF(tx, ty), txt)

    def _paint_tide(self, p, d, W, H, k):
        self._geo = None
        now, off = d["now"], d["off"]
        t0, t1 = self._win(now)
        f0, f1 = self.st.full(now)
        color = COL["tide"]
        bg = mix(COL["bg"], tint(color), 0.7)
        pts = [(t, v) for t, v in d.get("tide_series") or [] if t0 - 3600 <= t <= t1 + 3600]
        L, R, TP, B, _ = self._frame(W, H, k)
        TP += 14 * k                                       # sitio para las horas de pleamar
        if len(pts) < 3:
            self._map = None
            p.setPen(qc(COL["dim"]))
            p.setFont(font(12 * k))
            p.drawText(self.rect(), Qt.AlignCenter, "No tide data")
            return
        vs = [v for t, v in d["tide_series"] if t0 - 1800 <= t <= t1 + 1800] or [v for _, v in pts]
        lo, hi = min(vs), max(vs)                          # escala según lo que se ve
        rng = max(0.2, hi - lo)
        tl = [lm for lm in (limit_of(self.st, "tide", "high"), limit_of(self.st, "tide", "low"))
              if lm is not None and lo - rng * 0.5 <= lm <= hi + rng * 0.5]
        if tl:                                             # el límite entra si está cerca de lo que se ve
            lo, hi = min([lo] + tl), max([hi] + tl)
        pad, padl = (hi - lo) * 0.25 or 0.1, (hi - lo) * 0.42 or 0.15
        X = lambda t: L + (min(max(t, t0), t1) - t0) / (t1 - t0) * (R - L)
        Y = lambda v: B - (v - (lo - padl)) / ((hi + pad) - (lo - padl)) * (B - TP)
        self._map = (t0, t1, L, R)
        for v in (lo, hi) if self.st.cfg.get("grid_y", True) else ():
            pen = QPen(qc(self._grid_col(), 0.85), 1)
            pen.setDashPattern([3, 3])
            p.setPen(pen)
            p.drawLine(QPointF(0, Y(v)), QPointF(W, Y(v)))
        self._xlabels(p, t0, t1, off, L, R, B, k, X)
        te0 = t0 - L / (R - L) * (t1 - t0)
        te1 = t1 + (W - R) / (R - L) * (t1 - t0)
        Xu = lambda t: L + (t - t0) / (t1 - t0) * (R - L)
        dense = densify(d["tide_series"], te0, te1, max(300, (t1 - t0) / max(1, R - L) * 1.5)) or pts
        path = self._path(dense, Xu, Y, edges=False)
        area = QPainterPath(path)
        area.lineTo(QPointF(area.currentPosition().x(), B))
        area.lineTo(QPointF(area.elementAt(0).x, B))
        area.closeSubpath()
        g = QLinearGradient(0, TP, 0, B)
        fk = THEME.get("fill", 1.0) * crystal_fill()                  # (cristal: menos color de fondo)
        g.setColorAt(0, qc(color, 0.40 * fk))
        g.setColorAt(1, qc(color, 0.10 * fk))
        tide_on = self.st.plotted("tide", "tide")
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        if tide_on:
            p.drawPath(area)
        pen = QPen(qc(color), 2.2 * max(0.9, k))
        p.setBrush(Qt.NoBrush)
        if tide_on and crystal():                            # cristal: la curva con su borde marcado
            self._edge(p, path, pen.widthF())
        p.setPen(pen)
        if tide_on:
            p.drawPath(path)
        red = COL["err"]
        tlims = []
        for comp in ("high", "low"):                    # límites de la marea: por encima / por debajo
            Lm = limit_of(self.st, "tide", comp)
            if Lm is None or not (TP <= Y(Lm) <= B) or not tide_on:
                continue
            yl = Y(Lm)
            p.save()
            p.setClipRect(QRectF(0, 0, W, yl) if comp == "high" else QRectF(0, yl, W, H - yl))
            gr = QLinearGradient(0, TP, 0, B)
            gr.setColorAt(0, qc(red, 0.40))
            gr.setColorAt(1, qc(red, 0.18))
            p.setPen(Qt.NoPen)
            p.setBrush(gr)
            if comp == "high":
                p.drawPath(area)                        # entre la curva y la línea, por encima
            else:                                       # entre la línea y la curva, por debajo
                above = QPainterPath(path)
                above.lineTo(QPointF(above.currentPosition().x(), 0))
                above.lineTo(QPointF(above.elementAt(0).x, 0))
                above.closeSubpath()
                p.drawPath(above)
            rp = QPen(qc(red), 2.2 * max(0.9, k))
            p.setPen(rp)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            p.restore()
            self._limit_line(p, yl, W)
            tlims.append((yl, Lm))
        ylab = []
        for v in (lo, hi):                              # etiquetas del eje encima de la curva (se leen)
            if any(abs(Y(v) - yl) < 13 * k for yl, _ in tlims):
                continue
            right = self._ylabel(p, self._ylx(k), Y(v), f"{v:+.1f}{TS}m", k, bg)
            ylab.append((Y(v), right))
        for yl, Lm in tlims:
            right = self._ylabel(p, self._ylx(k), yl, f"{Lm:+.1f}{TS}m", k, bg, COL["err"])
            ylab.append((yl, right))
        TT = [t for t, _ in d["tide_series"]]
        TV = [v for _, v in d["tide_series"]]
        p.setFont(font(TYPE["chart"] * k))
        fm = QFontMetricsF(p.font())
        last_end = {"HW": -1e9, "LW": -1e9}                 # con 7 días: sin etiquetas encimadas
        for te, ve, kk in (d.get("tide_ext") or []) if tide_on else []:
            if not (t0 < te < t1):
                continue
            vc = smooth_at(TT, TV, te) if len(TT) > 1 else ve
            x, y = X(te), Y(vc)
            p.setPen(Qt.NoPen)
            p.setBrush(qc(COL["fg"]))
            p.drawEllipse(QPointF(x, y), 2.4 * k, 2.4 * k)
            txt = local(te, off)
            w = fm.horizontalAdvance(txt)
            tx = min(max(x - w / 2, L), R - w)
            ty = y - 7 * k if kk == "HW" else y + 7 * k + fm.ascent()
            for yl, right in ylab:                      # sin tapar las etiquetas del eje
                if tx < right + 3 and abs((ty - fm.ascent() / 2) - yl) < fm.height():
                    tx = right + 3
            if tx < last_end.get(kk, -1e9) + 4 * k:
                continue
            last_end[kk] = tx + w
            p.setPen(qc(bg, 0.9))
            for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                p.drawText(QPointF(tx + ox, ty + oy), txt)
            p.setPen(qc(COL["fg"]))
            p.drawText(QPointF(tx, ty), txt)
        self._geo = dict(t0=t0, t1=t1, L=L, R=R, TP=TP, B=B, lo=lo, hi=hi, pad=pad, padl=padl, color=color, bg=bg,
                         TT=TT, TV=TV, now=now, on=tide_on,
                         vn=smooth_at(TT, TV, now) if (tide_on and t0 <= now <= t1) else None)

    def _tide_dynamic(self, p, d, k):
        g = self._geo
        if not g:
            return
        t0, t1, L, R, TP, B = g["t0"], g["t1"], g["L"], g["R"], g["TP"], g["B"]
        lo, hi, pad, padl, color, bg, TT, TV, now = (g[x] for x in ("lo", "hi", "pad", "padl", "color", "bg", "TT",
                                                                    "TV", "now"))
        X = lambda t: L + (min(max(t, t0), t1) - t0) / (t1 - t0) * (R - L)
        Y = lambda v: B - (v - (lo - padl)) / ((hi + pad) - (lo - padl)) * (B - TP)
        if t0 <= now <= t1:
            xn = X(now)
            self._now_line(p, xn, B, bg)
            vn = g["vn"]
            if vn is not None:
                self._now_marker(p, xn, Y(vn), color, k)
        ht = self.st.hover(self.kind)
        if ht is not None and t0 <= ht <= t1:
            xh = X(ht)
            p.setPen(QPen(qc(COL["fg"], 0.6), 1))
            p.save()                                    # línea nítida, en el mismo píxel que el tramo de arriba
            p.setRenderHint(QPainter.Antialiasing, False)
            p.setPen(QPen(qc(mix(bg, COL["fg"], 0.6)), 1))
            p.drawLine(round(xh), 0, round(xh), round(B))
            p.restore()
            vh = smooth_at(TT, TV, ht) if g.get("on", True) else None
            if vh is not None:
                y = Y(vh)
                p.setPen(QPen(qc(color), 1.5))
                p.setBrush(qc(COL["bg"]))
                p.drawEllipse(QPointF(xh, y), 3.6 * k, 3.6 * k)
                txt = f"{vh:+.2f}{TS}m"
                p.setFont(font(TYPE["chart"] * k, True))
                fm2 = QFontMetricsF(p.font())
                w = fm2.horizontalAdvance(txt)
                tx = xh + 7 * k if xh + 7 * k + w < R else xh - 7 * k - w
                p.setPen(qc(bg, 0.9))
                for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    p.drawText(QPointF(tx + ox, y - 6 * k + oy), txt)
                p.setPen(qc(color))
                p.drawText(QPointF(tx, y - 6 * k), txt)

# ====================================================================== ui_section.py ===
# ================================================================ sección ===
class ArrowIcon(QWidget):
    def __init__(self):
        super().__init__()
        self.towards, self.color = None, COL["fg"]
        self.setFixedSize(20, 20)

    def set(self, towards, color, size, box=None, badge=False):
        """«box» = (ancho, alto) del hueco: la flecha (de tamaño «size») se dibuja centrada en él.
        «badge»: un círculo suave detrás (como una pequeña rosa), para el valor principal."""
        self.towards, self.color, self.size_, self.badge = towards, color, size, badge
        bw, bh = box or (size, size)
        if (self.width(), self.height()) != (bw, bh):
            self.setFixedSize(bw, bh)
        self.update()

    def paintEvent(self, e):
        if self.towards is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = getattr(self, "size_", min(self.width(), self.height()))
        cx, cy = self.width() / 2, self.height() / 2
        if getattr(self, "badge", False):
            r = min(self.width(), self.height()) / 2 - 1
            p.setPen(QPen(qc(self.color, 0.45), 1.2))
            p.setBrush(qc(self.color, 0.13))
            p.drawEllipse(QPointF(cx, cy), r, r)
            s = r * 1.5
        paint_dir(p, cx, cy, self.towards, s * 0.86, self.color, max(1.7, s * 0.12))   # (o dos, en aspa)


class SecIcon(QWidget):
    """Iconos pequeños de la barra de cada sección, dibujados a mano con el mismo tamaño y trazo:
    «info» (ⓘ), «src» (globo: abre la fuente) y «pop» (sacar / meter la sección)."""
    def __init__(self, shape="src"):
        super().__init__()
        self.shape = shape
        self.color, self.hot_color, self.hot = COL["dim"], COL["fg"], False
        self.setFixedSize(19, 19)

    def set_style(self, color, hot_color, size):
        self.color, self.hot_color = color, hot_color
        if self.width() != size:
            self.setFixedSize(size, size)
        self.update()

    def enterEvent(self, e):
        self.hot = True
        self.update()

    def leaveEvent(self, e):
        self.hot = False
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.width()
        if self.hot:
            p.setPen(Qt.NoPen)
            p.setBrush(qc(self.hot_color, 0.16))
            p.drawRoundedRect(QRectF(0, 0, s, s), s * 0.22, s * 0.22)
        col = qc(self.hot_color if self.hot else self.color)
        pen = QPen(col, max(1.3, s * 0.085))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        cx = cy = s / 2
        r = s * 0.35
        if self.shape == "close":                    # una X fina
            q = r * 0.62
            p.drawLine(QPointF(cx - q, cy - q), QPointF(cx + q, cy + q))
            p.drawLine(QPointF(cx - q, cy + q), QPointF(cx + q, cy - q))
        elif self.shape == "info":                   # círculo con la «i»
            p.drawEllipse(QPointF(cx, cy), r, r)
            p.drawLine(QPointF(cx, cy - r * 0.08), QPointF(cx, cy + r * 0.48))
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(cx, cy - r * 0.45), pen.widthF() * 0.62, pen.widthF() * 0.62)
        elif self.shape == "pop":                    # dos ventanas: la de atrás asoma arriba a la derecha
            q = r * 1.25                             # lado de cada cuadrado
            d = r * 0.55                             # desplazamiento entre las dos
            x0, y0 = cx - (q + d) / 2, cy - (q + d) / 2
            p.drawRoundedRect(QRectF(x0, y0 + d, q, q), s * 0.06, s * 0.06)
            path = QPainterPath()                    # solo la parte visible de la de atrás
            path.moveTo(x0 + d, y0 + d)
            path.lineTo(x0 + d, y0)
            path.lineTo(x0 + d + q, y0)
            path.lineTo(x0 + d + q, y0 + q)
            path.lineTo(x0 + q, y0 + q)
            p.drawPath(path)
        else:                                        # globo: «abre la página web de la fuente»
            p.drawEllipse(QPointF(cx, cy), r, r)
            pen.setWidthF(pen.widthF() * 0.8)        # líneas de dentro un poco más finas
            p.setPen(pen)
            p.drawEllipse(QPointF(cx, cy), r * 0.45, r)
            p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))

class Divider(QWidget):
    """Línea fina entre los textos y el gráfico; se desvanece hacia los extremos."""
    def __init__(self, color):
        super().__init__()
        self.color = color
        self.setFixedHeight(9)

    def paintEvent(self, e):
        p = QPainter(self)
        g = QLinearGradient(0, 0, self.width(), 0)
        c = mix(COL["line"], self.color, 0.45)
        g.setColorAt(0, qc(c, 0.0))
        g.setColorAt(0.5, qc(c, 1.0))
        g.setColorAt(1, qc(c, 0.0))
        p.fillRect(QRectF(0, self.height() / 2, self.width(), 1), g)


def col_w(k):
    """Ancho de la columna de iconos (icono de la sección y flechas): todo el texto empieza en la misma x."""
    return round(28 * k)


class Row(QWidget):
    """Una línea de valores: flecha + texto principal (+ texto secundario debajo)."""
    def __init__(self, color, big=True):
        super().__init__()
        self.color, self.big = color, big
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.lay = lay
        self.arrow = ArrowIcon()
        lay.addWidget(self.arrow, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.main = QLabel("")
        self.sub = QLabel("")
        for w in (self.main, self.sub):
            w.setTextFormat(Qt.PlainText)
            col.addWidget(w, 0, Qt.AlignLeft)       # solo del ancho del texto: la manita, solo sobre él
        lay.addLayout(col, 1)
        self.sub.hide()

    def set_cursor(self, on):
        """Los valores son los de la hora del cursor (no los de ahora): otro tono."""
        if bool(on) != getattr(self, "cursor", False):
            self.cursor = bool(on)
            self.apply_css()

    def highlight(self, on):
        """Línea secundaria destacada (letra clara, como la principal): p. ej. swell y mar de viento con mar
        cruzada, que es cuando cuentan más que el total."""
        if bool(on) != getattr(self, "hot", False):
            self.hot = bool(on)
            self.apply_css()

    def apply_css(self):
        a = getattr(self, "alarm", (False, False))
        off = getattr(self, "off", (False, False))
        for lab, al, of, css in ((self.main, a[0], off[0], getattr(self, "css_main", "")),
                                 (self.sub, a[1], off[1], getattr(self, "css_sub", ""))):
            if getattr(self, "cursor", False) and getattr(self, "cur_col", None):   # valores del cursor
                css = f"color: {self.cur_col};"
            if lab is self.main and getattr(self, "hot", False):
                css = f"color: {COL['fg']};"
            if al:
                css = f"color: {COL['err']};"
            if of:                                  # curva apagada: el valor se ve, pero apagado
                base = COL["err"] if al else (css.split("color:")[-1].strip(" ;") if "color:" in css else COL["fg"])
                css = f"color: {mix(base, COL['bg'], 0.55)};"
            set_css(lab, css)
    def bind(self, kind, comps, app):
        """comps: (dato de la línea principal, dato de la secundaria): clic = apagar / encender su curva."""
        self.comps = comps
        for lab, comp in ((self.main, comps[0]), (self.sub, comps[1])):
            if comp is None:
                lab.unsetCursor()
                lab.mousePressEvent = lambda e: e.ignore()
                lab.setToolTip("")
                continue
            lab.setCursor(Qt.PointingHandCursor)
            on = app.st.plotted(kind, comp)
            lab.setToolTip("<p style='white-space:pre'>" + ("Click to switch it off: chart, map and strip<br>"
                           "<span style='color:#8aa'>the value stays here, dimmed</span>" if on else
                           "Switched off (chart, map, strip) — click to switch it on again") + "</p>")

            def press(e, c=comp):
                if e.button() == Qt.LeftButton:
                    app.toggle_plot(kind, c)
                    e.accept()
                else:
                    e.ignore()
            lab.mousePressEvent = press
        off = tuple(c is not None and not app.st.plotted(kind, c) for c in comps)
        if off != getattr(self, "off", (False, False)):
            self.off = off
            self.apply_css()

    def set(self, towards, main, sub="", alarm=(False, False)):
        if tuple(alarm) != getattr(self, "alarm", (False, False)):
            self.alarm = tuple(alarm)
            self.apply_css()
        k = self.window().property("k") or 1.0
        hh = round(QFontMetricsF(self.main.font()).height())
        box = (col_w(k), hh)        # misma columna que el icono
        self.arrow.set(towards, self.color, int((24 if self.big else 17) * k), box, badge=False)
        if self.main.text() != main:
            self.main.setText(main)
        if self.sub.text() != sub:
            self.sub.setText(sub)
        self.sub.setVisible(bool(sub))


class Section(QFrame):
    """Una sección: barra (icono, título, ⓘ, fuente, reloj, fecha), valores, línea y gráfico."""
    IS_SECTION = True                # (el gráfico busca su sección subiendo por los padres)
    def __init__(self, kind, app):
        super().__init__()
        self.kind, self.app, self.st = kind, app, app.st
        self.color = COL[kind]
        self.setObjectName("section")
        self.setAttribute(Qt.WA_StyledBackground, True)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.strip = QFrame()
        self.strip.setFixedWidth(4)
        outer.addWidget(self.strip)
        body = QFrame()
        body.setObjectName("body")
        body.paintEvent = self._paint_body
        self.body = body
        outer.addWidget(body, 1)
        v = QVBoxLayout(body)
        v.setContentsMargins(10, 6, 6, 4)
        v.setSpacing(2)
        self.body_lay = v

        # barra superior
        head = QWidget()
        h = QHBoxLayout(head)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        self.icon = QWidget()
        self.icon.setFixedSize(22, 22)
        self.icon.paintEvent = self._paint_icon
        h.addWidget(self.icon)
        self.title = QLabel(TITLES[kind])
        h.addWidget(self.title)
        if kind == "wind":                          # clic en «WIND 10 m / 50 m»: cambia de altura
            self.title.setCursor(Qt.PointingHandCursor)

            def _title_press(e):
                if e.button() == Qt.LeftButton:
                    self.app.set_wind_z(50 if int(self.st.cfg.get("wind_z", 10)) == 10 else 10)
                    e.accept()
                else:
                    e.ignore()
            self.title.mousePressEvent = _title_press
        elif kind == "cur":                         # clic en «CURRENT»: cuenta de Copernicus
            self.title.setCursor(Qt.PointingHandCursor)

            def _cur_press(e):
                if e.button() == Qt.LeftButton:
                    self.app.copernicus_dialog()
                    e.accept()
                else:
                    e.ignore()
            self.title.mousePressEvent = _cur_press
        elif kind == "tide":                        # clic en «TIDE»: calibración de la marea
            self.title.setCursor(Qt.PointingHandCursor)
            self.title.setToolTip("<p style='white-space:pre'><b>Calibrate tide</b><br>"
                                  "<span style='color:#8aa'>TotalTide harmonic analysis · tide source</span></p>")

            def _tide_press(e):
                if e.button() == Qt.LeftButton:
                    self.app.tide_settings()
                    e.accept()
                else:
                    e.ignore()
            self.title.mousePressEvent = _tide_press
        icons = QHBoxLayout()                       # los tres iconos: mismo tamaño, centrados entre sí
        icons.setContentsMargins(0, 0, 0, 0)
        icons.setSpacing(2)
        self.icons_lay = icons
        self.info = SecIcon("info")
        self.info.setToolTip(TIPS[kind])
        self.info.setCursor(Qt.WhatsThisCursor)
        icons.addWidget(self.info, 0, Qt.AlignVCenter)
        self.src = SecIcon("src")
        self.src.setToolTip("<p style='white-space:pre'><b>Data source</b> — open it at this point</p>")
        self.src.setCursor(Qt.PointingHandCursor)
        self.src.mousePressEvent = lambda e: self.app.open_source(self.kind)
        icons.addWidget(self.src, 0, Qt.AlignVCenter)
        self.src.hide()                             # (el origen de los datos, a la derecha, ya abre la fuente)
        self.pop = SecIcon("pop")
        self.pop.setToolTip("<p style='white-space:pre'><b>Pop out / dock back</b><br>(you can also drag the section)</p>")
        self.pop.setCursor(Qt.PointingHandCursor)
        self.pop.mousePressEvent = lambda e: self.app.toggle_float(self.kind)
        h.addLayout(icons)
        h.addStretch(1)
        self.date = QLabel("", head)                # centro exacto de la sección (ver place_center)
        self.date.setTextFormat(Qt.RichText)
        self.date.setAlignment(Qt.AlignCenter)
        self.clock = QLabel("")                     # derecha: hora local (la UTC va debajo de la barra)
        self.clock.setTextFormat(Qt.RichText)
        self.clock.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(self.clock)
        self.clock.setCursor(Qt.PointingHandCursor)         # clic: Local ↔ UTC en todo el widget
        self.clock.setToolTip("<p style='white-space:pre'><b>Local time / UTC</b><br>"
                              "<span style='color:#8aa'>Click to switch all times (charts, dates, tide)</span></p>")

        def _clock_press(e):
            if e.button() == Qt.LeftButton:
                self.app.set_tz("local" if self.st.cfg.get("tz") == "utc" else "utc")
                e.accept()
            else:
                e.ignore()
        self.clock.mousePressEvent = _clock_press
        self.close_b = SecIcon("close")             # X: oculta la sección (vuelve desde el menú)
        self.close_b.setToolTip("<p style='white-space:pre'><b>Close this section</b><br>"
                                "<span style='color:#8aa'>Show it again: Menu ▸ Sections</span></p>")
        self.close_b.setCursor(Qt.PointingHandCursor)
        self.close_b.mousePressEvent = lambda e: (self.app.toggle_section(self.kind, False)
                                                  if e.button() == Qt.LeftButton else None)
        win_ctl = QHBoxLayout()                     # controles de ventana: sacar / meter · cerrar
        win_ctl.setContentsMargins(0, 0, 0, 0)
        win_ctl.setSpacing(6)
        win_ctl.addWidget(self.pop, 0, Qt.AlignVCenter)
        win_ctl.addWidget(self.close_b, 0, Qt.AlignVCenter)
        self.win_ctl = win_ctl
        h.addLayout(win_ctl)
        v.addWidget(head)
        self.head = head

        # valores: a la izquierda las filas, a la derecha los valores del cursor
        vals = QWidget()
        hv = QHBoxLayout(vals)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(8)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)                          # mismo ritmo entre líneas en todas las secciones
        self.rows = {}
        self.extra = None
        if kind == "wind":
            self.rows["wind"] = Row(self.color)
            self.rows["meas"] = Row(COL["fg"], big=False)
            left.addWidget(self.rows["wind"])
            left.addWidget(self.rows["meas"])
            self.rows["meas"].hide()
        elif kind == "cur":
            self.rows["total"] = Row(self.color)
            self.rows["tidal"] = Row(COL["tidecur"], big=False)
            self.rows["meas"] = Row(COL["fg"], big=False)
            left.addWidget(self.rows["total"])
            left.addWidget(self.rows["tidal"])
            left.addWidget(self.rows["meas"])
            self.rows["meas"].hide()
        elif kind == "wave":
            self.rows["total"] = Row(self.color)
            self.rows["swell"] = Row(COL["swell"], big=False)
            self.rows["windsea"] = Row(mix(COL["wave"], COL["fg"], 0.45), big=False)
            for r in self.rows.values():
                left.addWidget(r)
        else:
            self.tide_main = QLabel("")
            self.tide_sub = QLabel("")
            self.tide_arrow = ArrowIcon()               # subiendo / bajando, en la misma columna
            tr = QHBoxLayout()
            tr.setContentsMargins(0, 0, 0, 0)
            tr.addWidget(self.tide_arrow, 0, Qt.AlignTop)
            self.tide_arrow.hide()                      # sin flecha: el bloque de la marea va a la izquierda
            tc = QVBoxLayout()
            tc.setContentsMargins(0, 0, 0, 0)
            tc.setSpacing(0)
            tc.addWidget(self.tide_main)
            tc.addWidget(self.tide_sub)
            tr.addLayout(tc, 1)
            self.tide_row = tr
            left.addLayout(tr)
        left.addStretch(1)
        hv.addLayout(left, 1)
        self.left_lay = left
        self._wave2 = False                         # olas: swell y mar de viento en 2.ª columna
        # valores del cursor, flotantes bajo la fecha: a la izquierda «nombre valor» (alineado a la
        # derecha) y a la derecha la dirección; el corte entre ambos cae justo bajo el hueco fecha|hora
        self.hover = QLabel("", vals)
        self.hover.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.hover2 = QLabel("", vals)
        self.hover2.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.hover0 = QLabel("", vals)              # nombres (Wind / Gusts…), alineados a la derecha
        self.hover0.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.utc = QLabel("", vals)                 # hora UTC: debajo de la barra, bajo la hora local
        self.utc.setTextFormat(Qt.RichText)
        self.utc.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.utc2 = QLabel("", vals)                # (marea) 2.ª línea de la estación, a la derecha
        self.utc2.setTextFormat(Qt.RichText)
        for lab in (self.utc, self.utc2):            # origen de los datos: clic = abrir la fuente
            lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            lab.setAttribute(Qt.WA_TransparentForMouseEvents, False)
            lab.setCursor(Qt.PointingHandCursor)
            lab.setToolTip("<p style='white-space:pre'><b>Data source</b> — open it at this point</p>")
            lab.mousePressEvent = lambda e: (self.app.open_source(self.kind) if e.button() == Qt.LeftButton
                                             else e.ignore())
        for lab in (self.hover, self.hover2, self.hover0):
            lab.setTextFormat(Qt.PlainText)
            lab.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        v.addWidget(vals)
        self.vals = vals

        self.divider = Divider(self.color)
        v.addWidget(self.divider)
        self.chart = Chart(kind, app)
        v.addWidget(self.chart, 1)
        self.restyle()

    def _paint_body(self, e):
        """Fondo de la sección + líneas finas en cada medianoche que la atraviesan de arriba abajo
        (por detrás de los textos y del gráfico; solo cuando se ve más de un día)."""
        QFrame.paintEvent(self.body, e)
        d, ch = self.st.data, self.chart
        g = ch._geo
        if d and g and g["t0"] <= g["now"] <= g["t1"]:                 # «ahora»: tramo hasta la divisoria
            xc = g["L"] + (g["now"] - g["t0"]) / (g["t1"] - g["t0"]) * (g["R"] - g["L"])
            x = ch.mapTo(self.body, QPoint(0, 0)).x() + round(xc)
            y0 = self.divider.mapTo(self.body, QPoint(0, 0)).y() + (self.divider.height() + 1) // 2
            y1 = ch.mapTo(self.body, QPoint(0, 0)).y()
            pen = QPen(qc(mix(mix(COL["bg"], tint(self.color), 0.7), COL["fg"], 0.55)), 1)
            pen.setDashPattern([3, 3])
            q = QPainter(self.body)
            q.setPen(pen)
            q.drawLine(x, y0, x, y1 - 1)
            q.end()
            ph = (y1 - y0) % 6
            if getattr(ch, "_now_phase", None) != ph:   # el gráfico sigue el mismo ritmo de trazos
                ch._now_phase = ph
                ch.update()
        ht = self.st.hover(self.kind)
        if d and g and ht is not None and g["t0"] <= ht <= g["t1"]:     # cursor: tramo hasta la divisoria
            xc = g["L"] + (ht - g["t0"]) / (g["t1"] - g["t0"]) * (g["R"] - g["L"])
            x = ch.mapTo(self.body, QPoint(0, 0)).x() + round(xc)
            y0 = self.divider.mapTo(self.body, QPoint(0, 0)).y() + (self.divider.height() + 1) // 2
            y1 = ch.mapTo(self.body, QPoint(0, 0)).y()
            q = QPainter(self.body)
            q.setPen(QPen(qc(mix(mix(COL["bg"], tint(self.color), 0.7), COL["fg"], 0.6)), 1))   # opaco: sin costuras
            q.drawLine(x, y0, x, y1 + 1)
            q.end()
        # franjas por día: al ver varios días, y también con zoom dentro de esos días
        if not d or not g or (g["t1"] - g["t0"] <= DAY_S * 1.2 and core.CHART_NEXT_H <= 24):
            return
        t0, t1, L, R = g["t0"], g["t1"], g["L"], g["R"]
        off = d["off"]
        dx = ch.mapTo(self.body, QPoint(0, 0)).x()
        H = self.body.height()
        # días alternos con un tono un poco más claro (dos tonos, muy sutil); la paridad sale del día
        # del calendario, así los tonos no se intercambian al deslizar
        p = QPainter(self.body)
        tone = mix(self.color, COL["hi"], 0.5)
        top = self.divider.mapTo(self.body, QPoint(0, 0)).y() + (self.divider.height() + 1) // 2 + 1
        grad = QLinearGradient(0, top, 0, H)           # desde la línea divisoria hacia abajo
        grad.setColorAt(0, qc(tone, 0.05))
        grad.setColorAt(1, qc(tone, 0.065))
        X = lambda t: dx + L + (min(max(t, t0), t1) - t0) / (t1 - t0) * (R - L)
        day0 = math.floor((t0 + off) / DAY_S)
        dn = day0
        while True:
            a = dn * DAY_S - off
            if a >= t1:
                break
            if dn % 2 == 1:
                xa, xb = X(a), X(a + DAY_S)
                if a <= t0:                              # la franja llega hasta el borde del gráfico
                    xa = dx
                if a + DAY_S >= t1:
                    xb = dx + ch.width()
                if xb - xa > 0.5:
                    p.fillRect(QRectF(round(xa), top, round(xb) - round(xa), H - 2 - top), grad)
            dn += 1
        p.end()

    def recolor(self):
        self.color = COL[self.kind]
        self.divider.color = self.color
        self.divider.update()
        for key, r in self.rows.items():
            r.color = (COL["fg"] if key == "meas" else
                       comp_color(self.kind, key) if (self.kind, key) in COMP_NAMES else self.color)
        self.restyle()
        self.icon.update()

    def _paint_icon(self, e):
        p = QPainter(self.icon)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.icon.width(), self.icon.height()
        s = min(w, h) - 2
        paint_icon(p, self.kind, self.color, (w - s) / 2, (h - s) / 2, s)

    def restyle(self):
        """Colores y tamaños de letra (se llama al cambiar el tamaño de la caja o del texto)."""
        k = self.st.k
        c = self.color
        bodybg = mix(COL["bg"], tint(c), 0.7)
        if glass_theme():                                   # cristal: tarjeta esmerilada con borde de luz
            self.strip.setFixedWidth(0)
            self.setStyleSheet(
                f"#section {{ background: transparent; }}"
                f"#body {{ background: rgba(255,255,255,0.45);"
                f" border: 1px solid rgba(255,255,255,0.95);"
                f" border-left: 3px solid {c}; border-radius: {max(8, round(12 * k))}px; }}"
                f"QLabel {{ background: transparent; color: {COL['fg']}; }}")
        elif crystal():                                     # transparente oscuro: tarjeta de cristal, casi
            self.strip.setFixedWidth(4)                     #  sin color, con el filo bien marcado
            rim = QColor(mix(c, "#ffffff", 0.55))
            self.setStyleSheet(
                f"#section {{ background: transparent; }}"
                f"#body {{ background: {bga(mix(veil(), c, 0.04))};"
                f" border: 1px solid rgba({rim.red()},{rim.green()},{rim.blue()},0.70); }}"
                f"QLabel {{ background: transparent; color: {COL['fg']}; }}")
        else:
            self.strip.setFixedWidth(4)
            self.setStyleSheet(
                f"#section {{ background: transparent; }}"
                f"#body {{ background: {bga(bodybg)}; border: 1px solid {mix(COL['panel'], c, 0.35)}; }}"
                f"QLabel {{ background: transparent; color: {COL['fg']}; }}")
        set_css(self.strip, f"background: {c};")
        fs_ = lambda n, b=False, num=False: font(n * k, b, num)
        sec_col = mix(c, COL["dim"], 0.3)                   # color común de TODAS las líneas secundarias
        T = TYPE
        self.title.setFont(fs_(T["title"], True, True))
        set_css(self.title, f"color: {c};")
        isz = max(14, round(QFontMetricsF(self.title.font()).height() * 1.15))   # a la altura del título
        for ic in (self.info, self.src, self.pop):
            ic.set_style(mix(c, COL["dim"], 0.25), COL["fg"], isz)
        self.close_b.set_style(mix(c, COL["dim"], 0.45), COL["err"], isz)
        self.win_ctl.setSpacing(max(4, round(6 * k)))
        self.icons_lay.setSpacing(max(1, round(2 * k)))
        self.clock.setFont(fs_(T["title"], True))
        set_css(self.clock, f"color: {mix(c, COL['fg'], 0.55)};")
        if True:                                            # origen de los datos: mismo tamaño que «Gusts…»
            self.utc.setFont(fs_(T["line"], True))
            self.utc2.setFont(fs_(T["line"], False))
            set_css(self.utc, f"color: {mix(COL['fg'], COL['dim'], 0.25)};")
            set_css(self.utc2, f"color: {mix(c, COL['dim'], 0.35)};")
        else:
            self.utc.setFont(fs_(T["title"], True))        # mismo tamaño que la hora local: van apiladas
            set_css(self.utc, f"color: {sec_col};")
        self.date.setFont(fs_(T["title"], True))
        self.icon.setFixedSize(col_w(k), int(22 * k))
        gap = round(8 * k)                                  # mismo hueco icono→título y flecha→valor
        self.head.layout().setSpacing(gap)
        for r in self.rows.values():
            r.lay.setSpacing(gap)
        if self.kind == "tide":
            self.tide_row.setSpacing(0)
        self._gap = gap
        for key, r in self.rows.items():
            big = r.big
            r.main.setFont(fs_(T["value"] if big else T["line"], True, big))   # (número grande: su letra)
            r.sub.setFont(fs_(T["line"], True))
            r.css_main = f"color: {COL['fg'] if big or key == 'meas' else sec_col};"
            r.css_sub = f"color: {sec_col};"
            r.cur_col = mix(c, COL["fg"], 0.35)          # (tono de los valores a la hora del cursor)
            r.apply_css()
        if self.kind == "tide":
            self.tide_main.setFont(fs_(T["value"], True, True))
            self.tide_sub.setFont(fs_(T["line"], True))
            set_css(self.tide_sub, f"color: {sec_col};")
        self._sec_col = sec_col
        self._hover_pt = T["line"] * k
        self.divider.setFixedHeight(max(7, round(9 * k)))
        for lab in (self.hover, self.hover2, self.hover0):
            lab.setFont(fs_(T["line"], True))
            set_css(lab, f"color: {mix(c, COL['fg'], 0.35)};")
        n = 2 if self.kind == "tide" or self._wave2 else max(2, sum(1 for cc, _ in SHOW_COMPS.get(self.kind) or []
                                                                    if self.st.shown(self.kind, cc)))
        self.vals.setMinimumHeight(round(QFontMetricsF(self.hover.font()).height() * n))
        # el gráfico va de borde a borde de la sección; la cabecera y los valores llevan su margen
        self.body_lay.setContentsMargins(1, int(6 * k), 1, 1)
        self.head.layout().setContentsMargins(int(10 * k), 0, int(6 * k), 0)
        self.vals.layout().setContentsMargins(int(10 * k), 0, int(6 * k), 0)
        set_glow(self, c)                                   # halo «neón» si el fondo es transparente
        self.chart.update()

    # --- valores
    def render(self, d):
        self._vals_t = self.st.hover(self.kind)
        self._render_vals(d)
        self.render_meas(place=False)
        self.update_dates()
        self.chart.update()

    def _render_vals(self, d):
        """Los valores de arriba: los de AHORA o, mientras el cursor está en el gráfico, los de esa hora
        (en otro tono; la fecha de la barra dice cuál). Un solo bloque: no hay otro de «valores del cursor»."""
        st = self.st
        t = getattr(self, "_vals_t", None)
        if t is not None and d:
            d = values_at(d, t)
        if self.kind == "wind":
            z = d.get("wind_z", 10)
            ttl = f"{TITLES['wind']} {z} m"                  # siempre a la vista: 10 m o 50 m
            if self.title.text() != ttl:
                self.title.setText(ttl)
                other = 50 if z == 10 else 10
                self.title.setToolTip(f"<p style='white-space:pre'><b>Wind at {z} m</b><br>"
                                      f"<span style='color:#8aa'>Click to switch to {other} m</span></p>")
                self.info.setToolTip(
                    f"Wind at {z} m height" + (" (standard height of forecasts and Windy)." if z == 10 else
                                               " (deck / crane height: about 15–25 % more than at 10 m)."
                                               ) + " The arrow points where the wind blows TO; the direction "
                    "in degrees is where it comes FROM (meteorological convention).\n"
                    "Click the WIND title to switch between 10 m and 50 m.")
            ws, wd, wg = d["wind"]
            w10 = wind10_at(d, d["now"])
            bf = beaufort(w10)
            bft_txt = f"Bft {bf[0]}" if bf else ""
            bft_over = over(st, "wind", "bft", w10)
            gsub = st.shown("wind", "gusts")
            self.rows["wind"].bind("wind", ("wind", "gusts" if gsub else None) if st.shown("wind", "wind")
                                   else ("gusts", None), self.app)
            if st.shown("wind", "wind"):
                gtxt = f"Gusts {fnum(wg, 1)}{TS}kn" if st.shown("wind", "gusts") else ""
                self.rows["wind"].set(None if wd is None else wd + 180, f"{fnum(ws, 1)}{TS}kn {fdir(wd)}",
                                      " · ".join(x for x in (bft_txt, gtxt) if x),
                                      (over(st, "wind", "wind", ws) or bft_over, over(st, "wind", "gusts", wg)))
            else:
                self.rows["wind"].set(None if wd is None else wd + 180, f"Gusts {fnum(wg, 1)}{TS}kn {fdir(wd)}",
                                      alarm=(over(st, "wind", "gusts", wg), False))
        elif self.kind == "cur":
            if d.get("cur_src") == "dtn":
                src = ("<b style='color:#66bb6a'>● DTN forecast</b> (imported PDF)<br>"
                       "<span style='color:#8aa'>total current, no tidal part</span>")
            elif d.get("cur_src") == "cmems":
                src = ("<b style='color:#66bb6a'>● Copernicus Marine</b> (Mercator SMOC, 1/12°, hourly)<br>"
                       f"<span style='color:#8aa'>{d.get('cur_note') or ''}</span>")
            else:
                why = d.get("cur_note") or "Copernicus not logged in"
                src = ("<b style='color:#f0a040'>● Open-Meteo</b> (tidal part estimated)<br>"
                       f"<span style='color:#8aa'>{why}</span>")
            tip = (f"<p style='white-space:pre'>Current source: {src}<br>"
                   "<span style='color:#8aa'>Click: Copernicus account (log in / status)</span></p>")
            if self.title.toolTip() != tip:
                self.title.setToolTip(tip)
            ct, cd = d["cur_total"], d["cur_tide"]
            self.rows["total"].bind("cur", ("total", None), self.app)
            self.rows["tidal"].bind("cur", ("tidal", None), self.app)
            self.rows["total"].set(ct[1] if ct else None,
                                   f"{ct[0]:.2f}{TS}kn {fdir(ct[1])}" if ct else "N/A",
                                   alarm=(bool(ct) and over(st, "cur", "total", ct[0]), False))
            self.rows["tidal"].set(cd[1] if cd else None,
                                   f"Tidal {cd[0]:.2f}{TS}kn {cardinal(cd[1])}" if cd else "Tidal N/A",
                                   alarm=(bool(cd) and over(st, "cur", "tidal", cd[0]), False))
            self.rows["total"].setVisible(st.shown("cur", "total"))
            if d.get("cur_src") == "dtn":            # DTN solo da la total: línea vacía (guarda el sitio
                self.rows["tidal"].set(None, "\u00a0")  # de los valores del cursor)
                self.rows["tidal"].setVisible(True)
            else:
                self.rows["tidal"].setVisible(st.shown("cur", "tidal"))
        elif self.kind == "wave":
            hs, tp, dr = d["sea"]
            cx = crossed_at(d, d["now"])                     # mar cruzada: sin dirección ni periodo medios
            for key in ("total", "swell", "windsea"):
                self.rows[key].bind("wave", (key, None), self.app)
            hm = hmax(hs, tp)                                # ola máxima esperable (3 h)
            hm_txt = f"Max ≈ {fnum(hm, 1, TS + 'm')} in {HMAX_HOURS} h" if hm is not None else ""
            ss = sea_state(hs)                               # estado de la mar (OMM 0–9)
            if ss:
                hm_txt = f"SS {ss[0]} {ss[1]}" + (f" · {hm_txt}" if hm_txt else "")
            if cx:
                self.rows["total"].set(cross_arrows(cx), f"{fnum(hs, 1, TS + 'm')} · Crossed sea", hm_txt,
                                       alarm=(over(st, "wave", "total", hs), False))
                lab = self.rows["total"].main
                pre = "<p style='white-space:pre'>"
                lab.setToolTip(lab.toolTip().replace(pre, pre + crossed_tip(cx) + "<br><br>", 1))
            else:
                self.rows["total"].set(None if dr is None else dr + 180,
                                       f"{fnum(hs, 1, TS + 'm')} {fnum(tp, 1, TS + 's')} "
                                       f"{cardinal(dr) if dr is not None else '—'}",      # sin grados: poco sitio
                                       hm_txt, alarm=(over(st, "wave", "total", hs), False))
            self.rows["total"].sub.setToolTip(hmax_tip(hs, hm) if hm is not None else "")
            for key, (h_, t_, dd), lab in (("windsea", d["wind_wave"], "Wind sea"), ("swell", d["swell"], "Swell")):
                self.rows[key].set(None if dd is None else dd + 180,
                                   f"{lab} {fnum(h_, 1, TS + 'm')} {fnum(t_, 1, TS + 's')} "
                                   f"{cardinal(dd) if dd is not None else '—'}",
                                   alarm=(over(st, "wave", key, h_), False))
                self.rows[key].highlight(bool(cx))           # con mar cruzada, estas dos son las que cuentan
                self.rows[key].setVisible(st.shown("wave", key))
            self.rows["total"].setVisible(st.shown("wave", "total"))
        else:
            tn, rate = d["tide_now"], d["tide_rate"]
            if tn is None:
                self.tide_main.setText("N/A")
                self.tide_sub.setText("")
            else:
                tr = "" if rate is None else ("   ≈ Slack" if abs(rate) < 0.02 else
                                              f"   {'▲' if rate > 0 else '▼'} {abs(rate):.2f}{TS}m/h")
                self.tide_main.setText(f"{tn:+.2f}{TS}m{tr}")
                set_css(self.tide_main, f"color: {COL['err']};" if over(st, "tide", None, tn) else "")
                k = self.st.k
                hh = round(QFontMetricsF(self.tide_main.font()).height())
                self.tide_arrow.set(None,                   # sin flecha: solo guarda la columna (texto alineado)
                                    self.color, int(24 * k), (col_w(k), hh), badge=False)
                nxt = [e for e in d["tide_ext"] if e[0] > d["now"]][:3]
                self._next_ext = nxt[0] if nxt else None
                self._pack_tide()
            cur = mix(self.color, COL["fg"], 0.35)
            if t is not None and not over(st, "tide", None, tn):
                set_css(self.tide_main, f"color: {cur};")
            set_css(self.tide_sub, f"color: {cur if t is not None else self._sec_col};")
        for key, r in self.rows.items():
            r.set_cursor(t is not None and key != "meas")
        if self.kind == "wave":
            self.layout_wave()

    def render_meas(self, place=True):
        """Línea «Measured …» (instrumentos del barco u observación a mano); oculta si no hay dato."""
        r = self.rows.get("meas")
        if r is None:
            return
        m = self.app.measured(self.kind) if hasattr(self.app, "measured") else None
        was = not r.isHidden()
        if not m:
            r.hide()
        else:
            word = "Measured" if m["how"] == "nmea" else "Observed"
            nd = 1 if self.kind == "wind" else 2
            dr = m["dir"]
            txt = f"{word} {m['speed']:.{nd}f}{TS}kn" + ("" if dr is None else f" {fdir(dr)}")
            if m["how"] != "nmea":
                txt += f" · {max(0, round((time.time() - m['t']) / 60))} min ago"
            r.set(None if dr is None else (dr + 180 if self.kind == "wind" else dr), txt)
            fc = self.app.forecast_at(self.kind, m["t"])
            r.main.setToolTip("" if not fc else
                              f"<p style='white-space:pre'>{word} on board: <b>{m['speed']:.{nd}f} kn</b><br>"
                              f"Forecast for that moment: {fc[0]:.{nd}f} kn {fdir(fc[1])}<br>"
                              f"Difference: {m['speed'] - fc[0]:+.{nd}f} kn</p>")
            r.show()
        if place and was != (not r.isHidden()):
            self.update_dates()

    def _pack_tide(self):
        """Solo la próxima pleamar / bajamar, con cuenta atrás (las demás ya están en el gráfico)."""
        d, ne = self.st.data, getattr(self, "_next_ext", None)
        if not d or not ne:
            txt = ""
        else:
            t, v, kk = ne
            mins = max(0, round((t - time.time()) / 60))
            left = f"{mins // 60}h {mins % 60:02d}m" if mins >= 60 else f"{mins}m"
            txt = f"Next {kk} {local(t, d['off'])} · {v:.2f}{TS}m" + \
                ("" if getattr(self, "_vals_t", None) is not None else f" · in {left}")   # (cursor: sin cuenta)
        if self.tide_sub.text() != txt:
            self.tide_sub.setText(txt)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.kind == "tide":
            self._pack_tide()
        if self.kind == "wave":
            QTimer.singleShot(0, self.layout_wave)
        self.app.align_sections_soon()

    def update_dates(self):
        d = self.st.data
        if not d:
            return
        off = d["off"]
        t = self.st.hover(self.kind)
        c = self.color
        if t is not None:
            big, small = fdate(t, off, with_time=False), local(t, off)
            scol = mix(c, COL["fg"], 0.35)
        else:
            v = self.st.vw(self.kind)
            if v.zoom:
                tc = (v.zoom[0] + v.zoom[1]) / 2
                big = fdate(tc, off, with_time=False)
                if v.zoom[1] - v.zoom[0] >= core.CHART_NEXT_H * 3600 * 0.98:   # corrido, sin zoom: qué día
                    dd = math.floor((tc + off) / DAY_S) - math.floor((d["now"] + off) / DAY_S)
                    small = "Today" if dd == 0 else f"{dd:+d} Day{'s' if abs(dd) > 1 else ''}"
                else:
                    small = span_text(v.zoom[1] - v.zoom[0])
            else:
                big = fdate(d["now"] + v.day * DAY_S, off, with_time=False)
                small = "Today" if v.day == 0 else f"+{v.day} Day{'s' if v.day > 1 else ''}"
            scol = COL["dim"]
        html = (f"<span style='color:{mix(c, COL['fg'], 0.65)}'>{big}</span>"
                f"&nbsp;&nbsp;<span style='color:{scol}'>{small}</span>")
        if getattr(self, "_date_html", None) != html:
            self._date_html = html
            self.date.setText(html)
            self._date_parts = (big, small, scol, t is not None)
            self.place_center()
        if t != getattr(self, "_vals_t", None):         # el cursor se movió: los valores, a esa hora
            self._vals_t = t
            self._render_vals(d)
        nt = lt = rt = ""                                # (ya no hay bloque aparte con los del cursor)
        if self.hover.text() != lt or self.hover2.text() != rt or self.hover0.text() != nt:
            self.hover0.setText(nt)
            self.hover.setText(lt)
            self.hover2.setText(rt)
            self.place_hover()

    # --- fecha y valores del cursor: centrados en la sección, y en la misma x en todas las de la caja
    def _rows_right(self, h):
        """Dónde acaban (en coordenadas de la sección) los textos de la izquierda que quedan a la altura
        de las primeras «h» px del bloque de valores."""
        vals, right = self.vals, 0
        labs = [lab for r in self.left_rows() for lab in (r.main, r.sub) if lab.isVisible()]
        if self.kind == "tide":
            labs = [self.tide_main, self.tide_sub]
        for lab in labs:
            if not lab.text():
                continue
            p0 = lab.mapTo(vals, QPoint(0, 0))
            fm = QFontMetricsF(lab.font())
            for i, ln in enumerate(lab.text().split("\n")):
                ly0 = p0.y() + i * fm.lineSpacing()
                if ly0 < h - 2 and ly0 + fm.height() > 2:
                    right = max(right, p0.x() + fm.horizontalAdvance(ln))
        return vals.mapTo(self, QPoint(round(right), 0)).x()

    def _date_geom(self, big=None, small=None):
        """(ancho total, desplazamiento del hueco fecha|hora respecto al centro) de la fecha."""
        fm = QFontMetricsF(self.date.font())
        if big is None:
            big, small = getattr(self, "_date_parts", ("Mon 09 Nov", "Today"))[:2]
        wb, wg = fm.horizontalAdvance(big), fm.horizontalAdvance("  ")
        tot = fm.horizontalAdvance(big + "  " + small)
        return tot, -tot / 2 + wb + wg / 2

    def _template_left(self, fm=None):
        """Ancho de la parte izquierda de los valores del cursor con cifras «tipo» (estable)."""
        fm = fm or QFontMetricsF(self.hover.font())
        if self.kind == "tide":
            return fm.horizontalAdvance("Tide +8.88 m"), True
        spec = chart_spec(self.kind, self.st.data, self.st) if self.st.data else {"vis": [], "nd": 1, "unit": ""}
        num = "88.88" if spec["nd"] >= 2 else "88.8"
        return max([fm.horizontalAdvance(f"{c[3]} {num}{TS}{spec['unit']}") for c in spec["vis"]] or [0]), False

    def need_shift(self):
        """Cuánto habría que correr el centro a la derecha para no pisar los textos de la izquierda."""
        gap = 12 * self.st.k
        cx = self.width() / 2
        lw, single = self._template_left()
        th = QFontMetricsF(self.hover.font()).lineSpacing() * (1 if single else 3)
        rr = self._rows_right(th)
        tot, axo = self._date_geom("Mon 09 Nov", "07:45")
        cx = cx + DATE_SHIFT * self.st.k
        g = QFontMetricsF(self.hover.font()).horizontalAdvance("  ")
        need = rr + gap + tot / 2 - cx                  # el bloque empieza en el borde izquierdo de la fecha
        left_head = self.info.mapTo(self, QPoint(self.info.width(), 0)).x()
        need_d = left_head + gap + tot / 2 - cx
        return max(0.0, need, need_d)

    def place_center(self, shift=None):
        if shift is not None:
            self._shift = shift
        sh = getattr(self, "_shift", 0.0)
        cx = self.width() / 2 + sh                       # centro común (en coordenadas de la sección)
        self._axis_x = cx + DATE_SHIFT * self.st.k       # eje de la fecha y de los valores del cursor
        full = getattr(self, "_date_html", None)
        if full and self.date.text() != full:            # se vuelve a probar entera (quizá ya cabe)
            self.date.setText(full)
        self.date.adjustSize()
        dw, dh = self.date.width(), self.date.height()
        hx = self.head.mapFrom(self, QPoint(round(cx), 0)).x()
        clock_l = self.clock.geometry().left() - round(12 * self.st.k)
        x = min(hx - dw / 2 + round(DATE_SHIFT * self.st.k), clock_l - dw)   # a la derecha del centro
        left_head = self.head.mapFrom(self, self.info.mapTo(self, QPoint(self.info.width(), 0))).x() \
            + round(8 * self.st.k)
        if x < left_head:                                # no cabe: primero sin «Today», luego sin fecha
            parts = getattr(self, "_date_parts", None)
            if parts and parts[1]:
                c = self.color
                if len(parts) > 3 and parts[3]:          # con el cursor: lo que importa es la hora
                    self.date.setText(f"<span style='color:{parts[2]}'>{parts[1]}</span>")
                else:                                    # sin cursor: la fecha (sin «Today»)
                    self.date.setText(f"<span style='color:{mix(c, COL['fg'], 0.65)}'>{parts[0]}</span>")
                self.date.adjustSize()
                dw, dh = self.date.width(), self.date.height()
                x = max(left_head, min(hx - dw / 2 + round(DATE_SHIFT * self.st.k), clock_l - dw))
            if x + dw > clock_l + 2:
                self.date.hide()
                self._cx_used = self.width() / 2 + sh
                self.place_utc()
                self.place_hover()
                return
        self.date.setGeometry(round(x), (self.head.height() - dh) // 2, dw, dh)
        self.date.show()
        self._cx_used = self.head.mapTo(self, QPoint(round(x + dw / 2), 0)).x()   # centro real de la fecha
        self.place_utc()
        self.place_hover()

    def _left_lines(self):
        """Líneas de texto de la izquierda (en orden, solo las visibles): los valores del cursor y la hora
        UTC se colocan en sus mismas líneas base, para que todo quede alineado."""
        if self.kind == "tide":
            return [self.tide_main, self.tide_sub]
        out = []
        for r in self.left_rows():
            if not r.isHidden():
                out.append(r.main)
                if r.sub.text() and not r.sub.isHidden():
                    out.append(r.sub)
        return out

    def _src_names(self):
        """Nombre del origen de los datos, de largo a corto («MeteoFrance MFWAM» → «MFWAM»)."""
        nm = (getattr(self, "_src", None) or ("", []))[0] or ""
        out = [nm]
        for pre in ("MeteoFrance ", "Copernicus ", "Open-Meteo "):
            if nm.startswith(pre) and len(nm) > len(pre):
                out.append(nm[len(pre):])
        return out

    def left_rows(self):
        """Las líneas de la columna izquierda (con 2 columnas en las olas, sin swell ni mar de viento)."""
        return [r for key, r in self.rows.items() if not (self._wave2 and key in ("swell", "windsea"))]

    def _mid_right(self, i):
        """(olas, 2 columnas) Dónde acaba, en coordenadas de la sección, la línea i de la 2.ª columna."""
        if not self._wave2:
            return 0
        side = [self.rows[k] for k in ("swell", "windsea") if not self.rows[k].isHidden()]
        if i >= len(side):
            return 0
        r = side[i]
        return r.mapTo(self, QPoint(r.main.x() + round(QFontMetricsF(r.main.font()).horizontalAdvance(
            r.main.text())), 0)).x()

    def layout_wave(self):
        """Olas: swell y mar de viento en una 2.ª columna, a la derecha del valor principal (así la sección
        tiene 2 líneas como las demás y el gráfico su altura). Si no caben junto al origen de los datos (caja
        estrecha), debajo, como antes."""
        rows, vals, k = self.rows, self.vals, self.st.k
        tot = rows["total"]
        side = [rows[kk] for kk in ("swell", "windsea") if self.st.shown("wave", kk)]
        gap = round(22 * k)
        want = False
        if not tot.isHidden() and side and vals.width() > 50:
            fm_m = QFontMetricsF(tot.main.font())
            x0 = tot.main.mapTo(vals, QPoint(0, 0)).x()
            lr = x0 + fm_m.horizontalAdvance(tot.main.text())
            if tot.sub.text():
                lr = max(lr, x0 + QFontMetricsF(tot.sub.font()).horizontalAdvance(tot.sub.text()))
            xm = lr + gap
            right = vals.width() - vals.layout().contentsMargins().right() - 1
            src = getattr(self, "_src", None) or ("", [])
            fu = QFontMetricsF(self.utc.font())
            plain = lambda h: re.sub(r"<[^>]+>", "", h).replace("&nbsp;", " ")   # noqa: E731
            w_src = [min(fu.horizontalAdvance(plain(n)) for n in self._src_names()) if src[0] else 0,
                     min([fu.horizontalAdvance(plain(o)) for o in src[1] if o] or [0])]
            want = True
            for i, r in enumerate(side):
                w = r.sizeHint().width()
                if xm + w + (gap + w_src[i] if w_src[i] else 0) > right:
                    want = False
        if want != self._wave2:
            self._wave2 = want
            for r in (rows["swell"], rows["windsea"]):
                if want:
                    self.left_lay.removeWidget(r)
                else:
                    self.left_lay.insertWidget(self.left_lay.indexOf(tot) + 1 + (r is rows["windsea"]), r)
            self.restyle_lines()
        if want:
            lines = [tot.main] + ([tot.sub] if tot.sub.text() else [])
            fm = QFontMetricsF(side[0].main.font())
            b0 = self._baseline(tot.main)
            for i, r in enumerate(side):
                base = self._baseline(lines[i]) if i < len(lines) else b0 + fm.lineSpacing() * i
                hint = r.sizeHint()
                r.resize(hint)
                r.layout().activate()
                off = r.main.y() + (r.main.height() - fm.height()) / 2 + fm.ascent()
                r.move(round(xm), round(base - off))
                r.show()
                r.raise_()
            for kk in ("swell", "windsea"):
                if not self.st.shown("wave", kk):
                    rows[kk].hide()
        self.place_utc()

    def restyle_lines(self):
        """Alto mínimo del bloque de valores según cuántas líneas tiene."""
        n = 2 if self.kind == "tide" or self._wave2 else max(2, sum(
            1 for cc, _ in SHOW_COMPS.get(self.kind) or [] if self.st.shown(self.kind, cc)))
        self.vals.setMinimumHeight(round(QFontMetricsF(self.hover.font()).height() * n))
        self.app.align_sections() if hasattr(self.app, "align_sections") else None

    def _line_right(self, lab):
        """Dónde acaba (en coordenadas de la sección) el texto de una etiqueta de la izquierda."""
        fm = QFontMetricsF(lab.font())
        w = max((fm.horizontalAdvance(t) for t in lab.text().split("\n")), default=0)
        return lab.mapTo(self, QPoint(0, 0)).x() + round(w)

    def _baseline(self, lab):
        """Línea base del texto de una etiqueta, en coordenadas del bloque de valores."""
        fm = QFontMetricsF(lab.font())
        top = lab.mapTo(self.vals, QPoint(0, 0)).y()
        return top + (lab.height() - fm.height()) / 2 + fm.ascent()

    def place_hover(self):
        """Valores del cursor justificados a la izquierda desde la fecha; cada línea en la misma línea
        base que la línea de la izquierda que le corresponde (valor principal, ráfagas, marea…)."""
        vals = self.vals
        self.hover0.hide()
        self.hover2.hide()
        h1 = self.hover
        h1.hide()
        if not hasattr(self, "hlines"):
            self.hlines = []
        lines = h1.text().split("\n") if h1.text() else []
        while len(self.hlines) < len(lines):
            lab = QLabel("", vals)
            lab.setTextFormat(Qt.PlainText)
            lab.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.hlines.append(lab)
        for lab in self.hlines[len(lines):]:
            lab.hide()
        if not lines:
            self._utc_off = False
            self._src_state = None
            self._src_opt0 = 0
            self.place_utc()
            return
        k = self.st.k
        labs = self.hlines[:len(lines)]
        alarm = getattr(self, "_hover_alarm", [])
        for i, (lab, txt) in enumerate(zip(labs, lines)):
            lab.setText(txt)
            set_css(lab, f"color: {COL['err']};" if i < len(alarm) and alarm[i] else h1.styleSheet())
        # eje común: el centro de la fecha (cada línea se centra en él según su propio ancho)
        cxs = getattr(self, "_axis_x", None)
        if cxs is None:
            cxs = self.date.mapTo(self, QPoint(self.date.width() // 2, 0)).x()
        cx = vals.mapFrom(self, QPoint(round(cxs), 0)).x()
        pt = getattr(self, "_hover_pt", 14 * k)
        left = self._left_lines()
        rr = vals.mapFrom(self, QPoint(self._rows_right(
            max(1, round(self._baseline(left[min(len(left), len(lines)) - 1]) + 4)) if left else 20), 0)).x()
        lb = rr + 12 * k                                 # nunca encima de los valores de la izquierda
        # 1.º: centradas y sin tocar la hora UTC; 2.º: la UTC se oculta mientras se mira el gráfico;
        # 3.º: si aún no cabe (caja muy estrecha), letra algo menor (y se corren lo justo)
        # El origen de los datos (derecha) se decide una vez por pasada del cursor: si al empezar no caben
        # los dos, se oculta hasta que el cursor sale del gráfico (sin parpadeos al moverlo)
        gap = round(14 * k)
        srcs = (self.utc, self.utc2)

        def fits_with_src():
            """¿Caben los valores del cursor (letra normal) sin tocar el origen, línea a línea?"""
            for lab in labs:
                lab.setFont(font(pt, True))
                lab.adjustSize()
            for i, lab in enumerate(labs[:2]):           # (se corren a la derecha si tocan la izquierda)
                x = max(cx - lab.width() / 2, lb)
                if srcs[i].isVisible() and x + lab.width() > srcs[i].x() - gap:
                    return False
            return True

        state = getattr(self, "_src_state", None)
        if state is None:                                # 1.ª vez en esta pasada: se decide una sola vez
            state = "hide"
            nopt = max(1, len((getattr(self, "_src", None) or ("", []))[1]))
            self._utc_off = False
            for j in range(nopt):                        # 2.ª línea: de la versión larga a la corta
                self._src_opt0 = j
                self.place_utc()
                if not self.utc.isVisible():
                    break
                if fits_with_src():
                    state = "keep"
                    break
        elif state == "keep" and not fits_with_src():   # los valores crecieron: se oculta (y ya no vuelve)
            state = "hide"
        self._src_state = state
        if state == "keep":
            limit = vals.width()
        else:
            self._utc_off = True
            self._src_opt0 = 0
            self.place_utc()
            limit = vals.width()
            for f in (1.0, 0.92, 0.85, 0.78):            # caja muy estrecha: letra algo menor
                for lab in labs:
                    lab.setFont(font(pt * f, True))
                    lab.adjustSize()
                if max(lab.width() for lab in labs) <= limit - lb:
                    break
        fm = QFontMetricsF(labs[0].font())
        prev = None
        for i, lab in enumerate(labs):
            if i < len(left):
                base = self._baseline(left[i])
            else:
                base = (prev if prev is not None else fm.ascent()) + fm.lineSpacing()
            prev = base
            x = min(max(cx - lab.width() / 2, lb), limit - lab.width())
            lab.move(round(x), round(base - (lab.height() - fm.height()) / 2 - fm.ascent()))
            lab.show()
            lab.raise_()

    def _hover_text(self, t):
        """(izquierda, derecha): «nombre valor» por línea y su dirección (vacío si no aplica)."""
        d = self.st.data
        if self.kind == "tide":
            v = at(d.get("tide_series") or [], t)
            self._hover_alarm = [over(self.st, "tide", None, v)]
            return "", (f"Tide {v:+.2f}{TS}m" if v is not None else ""), ""
        spec = chart_spec(self.kind, d, self.st)
        cmp_ = compare_at(self.kind, d, t)
        if cmp_:                                  # dos fuentes: una línea cada una y la diferencia
            nd, un = spec["nd"], spec["unit"]
            lines, self._hover_alarm = [], []
            mname = (d.get("model_names") or {}).get(self.kind)
            for lab, v, dd in cmp_:
                if lab == "Model" and mname:      # el nombre del modelo, no la palabra «Model»
                    lab = mname
                if v is not None:
                    lines.append(f"{lab} {v:.{nd}f}{TS}{un}" + (f" {fdir(dd)}" if dd is not None else ""))
                    self._hover_alarm.append(over(self.st, self.kind, spec["vis"][0][0], v))
            if len(lines) == 2:                   # la diferencia, en la línea de la otra fuente
                lines[1] += f"  Δ{TS}{cmp_[0][1] - cmp_[1][1]:+.{nd}f}"
            return "", "\n".join(lines), ""
        dirs = hover_dirs(self.kind, d)
        names, vals_, right = [], [], []          # tres columnas: nombre | valor | dirección
        self._hover_alarm = []
        for c in spec["vis"]:
            v = at(c[1], t)
            if v is not None:
                self._hover_alarm.append(over(self.st, self.kind, c[0], v))
                dd = dir_interp(dirs[c[0]], t) if c[0] in dirs else None
                names.append("")
                vals_.append(f"{c[3]} {v:.{spec['nd']}f}{TS}{spec['unit']}"   # un solo espacio entre todo
                             + (f" {fdir(dd)}" if dd is not None else ""))
        return "", "\n".join(vals_), ""

    def tick_clock(self):
        d = self.st.data
        if d:
            k = self.st.k
            c = self.color
            lt = local(time.time(), d.get("off_local", d["off"]), "%H:%M:%S")
            ut = time.strftime("%H:%M:%S", time.gmtime())
            lab = f"color:{mix(c, COL['dim'], 0.45)}; font-size:{TYPE['chart'] * k:.1f}pt;"
            first = ("UTC", ut) if self.st.cfg.get("tz") == "utc" else ("Local", lt)
            txt = f"<span style='{lab}'>{first[0]}&nbsp;</span>{first[1]}"
            if self.clock.text() != txt:
                self.clock.setText(txt)
            if self.kind == "tide":
                self._pack_tide()                           # la cuenta atrás avanza
            utxt, opts = self.station_lines(d)
            if (utxt, opts) != getattr(self, "_src", None):
                self._src = (utxt, opts)
                self.utc.setText(utxt)
                self.utc2.setText(opts[0] if opts else "")
                if self.kind == "tide":
                    tip = self.tide_tip(d)
                    for lab in (self.utc, self.utc2):
                        lab.setToolTip(tip)
                self.place_utc()

    def station_lines(self, d):
        """(marea) De dónde sale la curva: puerto con constantes armónicas, o el modelo (calibrado o no)."""
        if self.kind != "tide":
            return self.source_lines(d)
        c = self.st.cfg
        dim = mix(COL["fg"], COL["dim"], 0.55)
        lab = lambda t: f"<span style='color:{dim}; font-weight:normal'>{t}&nbsp;&nbsp;</span>"
        x = d.get("tide_xfer") or {}
        if d.get("tide_port"):
            dist = f" · {x['km']:.0f} km" if x.get("km") is not None else ""
            xf = x.get("xfer")
            warn = "⚠ " if (x.get("check") and not x["check"]["open"]) else ""
            if xf:                                       # la marea de la estación, llevada a este punto
                lag, r = xf["lag2"], xf["r2"]
                when = "same time" if abs(lag) < 3 else f"{abs(lag):.0f} min {'later' if lag > 0 else 'earlier'}"
                return (lab("Station") + html.escape(str(d["tide_port"])) + " → here",
                        [f"{warn}HW {when} · range ×{r:.2f}{dist}", f"{warn}HW {when} · ×{r:.2f}",
                         f"{warn}×{r:.2f}"])
            return lab("Station") + html.escape(str(d["tide_port"])), \
                [warn + "Harmonic constants" + dist, warn + "Harmonic" + dist, warn + dist[3:]]
        cal = (abs(float(c.get("tide_dz", 0) or 0)) > 1e-6 or abs(float(c.get("tide_dt", 0) or 0)) > 1e-6
               or abs(float(c.get("tide_scale", 1) or 1) - 1) > 1e-6)
        if x.get("none"):
            return lab("Station") + "Open-Meteo model", [f"No analysed station within {TIDE_REF_KM} km · " +
                                                         ("calibrated" if cal else "not calibrated"),
                                                         "No station near", "Model"]
        return lab("Station") + "Open-Meteo model", (["Calibrated to this site", "Calibrated"] if cal
                                                     else ["Not calibrated"])

    def tide_tip(self, d):
        """Ayuda emergente de la estación: cómo se ha llevado la marea al punto y cómo es cada estación."""
        x = d.get("tide_xfer") or {}
        rows = []
        xf = x.get("xfer")
        if xf:
            rows.append(f"<b>{html.escape(str(x.get('from')))} → here</b> (model differential, by tide species)")
            rows.append(f"Semidiurnal: high water {abs(xf['lag2']):.0f} min {'later' if xf['lag2'] > 0 else 'earlier'},"
                        f" range ×{xf['r2']:.2f}")
            rows.append(f"Diurnal: {abs(xf['lag1']):.0f} min {'later' if xf['lag1'] > 0 else 'earlier'},"
                        f" ×{xf['r1']:.2f} · heights above chart datum scaled ×{xf['rz']:.2f}")
        elif x.get("from"):
            why = ("carrying it to your position is off (Tide menu)" if x.get("xfer_off") else
                   x.get("xfer_err") or "you are at the station")
            rows.append(f"<b>{html.escape(str(x['from']))}</b> as it is: {html.escape(why)}")
        elif x.get("none"):
            rows.append(f"<b>Open-Meteo model</b>: {html.escape(x['none'])}")
        checks = x.get("checks") or {}
        if checks:
            rows.append("")
            rows.append("<b>Stations</b> (their tide vs the open sea next to them):")
            for name, ch in sorted(checks.items(), key=lambda kv: kv[1].get("km", 0)):
                mark = "✓ open coast" if ch["open"] else "⚠ " + "; ".join(ch["why"])
                rows.append(f"{html.escape(name)} · {ch.get('km', 0):.0f} km · {html.escape(mark)}")
        if not rows:
            return ""
        return "<p style='white-space:pre'>" + "<br>".join(rows) + "</p>"

    @staticmethod
    def run_texts(d, part):
        """Pasada del modelo: ["Run 00 UTC · 7 h ago", "00Z run"] (⚠ si es más vieja de lo normal) o None."""
        r = (d.get("runs") or {}).get(part)
        if not r or not r.get("init"):
            return None
        age = max(0.0, time.time() - r["init"])
        hh = time.strftime("%H", time.gmtime(r["init"]))
        every = r.get("every") or 21600
        warn = "⚠ " if age > 2 * every + 8 * 3600 else ""          # (no ha salido la pasada siguiente)
        h = age / 3600
        ago = f"{round(age / 60)} min" if h < 1 else f"{round(h)} h" if h < 48 else f"{h / 24:.1f} d"
        return [f"{warn}Run {hh} UTC · {ago} ago", f"{warn}{hh}Z run · {ago}", f"{warn}{hh}Z"]

    def source_lines(self, d):
        """(viento, corriente, olas) De dónde salen los datos: modelo, su pasada y celda más cercana."""
        dim = mix(COL["fg"], COL["dim"], 0.55)
        lab = lambda t: f"<span style='color:{dim}; font-weight:normal'>{t}&nbsp;&nbsp;</span>"
        cell = lambda g: (f" · cell {g['near']:.1f} km" if g and g.get("near") is not None else "")
        two = lambda a, b: [a + b, a] if b else [a]                # con la celda y, si no cabe, sin ella
        dt = d.get("dtn")
        if dt and dt.get("on"):                                   # pronóstico de DTN importado
            pos = d.get("pos") or (None, None)
            dist = (f" · {km(pos[0], pos[1], dt['lat'], dt['lon']):.0f} km"
                    if None not in (pos[0], pos[1], dt.get("lat"), dt.get("lon")) else "")
            iss = (time.strftime("%d %b %H:%M", time.gmtime(dt["issued"])) + " UTC") if dt.get("issued") else ""
            if dt.get("stale"):
                age = f"⚠ {dt['age_h']:.0f} h old"
                return f"DTN {dt['name']}", [f"{age} · issued {iss}{dist}", f"{age}{dist}", age]
            return f"DTN {dt['name']}", [f"Issued {iss}{dist}", f"{iss}{dist}", iss]
        def with_run(part, tail, fallback):
            rt = self.run_texts(d, part)
            return [rt[0] + tail, rt[0], rt[1], rt[2]] if rt else fallback
        if self.kind == "wind":
            m = d.get("wind_model") or "Open-Meteo"
            if m.startswith("ECMWF"):
                return "ECMWF IFS", with_run("wind", " · 9 km", ["Open-Meteo · 9 km grid", "9 km grid"])
            return "Open-Meteo", two("Best available model", cell(d.get("wgrid")))
        if self.kind == "cur":
            if d.get("cur_src") == "cmems":
                nr = d.get("cur_near")
                return ("Copernicus Marine",
                        two("SMOC", f" · cell {nr:.1f} km" if nr is not None else ""))
            return "MeteoFrance SMOC", with_run("sea", cell(d.get("grid")), two("Ocean model", cell(d.get("grid"))))
        wm = d.get("wave_model")
        name = WAVE_MODELS[wm][0] if wm in WAVE_MODELS else "Open-Meteo marine"
        if d.get("wave_parts_from"):                     # total de este modelo; swell y mar de viento, de MFWAM
            pf = WAVE_MODELS.get(d["wave_parts_from"], ("MFWAM",))[0].split()[-1]
            name += f" + {pf}"
        return name, with_run("waves", cell(d.get("grid")), two("Wave model (automatic)" if wm == "best_match"
                                                                 else "Wave model", cell(d.get("grid"))))

    def place_utc(self):
        """Hora UTC justo debajo de la barra, centrada bajo la hora local.
        (En la marea, ese hueco es para la estación: dos líneas a la derecha, en las líneas base de la
        izquierda y con el mismo borde derecho que los iconos de la barra.)"""
        if True:                                          # (todas: el origen de los datos)
            left = self._left_lines()
            mr = self.vals.layout().contentsMargins().right()
            right = self.vals.width() - mr - 1
            gap = round(18 * self.st.k)                  # aire mínimo con el texto de la izquierda
            off = getattr(self, "_utc_off", False)
            opts = (getattr(self, "_src", None) or ("", []))[1]

            def put(lab, i, txt=None):
                """Coloca la línea en la base de la i-ésima línea de la izquierda; ¿cabe?"""
                if txt is not None and lab.text() != txt:
                    lab.setText(txt)
                lab.adjustSize()
                fm = QFontMetricsF(lab.font())
                y = round(self._baseline(left[i]) - (lab.height() - fm.height()) / 2 - fm.ascent())
                lab.move(round(right - lab.width()), y)
                lr = max(self._line_right(left[i]), self._mid_right(i))
                return lab.x() >= self.vals.mapFrom(self, QPoint(lr, 0)).x() + gap

            ok1 = False
            if self.utc.text() and not off and len(left) >= 1:   # el modelo; si no cabe, su nombre corto
                for nm in self._src_names():
                    if put(self.utc, 0, nm):
                        ok1 = True
                        break
            ok2 = False
            if ok1 and len(left) >= 2:                   # 2.ª línea: la versión más larga que quepa
                for t in opts[getattr(self, "_src_opt0", 0):]:
                    if t and put(self.utc2, 1, t):
                        ok2 = True
                        break
            self.utc.setVisible(ok1)
            self.utc2.setVisible(ok2)
            for lab in (self.utc, self.utc2):
                lab.raise_()
            return
        self.utc.adjustSize()
        # centrada bajo la hora local (las dos líneas comparten el mismo eje)
        cw = min(self.clock.width(), self.clock.sizeHint().width())
        cxc = self.clock.mapTo(self, QPoint(self.clock.width() - cw // 2, 0)).x()
        right = self.vals.mapFrom(self, QPoint(cxc, 0)).x() + self.utc.width() / 2
        right = min(right, self.vals.width())
        left = self._left_lines()
        y = 0
        if left:                                         # en la línea base del valor principal
            fm = QFontMetricsF(self.utc.font())
            y = round(self._baseline(left[0]) - (self.utc.height() - fm.height()) / 2 - fm.ascent())
        self.utc.move(round(right - self.utc.width()), y)
        if not getattr(self, "_utc_off", False):        # (se oculta mientras los valores del cursor la tapan)
            self.utc.show()
        self.utc.raise_()

    # --- arrastrar la sección: dentro de la caja la reordena, fuera la deja suelta
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.app.start_drag(self, e)
        e.accept()

    def mouseDoubleClickEvent(self, e):
        if self.window() is self.app.win:
            self.app.place_right(self.app.win, animate=True)
        else:
            self.app.snap_quadrant(self.kind)

    def contextMenuEvent(self, e):
        self.app.show_menu(e.globalPos())


class Placeholder(QWidget):
    """Hueco de una sección que está fuera: marco fino con su nombre, para saber que va ahí."""
    def __init__(self, kind, app):
        super().__init__()
        self.kind, self.app = kind, app
        self.hot = False

    def set_hot(self, on):
        if on != self.hot:
            self.hot = on
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        k = self.app.st.k
        color = COL[self.kind]
        r = QRectF(self.rect()).adjusted(4.5, 0.5, -0.5, -0.5)
        p.setBrush(qc(mix(COL["bg"], tint(color), 0.35 if not self.hot else 0.6)))
        p.setPen(QPen(qc(color if self.hot else mix(COL["panel"], color, 0.30)), 2 if self.hot else 1))
        p.drawRoundedRect(r, 3, 3)
        p.setPen(qc(mix(COL["dim"], color, 0.45 if not self.hot else 0.8)))
        p.setFont(font(14 * k, True))
        cy = r.center().y()
        p.drawText(QRectF(r.left(), cy - 22 * k, r.width(), 20 * k), Qt.AlignHCenter | Qt.AlignBottom,
                   TITLES[self.kind])
        p.setPen(qc(mix(COL["dim"], COL["bg"], 0.25)))
        p.setFont(font(TYPE["chart"] * k))
        p.drawText(QRectF(r.left(), cy + 2 * k, r.width(), 18 * k), Qt.AlignHCenter | Qt.AlignTop,
                   "floating · drag it here to dock" if not self.hot else "release to dock here")

# ====================================================================== ui_windows.py ===
from PySide6.QtGui import QResizeEvent

class DockArea(QWidget):
    """Interior de la caja: una posición por sección, todas del mismo alto. Las secciones que están fuera
    dejan su hueco. Las posiciones se animan (al reordenar, las demás se desplazan suaves)."""
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.holes = {}
        self.anims = {}
        self.incoming = set()               # secciones sueltas que están entrando (ya tienen su sitio)
        self.setMouseTracking(True)

    def slot_kinds(self):
        """Posiciones de la caja. Con «la caja se ajusta», solo las secciones que están dentro (y las que
        están entrando); si no, todas las activas (las de fuera dejan su hueco)."""
        order = self.app.shown_order()
        if not self.app.fit_mode():
            return order
        ks = [k for k in order if self.app.is_docked(k) or k in self.incoming]
        return ks or order[:1]

    # --- tamaño de cada sección (alto en vertical, ancho en horizontal), elegido con el ratón
    def _size_key(self):
        return "qt_sizes_h" if self.app.horizontal() else "qt_sizes_v"

    def sizes(self, kinds):
        """Tamaño «base» de cada sección (px). Las que no tienen uno guardado toman la media."""
        saved = self.app.st.cfg.get(self._size_key()) or {}
        known = [saved[k] for k in kinds if isinstance(saved.get(k), (int, float)) and saved[k] > 0]
        avg = sum(known) / len(known) if known else 1.0
        return [float(saved.get(k)) if isinstance(saved.get(k), (int, float)) and saved[k] > 0 else avg
                for k in kinds]

    def slot_rects_for(self, W, H, kinds=None):
        order = kinds or self.slot_kinds()
        n = len(order)
        sp = round(5 * self.app.st.k)
        horiz = self.app.horizontal()
        total = (W if horiz else H) - sp * (n - 1)
        base = self.sizes(order)
        f = total / max(1e-6, sum(base))                 # se reparten en proporción a su tamaño
        out, pos = {}, 0.0
        for i, (kind, b) in enumerate(zip(order, base)):
            size = b * f
            a0, a1 = round(pos), round(pos + size) if i < n - 1 else (W if horiz else H)
            out[kind] = QRect(a0, 0, a1 - a0, H) if horiz else QRect(0, a0, W, a1 - a0)
            pos += size + sp
        return out

    # --- arrastrar el hueco entre dos secciones: una crece y la de al lado se encoge (la caja no cambia)
    def _gap_at(self, p):
        horiz = self.app.horizontal()
        rects = self.slot_rects()
        order = self.slot_kinds()
        for kind in order[:-1]:
            r = rects[kind]
            edge = r.right() if horiz else r.bottom()
            v = p.x() if horiz else p.y()
            if edge + 1 <= v <= edge + round(5 * self.app.st.k):       # solo la franja entre las dos
                return kind
        return None

    def mouseMoveEvent(self, e):
        p = e.position().toPoint()
        if getattr(self, "_split", None) is not None:
            self._split_move(e.globalPosition().toPoint())
            return
        # (el cursor ↕ lo pone CursorFix; aquí no se fija ninguno: lo heredarían las secciones)

    def mousePressEvent(self, e):
        kind = self._gap_at(e.position().toPoint()) if e.button() == Qt.LeftButton else None
        if not kind:
            return super().mousePressEvent(e)
        self.begin_split(kind, e.globalPosition().toPoint())

    def begin_split(self, kind, gp):
        horiz = self.app.horizontal()
        rects = self.slot_rects()
        kinds = self.slot_kinds()
        # a partir de aquí los tamaños guardados son los reales (factor 1)
        cfg = self.app.st.cfg.setdefault(self._size_key(), {})
        for k in kinds:
            cfg[k] = rects[k].width() if horiz else rects[k].height()
        w = self.app.win
        nxt = kinds[kinds.index(kind) + 1]               # la sección de debajo (o de la derecha)
        self._split = {"kind": kind, "next": nxt, "p0": gp, "s0": cfg[kind], "s1": cfg[nxt],
                       "g0": w.geometry(), "horiz": horiz}

    def _split_move(self, gp):
        """El hueco entre dos secciones se mueve libremente (arriba o abajo / a los lados): una crece y la
        de al lado se encoge lo mismo; la caja no cambia de tamaño."""
        sp = self._split
        k = self.app.st.k
        d = (gp.x() - sp["p0"].x()) if sp["horiz"] else (gp.y() - sp["p0"].y())
        a0, b0 = sp["s0"], sp["s1"]
        mn = round((280 if sp["horiz"] else 120) * k)    # tamaño mínimo: el gráfico sigue legible
        mn = min(mn, (a0 + b0) / 2 - 1)
        d = max(mn - a0, min(d, b0 - mn))
        cfg = self.app.st.cfg[self._size_key()]
        cfg[sp["kind"]] = a0 + d
        cfg[sp["next"]] = b0 - d
        self.relayout()

    def end_split(self):
        self._split = None
        self.app.remember_geometry()
        self.app.save()
        self.app.rescale()

    def mouseReleaseEvent(self, e):
        if getattr(self, "_split", None) is not None:
            self.end_split()
            return
        super().mouseReleaseEvent(e)

    def reset_sizes(self):
        """Doble clic en el hueco entre secciones: todas vuelven a tener el mismo tamaño."""
        self.app.st.cfg.pop(self._size_key(), None)
        self.app.save()
        self.relayout(animate=True)

    def mouseDoubleClickEvent(self, e):
        if self._gap_at(e.position().toPoint()):
            self.reset_sizes()
            return
        super().mouseDoubleClickEvent(e)

    def leaveEvent(self, e):
        pass

    def widget_for(self, kind):
        sec = self.app.secs[kind]
        if sec.parent() is self:
            return sec
        if kind not in self.holes:
            ph = Placeholder(kind, self.app)
            ph.setParent(self)
            self.holes[kind] = ph
        return self.holes[kind]

    def slot_rects(self):
        return self.slot_rects_for(self.width(), self.height())

    def relayout(self, animate=False):
        rects = self.slot_rects()
        for kind, r in rects.items():
            w = self.widget_for(kind)
            fresh = not w.isVisible()
            w.show()
            old = self.anims.pop(kind, None)
            if old is not None:
                old.stop()
            if animate and not fresh and w.geometry().isValid() and w.geometry() != r and w.width() > 0:
                a = QPropertyAnimation(w, b"geometry", self)
                a.setDuration(190)
                a.setEasingCurve(QEasingCurve.OutCubic)
                a.setStartValue(w.geometry())
                a.setEndValue(r)
                a.start()
                self.anims[kind] = a
            else:
                w.setGeometry(r)
        for kind, ph in list(self.holes.items()):
            if self.app.secs[kind].parent() is self:
                ph.hide()
                ph.deleteLater()
                del self.holes[kind]
            elif kind not in rects:                  # (la caja se ajustó: ese hueco ya no existe)
                ph.hide()

    def resizeEvent(self, e):
        self.relayout(False)

    def slot_at(self, gpos):
        """Posición de la caja bajo un punto de pantalla (o None si está fuera)."""
        lp = self.mapFromGlobal(gpos)
        if not self.rect().adjusted(-30, -30, 30, 30).contains(lp):
            return None
        best, dist = None, None
        for kind, r in self.slot_rects().items():
            dd = abs((lp.x() - r.center().x()) if self.app.horizontal() else (lp.y() - r.center().y()))
            if dist is None or dd < dist:
                best, dist = kind, dd
        return best

    def global_rect(self, kind):
        r = self.slot_rects().get(kind) or self.rect()
        return QRect(self.mapToGlobal(r.topLeft()), r.size())


_U32 = None


def _user32():
    """user32 con las firmas bien puestas. ¡Importante!: sin «argtypes», ctypes pasa -1 como entero de
    32 bits y Windows (64 bits) no lo entiende como HWND_TOPMOST: la llamada fallaba en silencio."""
    global _U32
    if _U32 is None:
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SetWindowPos.restype = wintypes.BOOL
        gwl = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
        gwl.argtypes = [wintypes.HWND, ctypes.c_int]
        gwl.restype = ctypes.c_ssize_t
        u._gwl = gwl
        _U32 = u
    return _U32


HWND_TOP, HWND_TOPMOST, HWND_NOTOPMOST = 0, -1, -2
_SWP_KEEP = 0x0002 | 0x0001 | 0x0010 | 0x0200          # NOMOVE | NOSIZE | NOACTIVATE | NOOWNERZORDER


def win_set_z(w, after):
    """(Windows) Coloca la ventana en el orden de capas: HWND_TOPMOST / NOTOPMOST / TOP. True si se pudo."""
    if sys.platform != "win32" or not w.isVisible():
        return False
    try:
        import ctypes
        u = _user32()
        return bool(u.SetWindowPos(ctypes.c_void_p(int(w.winId())), ctypes.c_void_p(after), 0, 0, 0, 0, _SWP_KEEP))
    except Exception:                                    # noqa: BLE001
        return False


def win_is_topmost(w):
    """(Windows) ¿La ventana está de verdad «siempre visible»? (WS_EX_TOPMOST)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        return bool(_user32()._gwl(ctypes.c_void_p(int(w.winId())), -20) & 0x00000008)   # GWL_EXSTYLE
    except Exception:                                    # noqa: BLE001
        return None


_WS_SYSMENU, _WS_MINIMIZEBOX = 0x00080000, 0x00020000


def win_taskbar_min(w):
    """(Windows) Que el clic en su botón de la barra de tareas la minimice y la vuelva a mostrar, como a
    cualquier ventana. Windows solo lo hace si la ventana lleva «botón de minimizar» en su estilo, y las
    ventanas sin bordes de Qt no lo llevan: se le pone (no se ve nada distinto). Solo a las que tienen
    botón en la barra de tareas (no a las «de herramienta», que minimizadas no tendrían vuelta)."""
    if sys.platform != "win32" or w.windowType() == Qt.Tool:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        u = _user32()
        if not hasattr(u, "_swl"):
            swl = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
            swl.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            swl.restype = ctypes.c_ssize_t
            u._swl = swl
        h = ctypes.c_void_p(int(w.winId()))
        s = u._gwl(h, -16)                                   # GWL_STYLE
        want = s | _WS_MINIMIZEBOX | _WS_SYSMENU
        if want != s:
            u._swl(h, -16, want)
        return True
    except Exception:                                    # noqa: BLE001
        return False


def cursor_on_taskbar():
    """(Windows) ¿El ratón está sobre la barra de tareas? (None si no se sabe)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        u = _user32()
        if not hasattr(u, "_wfp"):
            u.WindowFromPoint.argtypes = [wintypes.POINT]
            u.WindowFromPoint.restype = wintypes.HWND
            u.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
            u.GetAncestor.restype = wintypes.HWND
            u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            u._wfp = True
        pt = wintypes.POINT()
        u.GetCursorPos(ctypes.byref(pt))
        h = u.WindowFromPoint(pt)
        if not h:
            return False
        root = u.GetAncestor(h, 2) or h                      # GA_ROOT
        b = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(root, b, 64)
        return b.value in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd")
    except Exception:                                    # noqa: BLE001
        return None


def keep_on_top(w):
    """Vuelve a poner la ventana por encima de todo sin activarla. En Windows, la barra de tareas y otras
    ventanas «siempre visibles» pueden quedar delante (la última que se activa gana): se reafirma."""
    win_set_z(w, HWND_TOPMOST)


def apply_topmost(w, top):
    """(Windows) «Siempre visible» sí / no, directamente sobre la ventana: sin rehacerla ni cambiar su
    estilo (nada parpadea ni se pone blanco), sin activarla ni moverla."""
    win_set_z(w, HWND_TOPMOST if top else HWND_NOTOPMOST)


def show_up(w):
    """Muestra la ventana de verdad: si quedó minimizada (Win+D, clic en la barra de tareas…) mientras
    estaba oculta, un show() a secas la volvería a sacar minimizada, es decir, invisible."""
    if w.isMinimized():
        w.setWindowState(w.windowState() & ~Qt.WindowMinimized)
    w.show()


def menu_on_top(m):
    """Un menú (y sus submenús) siempre por delante de todo el widget: caja, mapa, tira y diálogos, que
    pueden ser ventanas «siempre visibles». Se marca como tal y se reafirma cada vez que se abre."""
    for mm in [m, *m.findChildren(QMenu)]:
        if getattr(mm, "_on_top", False):
            continue
        mm._on_top = True
        mm.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        mm.aboutToShow.connect(lambda mm=mm: QTimer.singleShot(0, lambda: _menu_front(mm)))


def _menu_front(mm):
    try:
        if mm.isVisible():
            mm.raise_()
            keep_on_top(mm)
    except RuntimeError:                                 # (el menú ya se cerró)
        pass


def set_backdrop(w, on=None):
    """Windows: lo que hay detrás de la ventana se ve desenfocado (efecto cristal) y, en Windows 11, la
    ventana lleva las esquinas redondeadas. on=None: según la paleta. Si no se puede, no pasa nada."""
    on = glass_theme() if on is None else on
    nb = getattr(w, "no_blur", None)
    if on and nb is not None and nb():                      # (ventana redonda: sin desenfoque cuadrado)
        on = False
    if sys.platform != "win32" or not BACKDROP["ok"]:
        return False
    key = (int(w.winId()), on)                              # (si Qt rehace la ventana, otra vez)
    if getattr(w, "_backdrop", None) == key:
        return True
    try:
        import ctypes
        from ctypes import wintypes

        class ACCENT(ctypes.Structure):
            _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int),
                        ("GradientColor", ctypes.c_uint), ("AnimationId", ctypes.c_int)]

        class WCAD(ctypes.Structure):
            _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.c_void_p), ("SizeOfData", ctypes.c_size_t)]
        hwnd = wintypes.HWND(int(w.winId()))
        acc = ACCENT(3 if on else 0, 0, 0, 0)              # 3 = ACCENT_ENABLE_BLURBEHIND (fluido al moverla)
        data = WCAD(19, ctypes.cast(ctypes.pointer(acc), ctypes.c_void_p), ctypes.sizeof(acc))   # 19 = WCA_ACCENT_POLICY
        fn = ctypes.windll.user32.SetWindowCompositionAttribute
        fn.argtypes = [wintypes.HWND, ctypes.POINTER(WCAD)]
        fn.restype = wintypes.BOOL
        ok = bool(fn(hwnd, ctypes.byref(data)))
        try:                                                # Windows 11: esquinas redondeadas (33)
            pref = ctypes.c_int(2 if on else 0)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception:                                   # noqa: BLE001  (Windows 10: no existe)
            pass
    except Exception:                                       # noqa: BLE001
        ok = False
    w._backdrop = key if ok else None
    if on and not ok:                                       # Windows no desenfoca: cristal casi opaco
        BACKDROP["ok"] = False
        app = getattr(w, "app", None)
        if app is not None and hasattr(app, "apply_glass"):
            QTimer.singleShot(0, app.apply_glass)
    return ok


class _ResizeVeil(QWidget):
    """Lo que se ve de una ventana MIENTRAS se cambia su tamaño: su imagen ya hecha, estirada (como hace el
    mapa redondo). Tapa todo lo demás, así nada de dentro se recoloca ni se repinta en cada paso."""
    def __init__(self, parent):
        super().__init__(parent)
        self.snap = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)          # (lo de debajo ni se pinta)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        if self.snap is not None:
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(QRectF(self.rect()), self.snap, QRectF(self.snap.rect()))
        p.end()


class Frameless(QWidget):
    """Ventana sin bordes que se redimensiona desde cualquier borde (lo hace el propio sistema)."""
    EDGE = 4                                    # franja fina del borde para cambiar el tamaño

    def raise_(self):
        """Delante de las demás. En Windows, a mano: el «raise» de Qt (con la app sin el foco) quita el
        «siempre visible» de las ventanas que Qt no tiene marcadas así; aquí se respeta lo elegido."""
        if sys.platform == "win32" and self.isVisible():
            app = getattr(self, "app", None)
            top = True if app is None else (self is getattr(app, "strip", None)
                                            or bool(app.st.cfg.get("topmost", True)))
            if win_set_z(self, HWND_TOPMOST if top else HWND_TOP):
                return
        super().raise_()

    def glass_a(self):
        """Opacidad del fondo de esta ventana (la tira compacta tiene la suya)."""
        return GLASS["a"]

    def paintEvent(self, e):
        """Fondo de la ventana (puede ser transparente) y su marco fino."""
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        W, H = self.width(), self.height()
        if glass_theme():                                  # cristal: uniforme y luminoso, sin sombras
            p.fillRect(self.rect(), qc("#ffffff", self.glass_a()))
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            hl = QLinearGradient(0, 0, 0, min(56.0, H * 0.3))     # brillo arriba (luz, nunca oscuridad)
            hl.setColorAt(0.0, qc("#ffffff", 0.45))
            hl.setColorAt(1.0, qc("#ffffff", 0.0))
            p.fillRect(QRectF(0, 0, W, min(56.0, H * 0.3)), hl)
            p.setPen(QPen(qc("#ffffff", 0.95), 1))          # filo de luz alrededor (sin línea oscura)
            p.drawRect(QRectF(0.5, 0.5, W - 1, H - 1))
            p.end()
            return
        p.fillRect(self.rect(), bgq(veil(self.glass_a()), a=self.glass_a()))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if crystal(self.glass_a()):                        # cristal: filo de luz y sombra, brillo arriba
            crystal_rim(p, QRectF(0, 0, W, H))
            p.end()
            return
        p.setPen(QPen(qc(COL["line"]), 1))
        p.drawRect(QRectF(0.5, 0.5, W - 1, H - 1))
        p.end()

    def showEvent(self, e):
        super().showEvent(e)
        set_backdrop(self)                                 # (cristal: el desenfoque de Windows detrás)
        win_taskbar_min(self)                              # (clic en la barra de tareas: minimiza / muestra)
        if sys.platform == "win32" and self is not getattr(self.app, "strip", None):
            QTimer.singleShot(0, lambda: apply_topmost(self, self.app.st.cfg.get("topmost", True)))

    def __init__(self, app, tool=False, top=None):
        flags = Qt.Window | Qt.FramelessWindowHint
        if tool:
            flags |= Qt.Tool
        if top or (top is None and app.st.cfg.get("topmost", True)):
            flags |= Qt.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.app = app
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)     # el fondo puede ser transparente (el texto no)
        # las ayudas (tooltips) salen aunque la ventana no sea la activa (el widget casi nunca lo es)
        self.setAttribute(Qt.WA_AlwaysShowToolTips, True)

    def changeEvent(self, e):
        """Al activar una ventana del widget (clic en la caja, en el mapa…) vienen al frente TODAS: sin
        «Always on top», el mapa no se queda tapado detrás de otra aplicación mientras la caja se ve."""
        super().changeEvent(e)
        if e.type() == QEvent.ActivationChange:
            tb = getattr(self.app, "taskbar_activation", None)
            if tb is not None:
                tb(self, self.isActiveWindow())
            if self.isActiveWindow():
                fn = getattr(self.app, "raise_group", None)
                if fn is not None:
                    fn(self)

    def _edges(self, pos):
        r, m = self.rect(), self.EDGE
        e = Qt.Edges()
        if pos.x() <= m:
            e |= Qt.LeftEdge
        if pos.x() >= r.width() - m:
            e |= Qt.RightEdge
        if pos.y() <= m:
            e |= Qt.TopEdge
        if pos.y() >= r.height() - m:
            e |= Qt.BottomEdge
        return e

    # ---- cambiar de tamaño por los bordes, a mano (no con Windows: con ventanas transparentes sin borde su
    # cambio de tamaño parpadea). Como el mapa redondo: mientras se arrastra se ve la imagen ya hecha,
    # estirada; al parar o soltar, todo se recoloca y se pinta nítido UNA vez. Lo mueve CursorFix.poll.
    def begin_edge(self, ed, gp):
        self._ez = {"ed": ed, "p0": QPoint(gp), "g0": self.geometry(), "moved": False, "last": QPoint(gp),
                    "t": time.perf_counter(), "any": False}
        self.app._edge_win = self

    def _edge_rect(self, gp):
        z = self._ez
        g0, ed = z["g0"], z["ed"]
        dx, dy = gp.x() - z["p0"].x(), gp.y() - z["p0"].y()
        mn, mx = self.minimumSize(), self.maximumSize()
        l, t, r, b = g0.left(), g0.top(), g0.right(), g0.bottom()
        if ed & Qt.LeftEdge:
            l = r + 1 - max(mn.width(), min(mx.width(), g0.width() - dx))
        elif ed & Qt.RightEdge:
            r = l - 1 + max(mn.width(), min(mx.width(), g0.width() + dx))
        if ed & Qt.TopEdge:
            t = b + 1 - max(mn.height(), min(mx.height(), g0.height() - dy))
        elif ed & Qt.BottomEdge:
            b = t - 1 + max(mn.height(), min(mx.height(), g0.height() + dy))
        return QRect(QPoint(l, t), QPoint(r, b))

    def edge_move(self, gp):
        z = getattr(self, "_ez", None)
        if z is None:
            return
        if not z["moved"]:
            if (gp - z["p0"]).manhattanLength() < 4:       # (un clic o un doble clic no cambian el tamaño)
                return
            z["moved"] = True
        now = time.perf_counter()
        if gp != z["last"]:
            z["last"], z["t"] = QPoint(gp), now
            r = self._edge_rect(gp)
            if r != self.geometry():
                if not getattr(self, "_rz_live", False):
                    self._rz_enter()
                z["any"] = True
                self.setGeometry(r)
        elif getattr(self, "_rz_live", False) and now - z["t"] > 0.18:
            self._rz_leave()                               # el ratón paró: nítido, a su tamaño

    def end_edge(self):
        z, self._ez = getattr(self, "_ez", None), None
        if getattr(self.app, "_edge_win", None) is self:
            self.app._edge_win = None
        if getattr(self, "_rz_live", False):
            self._rz_leave()
        if z is not None and z["any"]:
            fn = getattr(self, "edge_resized", None)       # (cada ventana: lo suyo al terminar)
            if fn is not None:
                fn()

    def _rz_enter(self):
        veil = getattr(self, "_rz_veil", None)
        if veil is None:
            veil = self._rz_veil = _ResizeVeil(self)
        veil.hide()
        veil.snap = self.grab()                            # la ventana tal como está ahora
        self._rz_size0 = self.size()
        lay = self.layout()
        if lay is not None:
            lay.setEnabled(False)                          # (lo de dentro no se recoloca en cada paso)
        self._rz_live = True
        veil.setGeometry(self.rect())
        veil.show()
        veil.raise_()

    def _rz_leave(self):
        self._rz_live = False
        lay = self.layout()
        if lay is not None:
            lay.setEnabled(True)
        self._user_rz = True                               # (es el usuario quien eligió este tamaño)
        try:
            QApplication.sendEvent(self, QResizeEvent(self.size(), getattr(self, "_rz_size0", self.size())))
            if lay is not None:
                lay.activate()
        finally:
            self._user_rz = False
        veil = getattr(self, "_rz_veil", None)
        if veil is not None:
            veil.hide()
            veil.snap = None
        self.update()

    def event(self, e):
        if e.type() == QEvent.Resize and getattr(self, "_rz_live", False):
            self._rz_veil.setGeometry(self.rect())         # arrastrando: solo la imagen estirada
            return True
        return super().event(e)

    def mouseMoveEvent(self, e):
        pr = getattr(self, "_mv_press", None)
        if pr is not None and (e.buttons() & Qt.LeftButton) and \
                (e.globalPosition().toPoint() - pr).manhattanLength() > 4:
            self._mv_press = None                  # se mueve de verdad: ahora sí, mover la ventana
            self.windowHandle().startSystemMove()
            return
        self.unsetCursor()          # (el cursor de los bordes lo pone CursorFix: no queda «pegado» al salir)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        ed = self._edges(e.position().toPoint())
        if ed:
            self.begin_edge(ed, e.globalPosition().toPoint())
        else:                                       # (mover, solo cuando el ratón se mueva: un clic o un
            self._mv_press = e.globalPosition().toPoint()   #  doble clic no arrastran la ventana con él)

    def mouseReleaseEvent(self, e):
        self._mv_press = None
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        self._mv_press = None
        super().mouseDoubleClickEvent(e)

    def contextMenuEvent(self, e):
        self.app.show_menu(e.globalPos())

    def keyPressEvent(self, e):
        """← → en cualquier ventana del widget (caja o mapa): 1 h adelante / atrás (Shift: 1 día);
        Inicio o Esc: volver a «ahora». Todo (caja, mapa) sigue esa hora."""
        fn = getattr(self.app, "time_key", None)
        if fn is not None and fn(e):
            e.accept()
            return
        super().keyPressEvent(e)

    def leaveEvent(self, e):
        self.unsetCursor()


class CursorFix(QObject):
    """Bordes y separadores con prioridad sobre todo lo demás.

    · Cerca del borde de una ventana (caja o sección suelta) el cursor es ↔ / ↕ / diagonal y al pulsar
      se CAMBIA EL TAMAÑO (aunque debajo haya una sección o un gráfico).
    · En la franja entre dos secciones de la caja el cursor es ↕ (↔ en horizontal) y al pulsar se
      cambia el alto de la sección.
    · En cualquier otro sitio, puntero normal: ahí se mueve la caja o se arrastra la sección."""
    SHAPES = {Qt.LeftEdge: Qt.SizeHorCursor, Qt.RightEdge: Qt.SizeHorCursor,
              Qt.TopEdge: Qt.SizeVerCursor, Qt.BottomEdge: Qt.SizeVerCursor}

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.shape = None                                # cursor forzado ahora (o None)
        self.t = QTimer(self, interval=30, timeout=self.poll)
        self.t.start()

    def _zone(self, gp):
        """('edge', ventana, bordes) · ('gap', dock, sección) · None, para un punto de pantalla."""
        w = QApplication.widgetAt(gp)
        win = w.window() if w is not None else None
        if not isinstance(win, Frameless) or not win.isVisible():
            return None
        rim = getattr(win, "rim_edges", None)              # ventana redonda: el filo del círculo
        if rim is not None:
            ed = rim(QPointF(win.mapFromGlobal(gp)))
            if ed:
                return ("rim", win, ed)
        ed = win._edges(win.mapFromGlobal(gp))
        if ed:
            return ("edge", win, ed)
        if win is self.app.win:
            dock = win.dock
            dp = dock.mapFromGlobal(gp)
            if dock.rect().contains(dp):
                kind = dock._gap_at(dp)
                if kind:
                    return ("gap", dock, kind)
        if win is getattr(self.app, "strip", None):     # la tira: manita, para que se vea que es pulsable
            return ("strip", win, None)
        q = w                                            # algo pulsable (icono, texto con manita): manita
        while q is not None and q is not win:            # forzada, también si la ventana no está activa
            if q.testAttribute(Qt.WA_SetCursor):
                if q.cursor().shape() == Qt.PointingHandCursor and q.isEnabled():
                    return ("hand", q, None)
                break
            q = q.parentWidget()
        return None

    def _shape_for(self, z):
        if z is None:
            return None
        if z[0] in ("strip", "hand"):
            return Qt.PointingHandCursor
        if z[0] == "gap":
            return Qt.SizeHorCursor if self.app.horizontal() else Qt.SizeVerCursor
        ed = z[2]
        if ed in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge):
            return Qt.SizeFDiagCursor
        if ed in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge):
            return Qt.SizeBDiagCursor
        return self.SHAPES.get(ed)

    def _set(self, shape):
        if shape == self.shape:
            return
        if self.shape is not None:
            QApplication.restoreOverrideCursor()
        if shape is not None:
            QApplication.setOverrideCursor(QCursor(shape))
        self.shape = shape

    def poll(self):
        ew = getattr(self.app, "_edge_win", None)
        if ew is not None:                                                  # cambiando el tamaño por un borde
            if self.t.interval() != 12:
                self.t.setInterval(12)
            try:
                if left_button_down():
                    ew.edge_move(QCursor.pos())
                else:
                    ew.end_edge()
            except RuntimeError:                                            # (la ventana ya no existe)
                self.app._edge_win = None
            return
        if self.t.interval() != 30:
            self.t.setInterval(30)
        mw = getattr(self.app, "map_win", None)
        if mw is not None and getattr(mw, "_rim", None) is not None:       # cambiando el tamaño del círculo
            if left_button_down():
                mw.rim_move(QPointF(QCursor.pos()))
            else:
                mw.end_rim()
            return
        dock = getattr(self.app, "win", None) and self.app.win.dock
        if dock is not None and getattr(dock, "_split", None) is not None:      # cambiando un alto
            if left_button_down():
                dock._split_move(QCursor.pos())
            else:
                dock.end_split()
            return
        if left_button_down() or QApplication.activePopupWidget() is not None:
            return                                       # (durante un arrastre no se toca nada)
        self._set(self._shape_for(self._zone(QCursor.pos())))

    def eventFilter(self, obj, ev):
        et = ev.type()
        if et in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and isinstance(obj, QWidget):
            try:
                if ev.button() != Qt.LeftButton:
                    return False
                gp = ev.globalPosition().toPoint()
            except AttributeError:
                return False
            z = self._zone(gp)
            if z is None or z[0] in ("strip", "hand"):  # solo cambian el cursor: el clic es de quien está debajo
                return False
            if z[0] == "rim":                           # filo del círculo: tamaño (centro quieto)
                if et == QEvent.MouseButtonPress:
                    z[1].start_rim(QPointF(gp))
                else:                                   # doble clic en el filo: como en el resto del bisel
                    z[1]._rim = None                    #  (pantalla completa ↔ el tamaño de antes)
                    z[1].toggle_full()
                return True
            if z[0] == "edge":
                if et == QEvent.MouseButtonPress:
                    z[1].begin_edge(z[2], gp)
                return True                              # el borde manda: nada debajo recibe el clic
            if et == QEvent.MouseButtonDblClick:          # doble clic en el separador: alturas iguales
                z[1].reset_sizes()
            else:
                z[1].begin_split(z[2], gp)
            return True
        if et == QEvent.Enter and isinstance(obj, QWidget):
            w = obj.window()
            if isinstance(w, Frameless) and obj is not w and w.testAttribute(Qt.WA_SetCursor):
                w.unsetCursor()
        return False


class FloatWindow(Frameless):
    """Ventana de una sección suelta (la sección es la misma: no se reconstruye)."""
    def __init__(self, app, kind):
        super().__init__(app, tool=True)
        self.kind = kind
        self.setWindowTitle(TITLES[kind].title())
        self.glass()
        self.setMinimumSize(260, 160)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(4, 4, 4, 4)

    def glass(self):
        self.update()

    def moveEvent(self, e):
        super().moveEvent(e)
        self.app.remember_float(self.kind)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.app.remember_float(self.kind)


# =============================================================== encabezado ===
class HeaderButton(QWidget):
    """Botón del encabezado dibujado a mano: todos del mismo alto, centrados y con el mismo trazo."""
    def __init__(self, key, tip, app):
        super().__init__()
        self.key, self.app, self.hot = key, app, False
        self.color, self.frame = COL["dim"], False
        self.setToolTip(tip)
        self.setCursor(Qt.PointingHandCursor)

    def set_size(self, s):
        w = round(s * 1.35) if self.key == "gps" else s
        self.setFixedSize(w, s)

    def set_color(self, color, frame=False):
        if (color, frame) != (self.color, self.frame):
            self.color, self.frame = color, frame
            self.update()

    def enterEvent(self, e):
        self.hot = True
        self.update()

    def leaveEvent(self, e):
        self.hot = False
        self.update()

    def mousePressEvent(self, e):
        self.app.header_button(self.key, e)

    def wheelEvent(self, e):
        """Rueda sobre el calendario: más o menos días a la vista (1 · 2 · 3 · 7)."""
        if self.key != "days":
            return e.ignore()
        d = e.angleDelta().y()
        if not d:
            return
        rs = list(CHART_RANGES)
        i = rs.index(core.CHART_NEXT_H) if core.CHART_NEXT_H in rs else 0
        i = min(max(i + (1 if d > 0 else -1), 0), len(rs) - 1)
        if rs[i] != core.CHART_NEXT_H:
            self.app.set_days(rs[i])
        e.accept()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        s = H
        if self.hot:
            p.setPen(Qt.NoPen)
            p.setBrush(qc(COL["err"] if self.key == "close" else COL["fg"], 0.22 if self.key == "close" else 0.10))
            p.drawRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), s * 0.22, s * 0.22)
        col = COL["fg"] if self.hot and self.key not in ("gps", "pin") else self.color
        pen = QPen(qc(col), max(1.4, s * 0.075))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        cx, cy, r = W / 2, H / 2, s * 0.26           # «r»: medio tamaño común del dibujo
        k = self.key
        if k.startswith("sec_"):                           # icono de la sección: color = encendida
            kind = k[4:]
            on = getattr(self, "sec_on", True)
            col = COL[kind] if on else mix(COL["dim"], COL["bg"], 0.35)
            if on and not self.hot:                        # halo suave detrás: «está encendida»
                p.setPen(Qt.NoPen)
                p.setBrush(qc(COL[kind], 0.13))
                p.drawRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), s * 0.22, s * 0.22)
            sz = s * 0.72
            paint_icon(p, kind, col, (W - sz) / 2, (H - sz) / 2, sz)
            return
        if k in ("gps", "windy"):
            f = font(s * (0.40 if k == "gps" else 0.56), True)
            p.setFont(f)
            if k == "gps" and self.frame:
                p.drawRoundedRect(QRectF(W * 0.08, H * 0.2, W * 0.84, H * 0.6), s * 0.1, s * 0.1)
            p.drawText(QRectF(0, 0, W, H), Qt.AlignCenter, "GPS" if k == "gps" else "W")
        elif k == "link":                                  # eslabones: juntos = enlazadas, separados = no
            on = getattr(self, "linked", True)
            p.save()
            p.translate(cx, cy)
            p.rotate(-45)
            lw, lh = r * 1.35, r * 0.76
            c = lw * 0.30 if on else lw * 0.5 + r * 0.22     # centro de cada eslabón (solapados o no)
            for sgn in (-1, 1):
                p.drawRoundedRect(QRectF(sgn * c - lw / 2, -lh / 2, lw, lh), lh / 2, lh / 2)
            if not on:                                     # rayitas en el hueco: cadena rota
                for yy in (-1, 1):
                    p.drawLine(QPointF(0, yy * lh * 0.62), QPointF(0, yy * lh * 0.95))
            p.restore()
        elif k == "days":                                  # calendario con los días a la vista dentro
            n = str(getattr(self, "ndays", 1))
            bw, bh = r * 1.80, r * 1.62
            box = QRectF(cx - bw / 2, cy - bh / 2 + r * 0.14, bw, bh)
            p.drawRoundedRect(box, r * 0.28, r * 0.28)
            p.drawLine(QPointF(box.left(), box.top() + bh * 0.30), QPointF(box.right(), box.top() + bh * 0.30))
            for fx in (0.30, 0.70):                         # anillas
                x = box.left() + bw * fx
                p.drawLine(QPointF(x, box.top() - r * 0.20), QPointF(x, box.top() + r * 0.16))
            p.setFont(font(bh * 0.70, True))
            p.setPen(qc(COL["fg"]))
            p.drawText(QRectF(box.left(), box.top() + bh * 0.30, bw, bh * 0.70), Qt.AlignCenter, n)
        elif k == "zoomreset":                             # lupa con «−»: volver a todo el intervalo
            on = getattr(self, "zoomed", False)
            if not on and not self.hot:
                pen.setColor(qc(mix(COL["dim"], COL["bg"], 0.35)))
                p.setPen(pen)
            rr = r * 0.72
            c0 = QPointF(cx - r * 0.18, cy - r * 0.18)
            p.drawEllipse(c0, rr, rr)
            p.drawLine(QPointF(c0.x() + rr * 0.72, c0.y() + rr * 0.72), QPointF(cx + r * 0.95, cy + r * 0.95))
            p.drawLine(QPointF(c0.x() - rr * 0.48, c0.y()), QPointF(c0.x() + rr * 0.48, c0.y()))
        elif k == "now":                                   # reloj: «ahora»
            rr = r * 0.95
            p.drawEllipse(QPointF(cx, cy), rr, rr)
            p.drawLine(QPointF(cx, cy), QPointF(cx, cy - rr * 0.6))
            p.drawLine(QPointF(cx, cy), QPointF(cx + rr * 0.45, cy + rr * 0.25))
        elif k == "autohide":                              # chincheta: clavada = siempre visible
            pinned = getattr(self, "pinned", False)
            p.save()
            p.translate(cx, cy)
            if not pinned:
                p.rotate(40)                               # suelta e inclinada = se oculta sola
            hw = r * 0.62
            path = QPainterPath()                          # cabeza
            path.moveTo(-hw * 0.62, -r * 0.92)
            path.lineTo(hw * 0.62, -r * 0.92)
            path.lineTo(hw * 0.5, -r * 0.2)
            path.lineTo(hw, r * 0.15)
            path.lineTo(-hw, r * 0.15)
            path.lineTo(-hw * 0.5, -r * 0.2)
            path.closeSubpath()
            p.drawPath(path)
            p.drawLine(QPointF(0, r * 0.15), QPointF(0, r * 0.92))   # aguja
            p.restore()
        elif k == "map":                                   # mapa de fuerzas
            if getattr(self, "map_on", False):
                p.setPen(Qt.NoPen)
                p.setBrush(qc(col, 0.16))
                p.drawRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), s * 0.22, s * 0.22)
            sz = s * 0.70
            paint_icon(p, "map", col, (W - sz) / 2, (H - sz) / 2, sz)
        elif k == "quad":                                  # 4 cuadros: una sección en cada cuarto de pantalla
            bw = r * 1.80
            g_ = bw * 0.16
            c_ = (bw - g_) / 2
            for ix in (0, 1):
                for iy in (0, 1):
                    q = QRectF(cx - bw / 2 + ix * (c_ + g_), cy - bw / 2 + iy * (c_ + g_), c_, c_)
                    if getattr(self, "quad_on", False):
                        p.setBrush(qc(col, 0.35))
                    p.drawRoundedRect(q, s * 0.03, s * 0.03)
            p.setBrush(Qt.NoBrush)
        elif k == "sizes":                                 # caja con 3 secciones iguales
            bw, bh = r * 1.55, r * 1.80
            box = QRectF(cx - bw / 2, cy - bh / 2, bw, bh)
            p.drawRoundedRect(box, s * 0.04, s * 0.04)
            for f in (1 / 3, 2 / 3):
                y = box.top() + bh * f
                p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        elif k == "compact":
            p.drawRoundedRect(QRectF(cx - r * 0.9, cy - r * 0.58, 1.8 * r, 1.16 * r), s * 0.04, s * 0.04)
        elif k == "pin":
            p.drawEllipse(QPointF(cx, cy), r * 0.62, r * 0.62)
            for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
                p.drawLine(QPointF(cx + dx * r * 0.42, cy + dy * r * 0.42), QPointF(cx + dx * r * 0.90, cy + dy * r * 0.90))
            p.setPen(Qt.NoPen)
            p.setBrush(qc(col))
            p.drawEllipse(QPointF(cx, cy), s * 0.05, s * 0.05)
        elif k == "refresh":
            rr = r * 0.86
            cy += s * 0.02                                  # (la punta de la flecha sube: se compensa)
            p.drawArc(QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr), 70 * 16, 290 * 16)
            ang = math.radians(70)
            tx, ty = cx + rr * math.cos(ang), cy - rr * math.sin(ang)
            p.setPen(Qt.NoPen)
            p.setBrush(qc(col))
            a = s * 0.13
            p.drawPolygon(QPolygonF([QPointF(tx + a * 0.9, ty), QPointF(tx - a * 0.5, ty - a * 0.85),
                                     QPointF(tx - a * 0.5, ty + a * 0.85)]))
        elif k == "min":
            p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
        elif k == "close":
            q = r * 0.8
            p.drawLine(QPointF(cx - q, cy - q), QPointF(cx + q, cy + q))
            p.drawLine(QPointF(cx - q, cy + q), QPointF(cx + q, cy - q))


class Header(QFrame):
    """Barra de arriba: punto, coordenadas, botones. Se oculta sola y baja al acercar el ratón."""
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setObjectName("header")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMouseTracking(True)
        outer = QVBoxLayout(self)                # arriba: punto y ventana · abajo: barra de iconos rápidos
        outer.setContentsMargins(10, 6, 8, 6)
        outer.setSpacing(4)
        lay = QHBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        outer.addLayout(lay)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.name = QLabel("Selected point")
        self.sub = QLabel("")
        self.grid = QLabel("")
        self.gpsl = QLabel("")                  # estado del GPS: arriba, a la derecha del nombre
        self.gpsl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.gpsl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)   # se recorta (…) si no cabe
        self._gps_full = ""
        self.gpsl.resizeEvent = lambda e: (QLabel.resizeEvent(self.gpsl, e), self._elide_gps())
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(12)
        self.udpl = QLabel("● sending data")    # salida UDP en marcha: discreto, en verde
        self.udpl.hide()
        top.addWidget(self.name, 0)
        top.addWidget(self.udpl, 0)
        top.addWidget(self.gpsl, 1)
        col.addLayout(top)
        for w in (self.sub, self.grid):
            col.addWidget(w)
        self.gpsl.hide()
        lay.addLayout(col, 1)
        bar = QHBoxLayout()                     # arriba a la derecha: minimizar y cerrar
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(2)
        self.bar = bar
        tools = QHBoxLayout()                   # barra de iconos rápidos, debajo del texto
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(4)
        self.tools = tools
        self.buttons = {}
        for key, tip in (("pin", "<b>Location</b> — choose the point on the map"),
                         ("gps", "<b>GPS</b> — follow the vessel<br><span style='color:#8aa'>Right-click: GPS input settings</span>"),
                         ("refresh", "<b>Refresh</b> — download new data now"),
                         ("windy", "<b>Windy</b> — open this point in Windy"),
                         ("link", ""),
                         ("compact", "<b>Compact mode</b> — strip with the 4 values"),
                         ("quad", ""),
                         ("map", ""),
                         ("sizes", "<b>Reset window sizes</b> — every section the same size again"),
                         ("autohide", ""),
                         ("now", "<b>Now</b> — back to the current moment<br>"
                                 "<span style='color:#8aa'>Today, without zoom, in every section</span>"),
                         ("zoomreset", "<b>Reset zoom</b> — whole span again, in every section"),
                         ("days", "<b>Days on screen</b> — 1, 2, 3 or 7<br>"
                                  "<span style='color:#8aa'>Click to choose · mouse wheel to change</span>"),
                         ("min", "<b>Minimize</b>"),
                         ("close", "<b>Close</b> the widget")):
            b = HeaderButton(key, f"<p style='white-space:pre'>{tip}</p>", app)
            self.buttons[key] = b
            if key in ("min", "close"):
                bar.addWidget(b, 0, Qt.AlignVCenter)
            else:
                tools.addWidget(b, 0, Qt.AlignVCenter)     # todos a la misma distancia
        tools.addStretch(1)
        for kind in SECTION_ORDER:                # a la derecha: encender / apagar cada sección
            key = "sec_" + kind
            b = HeaderButton(key, "", app)
            self.buttons[key] = b
            tools.addWidget(b, 0, Qt.AlignVCenter)
        lay.addLayout(bar)
        lay.setAlignment(bar, Qt.AlignTop)
        self.sep = QFrame()                     # línea fina entre el texto y la barra de iconos
        self.sep.setFixedHeight(1)
        outer.addWidget(self.sep)
        outer.addLayout(tools)
        self.restyle()

    def restyle(self):
        k = self.app.st.k
        # con «Auto-hide» el encabezado sale ENCIMA de las secciones: ahí casi no puede transparentar
        over_ = self.app.st.cfg.get("autohide", True)
        hb = bga(COL['bg'], 1, max(GLASS["a"], 0.93)) if over_ else bga(COL['bg'])
        if glass_theme():                               # cristal: el encabezado también
            hb = "rgba(255,255,255,0.55)" if over_ else "transparent"
        self.setStyleSheet(f"#header {{ background: {hb}; border-bottom: 1px solid {COL['line']}; }}"
                           f"QLabel {{ background: transparent; color: {COL['fg']}; }}")
        set_glow(self, mix(COL["fg"], COL["wave"], 0.5))
        k = max(k, 1.0)                         # el encabezado nunca se achica por debajo del tamaño normal
        self.name.setFont(font(16 * k, True))
        self.sub.setFont(font(13 * k))
        self.grid.setFont(font(12 * k))
        self.grid.setStyleSheet(f"color: {COL['dim']};")
        self.gpsl.setFont(font(12 * k))
        self.udpl.setFont(font(12 * k))
        size = max(22, round(QFontMetricsF(self.name.font()).height() * 1.25))   # alto de la 1.ª línea
        tsize = max(26, round(size * 1.22))     # los de la barra de abajo, más grandes
        self._tsize = tsize
        for key, b in self.buttons.items():
            b.set_size(size if key in ("min", "close") else tsize)
            if not key.startswith("sec_"):
                b.set_color(COL["err"] if key == "pin" else COL["dim"])
        self.sep.setStyleSheet(f"background: {mix(COL['line'], COL['bg'], 0.3)};")
        self.tools.setSpacing(max(1, round(1.2 * k)))
        # la fila queda centrada con el nombre del punto
        self.bar.setContentsMargins(0, round((QFontMetricsF(self.name.font()).height() - size) / 2), 0, 0)
        self.paint_gps()
        self.paint_link()
        self.paint_quad()
        self.paint_map()
        self.paint_autohide()
        self.paint_sections()
        self.paint_days()
        self.fit_tools()

    def paint_days(self):
        """1 2 3 7 iluminado según los días a la vista; la lupa, viva solo si hay algún zoom."""
        b = self.buttons.get("days")
        if b is not None:
            n = max(1, round(core.CHART_NEXT_H / 24))
            if getattr(b, "ndays", None) != n:
                b.ndays = n
                b.update()
        b = self.buttons.get("zoomreset")
        if b is not None:
            z = any(v.zoom for v in self.app.st.views.values())
            if getattr(b, "zoomed", None) != z:
                b.zoomed = z
                b.update()

    def fit_tools(self):
        """Barra de iconos: si la caja es estrecha, los iconos se hacen más pequeños (nunca se montan)."""
        full = getattr(self, "_tsize", 28)
        btns = [b for key, b in self.buttons.items() if key not in ("min", "close")]
        if not btns:
            return
        m = self.layout().contentsMargins()
        avail = self.width() - m.left() - m.right()
        sp = self.tools.spacing()
        units = sum(1.35 if b.key == "gps" else 1.0 for b in btns)
        gaps = sp * (len(btns) - 1) + 6                       # + un mínimo para el hueco del centro
        t = int(max(16, min(full, (avail - gaps) / units)))
        if btns[0].height() != t:
            for b in btns:
                b.set_size(t)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit_tools()

    def paint_sections(self):
        for kind in SECTION_ORDER:
            b = self.buttons["sec_" + kind]
            on = self.app.enabled(kind)
            b.sec_on = on
            b.setToolTip(f"<p style='white-space:pre'><b>{TITLES[kind].title()}</b> — "
                         + ("shown<br><span style='color:#8aa'>Click to hide it</span>" if on else
                            "hidden<br><span style='color:#8aa'>Click to show it</span>") + "</p>")
            b.update()

    def paint_quad(self):
        on = bool(self.app.st.cfg.get("quad"))
        b = self.buttons["quad"]
        b.quad_on = on
        b.set_color(mix(COL["dim"], COL["fg"], 0.55) if on else COL["dim"])
        b.setToolTip("<p style='white-space:pre'>" + (
            "<b>Back to the box</b> — all sections in the box, docked on the right" if on else
            "<b>Four quarters</b> — one section in each quarter of the screen<br>"
            "<span style='color:#8aa'>Click again to bring them back to the box</span>") + "</p>")
        b.update()
        z = self.buttons["sizes"]                          # sin uso mientras están en los cuartos
        z.setEnabled(not on)
        z.set_color(mix(COL["dim"], COL["bg"], 0.6) if on else COL["dim"])
        z.setToolTip("<p style='white-space:pre'>" + (
            "<b>Reset window sizes</b> — not available in four quarters<br>"
            "<span style='color:#8aa'>Go back to the box first (icon on the left)</span>" if on else
            "<b>Reset window sizes</b> — every section the same size again") + "</p>")
        z.update()

    def paint_map(self):
        on = bool(self.app.st.cfg.get("map_on"))
        b = self.buttons["map"]
        b.map_on = on
        b.set_color(mix(COL["dim"], COL["fg"], 0.55) if on else COL["dim"])
        b.setToolTip("<p style='white-space:pre'><b>Metocean map</b> — wind, current and waves together, "
                     "at the cursor time<br><span style='color:#8aa'>" +
                     ("Click to close it" if on else "Arrows point where each force pushes") + "</span></p>")
        b.update()

    def paint_autohide(self):
        on = bool(self.app.st.cfg.get("autohide", True))
        b = self.buttons["autohide"]
        b.pinned = not on
        b.set_color(mix(COL["dim"], COL["fg"], 0.55) if not on else COL["dim"])
        b.setToolTip("<p style='white-space:pre'>" + (
            "<b>Header hides by itself</b> — it comes down when the mouse gets close<br>"
            "<span style='color:#8aa'>Click to keep it always visible</span>" if on else
            "<b>Header always visible</b> (pinned)<br>"
            "<span style='color:#8aa'>Click to let it hide by itself</span>") + "</p>")
        b.update()

    def paint_link(self):
        on = self.app.st.linked
        b = self.buttons["link"]
        b.linked = on
        b.set_color(mix(COL["dim"], COL["fg"], 0.55) if on else COL["dim"])
        b.setToolTip("<p style='white-space:pre'>" + (
            "<b>Sections linked</b> — day, zoom and cursor move together<br>"
            "<span style='color:#8aa'>Click to unlink: each section on its own</span>" if on else
            "<b>Sections unlinked</b> — each section has its own day and zoom<br>"
            "<span style='color:#8aa'>Click to link them again</span>") + "</p>")
        b.update()

    def paint_udp(self, outs, err=False, logging=False):
        """«● sending data» junto al nombre mientras haya alguna salida UDP en marcha (rojo si falla)."""
        self.udpl.setVisible(bool(outs))
        if not outs:
            return
        txt = "● UDP error" if err else ("● sending data" + (" · saving" if logging else ""))
        if self.udpl.text() != txt:
            self.udpl.setText(txt)
        self.udpl.setStyleSheet(f"color: {COL['err'] if err else COL['ok']};")
        tip = "<br>".join(f"{html.escape(o.get('name') or '')} → {html.escape(str(o.get('host')))} : {o.get('port')}"
                          + (" · saved to file" if o.get("log") else "") for o in outs)
        self.udpl.setToolTip(f"<p style='white-space:pre'><b>Sending data by UDP every second</b><br>{tip}<br>"
                             "<span style='color:#8aa'>Menu ▸ Send data by UDP… to change or stop</span></p>")

    def paint_gps(self):
        c = self.app.st.cfg
        on = bool(c.get("gps_on") and c.get("gps_follow"))
        live = on and self.app.gps and time.time() - self.app.gps["t"] < 10
        col = COL["ok"] if live else (COL["cur"] if on else COL["dim"])
        self.buttons["gps"].set_color(col, frame=on)
        txt, gc = self.app.gps_line()
        if txt:
            if self._gps_full != txt:
                self._gps_full = txt
                self.gpsl.setToolTip(txt)
                self._elide_gps()
            self.gpsl.setStyleSheet(f"color: {gc};")
        self.gpsl.setVisible(bool(txt))

    def _elide_gps(self):
        w = self.gpsl.width()
        if self._gps_full:
            t = self.gpsl.fontMetrics().elidedText(self._gps_full, Qt.ElideRight, w) if w > 20 else self._gps_full
            if self.gpsl.text() != t:
                self.gpsl.setText(t)

    # --- el borde de arriba (y las esquinas) del encabezado también cambian el tamaño de la caja
    def _win_edges(self, pos):
        w = self.window()
        return w._edges(self.mapTo(w, pos)) if isinstance(w, Frameless) else Qt.Edges()

    def mouseMoveEvent(self, e):
        if getattr(self, "_mv", None) is not None and (e.buttons() & Qt.LeftButton):
            self.app.drag_box(self._mv, e.globalPosition().toPoint())
            return
        # (el cursor de los bordes lo pone CursorFix, solo en la franja fina)

    def leaveEvent(self, e):
        self.unsetCursor()

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        ed = self._win_edges(e.position().toPoint())
        if ed:
            self.window().begin_edge(ed, e.globalPosition().toPoint())
        else:                                   # mover a mano: imán en los bordes y cambio de disposición
            self._mv = {"p0": e.globalPosition().toPoint(), "w0": self.app.win.pos(), "on": False, "zone": None}

    def mouseReleaseEvent(self, e):
        mv, self._mv = getattr(self, "_mv", None), None
        if mv is not None and mv["on"]:
            self.app.drop_box(mv)

    def mouseDoubleClickEvent(self, e):
        """Doble clic en el encabezado: vertical, pegada a la derecha y de arriba abajo."""
        self._mv = None
        if e.button() == Qt.LeftButton:
            self.app.dock_right()


class SnapHint(QWidget):
    """Rectángulo translúcido que muestra dónde quedará la caja al soltarla en un borde."""
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        p.setPen(QPen(qc(COL["wave"], 0.9), 2))
        p.setBrush(qc(COL["wave"], 0.14))
        p.drawRoundedRect(r, 8, 8)


# ============================================================ ventana caja ===
class BoxWindow(Frameless):
    """La caja: ventana sin bordes con las secciones; se mueve y redimensiona desde cualquier borde."""
    def __init__(self, app):
        super().__init__(app)
        self.setWindowTitle(APP_NAME)
        self.glass()
        self.setMinimumSize(300, 360)
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(2)
        self.header = Header(app)
        self.header.setParent(self)              # superpuesto (no ocupa sitio en el diseño)
        self.header.hide()
        self.dock = DockArea(app)
        v.addWidget(self.dock, 1)
        self.status = QLabel("")
        self.status.setStyleSheet(f"color: {COL['dim']}; background: transparent;")
        v.addWidget(self.status)
        self._hdr_anim = None
        self._hdr_on = False
        self._hover_timer = QTimer(self, interval=110, timeout=self._watch_header)
        self._hover_timer.start()

    def glass(self):
        self.update()

    # --- escala de letra según el ancho de la caja
    def resizeEvent(self, e):
        super().resizeEvent(e)
        now_ = time.perf_counter()
        if now_ - getattr(self, "_rs_at", 0.0) >= 0.15:    # (arrastrando: como mucho ~7 veces por segundo…)
            self._rs_at = now_
            self.app.rescale()
        t = getattr(self, "_rs_t", None)
        if t is None:
            t = self._rs_t = QTimer(self, singleShot=True, interval=150, timeout=self._rescale_done)
        t.start()                                           # (…y al parar, la definitiva)
        self._place_header()
        self.app.remember_geometry()

    def _rescale_done(self):
        self._rs_at = time.perf_counter()
        self.app.rescale()
        self._place_header()

    def hdr_h(self):
        """Alto real del encabezado con la letra y las líneas que tenga ahora (se recalcula al momento)."""
        lay = self.header.layout()
        lay.invalidate()
        lay.activate()
        w = max(1, self.width())
        h = lay.totalHeightForWidth(w) if lay.hasHeightForWidth() else lay.totalSizeHint().height()
        return max(h, lay.totalMinimumSize().height())

    def _place_header(self):
        h = self.hdr_h()
        y = 0 if self._hdr_on else -h
        if self._hdr_anim is None or self._hdr_anim.state() != QPropertyAnimation.Running:
            self.header.setGeometry(0, y, self.width(), h)

    def header_space(self):
        """Sin «Auto-hide header» el encabezado ocupa su propio sitio: las secciones empiezan debajo."""
        lay = self.layout()
        if self._hdr_on and (self._hdr_anim is None or self._hdr_anim.state() != QPropertyAnimation.Running):
            hh = self.hdr_h()
            if self.header.height() != hh or self.header.width() != self.width():
                self.header.setGeometry(0, 0, self.width(), hh)
        top = 4 if self.app.st.cfg.get("autohide", True) else self.hdr_h() + 3
        if lay.contentsMargins().top() != top:
            lay.setContentsMargins(4, top, 4, 4)

    # --- encabezado que aparece al acercar el ratón arriba
    def _watch_header(self):
        if not self.isVisible():
            return
        self.header_space()
        pos = self.mapFromGlobal(QCursor.pos())
        inside = self.rect().contains(pos)
        h = self.hdr_h()
        want = inside and pos.y() < (h + 12 if self._hdr_on else 22)
        if not self.app.st.cfg.get("autohide", True):
            want = True
        if want != self._hdr_on:
            self._hdr_on = want
            self.header.show()
            self.header.raise_()
            if self._hdr_anim:
                self._hdr_anim.stop()
            a = QPropertyAnimation(self.header, b"geometry", self)
            a.setDuration(160)
            a.setEasingCurve(QEasingCurve.OutCubic)
            a.setStartValue(self.header.geometry())
            a.setEndValue(QRect(0, 0 if want else -h, self.width(), h))
            a.start()
            self._hdr_anim = a

    def begin_move(self, e):
        self.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, e):
        self.app.place_right(self, animate=True)

    def moveEvent(self, e):
        super().moveEvent(e)
        self.app.remember_geometry()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange:
            self.app.on_box_state()

    def closeEvent(self, e):
        self.app.quit()

# ====================================================================== ui_dialogs.py ===
class _GpsQueue:
    """El lector NMEA del núcleo entrega posiciones con .put(): aquí van a la interfaz por una señal."""
    def __init__(self, bus):
        self.bus = bus

    def put(self, item):
        if item and item[0] == "gps":
            self.bus.gps.emit(item[1])


def _check_png(color=None):
    """Marca ✓ blanca para las casillas (los estilos de Qt necesitan una imagen): se dibuja una vez."""
    import tempfile
    color = color or "#06121d"
    path = os.path.join(tempfile.gettempdir(), f"widget_marino_check_{color[1:]}.png")
    if not os.path.exists(path):
        pm = QPixmap(28, 28)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(color), 4.2)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawPolyline([QPointF(6.5, 14.5), QPointF(11.5, 19.5), QPointF(21.5, 8.5)])
        p.end()
        pm.save(path)
    return path.replace("\\", "/")


def _arrow_png(color):
    """Flecha ▾ de las listas desplegables, del color de la paleta (se dibuja una vez por color)."""
    import tempfile
    path = os.path.join(tempfile.gettempdir(), f"widget_marino_arrow_{color[1:]}.png")
    if not os.path.exists(path):
        pm = QPixmap(20, 12)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(1, 1), QPointF(19, 1), QPointF(10, 11)]))
        p.end()
        pm.save(path)
    return path.replace("\\", "/")


def dialog_css():
    F, LN, PN = COL["fg"], COL["line"], COL["panel2"]
    try:
        chk = _check_png(COL["ink"])
    except Exception:                                    # noqa: BLE001  (sin imagen: casilla rellena)
        chk = ""
    img = f" image: url({chk});" if chk else ""
    try:
        arrow = f" image: url({_arrow_png(COL['dim'])});"
    except Exception:                                    # noqa: BLE001
        arrow = ""
    return (f"QDialog {{ background: {COL['bg']}; }}"
            f"QListWidget {{ background: {PN}; color: {F}; border: 1px solid {LN}; border-radius: 4px;"
            f" outline: none; font-family: '{FONTS['ui']}'; font-size: 13px; padding: 2px; }}"
            f"QListWidget::item {{ padding: 4px 4px; border-radius: 3px; }}"
            f"QListWidget::item:hover {{ background: {COL['hover']}; }}"
            f"QListWidget::item:selected {{ background: {COL['sel']}; color: {F}; }}"
            f"QListWidget::indicator, QCheckBox::indicator {{ width: 14px; height: 14px; border-radius: 3px;"
            f" border: 1px solid {COL['border']}; background: {COL['bg']}; }}"
            f"QListWidget::indicator:hover, QCheckBox::indicator:hover {{ border-color: {COL['wave']}; }}"
            f"QListWidget::indicator:checked, QCheckBox::indicator:checked {{ background: {COL['wave']};"
            f" border-color: {COL['wave']};{img} }}"
            f"QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}"
            f"QScrollBar::handle:vertical {{ background: {COL['scroll']}; border-radius: 3px; min-height: 24px; }}"
            f"QScrollBar::handle:vertical:hover {{ background: {COL['border']}; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}"
            f"QLabel {{ color: {F}; background: transparent; font-family: '{FONTS['ui']}'; font-size: 13px; }}"
            f"QLabel#title {{ font-size: 17px; font-weight: bold; }}"
            f"QLabel#hint {{ color: {COL['dim']}; font-size: 12px; }}"
            f"QLabel#bold {{ font-weight: bold; }}"
            f"QLineEdit, QPlainTextEdit, QComboBox {{ background: {PN}; color: {F}; border: 1px solid {LN};"
            f" border-radius: 3px; padding: 3px 5px; selection-background-color: {COL['wave']};"
            f" font-family: '{FONTS['ui']}'; font-size: 13px; }}"
            f"QPlainTextEdit {{ font-family: Consolas, 'DejaVu Sans Mono', monospace; }}"
            f"QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: {COL['wave']}; }}"
            f"QComboBox::drop-down {{ border: none; width: 20px; }}"
            f"QComboBox::down-arrow {{{arrow} width: 10px; height: 6px; }}"
            f"QComboBox QAbstractItemView {{ background: {PN}; color: {F}; selection-background-color: {COL['sel']}; }}"
            f"QCheckBox, QRadioButton {{ color: {F}; font-family: '{FONTS['ui']}'; font-size: 13px; spacing: 6px; }}"
            f"QRadioButton::indicator {{ width: 11px; height: 11px; border-radius: 7px; border: 2px solid {LN};"
            f" background: {PN}; }}"
            f"QRadioButton::indicator:hover {{ border-color: {COL['wave']}; }}"
            f"QRadioButton::indicator:checked {{ background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5,"
            f" fy:0.5, stop:0 {COL['wave']}, stop:0.55 {COL['wave']}, stop:0.65 {PN}, stop:1 {PN});"
            f" border-color: {COL['wave']}; }}"
            f"QPushButton {{ background: {LN}; color: {F}; border: none; border-radius: 4px; padding: 5px 14px;"
            f" font-family: '{FONTS['ui']}'; font-size: 13px; }}"
            f"QPushButton:hover {{ background: {COL['sel']}; }}"
            f"QPushButton#main {{ background: {COL['wave']}; color: {COL['ink']}; font-weight: bold; }}"
            f"QPushButton#main:hover {{ background: {COL['fg']}; }}"
            f"QPushButton:disabled {{ color: {COL['dim']}; }}")


class Dialog(QDialog):
    """Diálogo con el estilo del widget, junto a la caja (una ventana normal: otro programa la puede
    tapar). Solo uno de cada tipo."""
    _open = {}

    @classmethod
    def open(cls, app):
        old = cls._open.get(cls)
        try:
            alive = old is not None and old.isVisible()
        except RuntimeError:                              # ya cerrado (y borrado)
            alive = False
        if alive:
            if old.isMinimized():
                old.showNormal()
            old.raise_()
            old.activateWindow()
            return old
        d = cls(app)
        cls._open[cls] = d
        d.place()
        d.show()
        d.raise_()
        d.activateWindow()
        return d

    def __init__(self, app, title):
        # ventana normal, pero mientras se trabaja con el widget va por ENCIMA de él (la caja, el mapa y la
        # tira están siempre delante); al pasar a otro programa deja de estarlo y ese programa la tapa
        super().__init__(None, Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                         | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint)
        self.app = app
        QGuiApplication.instance().applicationStateChanged.connect(self._app_state)
        self.setWindowTitle(title)
        self.setStyleSheet(dialog_css())
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(18, 14, 18, 14)
        self.lay.setSizeConstraint(QVBoxLayout.SetMinimumSize)      # crece con el texto, nunca se aplasta
        self.lay.setSpacing(6)

    def label(self, text, kind=None, wrap=False):
        lab = QLabel(text)
        if kind:
            lab.setObjectName(kind)
        lab.setWordWrap(wrap)
        return lab

    def add(self, w, stretch=0):
        if isinstance(w, QWidget):
            self.lay.addWidget(w, stretch)
        else:
            self.lay.addLayout(w, stretch)
        return w

    def buttons(self, items):
        row = QHBoxLayout()
        row.addStretch(1)
        out = {}
        for text, fn, main in items:
            b = QPushButton(text)
            if main:
                b.setObjectName("main")
                b.setDefault(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            row.addWidget(b)
            out[text] = b
        self.lay.addSpacing(6)
        self.lay.addLayout(row)
        return out

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, lambda: self._front(True))

    def _app_state(self, state):
        try:
            # al pasar a otro programa deja de ir delante… salvo si está sobre el widget (que siempre va
            # delante): entonces se queda encima de él, nunca escondida detrás
            self._front(state == Qt.ApplicationActive or self._over_widget())
        except RuntimeError:                              # (ya borrado)
            pass

    def _widget_rects(self):
        try:
            return [w.frameGeometry() for w in self.app.all_windows() if w.isVisible() and w is not self]
        except Exception:                                # noqa: BLE001
            return []

    def _over_widget(self):
        g = self.frameGeometry()
        return any(g.intersects(r) for r in self._widget_rects())

    def _front(self, on):
        """Encima de todo (incluidas las ventanas del widget) o no, sin activarla ni moverla."""
        if not self.isVisible():
            return
        if sys.platform == "win32":
            pass  # (from ui_windows import win_set_z, HWND_TOPMOST, HWND_NOTOPMOST: ya incluido)
            if win_set_z(self, HWND_TOPMOST if on else HWND_NOTOPMOST):
                return
        if on:
            self.raise_()

    def place(self):
        """Junto al widget pero sin taparlo ni quedar tapada: al lado libre de la caja, del mapa y de las
        secciones sueltas; si no hay sitio libre, donde menos se solape."""
        self.adjustSize()
        box = self.app.win.geometry()
        a = self.app.work_area(self.app.win)
        fw = self.frameGeometry()
        dw, dh = max(fw.width(), self.width() + 16), max(fw.height(), self.height() + 40)
        rects = self._widget_rects() or [self.app.win.frameGeometry()]
        y = max(a.top() + 8, min(box.top() + 40, a.bottom() - dh - 8))
        xs = []
        for r in sorted(rects, key=lambda r: -r.right()):
            xs += [r.left() - dw - 14, r.right() + 14]
        xs += [a.left() + 8, a.right() - dw - 8]
        best, cost = None, None
        for x in xs:
            for yy in (y, a.top() + 8, a.bottom() - dh - 8):
                q = QRect(int(x), int(yy), int(dw), int(dh))
                if not a.contains(q):
                    continue
                ov = sum(q.intersected(r).width() * q.intersected(r).height() for r in rects if q.intersects(r))
                if best is None or ov < cost:
                    best, cost = q, ov
                if ov == 0:
                    break
            if cost == 0:
                break
        if best is None:
            best = QRect(max(a.left(), box.left() - dw - 14), y, dw, dh)
        self.move(best.topLeft())


def say(lab, text, color=None):
    lab.setText(text)
    lab.setStyleSheet(f"color: {color or COL['dim']};")


class GpsDialog(Dialog):
    PX = "gps"                                   # prefijo de sus ajustes (gps_on, gps_mode, gps_port…)
    WIN = "GPS position (NMEA)"
    HEAD = "Vessel position from NMEA"
    HINT = ("From NaviPac, a GPS, a multiplexer… ($GGA, $RMC or $GLL).\n"
            f"The widget downloads new data when the vessel moves more than {REFETCH_KM:g} km.\n"
            "Wind and current sentences arriving on this same input are read too.")
    ON = "Read NMEA position"

    def __init__(self, app):
        super().__init__(app, self.WIN)
        c = app.st.cfg
        self.add(self.label(self.HEAD, "title"))
        self.add(self.label(self.HINT, "hint"))
        self.on = QCheckBox(self.ON)
        self.on.setChecked(bool(c.get(self.PX + "_on")))
        self.fol = QCheckBox("Follow the vessel (update the point automatically)")
        self.fol.setChecked(bool(c.get("gps_follow", True)))
        self.add(self.on)
        self.add(self.fol)
        self.fol.setVisible(self.PX == "gps")
        row = QHBoxLayout()
        row.addWidget(self.label("Input", "bold"))
        self.modes = QButtonGroup(self)
        for key, name in NmeaSource.MODES.items():
            r = QRadioButton(name)
            r.setProperty("key", key)
            r.setChecked(c.get(self.PX + "_mode", "udp") == key)
            self.modes.addButton(r)
            row.addWidget(r)
        row.addStretch(1)
        self.add(row)
        self.modes.buttonClicked.connect(lambda _b: self.show_page())
        g = QGridLayout()
        g.setHorizontalSpacing(8)
        self.udp_port = QLineEdit(str(c.get(self.PX + "_port", AUX_PORTS.get(self.PX, NMEA_PORT))))
        self.tcp_host = QLineEdit(str(c.get(self.PX + "_tcp_host", "127.0.0.1")))
        self.tcp_port = QLineEdit(str(c.get(self.PX + "_tcp_port", 4001)))
        self.tcp_listen = QLineEdit(str(c.get(self.PX + "_tcp_listen", 4001)))
        self.ser_port = QComboBox()
        self.ser_port.setEditable(True)
        self.ser_port.setEditText(str(c.get(self.PX + "_serial", "COM1")))
        self.baud = QComboBox()
        self.baud.addItems(["4800", "9600", "19200", "38400", "57600", "115200"])
        self.baud.setCurrentText(str(c.get(self.PX + "_baud", 4800)))
        self.pages = {}
        for key, items, hint in (
                ("udp", [("UDP port", self.udp_port)],
                 "The widget listens on all network cards (10110 is the NMEA standard)."),
                ("tcp_client", [("Host / IP", self.tcp_host), ("Port", self.tcp_port)],
                 "The widget connects to a TCP server that sends NMEA (e.g. NaviPac TCP output)."),
                ("tcp_server", [("Listen on TCP port", self.tcp_listen)],
                 "The NMEA source connects to this PC (use this PC's IP and this port)."),
                ("serial", [("Port", self.ser_port), ("Baud", self.baud)], "")):
            w = QWidget()
            gl = QGridLayout(w)
            gl.setContentsMargins(0, 6, 0, 0)
            for i, (lab, field) in enumerate(items):
                gl.addWidget(self.label(lab), 0, i * 2)
                gl.addWidget(field, 0, i * 2 + 1)
            if key == "serial":
                rescan = QPushButton("⟳")
                rescan.setToolTip("Look again for serial ports")
                rescan.clicked.connect(self.fill_ports)
                gl.addWidget(rescan, 0, 4)
                self.ser_note = self.label("", "hint", wrap=True)
                gl.addWidget(self.ser_note, 1, 0, 1, 5)
            else:
                gl.addWidget(self.label(hint, "hint", wrap=True), 1, 0, 1, 4)
            self.pages[key] = w
            self.add(w)
        self.live = self.add(self.label("", "hint"))
        self.live.setStyleSheet("font-family: Consolas, 'DejaVu Sans Mono', monospace;")
        self.buttons([("Close", self.close, False), ("Apply", self.save, True)])
        # al tocar cualquier ajuste de la entrada se entiende que se quiere usar: se marca «leer»
        turn_on = lambda *_: self.on.setChecked(True)          # noqa: E731
        self.modes.buttonClicked.connect(turn_on)
        for le in (self.udp_port, self.tcp_host, self.tcp_port, self.tcp_listen, self.ser_port.lineEdit()):
            le.textEdited.connect(turn_on)
        self.ser_port.activated.connect(turn_on)
        self.baud.activated.connect(turn_on)
        self.show_page()
        self.t = QTimer(self, interval=1000, timeout=self.tick)
        self.t.start()
        self.tick()

    def mode(self):
        b = self.modes.checkedButton()
        return b.property("key") if b else "udp"

    def show_page(self):
        for k, w in self.pages.items():
            w.setVisible(k == self.mode())
        if self.mode() == "serial":
            self.fill_ports()
        self.adjustSize()

    def fill_ports(self):
        ports = serial_ports()
        cur = self.ser_port.currentText()
        self.ser_port.clear()
        self.ser_port.addItems([f"{dev} — {desc}" if desc and desc != "n/a" else dev for dev, desc in ports])
        self.ser_port.setEditText(cur)
        if ports:
            say(self.ser_note, "Usual NMEA speed: 4800 bd (AIS / some receivers: 38400).")
        else:
            try:
                import serial  # noqa: F401
                say(self.ser_note, "No serial ports found. Check the USB adapter and press ⟳, "
                                   "or type the port (e.g. COM3).", COL["cur"])
            except ImportError:
                say(self.ser_note, "Serial support will be installed when you press Apply.", COL["cur"])

    def tick(self):
        if self.PX != "gps":
            return self.tick_aux()
        app, g = self.app, self.app.gps
        err, lst = app.gps_error(), getattr(app, self.PX + "_listener", None)
        if err:
            say(self.live, err, COL["err"])
        elif g and time.time() - g["t"] < 10:
            say(self.live, f"Last fix {time.time() - g['t']:.0f} s ago from {g.get('src', '?')}\n"
                           f"{fpos(g['lat'], g['lon'])}", COL["ok"])
        elif lst:
            say(self.live, f"Waiting for NMEA… ({lst.status or lst.describe()})", COL["cur"])
        else:
            say(self.live, "Not reading NMEA")

    def save(self):
        def num(e):
            v = int(e.text().strip())
            assert 1 <= v <= 65535
            return v
        m = self.mode()
        if not self.on.isChecked() and not self.app.st.cfg.get(self.PX + "_on"):
            self.on.setChecked(True)          # ya estaba apagada y se pulsa «Apply»: se quiere leer
        new = {self.PX + "_on": self.on.isChecked(), "gps_follow": self.fol.isChecked(), self.PX + "_mode": m}
        try:
            if m == "udp":
                new[self.PX + "_port"] = num(self.udp_port)
            elif m == "tcp_client":
                host = self.tcp_host.text().strip()
                assert host
                new.update({self.PX + "_tcp_host": host, self.PX + "_tcp_port": num(self.tcp_port)})
            elif m == "tcp_server":
                new[self.PX + "_tcp_listen"] = num(self.tcp_listen)
            else:
                sp = self.ser_port.currentText().split(" — ")[0].strip()
                assert sp
                new.update({self.PX + "_serial": sp, self.PX + "_baud": int(self.baud.currentText())})
        except (ValueError, AssertionError):
            say(self.live, "Check the values: ports go from 1 to 65535.", COL["err"])
            return
        if m == "serial" and new[self.PX + "_on"]:
            try:
                import serial  # noqa: F401
            except ImportError:
                say(self.live, "Installing serial support (pyserial)…", COL["cur"])

                def inst():
                    try:
                        self.app.pip_install("pyserial")
                        self.app.bus.call.emit(lambda: (self.fill_ports(), self.apply(new)))
                    except Exception as e:                 # noqa: BLE001
                        msg = str(e)[:200]
                        self.app.bus.call.emit(lambda: say(self.live, msg, COL["err"]))
                threading.Thread(target=inst, daemon=True).start()
                return
        self.apply(new)

    def apply(self, new):
        if self.PX != "gps":
            return self.apply_aux(new)
        app, c = self.app, self.app.st.cfg
        keys = (self.PX + "_on", self.PX + "_mode", self.PX + "_port", self.PX + "_tcp_host", self.PX + "_tcp_port", self.PX + "_tcp_listen",
                self.PX + "_serial", self.PX + "_baud")
        changed = any(new.get(k, c.get(k)) != c.get(k) for k in keys)
        c.update(new)
        app.save()
        if not new[self.PX + "_on"]:
            app.stop_gps()
            app.gps = None
        elif changed or not getattr(app, self.PX + "_listener", None):
            app.gps = None
            app.start_gps()
        if new[self.PX + "_on"] and new["gps_follow"] and app.gps:
            app._last_fetch_pos = None
            app._last_fetch_t = 0
            app._on_gps(app.gps)
        app.win.header.paint_gps()
        say(self.live, "Applied ✓", COL["ok"])


class InstDialog(GpsDialog):
    """Entrada propia de un instrumento (anemómetro o correntímetro/ADCP) que no llega por la del GPS."""
    KIND = "wind"

    def apply_aux(self, new):
        app, c = self.app, self.app.st.cfg
        new.pop("gps_follow", None)
        c.update(new)
        app.save()
        app.start_aux(self.PX)
        say(self.live, "Applied ✓", COL["ok"])

    def tick_aux(self):
        app = self.app
        lst = app.aux.get(self.PX)
        err = app.aux_err.get(self.PX) or (lst.err if lst else "")
        if not lst and not err:
            say(self.live, "Not reading this input")
            return
        m = app.inst.mean(self.KIND, window_s=60) if lst else None
        if m and time.time() - m["t"] < 15:
            what = "from" if self.KIND == "wind" else "towards"
            say(self.live, f"✓ {m['speed']:.1f} kn {what} {m['dir']:03.0f}°  (mean of the last minute)\n"
                           f"{lst.last_line}", COL["ok"])
        elif lst and time.time() - lst.last_rx < 15:
            say(self.live, "NMEA is arriving, but not the sentences needed (see above):\n" + lst.last_line,
                COL["cur"])
        elif err:
            say(self.live, err, COL["err"])
        else:
            say(self.live, f"Waiting for NMEA… ({lst.status or lst.describe()})", COL["cur"])


class AnemoDialog(InstDialog):
    PX, KIND = "anm", "wind"
    WIN = "Anemometer input (NMEA)"
    HEAD = "Measured wind from the anemometer"
    HINT = ("Use this if the anemometer comes on its own port (not together with the GPS).\n"
            "Reads $--MWD (true wind) or $--MWV (relative to the bow). With MWV the widget also needs\n"
            "heading ($--HDT / HDG) and, for apparent wind, the GPS speed and course, from any input.")
    ON = "Read the anemometer"


class AdcpDialog(InstDialog):
    PX, KIND = "adcp", "cur"
    WIN = "Current meter / ADCP input (NMEA)"
    HEAD = "Measured current from a current meter or ADCP"
    HINT = ("Reads NMEA current sentences: $--VDR (set and drift) or $--CUR (ADCP layers: the first\n"
            "layer is used, true direction). Binary ADCP formats (PD0…) are not read: send the current\n"
            "as NMEA from the ADCP software or from NaviPac.")
    ON = "Read the current meter / ADCP"


class HeadingDialog(InstDialog):
    PX, KIND = "hdg", "hdg"
    WIN = "Heading input (NMEA)"
    HEAD = "Vessel heading from the gyro / compass"
    HINT = ("Use this if the heading comes on its own port (not together with the GPS).\n"
            "Reads $--HDT or $--THS (true heading) and $--HDG (magnetic, used only if it brings the variation).\n"
            "The heading turns the vessel on the metocean map and is needed for wind measured relative to the bow.")
    ON = "Read the heading"

    def tick_aux(self):
        app = self.app
        lst = app.aux.get(self.PX)
        err = app.aux_err.get(self.PX) or (lst.err if lst else "")
        if not lst and not err:
            say(self.live, "Not reading this input")
            return
        h = app.inst._get("hdg", time.time()) if lst else None
        if lst and h is not None and time.time() - lst.last_rx < 15:
            say(self.live, f"✓ Heading {h:05.1f}°\n{lst.last_line}", COL["ok"])
        elif lst and time.time() - lst.last_rx < 15:
            say(self.live, "NMEA is arriving, but not a heading (HDT, THS or HDG with variation):\n"
                + lst.last_line, COL["cur"])
        elif err:
            say(self.live, err, COL["err"])
        else:
            say(self.live, f"Waiting for NMEA… ({lst.status or lst.describe()})", COL["cur"])


class TideDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Calibrate tide")
        c = app.st.cfg
        self.add(self.label("Match the tide to your official tide table", "title"))
        self.add(self.label(
            "Best — harmonic analysis (same curve as TotalTide, any date):\n"
            "   TotalTide → Heights tab of the port → 30 days, every 60 min (15 days minimum).\n"
            "   Paste them here, write the port name below and press «Calculate».\n"
            "Quick — HWLW tab: paste 4 or more high and low waters for the next 2 days\n"
            "   (date, time, height). The widget corrects time, range and level.", "hint"))
        self.txt = QPlainTextEdit()
        self.txt.setMinimumSize(520, 170)
        if c.get("tide_table"):
            self.txt.setPlainText(c["tide_table"])
        self.add(self.txt, 1)
        row = QHBoxLayout()
        for text, fn in (("📋 Paste", self.paste), ("Clear", self.txt.clear), ("Calculate", self.calc)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        self.add(row)
        self.res = self.add(self.label("", "hint", wrap=True))
        self.add(self.label("Applied correction (you can edit it by hand):", "bold"))
        g = QGridLayout()
        self.ents = {}
        for i, (label, key, default, hint) in enumerate((
                ("Time shift (min):", "tide_dt", 0, "+ = the table is later than the model"),
                ("Range factor (×):", "tide_scale", 1, "1 = no change; 1.4 = 40 % more range"),
                ("Level shift (m):", "tide_dz", 0, "converts to chart datum (CD)"),
                ("Datum label:", "tide_ref", "", "text shown, e.g.: CD Bandra"))):
            v = c.get(key, default)
            e = QLineEdit(f"{v:.3g}" if isinstance(v, float) else str(v))
            e.setMaximumWidth(120)
            g.addWidget(self.label(label), i, 0)
            g.addWidget(e, i, 1)
            g.addWidget(self.label(hint, "hint"), i, 2)
            self.ents[key] = e
        self.port_e = QLineEdit()
        self.port_e.setMaximumWidth(120)
        plist = ", ".join(p["name"] for p in (c.get("tide_ports") or [])) or "none yet"
        g.addWidget(self.label("Port name:"), 4, 0)
        g.addWidget(self.port_e, 4, 1)
        g.addWidget(self.label(f"for the harmonic analysis · saved ports: {plist}", "hint"), 4, 2)
        self.add(g)
        self.err = self.add(self.label(""))
        self.buttons([("Remove correction", self.reset, False), ("Cancel", self.close, False),
                      ("Save", self.save, True)])
        self.pending = {}
        self._calc_text = None

    def paste(self):
        txt = QGuiApplication.clipboard().text()
        if not txt:
            say(self.res, "The clipboard is empty. Copy the table first (Ctrl+C).", COL["err"])
            return
        self.txt.insertPlainText(txt)

    def setv(self, key, val):
        self.ents[key].setText(str(val))

    def calc(self):
        d = self.app.st.data
        self.pending.clear()
        self._calc_text = self.txt.toPlainText().strip()
        off = d["off"] if d else 0
        text = self.txt.toPlainText()
        hts = parse_heights(text, off)
        if looks_like_heights(hts):                            # alturas horarias → análisis armónico
            say(self.res, f"Analysing {len(hts)} heights…")
            QApplication.processEvents()
            H = harm_fit(hts)
            if not H:
                say(self.res, "Could not analyse these heights (need at least 1 day).", COL["err"])
                return
            self.pending["H"] = H
            pname, ppos = tt_header(text)
            self.pending["pos"] = ppos
            saved = {p.get("name") for p in (self.app.st.cfg.get("tide_ports") or [])}
            if pname and (self.port_e.text().strip() in ("", "Port") or self.port_e.text().strip() in saved):
                self.port_e.setText(pname)
            main = "  ".join(f"{k} {H['const'][k][0]:.2f}" for k in ("M2", "S2", "K1", "O1") if k in H["const"])
            good = H["rms"] < 0.05 and H["span_d"] >= 25
            warn = ("" if H["span_d"] >= 25 else
                    f"\n⚠ Only {H['span_d']:.0f} days: expect errors of ~10 cm. Paste 30 days for best results.")
            say(self.res, f"✓ Harmonic analysis: {H['n']} heights over {H['span_d']:.1f} days · "
                          f"{len(H['fitted'])} constituents (+{len(H['tied'])} inferred)\n"
                          f"Fit to TotalTide: RMS {H['rms'] * 100:.1f} cm, max {H['maxerr'] * 100:.0f} cm · "
                          f"{main} m{warn}\nPress «Save» to keep this port.", COL["ok"] if good else COL["cur"])
            if not self.port_e.text().strip():
                self.port_e.setText(self.ents["tide_ref"].text().replace("CD", "").strip() or "Port")
            return
        if self._secondary(text, off):                         # PM/BM + puerto armónico → puerto nuevo
            return
        if not d or not d.get("tide_raw"):
            say(self.res, "No model tide data yet. Wait for it to load.", COL["err"])
            return
        raw = d["tide_raw"]
        obs = parse_tide_table(text, d["off"], raw[0][0], raw[-1][0])
        if len(obs) < 2:
            say(self.res, "Not enough lines recognised. Format: date  time  height", COL["err"])
            return
        fit = fit_tide(find_extremes(raw), obs)
        if not fit:
            say(self.res, "Could not match the times with the model (±4 h).\n"
                          "Are they for the coming days and in local time?", COL["err"])
            return
        self.setv("tide_dt", f"{fit['dt']:.0f}")
        self.setv("tide_scale", f"{fit['scale']:.3f}")
        self.setv("tide_dz", f"{fit['dz']:.2f}")
        if not self.ents["tide_ref"].text().strip():
            self.setv("tide_ref", "CD")
        warn = "" if fit["amp_ok"] else "\n⚠ Include both high AND low waters to compute the range."
        say(self.res, f"✓ {fit['n']} points matched.  Time {fit['dt']:+.0f} min · range ×{fit['scale']:.2f} · "
                      f"level {fit['dz']:+.2f} m\nRemaining mean error: {fit['err_t']:.0f} min and "
                      f"{fit['err_h']:.2f} m{warn}",
            COL["ok"] if fit["err_h"] < 0.25 and fit["err_t"] < 30 else COL["cur"])

    def _secondary(self, text, off):
        """Tabla de pleamares/bajamares (HWLW) de un puerto nuevo: se crea como puerto secundario del
        puerto armónico más cercano (misma curva, con hora, amplitud y nivel ajustados a la tabla)."""
        c = self.app.st.cfg
        ports = [p for p in (c.get("tide_ports") or []) if p.get("const")]
        if not ports:
            return False
        pname, ppos = tt_header(text)
        if pname and pname.isupper():
            pname = pname.title()
        typed = self.port_e.text().strip()
        saved = {p.get("name") for p in ports}
        name = typed if typed and typed not in ("Port",) else pname
        if not name:
            return False
        now = time.time()
        obs = parse_tide_table(text, off, now - 400 * 86400, now + 400 * 86400)
        if len(obs) < 4:
            return False
        lat, lon = ppos or (c.get("lat"), c.get("lon"))
        cands = [p for p in ports if p.get("name") != name] or ports
        try:
            base = min(cands, key=lambda p: km(lat, lon, p["lat"], p["lon"]))
        except (KeyError, TypeError):
            base = cands[0]
        fit = secondary_fit(base, obs)
        if not fit or not fit["amp_ok"]:
            say(self.res, f"Could not match this table with {base.get('name')} (±4 h). "
                          "Paste high AND low waters (date, time, height).", COL["err"])
            return True
        H = harm_shift(base, fit["dt"], fit["scale"], fit["dz"])
        H.update(base=base.get("name"), rms=fit["err_h"], n=fit["n"],
                 span_d=(obs[-1][0] - obs[0][0]) / 86400.0)
        self.pending["H"] = H
        self.pending["pos"] = ppos
        self.port_e.setText(name)
        days = H["span_d"]
        warn = "" if days >= 6 else "\n⚠ Only %.0f day(s) of tides: paste 7 days or more for a better fit." % max(1, days)
        ok = fit["err_h"] < 0.15 and fit["err_t"] < 20
        say(self.res, f"✓ New port «{name}» from {fit['n']} high/low waters, based on {base.get('name')}: "
                      f"time {fit['dt']:+.0f} min · range ×{fit['scale']:.2f} · level {fit['dz']:+.2f} m\n"
                      f"Mean difference with the table: {fit['err_t']:.0f} min and {fit['err_h']:.2f} m{warn}\n"
                      f"Press «Save» to keep this port.", COL["ok"] if ok else COL["cur"])
        return True

    def reset(self):
        for k, v in (("tide_dt", "0"), ("tide_scale", "1"), ("tide_dz", "0"), ("tide_ref", "")):
            self.setv(k, v)
        self.res.setText("")

    def save(self):
        c = self.app.st.cfg
        try:
            dt = float(self.ents["tide_dt"].text().replace(",", ".") or 0)
            sc = float(self.ents["tide_scale"].text().replace(",", ".") or 1)
            dz = float(self.ents["tide_dz"].text().replace(",", ".") or 0)
        except ValueError:
            say(self.err, "Time, range and level must be numbers.", COL["err"])
            return
        H = self.pending.get("H")
        text = self.txt.toPlainText().strip()
        if not H and text and text != (c.get("tide_table") or "").strip() and text != self._calc_text:
            self.calc()                                        # (pegó la tabla y no pulsó «Calculate»)
            H = self.pending.get("H")
            if not H and not self.res.text().startswith("✓"):
                return
            if not H:
                return self.save()
        if H:                                                  # guardar el puerto analizado
            name = self.port_e.text().strip() or "Port"
            plat, plon = self.pending.get("pos") or (c.get("lat"), c.get("lon"))
            H = dict(H, name=name, lat=plat, lon=plon, created=time.strftime("%Y-%m-%d"))
            ports = [p for p in (c.get("tide_ports") or []) if p.get("name") != name]
            c["tide_ports"] = ports + [H]
            c["tide_port_mode"] = name                   # el puerto recién calibrado es el que se usa
                                                         # («auto» cogería el más cercano: p. ej. Mumbai)
            c["tide_ref"] = self.ents["tide_ref"].text().strip() or f"CD {name}"
        else:
            c["cal_pos"] = [c.get("lat"), c.get("lon")]
            c.update(tide_dt=dt, tide_scale=sc, tide_dz=dz, tide_ref=self.ents["tide_ref"].text().strip(),
                     tide_table=self.txt.toPlainText().strip())
        self.app.save()
        self.close()
        self.app.refresh()


def cm_file():
    """Archivo de credenciales de Copernicus (respeta la carpeta propia si se definió una)."""
    d = os.environ.get("COPERNICUSMARINE_CREDENTIALS_DIRECTORY") or os.path.join(os.path.expanduser("~"),
                                                                                  ".copernicusmarine")
    return os.path.join(d, ".copernicusmarine-credentials")


def cm_user():
    """Usuario guardado de Copernicus en este PC: nombre, "" (sesión sin nombre legible) o None."""
    try:
        with open(cm_file(), encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return None
    for ln in raw.splitlines():
        k, _, v = ln.partition("=")
        if k.strip().lower() in ("username", "user") and v.strip():
            return v.strip()
    try:
        js = json.loads(raw)
        u = js.get("username") or js.get("user")
        if u:
            return str(u)
    except Exception:                                          # noqa: BLE001
        pass
    try:
        import base64
        dec = base64.b64decode(raw.strip()).decode("utf-8", "replace")
        if ":" in dec:
            return dec.split(":", 1)[0]
    except Exception:                                          # noqa: BLE001
        pass
    return ""


def cm_check():
    """Comprueba con el servidor si las credenciales guardadas sirven: True / False / None (no se pudo saber)."""
    import copernicusmarine as cmk
    try:
        return bool(cmk.login(check_credentials_valid=True))
    except TypeError:                                          # versiones antiguas: sin esa opción
        return None
    except Exception:                                          # noqa: BLE001
        return False


class CopernicusDialog(Dialog):
    """Cuenta de Copernicus: dice claramente si hay sesión, si es válida y de dónde salen las corrientes."""
    def __init__(self, app):
        super().__init__(app, "Copernicus account")
        self.lib_err = ""
        try:
            import copernicusmarine  # noqa: F401
            self.has_lib = True
        except BaseException as e:                             # noqa: BLE001  (también SystemExit, etc.)
            self.has_lib = False
            self.lib_err = f"{type(e).__name__}: {e}"[:300]
            try:
                dlog(f"copernicusmarine import failed: {self.lib_err}")
            except Exception:                                  # noqa: BLE001
                pass
        self.verified = None                                   # True / False / None (sin comprobar)
        self.add(self.label("Copernicus Marine account", "title"))
        self.badge = self.add(QLabel(""))
        self.badge.setMinimumHeight(40)
        self.detail = self.add(self.label("", "hint", wrap=True))
        self.src = self.add(self.label("", None, wrap=True))
        self.add(self.label("Better currents (SMOC model, total + tidal). Without an account the widget uses\n"
                            "Open-Meteo automatically. The account is free and is saved only on this computer.",
                            "hint"))
        self.form = QWidget()
        g = QGridLayout(self.form)
        g.setContentsMargins(0, 4, 0, 0)
        self.eu, self.ep = QLineEdit(), QLineEdit()
        self.ep.setEchoMode(QLineEdit.Password)
        self.eu.setMinimumWidth(240)
        g.addWidget(self.label("Username"), 0, 0)
        g.addWidget(self.eu, 0, 1)
        g.addWidget(self.label("Password"), 1, 0)
        g.addWidget(self.ep, 1, 1)
        self.add(self.form)
        link = self.label("<a style='color:%s' href='https://data.marine.copernicus.eu/register'>"
                          "Create a free account</a>" % COL["wave"])
        link.setOpenExternalLinks(True)
        self.add(link)
        self.msg = self.add(self.label("", None, wrap=True))
        bs = self.buttons([("Check again", self.check, False), ("Log out", self.logout, False),
                           ("Close", self.close, False), ("Log in", self.login, True)])
        self.btn_in, self.btn_out, self.btn_chk = bs["Log in"], bs["Log out"], bs["Check again"]
        self.ep.returnPressed.connect(self.login)
        self.show_status()
        if cm_user() is not None and self.has_lib:
            self.check()
        (self.ep if self.eu.text() else self.eu).setFocus()

    def set_badge(self, text, color):
        self.badge.setText(text)
        self.badge.setStyleSheet(f"color: {color}; background: {mix(COL['bg'], color, 0.16)};"
                                 f"border: 1px solid {color}; border-radius: 5px; padding: 8px 12px;"
                                 f"font-size: 15px; font-weight: bold;")

    def show_status(self):
        u = cm_user()
        logged = u is not None
        who = f" as {u}" if u else ""
        if not self.has_lib:
            self.set_badge("●  Copernicus not available", COL["cur"])
            if FROZEN:
                self.detail.setText("This .exe could not load Copernicus support:\n" + (self.lib_err or "unknown error")
                                    + "\n(rebuild the .exe including copernicusmarine — see the instructions)")
                self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
            else:
                self.detail.setText("Copernicus support is not installed: pip install copernicusmarine\n"
                                    + (self.lib_err if "No module named" not in self.lib_err else ""))
        elif not logged:
            self.set_badge("●  NOT LOGGED IN", COL["dim"])
            self.detail.setText("Write your Copernicus username and password and press «Log in».")
        elif self.verified is None:
            self.set_badge(f"●  LOGGED IN{who}", COL["ok"])
            self.detail.setText("Credentials saved on this computer.")
        elif self.verified:
            self.set_badge(f"✓  LOGGED IN{who} · verified", COL["ok"])
            self.detail.setText("Copernicus accepted the saved credentials.")
        else:
            self.set_badge(f"✕  SAVED LOGIN NOT VALID{who}", COL["err"])
            self.detail.setText("Copernicus rejected the saved username/password. Log in again.")
        d = self.app.st.data
        if d:
            if d.get("cur_src") == "cmems":
                say(self.src, "Currents now from: Copernicus SMOC ✓", COL["ok"])
            else:
                why = d.get("cur_note") or ""
                say(self.src, "Currents now from: Open-Meteo" + (f"\n({why})" if why else ""), COL["cur"])
        else:
            self.src.setText("")
        if u and not self.eu.text():
            self.eu.setText(u)
        self.btn_in.setText("Change account" if logged else "Log in")
        self.btn_out.setEnabled(logged)
        self.btn_chk.setEnabled(logged and self.has_lib)
        for w in (self.eu, self.ep, self.btn_in):
            w.setEnabled(self.has_lib)

    def check(self):
        say(self.msg, "Checking the saved login with Copernicus…")
        self.btn_chk.setEnabled(False)

        def work():
            ok = cm_check()
            self.app.bus.call.emit(lambda: self.checked(ok))
        threading.Thread(target=work, daemon=True).start()

    def checked(self, ok):
        try:
            self.verified = ok
            self.msg.setText("" if ok is not None else "")
            if ok is None:
                say(self.msg, "This copernicusmarine version cannot verify a login without downloading;"
                              " it will be tested on the next refresh.")
            self.show_status()
        except RuntimeError:                                   # el diálogo ya se cerró
            pass

    def login(self):
        u, pw = self.eu.text().strip(), self.ep.text()
        if not u or not pw:
            say(self.msg, "Write your username and password.", COL["err"])
            return
        say(self.msg, "Checking with Copernicus…")
        self.btn_in.setEnabled(False)

        def work():
            import copernicusmarine as cmk
            try:
                try:
                    ok = cmk.login(username=u, password=pw, force_overwrite=True)
                except TypeError:
                    ok = cmk.login(username=u, password=pw, overwrite_configuration_file=True)
                ok, err = ok is not False, ""
            except Exception as e:                             # noqa: BLE001
                ok, err = False, str(e)[:160]
            self.app.bus.call.emit(lambda: self.result(ok, err))
        threading.Thread(target=work, daemon=True).start()

    def result(self, ok, err):
        try:
            self.btn_in.setEnabled(True)
            if ok and cm_user() is not None:
                self.ep.clear()
                self.verified = True
                say(self.msg, "✓ Login correct. Downloading Copernicus currents…", COL["ok"])
                self.app.refresh(force=True)
                QTimer.singleShot(8000, self.show_status)
            else:
                self.verified = False if cm_user() is not None else None
                say(self.msg, "✕ Login failed: check username and password." + (f"\n{err}" if err else ""),
                    COL["err"])
            self.show_status()
        except RuntimeError:
            pass

    def logout(self):
        try:
            os.remove(cm_file())
        except OSError:
            pass
        self.ep.clear()
        self.verified = None
        say(self.msg, "Logged out. Currents will come from Open-Meteo.")
        self.show_status()
        self.app.refresh(force=True)


class ColorsDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Section colors")
        self.add(self.label("Section colors", "title"))
        self.add(self.label("Click a color to apply it. «…» opens the full color picker.", "hint"))
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        self.sw = {}
        for i, kind in enumerate(SECTION_ORDER):
            sw = QLabel(TITLES[kind])
            sw.setAlignment(Qt.AlignCenter)
            sw.setFixedSize(120, 30)
            self.sw[kind] = sw
            g.addWidget(sw, i, 0)
            pal = QHBoxLayout()
            pal.setSpacing(2)
            for c in COLOR_PRESETS:
                b = QPushButton("")
                b.setFixedSize(18, 18)
                b.setCursor(Qt.PointingHandCursor)
                b.setStyleSheet(f"QPushButton {{ background: {c}; border: 1px solid {COL['bg']}; "
                                f"border-radius: 2px; padding: 0; }} QPushButton:hover {{ border-color: {COL['fg']}; }}")
                b.clicked.connect(lambda _=False, k=kind, c=c: self.set_color(k, c))
                pal.addWidget(b)
            g.addLayout(pal, i, 1)
            more = QPushButton("…")
            more.clicked.connect(lambda _=False, k=kind: self.pick(k))
            g.addWidget(more, i, 2)
        self.add(g)
        self.buttons([("Reset colors", self.reset, False), ("Close", self.close, False)])
        self.paint()

    def paint(self):
        for k, sw in self.sw.items():
            c = COL[k]
            sw.setStyleSheet(f"background: {tint(c)}; color: {c}; border: 2px solid {c}; font-weight: bold;")

    def set_color(self, kind, c):
        if not c:
            return
        cfg = self.app.st.cfg
        colors = dict(cfg.get("colors") or {})
        colors[kind] = c.lower()
        cfg["colors"] = colors
        self.app.save()
        self.app.apply_colors(colors)
        self.paint()
        self.app.recolor()

    def pick(self, kind):
        col = QColorDialog.getColor(QColor(COL[kind]), self, f"{TITLES[kind].title()} color")
        if col.isValid():
            self.set_color(kind, col.name())

    def reset(self):
        self.app.st.cfg.pop("colors", None)
        self.app.save()
        self.app.apply_colors(None)
        self.paint()
        self.app.recolor()


class ResetDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Reset to defaults")
        self.add(self.label("Reset everything to defaults?", "title"))
        self.add(self.label(
            "Layout, window sizes and positions, sections and their data, chart time span,\n"
            "text size, transparency, colors, compact mode and window behaviour go back\n"
            "to how they were the first time.\n\n"
            "Kept: the chosen point, your tide ports and calibration, the GPS input\n"
            "and the Copernicus login. The widget restarts by itself.", "hint"))
        self.buttons([("Cancel", self.close, False), ("Reset and restart", self.go, True)])

    def go(self):
        self.close()
        self.app.reset_all()


class LimitsDialog(Dialog):
    """Límites de seguridad del proyecto: lo que los pase se pinta en rojo (curva, valor y cursor)."""
    def __init__(self, app):
        super().__init__(app, "Safety limits")
        self.add(self.label("Safety limits for this project", "title"))
        self.add(self.label("When a value goes past its limit, the curve, the value now and the cursor\n"
                            "values turn red, and a dashed red line shows the limit on the chart.\n"
                            "Leave a box empty (or type 0) to switch that limit off.", "hint"))
        self.lay.addSpacing(6)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(5)
        cur = app.st.cfg.get("limits") or {}
        self.edits = {}
        r = 0
        for kind in SECTION_ORDER:
            t = self.label(TITLES[kind].title(), "bold")
            t.setStyleSheet(f"color: {COL[kind]};")
            grid.addWidget(t, r, 0, 1, 3)
            r += 1
            for comp, name, unit in LIMIT_ITEMS[kind]:
                grid.addWidget(self.label("   " + name), r, 0)
                e = QLineEdit()
                e.setFixedWidth(80)
                e.setAlignment(Qt.AlignRight)
                v = (cur.get(kind) or {}).get(comp)
                e.setText("" if v in (None, "") else f"{float(v):g}")
                e.setPlaceholderText("off")
                grid.addWidget(e, r, 1)
                grid.addWidget(self.label(unit, "hint"), r, 2)
                self.edits[(kind, comp)] = e
                r += 1
        grid.setColumnStretch(3, 1)
        self.add(grid)
        self.msg = self.add(self.label("", "hint"))
        for e in self.edits.values():                  # al cambiar algo, se quita el «Applied ✓»
            e.textEdited.connect(lambda _t: say(self.msg, ""))
        self.buttons([("Clear all", self.clear, False), ("Close", self.close, False),
                      ("Apply", lambda: self.apply(), False), ("Save", lambda: self.go(True), True)])

    def apply(self):
        """Aplica sin cerrar: el gráfico cambia al momento y se pueden seguir probando valores."""
        if self.go(close=False):
            say(self.msg, "Applied ✓", COL["ok"])

    def clear(self):
        for e in self.edits.values():
            e.clear()

    def go(self, close=True):
        out = {}
        for (kind, comp), e in self.edits.items():
            t = e.text().strip().replace(",", ".")
            if not t:
                continue
            try:
                f = float(t)
                if f == 0:                             # 0 = apagado (la casilla vuelve a decir «off»)
                    e.clear()
                    continue
                out.setdefault(kind, {})[comp] = f
            except ValueError:
                say(self.msg, f"«{t}» is not a number ({TITLES[kind].title()}).", COL["err"])
                e.setFocus()
                return False
        self.app.st.cfg["limits"] = out
        self.app.save()
        self.app.apply_limits()
        if close:
            self.close()
        return True

# ====================================================================== ui_help.py ===
# Textos de la ayuda. @wind@ @cur@ @wave@ @tide@ @dim@ se cambian por los colores del widget.
HELP = {"en": [
("How to read it", """
<h2>How to read the widget</h2>
<p>Every section works the same way, so once you can read one you can read all four.</p>
<h3>The big line on top</h3>
<p>The <b>value now</b>, its unit and its direction, e.g. <b>Wind 8.6 kn E 085°</b>.
The small grey lines below it add detail (gusts, swell, the next high water…).</p>
<h3>The chart</h3>
<ul>
<li>The <b>bright vertical line</b> is <i>now</i>. Left of it is the recent past, right of it the forecast.</li>
<li>The <b>arrows</b> under the curve show the direction at each moment.</li>
<li><b>Max</b> marks the highest value of the period shown.</li>
<li>Menu ▸ Appearance ▸ <b>Grid lines</b> turns the vertical (hours) and horizontal (values) guide lines on or off.</li>
<li>When you show several days, every other day has a slightly different <b>background tone</b>, so you can tell where each day starts.</li>
<li>Use <b>‹ ›</b> at the chart edges to move day by day through the 7-day forecast.</li>
</ul>
<h3>Zoom</h3>
<ul>
<li><b>Drag sideways</b> across a chart to select a stretch of time: the chart zooms in to it and the hour labels adapt (down to every 15 minutes).</li>
<li>The <b>mouse wheel</b> moves one day forward or back (down = next day). When zoomed, it shows the same hours of the next or previous day.</li>
<li><b>Ctrl + wheel</b> slides the chart hour by hour (15–30 min when zoomed in).</li>
<li><b>Shift + wheel</b> zooms in and out around the cursor.</li>
<li>While zoomed, <b>‹ ›</b> slide the window half its width.</li>
<li><b>Double-click</b> the chart to go back to the whole day.</li>
<li>To move a section out of the box, drag it <b>up or down</b> (or from its top part).</li>
</ul>
<h3>Safety limits</h3>
<p>Menu ▸ <b>Safety limits…</b> sets the project limits (wind, gusts, <b>Beaufort</b>, current, waves,
<b>sea state</b>, tide above / below). Beaufort and sea state are the highest force / state allowed (e.g. 5 and 4).
When a value goes past its limit, the part of the curve beyond it, the value now and the cursor values turn
<b style="color:@err@">red</b>, and a dashed red line marks the limit on the chart, with its value on the scale.</p>
<h3>No signal</h3>
<p>The 7-day forecast is saved on the computer, so without connection the widget keeps working with it and
retries by itself every 2 minutes. The header then shows <b>⚠ OFFLINE</b>, when the data is from and how old it
is (grey → amber after 6 h → red after 24 h), and how far away the data point is if the vessel has moved.
With signal and GPS following, new data is downloaded every time the vessel moves 3 km (at most once a minute).
Tide from an analysed TotalTide port is calculated on the computer: it needs no signal at all.</p>
<h3>How fresh the data is</h3>
<p>The bottom bar says when the forecast was downloaded and how long ago (<b>Updated 12:46 · 34 min ago</b>);
it turns amber when a download is overdue and red after 6 h. The models publish new runs only a few times a day,
so Menu ▸ <b>Download new forecast every</b> 30 min is plenty (15 min · 30 min · 1 h · 3 h); the values for
«now» are recalculated every minute anyway. Copernicus currents (published once a day) are downloaded every 3 h.
If one server does not answer (waves &amp; tide, wind or Copernicus), its previous data is kept for up to 12 h and the
bottom bar says so in amber (<b>⚠ waves &amp; tide from 10:15</b>); point at it to see the reason.
A lost connection is retried once at once and then every 2 minutes.</p>
<h3>Local time or UTC</h3>
<p>Menu ▸ <b>Times in</b> ▸ Local or UTC. The charts, dates, HW/LW times and cursor all follow that choice;
the clock at the top of each section shows that time first and the other one below it.</p>
<h3>Linked or independent sections</h3>
<p>The <b>chain icon</b> in the header (or Menu ▸ Link all sections) decides whether the sections move together.
<b>Linked</b>: changing the day or zooming in one section does the same in all of them, and the cursor shows the same moment everywhere.
<b>Unlinked</b> (broken chain): each section keeps its own day and zoom — e.g. tide for tomorrow while wind stays on today.</p>
<h3>The cursor</h3>
<p>Move the mouse over any chart: a line follows it and the date bar shows that moment in
<b>local time</b>. The values at the top of each section change to that moment (in a lighter tone),
with direction, period and everything else; move the mouse away and they go back to <b>now</b>.</p>
<h3>Arranging the box</h3>
<ul>
<li>Drag the header to move it; it snaps to the screen edges. Drop it on the top or bottom edge and it turns horizontal; on the left or right edge, vertical.</li>
<li>Double-click the header to fit it to the right edge of the screen.</li>
<li>Thin edge of the box → resize. Thin line between two sections → change their sizes (double-click it to share the space equally).</li>
<li>Right-click anywhere for the menu.</li>
</ul>
"""),
("Wind", """
<h2 style="color:@wind@">Wind</h2>
<p>Wind at 10 m above the sea, in <b>knots</b> (1 kn = 1.852 km/h ≈ 0.5 m/s).</p>
<h3>Mean and gusts</h3>
<p><b>Wind</b> is the mean speed (a 10-minute average). <b>Gusts</b> are the short peaks
you should expect on top of it. For crane lifts, deck work or small boats, look at the gusts.</p>
<h3>10 m or 50 m</h3>
<p>Forecasts give the wind at <b>10 m</b> above the sea — the international standard, the one in Windy, buoys
and weather reports. Higher up there is less friction with the sea, so the wind is <b>stronger</b>: at
<b>50 m</b> (deck, bridge, crane jib) it typically blows around <b>15–25 % more</b>.</p>
<ul>
<li><b>WIND 10 m</b>: to compare with forecasts, Windy or weather bulletins.</li>
<li><b>WIND 50 m</b>: closer to what you feel on a high deck, a platform or a crane — use it for lifts and
work at height. (Menu ▸ Sections ▸ Wind ▸ Wind height.)</li>
</ul>
<p style="color:@dim@">How 50 m is worked out: the widget takes the model wind at 10 m and at 100 m (ECMWF; 80 m if not
available) and follows the logarithmic wind profile between them, hour by hour. Without upper data it uses the
standard open-sea rule (≈ +20 %). Gusts are scaled by the same factor, and the direction is kept.</p>
<h3>Beaufort scale (Bft)</h3>
<p>Under the wind value: <b>Bft 4</b>, the Beaufort force (0–12) of the mean wind <b>at 10 m</b> — also when the
widget shows 50 m, because the scale is defined at 10 m. It is the one for now, or for the cursor time.
3 Gentle breeze 7–10 kn · 4 Moderate 11–16 · 5 Fresh 17–21 · 6 Strong 22–27 · 7 Near gale 28–33 ·
8 Gale 34–40 · 9 Strong gale 41–47 · 10 Storm 48–55. A maximum Beaufort can be set in Safety limits.</p>
<h3>Direction: where it comes FROM</h3>
<p>Wind is named after where it comes <b>from</b>. <b>Wind N 000°</b> blows from the north
towards the south. The arrows on the chart point the way the air is moving.</p>
<table>
<tr><td><b>0–10 kn</b></td><td>light — calm sea, ripples</td></tr>
<tr><td><b>11–16 kn</b></td><td>moderate — small waves, frequent white caps</td></tr>
<tr><td><b>17–21 kn</b></td><td>fresh — moderate waves, many white caps</td></tr>
<tr><td><b>22–27 kn</b></td><td>strong — large waves, spray</td></tr>
<tr><td><b>28 kn +</b></td><td>near gale and above</td></tr>
</table>
"""),
("Current", """
<h2 style="color:@cur@">Current</h2>
<p>The horizontal movement of the water at the surface, in <b>knots</b>.</p>
<h3>Direction: where it goes TO</h3>
<p>This is the opposite of wind and waves. A current is named after where it <b>goes</b>:
<b>Current S 182°</b> means the water flows <b>towards the south</b>. A buoy left in the
water would drift that way. This is the same convention as Windy and nautical charts.</p>
<p style="color:@dim@">Easy rule: wind and waves <b>come from</b> · current <b>goes to</b>.</p>
<h3>Total and tidal current</h3>
<ul>
<li><b>Total current</b> = everything the water really does: the tidal stream + the general
ocean circulation (monsoon drift, coastal currents) + the drift caused by the waves.</li>
<li><b>Tidal current</b> = only the part that comes from the tide. It turns with the tide,
roughly every 6 hours, and is strongest around mid-tide.</li>
</ul>
<p>The difference between the two is the steady drift that does not turn with the tide.</p>
<h3>Slack water</h3>
<p>When the tidal stream turns, the speed drops close to zero for a short time: that is
<b>slack water</b>, usually the best moment for diving, ROV or towing work.
Near slack, the direction changes quickly and is not very meaningful — compare directions
when the current is strong.</p>
<h3>Sources</h3>
<p>With a <b>Copernicus</b> account the widget uses Mercator SMOC (1/12°, hourly), which gives
the total and the tidal current separately. Without it, it uses Open-Meteo (same family of
models) and estimates the tidal part itself.</p>
"""),
("Waves", """
<h2 style="color:@wave@">Waves</h2>
<h3>Hs — significant wave height</h3>
<p>The height of the sea, in metres, as an experienced observer would estimate it:
the average of the highest third of the waves. Individual waves vary a lot:
about <b>1 in 7</b> waves is higher than Hs, and the highest wave in an hour can be
<b>up to twice Hs</b>.</p>
<h3>Sea state (SS)</h3>
<p>Under the waves value: <b>SS 3 Slight</b>, the WMO sea state (code 3700, Douglas scale, 0–9) from Hs — for now or
for the cursor time. 2 Smooth ≤ 0.5 m · 3 Slight ≤ 1.25 m · 4 Moderate ≤ 2.5 m · 5 Rough ≤ 4 m · 6 Very rough ≤ 6 m ·
7 High ≤ 9 m. A maximum sea state can be set in Safety limits.</p>
<h3>Period</h3>
<p>The seconds between two crests. A long period (12 s and more) means a powerful, long
swell that makes vessels pitch and roll even if it looks low; a short period (under 6 s)
means a choppy local sea.</p>
<h3>Swell and wind sea</h3>
<ul>
<li><b>Wind sea</b>: waves raised by the wind blowing <i>here and now</i>. Short and steep.</li>
<li><b>Swell</b>: waves that come from far away, made by distant storms. Long and regular.</li>
<li><b>Total sea</b>: both together — the sea you actually see.</li>
</ul>
<h3>Direction: where they come FROM</h3>
<p>Like the wind: <b>Swell SW 225°</b> comes from the south-west.</p>
<h3>Expected maximum wave</h3>
<p>Under the main value: <b>Max ≈ 1.3 m in 3 h</b>. Hs is the <i>significant</i> height (about the
mean of the highest third of the waves), not the highest wave. In 3 hours of the same sea, single
waves of about 1.9 × Hs are normal (Rayleigh statistics). Useful when lowering or recovering
equipment; an even higher wave is possible, but rare.</p>
<h3>Crossed sea</h3>
<p>When swell and wind sea are <b>both important</b> (the smaller one at least half the
height of the larger, and 0.2 m or more) and come <b>more than 45° apart</b>, the widget says
<b>0.7 m · Crossed sea</b>. The height is still the total (the one for your limits), but the
mean direction and period are hidden: they are an average of two seas and do not match any real
wave. Look at the Swell and Wind sea lines instead, which are shown brighter. On the chart the
direction arrows become two crossed arrows (swell and wind sea, in their colours); on the map
the total marker fades and the two real seas stand out.
The three limits (angle, how big the smaller sea must be, minimum height) can be changed in
<b>menu ▸ Crossed sea</b>, or the warning switched off.</p>
"""),
("Tide — how it is calculated", """
<h2 style="color:@tide@">Tide — how it is calculated</h2>
<p>The tide looks complicated, but it is built from a few very simple ideas.
Here they are, one at a time.</p>

<h3>1 · The Moon pulls the sea</h3>
<p>The Moon pulls the ocean a little more on the side of the Earth facing it, and a little less
on the far side. The result is <b>two bulges of water</b>: one under the Moon and one on the
opposite side. The Earth turns underneath them, so every coast passes under a bulge
<b>twice a day</b>: two high waters and two low waters.</p>
<p>The Moon also moves along its orbit, so the Earth needs <b>24 h 50 min</b> to face it again.
That is why high water comes about <b>50 minutes later every day</b>, and one tide lasts
<b>12 h 25 min</b>.</p>

<h3>2 · The Sun does the same, but weaker</h3>
<p>The Sun makes its own two bulges, about half as strong, with a period of exactly <b>12 h</b>.</p>
<ul>
<li><b>New and full Moon</b>: Sun and Moon pull in line → their bulges add up → <b>spring tides</b> (big range).</li>
<li><b>Quarter Moons</b>: they pull at right angles → they partly cancel → <b>neap tides</b> (small range).</li>
</ul>
<p>Springs come every <b>14.8 days</b>: exactly the time the 12 h 25 min tide and the 12 h tide need to fall into step again.</p>

<h3>3 · The tide is a chord of notes</h3>
<p>Here is the key idea. Each of these effects is a perfectly regular wave, like a musical note.
The tide you see is <b>all the notes played together</b>. Oceanographers call each note a
<b>constituent</b>:</p>
<table>
<tr><th>Note</th><th>Period</th><th>Where it comes from</th></tr>
<tr><td><b>M2</b></td><td>12.42 h</td><td>the Moon — usually the loudest note</td></tr>
<tr><td><b>S2</b></td><td>12.00 h</td><td>the Sun</td></tr>
<tr><td><b>N2</b></td><td>12.66 h</td><td>the Moon's distance changes (closer → stronger)</td></tr>
<tr><td><b>K1, O1</b></td><td>23.9 h, 25.8 h</td><td>Moon and Sun are north or south of the equator → one tide of the day is higher than the other</td></tr>
<tr><td><b>M4, MS4…</b></td><td>≈ 6 h</td><td>shallow water deforms the wave (fast rise, slow fall)</td></tr>
</table>
<p align="center"><img src="chord_en.png"></p>
<p>The <b>speed</b> of every note is known exactly from astronomy, for any date, past or future.
What astronomy can <i>not</i> tell is how <b>loud</b> each note is at a given port, and how
<b>late</b> it arrives. That depends on the depth, the shape of the coast and the seabed.
Those two numbers per note — <b>amplitude</b> and <b>phase</b> — are the port's
"fingerprint", and they never change.</p>

<h3>4 · How the widget learns a port</h3>
<p>You paste <b>30 days of hourly heights from TotalTide</b> (Menu ▸ Tide ▸ Calibrate tide).
That is about 720 heights. The widget then does what a sound engineer does with a mixing desk:
for every note it searches the volume (amplitude) and timing (phase) that, all added together,
reproduce those 720 heights as closely as possible. Mathematically this is called a
<b>least-squares fit</b>, and it has one single best answer.</p>
<ul>
<li><b>Why 30 days?</b> M2 and S2 are very close notes (12.42 h and 12.00 h). To tell them apart
you have to listen until they drift a full cycle apart: 14.8 days. M2 and N2 need 27.6 days.
With 30 days the widget separates the main notes cleanly. With fewer days it uses fewer notes,
and ties the small ones to a big neighbour with their standard astronomical ratio
(for example K2 = 0.27 × S2, P1 = 0.33 × K1).</li>
<li><b>Why every hour?</b> To see a note you need at least two samples per period.
Hourly data shows every note slower than 2 hours — all the important ones.</li>
</ul>
<p>When it finishes, the widget tells you the <b>RMS error</b>: how far, on average, its curve
is from the TotalTide heights you gave it. Below 5 cm is excellent.</p>

<h3>5 · The 18.6-year correction</h3>
<p>The Moon's orbit slowly wobbles, completing a cycle every <b>18.6 years</b>. Because of this,
some notes get a little louder or softer from year to year (M2 by ±4 %, K1 by ±11 %,
O1 by ±19 %). The widget corrects every note for the exact date (the "nodal factors"), so a
port learned this month still predicts correctly next year.</p>

<h3>6 · The prediction</h3>
<p>For any moment, the widget adds up all the notes:</p>
<p style="margin-left:14px"><b>height = mean level + note₁ + note₂ + … + note₃₀</b></p>
<p>Example at 10:00: mean level 2.10 m, M2 +1.20, S2 +0.40, K1 −0.15, O1 +0.08, the rest +0.02
→ <b>3.65 m</b>. Do that every few minutes and you get the curve on the chart.</p>
<ul>
<li><b>HW / LW</b> are simply the tops and bottoms of that curve.</li>
<li><b>m/h</b> is how fast the water is rising (▲) or falling (▼); ≈ means it is about to turn.</li>
<li>Heights are above <b>Chart Datum</b>, the same zero as TotalTide and the nautical chart,
so the widget and the chart can be compared directly with the soundings.</li>
</ul>
<p>This is exactly the method used by TotalTide and the official tide tables. That is why, with
a port analysed, the widget draws the same curve as TotalTide, for any date.</p>

<h3>7 · Without an analysed port</h3>
<p>If there is no port nearby, the widget uses a <b>global tide model</b> (Open-Meteo).
Its shape is good, but it may be a little early or late, too big or too small, and its zero
is mean sea level, not Chart Datum. Fix it once in <i>Calibrate tide</i> with three numbers:
<b>time shift</b> (minutes), <b>range factor</b> (×) and <b>level shift</b> (m, to Chart Datum).</p>

<h3>8 · Which station, and the tide at YOUR position</h3>
<p>The nearest station is not always the best one. In a <b>bay, an estuary or near a river</b> the tide
arrives <b>bigger, later and deformed</b> (fast rise, slow fall) — that is the place, not the open sea
where the vessel works. So, for every analysed station within <b>""" + str(TIDE_REF_KM) + """ km</b>, the
widget compares its tide with the model in the open water right next to it:</p>
<ul>
<li>✓ <b>open coast</b>: same size (×0.7–1.4), same time (±""" + str(int(OPEN_LAG_MIN)) + """ min) and an
undeformed curve.</li>
<li>⚠ <b>sheltered</b>: amplified or damped, late, or deformed by shallow water. Not used in Auto.</li>
</ul>
<p>In <b>Auto</b> it takes the nearest <b>open-coast</b> station (the model if there is none).
Point at the station name in the tide section to see every station and why.</p>
<p>Then the station's tide is <b>carried to your position</b>. The tide does not travel in a straight
line from the station to you, so this is not distance ÷ speed: the tide wave comes from the ocean
and moves along the co-tidal lines. Instead the widget compares the <b>model</b> at the station and at
your position, separately for the twice-a-day and the once-a-day tide, and gets two numbers:
how much <b>earlier or later</b> high water comes, and how much <b>bigger or smaller</b> the range is.
They are applied to the station's constituents, which are the accurate ones. Because the model is
compared with itself, most of its own errors cancel out. With the GPS following the vessel, it is
recalculated as you move. You see it as <i>Station X → here · HW 12 min earlier · range ×0.86</i>.
It can be switched off in Menu ▸ Tide.</p>

<h3>What a tide prediction does not include</h3>
<p>Weather. Strong wind and low pressure can push the real level 10–50 cm above (or below) the
prediction for a while — this is called <b>storm surge</b>. Low pressure of 10 hPa raises the
sea about 10 cm.</p>
"""),
("Mouse & keyboard tricks", """
<h2>Mouse &amp; keyboard tricks</h2>
<p>Everything the widget does with clicks, the wheel and dragging, place by place. Most of it is also
in the tooltips: point at anything for a second.</p>

<h3>Anywhere</h3>
<table>
<tr><td width="230"><b>Right-click</b></td><td>the menu, from any part of the box, a section, the strip or the map</td></tr>
<tr><td width="230"><b>Point and wait</b></td><td>every icon, title and value explains itself</td></tr>
</table>

<h3>The box</h3>
<table>
<tr><td width="230"><b>Drag the header</b></td><td>moves the box. Drop it on a <b>screen edge</b> (a shadow shows where):
top / bottom = sections side by side across the screen; left / right = stacked, full height</td></tr>
<tr><td width="230"><b>Double-click the header</b></td><td>back to the right edge, stacked, full height</td></tr>
<tr><td width="230"><b>Edges and corners</b></td><td>resize</td></tr>
<tr><td width="230"><b>Mouse to the top</b></td><td>shows the header when it hides by itself (pin icon keeps it visible)</td></tr>
<tr><td width="230"><b>Calendar icon</b></td><td>click: 1, 2, 3 or 7 days · <b>wheel over it</b>: more / fewer days</td></tr>
<tr><td width="230"><b>GPS icon</b></td><td>click: follow the vessel or stop · <b>right-click</b>: GPS input settings</td></tr>
<tr><td width="230"><b>Coloured icons on the right</b></td><td>show / hide each section</td></tr>
<tr><td width="230"><b>Bottom bar</b></td><td>point at it when it is amber or red: it says which source failed and why</td></tr>
</table>

<h3>Each section</h3>
<table>
<tr><td width="230"><b>WIND title</b></td><td>switches 10 m ↔ 50 m</td></tr>
<tr><td width="230"><b>CURRENT title</b></td><td>Copernicus account (log in / status)</td></tr>
<tr><td width="230"><b>TIDE title</b></td><td>tide calibration and tide source</td></tr>
<tr><td width="230"><b>Local time (top right)</b></td><td>switches Local ↔ UTC in the whole widget</td></tr>
<tr><td width="230"><b>Source name (right)</b></td><td>opens that data source at this point in the browser</td></tr>
<tr><td width="230"><b>Click a value</b> (e.g. Gusts, Swell, Wind sea)</td><td>switches that item off / on <b>everywhere
at once</b>: its curve, its mark on the map, its line under the map and in the strip. Here the value stays, dimmed:
click it again to switch it back on (Menu ▸ Sections does the same)</td></tr>
<tr><td width="230"><b>⧉ icon</b> · <b>✕</b></td><td>pop the section out / dock it back · close it (back from Menu ▸ Sections)</td></tr>
<tr><td width="230"><b>Drag a section</b></td><td>by its top strip (or up/down on the chart): reorder inside the box, or drop it outside to pop it out</td></tr>
<tr><td width="230"><b>Popped-out section</b></td><td>drop it in a <b>screen corner</b>: it fills that quarter · <b>double-click</b>: quarter ↔ back ·
drag it onto its place in the box to dock it</td></tr>
<tr><td width="230"><b>Gap between sections</b></td><td>drag: more room for one · <b>double-click</b>: all the same size again</td></tr>
</table>

<h3>Charts</h3>
<table>
<tr><td width="230"><b>Move the mouse</b></td><td>cursor with the values at that time (in every section when linked — chain icon)</td></tr>
<tr><td width="230"><b>Wheel</b></td><td>next / previous day</td></tr>
<tr><td width="230"><b>Ctrl + wheel</b></td><td>hour by hour</td></tr>
<tr><td width="230"><b>Shift + wheel</b></td><td>zoom in / out around the mouse</td></tr>
<tr><td width="230"><b>Drag sideways</b></td><td>zoom to that stretch of time</td></tr>
<tr><td width="230"><b>Double-click</b></td><td>out of the zoom: whole day again</td></tr>
<tr><td width="230"><b>‹ ›</b> at the edges</td><td>day by day (half a window when zoomed)</td></tr>
</table>

<p><b>Something odd with the windows?</b> Press <b>Ctrl+Shift+F12</b> (or Help ▸ Report a window problem) right after it happens: it saves what the windows did in the last 30 seconds, and a screenshot, in the <i>Metocean_reports</i> folder of your user folder. Send that file — no need to explain.</p>

<h3>Compact strip</h3>
<table>
<tr><td width="230"><b>Mouse over it</b></td><td>the box (with the map) opens beside it — or <b>the map only</b>, as chosen in Window ▸ Layout ▸ Compact strip ▸ On hover, show; move away and it folds</td></tr>
<tr><td width="230"><b>The map</b></td><td>free, like the box: it comes out where you last left it, with its size — with the box and alone, each its own spot (menu ▸ Charts and map ▸ <i>Put the map back beside…</i> to undo) · map only: <b>—</b> folds it at once</td></tr>
<tr><td width="230"><b>Drag</b> · <b>edges</b></td><td>move it · resize it</td></tr>
<tr><td width="230"><b>Wheel</b></td><td>more / less transparent (5 % steps)</td></tr>
<tr><td width="230"><b>Double-click</b></td><td>back to the normal box</td></tr>
</table>

<h3>Metocean map</h3>
<table>
<tr><td width="230"><b>Wheel on the map</b></td><td>forward / back in the forecast, smoothly: 20 min per notch (<b>Shift</b>: 6 h); the box follows · <b>Ctrl + wheel</b>: radius of the map (km) · <b>double-click</b>: default radius</td></tr>
<tr><td width="230"><b>← →</b> (box or map)</td><td>1 h forward / back (<b>Shift</b>: 1 day) · <b>Esc</b> or click on CURSOR: back to now</td></tr>
<tr><td width="230"><b>Mini map</b></td><td>shrink the map (round: under ~480 px) and the texts go away: only the vectors, the north and coloured marks on the rim where each force comes from · <b>hover</b> it to read the time and the values · <b>double-click</b> it: full screen; double-click again: back to the mini · make it bigger again and everything comes back</td></tr>
<tr><td width="230"><b>☰ — ×</b> (box and map)</td><td>menu · minimize that window (the other stays; minimizing the last one minimizes all) · close. The taskbar brings everything back</td></tr>
<tr><td width="230"><b>Heading pill</b></td><td>NMEA / GPS or MAN (manual) · <b>click the value</b> to type it (Enter = apply, Esc = cancel) ·
<b>wheel</b> over it: ±5° (manual)</td></tr>
<tr><td width="230"><b>Click or drag on the rose</b></td><td>(manual) points the bow there</td></tr>
<tr><td width="230"><b>GPS chip</b> (bottom right)</td><td>follow the vessel or stop</td></tr>
<tr><td width="230"><b>Line between map and values</b></td><td>drag: more map or more values · <b>double-click</b>: default</td></tr>
<tr><td width="230"><b>Icons in its title bar</b></td><td>show / hide the map or the values</td></tr>
<tr><td width="230"><b>Drag the map</b> next to the box</td><td>it sticks to that side and follows the box</td></tr>
<tr><td width="230"><b>Drag the map</b> away from the box</td><td>it stays exactly where you drop it (menu: <i>Map stuck to the box</i> to stick it again)</td></tr>
</table>

<h3>Windows of settings</h3>
<table>
<tr><td width="230"><b>Send data by UDP</b></td><td>tick the data and <b>drag</b> them to change the order; changes apply at once</td></tr>
<tr><td width="230"><b>UDP: Send every…</b></td><td>every second is best if the other program records on a hot key (it always has the latest value); minutes go on the clock (:00, :15…). The text file has its own interval (5, 15, 30 min)</td></tr>
<tr><td width="230"><b>Enter</b> · <b>Esc</b></td><td>the main button · close</td></tr>
</table>
"""),
], "es": [
("Cómo se lee", """
<h2>Cómo se lee el widget</h2>
<p>Todas las secciones funcionan igual: si sabes leer una, sabes leer las cuatro.</p>
<h3>La línea grande de arriba</h3>
<p>El <b>valor de ahora</b>, su unidad y su dirección, p. ej. <b>Wind 8.6 kn E 085°</b>.
Las líneas grises pequeñas de debajo dan detalle (rachas, mar de fondo, próxima pleamar…).</p>
<h3>El gráfico</h3>
<ul>
<li>La <b>línea vertical brillante</b> es <i>ahora</i>. A la izquierda, el pasado reciente; a la derecha, el pronóstico.</li>
<li>Las <b>flechas</b> bajo la curva muestran la dirección en cada momento.</li>
<li><b>Max</b> marca el valor más alto del periodo mostrado.</li>
<li>Menú ▸ Appearance ▸ <b>Grid lines</b> enciende o apaga las líneas guía verticales (horas) y horizontales (valores).</li>
<li>Al mostrar varios días, un día sí y otro no tiene un <b>tono de fondo</b> algo distinto, para ver dónde empieza cada uno.</li>
<li>Con <b>‹ ›</b> en los bordes del gráfico recorres día a día el pronóstico de 7 días.</li>
</ul>
<h3>Zoom</h3>
<ul>
<li><b>Arrastra de lado</b> sobre un gráfico para seleccionar un tramo de tiempo: el gráfico se acerca a él y las horas del eje se adaptan (hasta cada 15 minutos).</li>
<li>La <b>rueda del ratón</b> pasa un día adelante o atrás (hacia abajo = día siguiente). Con zoom, muestra las mismas horas del día siguiente o anterior.</li>
<li><b>Ctrl + rueda</b> corre el gráfico hora a hora (de 15 a 30 min con zoom cerrado).</li>
<li><b>Shift + rueda</b> acerca y aleja alrededor del cursor.</li>
<li>Con zoom, <b>‹ ›</b> corren la ventana media anchura.</li>
<li><b>Doble clic</b> en el gráfico vuelve al día entero.</li>
<li>Para sacar una sección de la caja, arrástrala <b>hacia arriba o abajo</b> (o desde su parte de arriba).</li>
</ul>
<h3>Límites de seguridad</h3>
<p>Menú ▸ <b>Safety limits…</b> fija los límites del proyecto (viento, rachas, <b>Beaufort</b>, corriente, olas,
<b>estado de la mar</b>, marea por encima / por debajo). Beaufort y estado de la mar son la fuerza / el estado máximo
permitido (p. ej. 5 y 4).
Cuando un valor pasa su límite, el tramo de la curva que lo pasa, el valor de ahora y los valores del cursor se ponen en
<b style="color:@err@">rojo</b>, y una línea roja discontinua marca el límite en el gráfico, con su valor en la escala.</p>
<h3>Sin señal</h3>
<p>El pronóstico de 7 días queda guardado en el ordenador: sin conexión el widget sigue funcionando con él y
reintenta solo cada 2 minutos. El encabezado muestra entonces <b>⚠ OFFLINE</b>, de cuándo son los datos y su
antigüedad (gris → ámbar a las 6 h → rojo a las 24 h), y a qué distancia está el punto de los datos si el barco se
ha movido. Con señal y siguiendo el GPS, se descargan datos nuevos cada vez que el barco se mueve 3 km (como mucho
una vez por minuto). La marea de un puerto analizado con TotalTide se calcula en el ordenador: no necesita señal.</p>
<h3>Lo frescos que son los datos</h3>
<p>La barra de abajo dice cuándo se descargó el pronóstico y hace cuánto (<b>Updated 12:46 · 34 min ago</b>);
se pone ámbar si una descarga va con retraso y roja pasadas 6 h. Los modelos sacan pasadas nuevas pocas veces al día:
Menú ▸ <b>Download new forecast every</b> 30 min es suficiente (15 min · 30 min · 1 h · 3 h); los valores de «ahora»
se recalculan igualmente cada minuto. Las corrientes de Copernicus (una vez al día) se descargan cada 3 h.
Si un servidor no contesta (oleaje y marea, viento o Copernicus), se mantienen sus datos anteriores hasta 12 h y la
barra de abajo lo dice en ámbar (<b>⚠ waves &amp; tide from 10:15</b>); al pasar el ratón se ve el motivo.
Si se corta la conexión se reintenta enseguida una vez y después cada 2 minutos.</p>
<h3>Hora local o UTC</h3>
<p>Menú ▸ <b>Times in</b> ▸ Local o UTC. Los gráficos, las fechas, las horas de pleamar/bajamar y el cursor siguen esa elección;
el reloj de arriba de cada sección muestra esa hora primero y la otra debajo.</p>
<h3>Secciones enlazadas o independientes</h3>
<p>El <b>icono de cadena</b> del encabezado (o Menú ▸ Link all sections) decide si las secciones se mueven juntas.
<b>Enlazadas</b>: cambiar de día o hacer zoom en una sección hace lo mismo en todas, y el cursor marca el mismo instante en todas.
<b>Desenlazadas</b> (cadena rota): cada sección tiene su propio día y zoom — p. ej. la marea de mañana mientras el viento sigue en hoy.</p>
<h3>El cursor</h3>
<p>Pasa el ratón por cualquier gráfico: una línea lo sigue y la barra de fecha muestra ese
momento en <b>hora local</b>. Los valores de arriba de cada sección pasan a ser los de ese instante
(en un tono más claro), con dirección, periodo y todo lo demás; al quitar el ratón vuelven a los de
<b>ahora</b>.</p>
<h3>Colocar la caja</h3>
<ul>
<li>Arrastra el encabezado para moverla; se imanta a los bordes de la pantalla. Suéltala en el borde de arriba o de abajo y se pone horizontal; en el izquierdo o el derecho, vertical.</li>
<li>Doble clic en el encabezado: se ajusta al borde derecho de la pantalla.</li>
<li>Borde fino de la caja → cambia su tamaño. Línea fina entre dos secciones → cambia su altura (doble clic: reparte el espacio por igual).</li>
<li>Clic derecho en cualquier sitio para el menú.</li>
</ul>
"""),
("Viento", """
<h2 style="color:@wind@">Viento (Wind)</h2>
<p>Viento a 10 m sobre el mar, en <b>nudos</b> (1 kn = 1,852 km/h ≈ 0,5 m/s).</p>
<h3>Medio y rachas</h3>
<p><b>Wind</b> es la velocidad media (promedio de 10 minutos). <b>Gusts</b> (rachas) son los
picos cortos que hay que esperar por encima. Para izados con grúa, trabajo en cubierta o
botes pequeños, mira las rachas.</p>
<h3>10 m o 50 m</h3>
<p>Los pronósticos dan el viento a <b>10 m</b> sobre el mar — el estándar internacional, el de Windy, las boyas
y los partes meteorológicos. Más arriba hay menos rozamiento con el mar, así que el viento es <b>más fuerte</b>:
a <b>50 m</b> (cubierta, puente, pluma de la grúa) suele soplar entre un <b>15 y un 25 % más</b>.</p>
<ul>
<li><b>WIND 10 m</b>: para comparar con pronósticos, Windy o partes meteorológicos.</li>
<li><b>WIND 50 m</b>: más parecido a lo que se siente en una cubierta alta, una plataforma o una grúa — úsalo para
izados y trabajos en altura. (Menú ▸ Sections ▸ Wind ▸ Wind height.)</li>
</ul>
<p style="color:@dim@">Cómo se calcula el de 50 m: el widget toma el viento del modelo a 10 m y a 100 m (ECMWF; 80 m si no
hay) y sigue el perfil logarítmico del viento entre los dos, hora a hora. Sin datos altos usa la regla estándar
de mar abierto (≈ +20 %). Las rachas se escalan con el mismo factor y la dirección no cambia.</p>
<h3>Escala Beaufort (Bft)</h3>
<p>Debajo del viento: <b>Bft 4</b>, la fuerza Beaufort (0–12) del viento medio <b>a 10 m</b> — también cuando el
widget muestra 50 m, porque la escala se define a 10 m. Es la de ahora o la del instante del cursor.
3 Flojo 7–10 kn · 4 Bonancible 11–16 · 5 Fresquito 17–21 · 6 Fresco 22–27 · 7 Frescachón 28–33 ·
8 Temporal 34–40 · 9 Temporal fuerte 41–47 · 10 Temporal duro 48–55. En Safety limits se puede poner un Beaufort máximo.</p>
<h3>Dirección: de DÓNDE viene</h3>
<p>El viento se nombra por donde <b>viene</b>. <b>Wind N 000°</b> sopla del norte hacia el sur.
Las flechas del gráfico apuntan hacia donde se mueve el aire.</p>
<table>
<tr><td><b>0–10 kn</b></td><td>flojo — mar en calma, rizos</td></tr>
<tr><td><b>11–16 kn</b></td><td>moderado — olas pequeñas, borreguillos frecuentes</td></tr>
<tr><td><b>17–21 kn</b></td><td>fresquito — olas moderadas, muchos borreguillos</td></tr>
<tr><td><b>22–27 kn</b></td><td>fresco/fuerte — olas grandes, rociones</td></tr>
<tr><td><b>28 kn +</b></td><td>frescachón y más</td></tr>
</table>
"""),
("Corriente", """
<h2 style="color:@cur@">Corriente (Current)</h2>
<p>El movimiento horizontal del agua en superficie, en <b>nudos</b>.</p>
<h3>Dirección: HACIA DÓNDE va</h3>
<p>Es al revés que el viento y las olas. La corriente se nombra por donde <b>va</b>:
<b>Current S 182°</b> significa que el agua corre <b>hacia el sur</b>. Una boya suelta en el
agua derivaría en esa dirección. Es la misma convención que Windy y las cartas náuticas.</p>
<p style="color:@dim@">Regla fácil: viento y olas <b>vienen de</b> · la corriente <b>va hacia</b>.</p>
<h3>Corriente total y de marea</h3>
<ul>
<li><b>Total current</b> = todo lo que hace realmente el agua: la corriente de marea + la
circulación general del océano (deriva del monzón, corrientes costeras) + la deriva que
producen las olas.</li>
<li><b>Tidal current</b> = solo la parte que viene de la marea. Gira con la marea, más o menos
cada 6 horas, y es más fuerte hacia media marea.</li>
</ul>
<p>La diferencia entre las dos es la deriva constante, la que no gira con la marea.</p>
<h3>Repunte (slack water)</h3>
<p>Cuando la corriente de marea gira, la velocidad baja casi a cero durante un rato: es el
<b>repunte</b>, normalmente el mejor momento para buceo, ROV o remolques.
Cerca del repunte la dirección cambia rápido y no significa mucho: compara direcciones
cuando la corriente es fuerte.</p>
<h3>Fuentes</h3>
<p>Con cuenta de <b>Copernicus</b> el widget usa Mercator SMOC (1/12°, horario), que da por
separado la corriente total y la de marea. Sin ella usa Open-Meteo (la misma familia de
modelos) y estima él mismo la parte de marea.</p>
"""),
("Olas", """
<h2 style="color:@wave@">Olas (Waves)</h2>
<h3>Hs — altura significativa</h3>
<p>La altura del mar, en metros, tal como la estimaría un observador con experiencia: la media
del tercio más alto de las olas. Las olas sueltas varían mucho: más o menos <b>1 de cada 7</b>
es más alta que Hs, y la ola más alta en una hora puede llegar a <b>el doble de Hs</b>.</p>
<h3>Estado de la mar (SS)</h3>
<p>Debajo de las olas: <b>SS 3 Slight</b>, el estado de la mar de la OMM (código 3700, escala Douglas, 0–9) a partir de
Hs — el de ahora o el del instante del cursor. 2 Rizada ≤ 0,5 m · 3 Marejadilla ≤ 1,25 m · 4 Marejada ≤ 2,5 m ·
5 Fuerte marejada ≤ 4 m · 6 Gruesa ≤ 6 m · 7 Muy gruesa ≤ 9 m. En Safety limits se puede poner un estado máximo.</p>
<h3>Periodo</h3>
<p>Los segundos entre dos crestas. Un periodo largo (12 s o más) es un mar de fondo largo y
potente que hace cabecear y balancear al barco aunque parezca bajo; un periodo corto
(menos de 6 s) es un mar local picado.</p>
<h3>Mar de fondo y mar de viento</h3>
<ul>
<li><b>Wind sea</b> (mar de viento): olas levantadas por el viento que sopla <i>aquí y ahora</i>. Cortas y empinadas.</li>
<li><b>Swell</b> (mar de fondo): olas que llegan de lejos, de tormentas distantes. Largas y regulares.</li>
<li><b>Total sea</b>: las dos juntas — el mar que de verdad ves.</li>
</ul>
<h3>Dirección: de DÓNDE vienen</h3>
<p>Como el viento: <b>Swell SW 225°</b> viene del suroeste.</p>
<h3>Ola máxima esperable</h3>
<p>Debajo del valor principal: <b>Max ≈ 1.3 m in 3 h</b>. Hs es la altura <i>significativa</i>
(más o menos la media del tercio de olas más altas), no la ola más alta. En 3 horas del mismo mar
son normales olas sueltas de unas 1.9 × Hs (estadística de Rayleigh). Útil para lanzar o recoger
equipos; una ola aún mayor es posible, pero rara.</p>
<h3>Mar cruzada</h3>
<p>Cuando el swell y el mar de viento son <b>importantes los dos</b> (el menor, al menos la mitad
de alto que el mayor y de 0.2 m o más) y llegan con <b>más de 45° de diferencia</b>, el widget
dice <b>0.7 m · Crossed sea</b>. La altura sigue siendo la total (la de tus límites), pero la
dirección y el periodo medios se ocultan: son una media de dos mares y no corresponden a ninguna
ola real. Mira las líneas Swell y Wind sea, que se ven más claras. En el gráfico las flechas de
dirección pasan a ser dos en aspa (swell y mar de viento, con sus colores); en el mapa la marca
del total se atenúa y destacan los dos mares reales.
Los tres límites (ángulo, cuánto debe medir el mar menor, altura mínima) se cambian en
<b>menú ▸ Crossed sea</b>, o se puede apagar el aviso.</p>
"""),
("Marea — cómo se calcula", """
<h2 style="color:@tide@">Marea — cómo se calcula</h2>
<p>La marea parece complicada, pero se construye con unas pocas ideas muy sencillas.
Aquí van, de una en una.</p>

<h3>1 · La Luna tira del mar</h3>
<p>La Luna atrae el océano un poco más en el lado de la Tierra que mira hacia ella, y un poco
menos en el lado contrario. El resultado son <b>dos abultamientos de agua</b>: uno bajo la Luna
y otro en el lado opuesto. La Tierra gira por debajo, así que cada costa pasa bajo un
abultamiento <b>dos veces al día</b>: dos pleamares y dos bajamares.</p>
<p>La Luna además avanza en su órbita, y la Tierra tarda <b>24 h 50 min</b> en volver a
tenerla de frente. Por eso la pleamar llega unos <b>50 minutos más tarde cada día</b>, y una
marea dura <b>12 h 25 min</b>.</p>

<h3>2 · El Sol hace lo mismo, pero más flojo</h3>
<p>El Sol forma sus propios dos abultamientos, más o menos la mitad de fuertes, con un periodo
de <b>12 h</b> exactas.</p>
<ul>
<li><b>Luna nueva y llena</b>: Sol y Luna tiran en línea → sus abultamientos se suman → <b>mareas vivas</b> (mucha carrera).</li>
<li><b>Cuartos</b>: tiran en ángulo recto → se anulan en parte → <b>mareas muertas</b> (poca carrera).</li>
</ul>
<p>Las vivas vuelven cada <b>14,8 días</b>: justo lo que tardan la marea de 12 h 25 min y la de
12 h en volver a ir al paso.</p>

<h3>3 · La marea es un acorde de notas</h3>
<p>Esta es la idea clave. Cada uno de estos efectos es una onda perfectamente regular, como
una nota musical. La marea que ves son <b>todas las notas sonando a la vez</b>. Los
oceanógrafos llaman a cada nota una <b>componente armónica</b>:</p>
<table>
<tr><th>Nota</th><th>Periodo</th><th>De dónde sale</th></tr>
<tr><td><b>M2</b></td><td>12,42 h</td><td>la Luna — casi siempre la nota más fuerte</td></tr>
<tr><td><b>S2</b></td><td>12,00 h</td><td>el Sol</td></tr>
<tr><td><b>N2</b></td><td>12,66 h</td><td>la distancia de la Luna cambia (más cerca → más fuerte)</td></tr>
<tr><td><b>K1, O1</b></td><td>23,9 h, 25,8 h</td><td>Luna y Sol están al norte o al sur del ecuador → una marea del día es más alta que la otra</td></tr>
<tr><td><b>M4, MS4…</b></td><td>≈ 6 h</td><td>el agua poco profunda deforma la onda (sube rápido, baja despacio)</td></tr>
</table>
<p align="center"><img src="chord_es.png"></p>
<p>La <b>velocidad</b> de cada nota se conoce con exactitud por la astronomía, para cualquier
fecha pasada o futura. Lo que la astronomía <i>no</i> puede decir es lo <b>fuerte</b> que suena
cada nota en un puerto concreto, ni con cuánto <b>retraso</b> llega. Eso depende de la
profundidad, la forma de la costa y el fondo. Esos dos números por nota —
<b>amplitud</b> y <b>fase</b> — son la "huella dactilar" del puerto, y no cambian nunca.</p>

<h3>4 · Cómo aprende el widget un puerto</h3>
<p>Pegas <b>30 días de alturas horarias de TotalTide</b> (Menú ▸ Tide ▸ Calibrate tide).
Son unas 720 alturas. El widget hace lo mismo que un técnico de sonido con su mesa de mezclas:
para cada nota busca el volumen (amplitud) y el momento (fase) que, sumados todos, reproducen
esas 720 alturas lo mejor posible. En matemáticas se llama <b>ajuste por mínimos
cuadrados</b>, y tiene una única mejor respuesta.</p>
<ul>
<li><b>¿Por qué 30 días?</b> M2 y S2 son notas muy parecidas (12,42 h y 12,00 h). Para
distinguirlas hay que escuchar hasta que se desfasen un ciclo entero: 14,8 días. M2 y N2
necesitan 27,6 días. Con 30 días el widget separa limpiamente las notas principales. Con menos
días usa menos notas, y ata las pequeñas a una vecina grande con su proporción astronómica
(por ejemplo K2 = 0,27 × S2, P1 = 0,33 × K1).</li>
<li><b>¿Por qué cada hora?</b> Para ver una nota hacen falta al menos dos muestras por periodo.
Con datos horarios se ven todas las notas más lentas que 2 horas: todas las importantes.</li>
</ul>
<p>Al terminar, el widget te dice el <b>error RMS</b>: a qué distancia media está su curva de
las alturas de TotalTide que le diste. Por debajo de 5 cm es excelente.</p>

<h3>5 · La corrección de 18,6 años</h3>
<p>La órbita de la Luna se tambalea despacio y completa un ciclo cada <b>18,6 años</b>. Por eso
algunas notas suenan un poco más fuerte o más flojo de un año a otro (M2 ±4 %, K1 ±11 %,
O1 ±19 %). El widget corrige cada nota para la fecha exacta (los "factores nodales"), así que
un puerto aprendido este mes sigue prediciendo bien el año que viene.</p>

<h3>6 · La predicción</h3>
<p>Para cualquier momento, el widget suma todas las notas:</p>
<p style="margin-left:14px"><b>altura = nivel medio + nota₁ + nota₂ + … + nota₃₀</b></p>
<p>Ejemplo a las 10:00: nivel medio 2,10 m, M2 +1,20, S2 +0,40, K1 −0,15, O1 +0,08, el resto
+0,02 → <b>3,65 m</b>. Repítelo cada pocos minutos y sale la curva del gráfico.</p>
<ul>
<li><b>HW / LW</b> (pleamar / bajamar) son simplemente las crestas y los valles de esa curva.</li>
<li><b>m/h</b> es lo rápido que sube (▲) o baja (▼) el agua; ≈ significa que está a punto de girar.</li>
<li>Las alturas son sobre el <b>datum de la carta</b> (Chart Datum), el mismo cero que TotalTide
y la carta náutica, así que se comparan directamente con las sondas.</li>
</ul>
<p>Es exactamente el método de TotalTide y de los anuarios oficiales de mareas. Por eso, con un
puerto analizado, el widget dibuja la misma curva que TotalTide, para cualquier fecha.</p>

<h3>7 · Sin puerto analizado</h3>
<p>Si no hay un puerto cerca, el widget usa un <b>modelo global de marea</b> (Open-Meteo). Su
forma es buena, pero puede ir algo adelantado o retrasado, ser algo más grande o pequeño, y su
cero es el nivel medio del mar, no el datum de la carta. Se corrige una vez en
<i>Calibrate tide</i> con tres números: <b>desfase horario</b> (minutos), <b>factor de
carrera</b> (×) y <b>desplazamiento de nivel</b> (m, al datum de la carta).</p>

<h3>8 · Qué estación, y la marea en TU posición</h3>
<p>La estación más cercana no siempre es la mejor. En una <b>bahía, un estuario o junto a un río</b> la
marea llega <b>más grande, más tarde y deformada</b> (sube rápido, baja lento): es la del sitio, no la
del mar abierto donde trabaja el barco. Por eso, en cada estación analizada a menos de
<b>""" + str(TIDE_REF_KM) + """ km</b>, el widget compara su marea con el modelo en el agua abierta de al
lado:</p>
<ul>
<li>✓ <b>costa abierta</b>: mismo tamaño (×0,7–1,4), misma hora (±""" + str(int(OPEN_LAG_MIN)) + """ min) y
curva sin deformar.</li>
<li>⚠ <b>abrigada</b>: amplificada o amortiguada, retrasada o deformada por el poco fondo. En Auto no se usa.</li>
</ul>
<p>En <b>Auto</b> toma la estación de <b>costa abierta</b> más cercana (el modelo si no hay ninguna).
Deja el ratón sobre el nombre de la estación, en la sección de marea, para ver todas y por qué.</p>
<p>Después la marea de la estación se <b>lleva a tu posición</b>. La marea no viaja en línea recta desde
la estación hasta ti, así que no es distancia ÷ velocidad: la onda llega del océano y avanza según las
líneas cotidales. El widget compara el <b>modelo</b> en la estación y en tu posición, por separado para
la marea de dos veces al día y la de una vez al día, y saca dos números: cuánto <b>antes o después</b>
llega la pleamar y cuánto <b>mayor o menor</b> es la carrera. Se aplican a las componentes de la
estación, que son las buenas. Como se compara el modelo consigo mismo, sus propios errores se cancelan
en buena parte. Con el GPS siguiendo al barco, se recalcula al moverte. Se ve como
<i>Station X → here · HW 12 min earlier · range ×0,86</i>. Se puede apagar en Menú ▸ Tide.</p>

<h3>Lo que una predicción de marea no incluye</h3>
<p>El tiempo. Viento fuerte y presión baja pueden subir (o bajar) el nivel real 10–50 cm
respecto a la predicción durante un rato: es la <b>marea meteorológica</b> (storm surge).
Una bajada de 10 hPa sube el mar unos 10 cm.</p>
"""),
("Ratón y teclado: trucos", """
<h2>Ratón y teclado: trucos</h2>
<p>Todo lo que hace el widget con clics, la rueda y arrastrando, sitio por sitio. Casi todo está también
en las ayudas emergentes: deja el ratón un segundo sobre cualquier cosa.</p>

<h3>En cualquier sitio</h3>
<table>
<tr><td width="230"><b>Clic derecho</b></td><td>el menú, desde la caja, una sección, la tira o el mapa</td></tr>
<tr><td width="230"><b>Señalar y esperar</b></td><td>cada icono, título y valor explica lo que hace</td></tr>
</table>

<h3>La caja</h3>
<table>
<tr><td width="230"><b>Arrastrar el encabezado</b></td><td>mueve la caja. Suéltala en un <b>borde de la pantalla</b> (una sombra
muestra dónde): arriba / abajo = secciones una al lado de otra a lo ancho; izquierda / derecha = apiladas, de arriba abajo</td></tr>
<tr><td width="230"><b>Doble clic en el encabezado</b></td><td>vuelve al borde derecho, apilada y de arriba abajo</td></tr>
<tr><td width="230"><b>Bordes y esquinas</b></td><td>cambiar el tamaño</td></tr>
<tr><td width="230"><b>Ratón arriba del todo</b></td><td>aparece el encabezado cuando se esconde solo (el icono de chincheta lo deja fijo)</td></tr>
<tr><td width="230"><b>Icono del calendario</b></td><td>clic: 1, 2, 3 o 7 días · <b>rueda encima</b>: más / menos días</td></tr>
<tr><td width="230"><b>Icono GPS</b></td><td>clic: seguir al barco o dejar de seguirlo · <b>clic derecho</b>: ajustes de la entrada GPS</td></tr>
<tr><td width="230"><b>Iconos de colores a la derecha</b></td><td>mostrar / ocultar cada sección</td></tr>
<tr><td width="230"><b>Barra de abajo</b></td><td>señálala cuando esté ámbar o roja: dice qué fuente falló y por qué</td></tr>
</table>

<h3>Cada sección</h3>
<table>
<tr><td width="230"><b>Título WIND</b></td><td>cambia 10 m ↔ 50 m</td></tr>
<tr><td width="230"><b>Título CURRENT</b></td><td>cuenta de Copernicus (iniciar sesión / estado)</td></tr>
<tr><td width="230"><b>Título TIDE</b></td><td>calibración y fuente de la marea</td></tr>
<tr><td width="230"><b>Hora local (arriba a la derecha)</b></td><td>cambia Local ↔ UTC en todo el widget</td></tr>
<tr><td width="230"><b>Nombre de la fuente (derecha)</b></td><td>abre esa fuente de datos en este punto, en el navegador</td></tr>
<tr><td width="230"><b>Clic en un valor</b> (p. ej. Gusts, Swell, Wind sea)</td><td>apaga / enciende ese dato <b>en todas
partes a la vez</b>: su curva, su marca en el mapa, su línea bajo el mapa y en la tira. Aquí el valor se queda,
atenuado: otro clic lo vuelve a encender (Menú ▸ Sections hace lo mismo)</td></tr>
<tr><td width="230"><b>Icono ⧉</b> · <b>✕</b></td><td>sacar la sección / devolverla · cerrarla (vuelve desde Menú ▸ Sections)</td></tr>
<tr><td width="230"><b>Arrastrar una sección</b></td><td>por su franja de arriba (o arriba/abajo sobre el gráfico): reordenar dentro de la caja, o soltarla fuera para sacarla</td></tr>
<tr><td width="230"><b>Sección suelta</b></td><td>suéltala en una <b>esquina de la pantalla</b>: ocupa ese cuarto · <b>doble clic</b>: cuarto ↔ vuelta ·
arrástrala a su hueco en la caja para devolverla</td></tr>
<tr><td width="230"><b>Hueco entre secciones</b></td><td>arrastrar: más sitio para una · <b>doble clic</b>: todas del mismo tamaño</td></tr>
</table>

<h3>Gráficos</h3>
<table>
<tr><td width="230"><b>Mover el ratón</b></td><td>cursor con los valores a esa hora (en todas las secciones si están enlazadas: icono de cadena)</td></tr>
<tr><td width="230"><b>Rueda</b></td><td>día siguiente / anterior</td></tr>
<tr><td width="230"><b>Ctrl + rueda</b></td><td>de hora en hora</td></tr>
<tr><td width="230"><b>Mayús + rueda</b></td><td>acercar / alejar alrededor del ratón</td></tr>
<tr><td width="230"><b>Arrastrar en horizontal</b></td><td>zoom a ese tramo de tiempo</td></tr>
<tr><td width="230"><b>Doble clic</b></td><td>salir del zoom: el día entero</td></tr>
<tr><td width="230"><b>‹ ›</b> en los bordes</td><td>de día en día (media ventana con zoom)</td></tr>
</table>

<p><b>¿Algo raro con las ventanas?</b> Pulsa <b>Ctrl+Shift+F12</b> (o Help ▸ Report a window problem) justo después: guarda lo que hicieron las ventanas en los últimos 30 segundos, y una captura, en la carpeta <i>Metocean_reports</i> de tu carpeta de usuario. Envía ese archivo, sin necesidad de explicar.</p>

<h3>Tira compacta</h3>
<table>
<tr><td width="230"><b>Ratón encima</b></td><td>se abre a su lado la caja (con el mapa) — o <b>solo el mapa</b>, según Window ▸ Layout ▸ Compact strip ▸ On hover, show; al apartarlo se recoge</td></tr>
<tr><td width="230"><b>El mapa</b></td><td>libre, como la caja: sale donde lo dejaste la última vez, con su tamaño — con la caja y solo, cada uno su sitio (menú ▸ Charts and map ▸ <i>Put the map back beside…</i> para deshacerlo) · solo el mapa: <b>—</b> lo recoge al momento</td></tr>
<tr><td width="230"><b>Arrastrar</b> · <b>bordes</b></td><td>moverla · cambiar su tamaño</td></tr>
<tr><td width="230"><b>Rueda</b></td><td>más / menos transparente (de 5 en 5 %)</td></tr>
<tr><td width="230"><b>Doble clic</b></td><td>vuelta a la caja normal</td></tr>
</table>

<h3>Mapa METOCEAN</h3>
<table>
<tr><td width="230"><b>Rueda sobre el mapa</b></td><td>adelante / atrás en el pronóstico, fluido: 20 min por golpe (<b>Shift</b>: 6 h); la caja lo sigue · <b>Ctrl + rueda</b>: radio del mapa (km) · <b>doble clic</b>: radio por defecto</td></tr>
<tr><td width="230"><b>← →</b> (caja o mapa)</td><td>1 h adelante / atrás (<b>Shift</b>: 1 día) · <b>Esc</b> o clic en CURSOR: volver a ahora</td></tr>
<tr><td width="230"><b>Mapa mini</b></td><td>encoge el mapa (redondo: menos de ~480 px) y se quitan los textos: solo los vectores, el norte y marcas de color en el filo de donde viene cada fuerza · <b>pasa el ratón</b> por encima para leer la hora y los valores · <b>doble clic</b>: a pantalla completa; otro doble clic: de vuelta al mini · agrándalo y vuelve todo</td></tr>
<tr><td width="230"><b>☰ — ×</b> (caja y mapa)</td><td>menú · minimizar esa ventana (la otra se queda; si minimizas la última, se minimiza todo) · cerrar. La barra de tareas lo devuelve todo</td></tr>
<tr><td width="230"><b>Pastilla del rumbo</b></td><td>NMEA / GPS o MAN (manual) · <b>clic en el valor</b> para escribirlo (Intro = aplicar, Esc = cancelar) ·
<b>rueda</b> encima: ±5° (manual)</td></tr>
<tr><td width="230"><b>Clic o arrastrar en la rosa</b></td><td>(manual) pone la proa hacia ahí</td></tr>
<tr><td width="230"><b>Pastilla GPS</b> (abajo a la derecha)</td><td>seguir al barco o dejar de seguirlo</td></tr>
<tr><td width="230"><b>Línea entre mapa y valores</b></td><td>arrastrar: más mapa o más valores · <b>doble clic</b>: por defecto</td></tr>
<tr><td width="230"><b>Iconos de su barra de título</b></td><td>mostrar / ocultar el mapa o los valores</td></tr>
<tr><td width="230"><b>Arrastrar el mapa</b> junto a la caja</td><td>se pega a ese lado y sigue a la caja</td></tr>
<tr><td width="230"><b>Arrastrar el mapa</b> lejos de la caja</td><td>se queda justo donde lo sueltas (menú: <i>Map stuck to the box</i> para volver a pegarlo)</td></tr>
</table>

<h3>Ventanas de ajustes</h3>
<table>
<tr><td width="230"><b>Send data by UDP</b></td><td>marca los datos y <b>arrástralos</b> para cambiar el orden; los cambios se aplican al momento</td></tr>
<tr><td width="230"><b>UDP: Send every…</b></td><td>cada segundo es lo mejor si el otro programa guarda con una tecla rápida (siempre tiene el último valor); los minutos van en hora redonda (:00, :15…). El archivo de texto tiene su propio intervalo (5, 15, 30 min)</td></tr>
<tr><td width="230"><b>Intro</b> · <b>Esc</b></td><td>el botón principal · cerrar</td></tr>
</table>
"""),
]}



def chord_image(lang, dpr=2.0):
    """Dibujo de la ayuda: dos notas (M2 de la Luna, S2 del Sol) y su suma → mareas vivas y muertas."""
    W, H = 560, 250
    img = QImage(int(W * dpr), int(H * dpr), QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(QColor(COL["panel2"]))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    es = lang == "es"
    L, R = 70, W - 12
    days = 15.0
    X = lambda d: L + (R - L) * d / days
    rows = [  # (y centro, escala px/m, nombre, color, función)
        (34, 13, "M2 · " + ("Luna" if es else "Moon"), COL["wave"], lambda t: 1.0 * math.cos(2 * math.pi * t / 12.42)),
        (78, 13, "S2 · Sol" if es else "S2 · Sun", COL["wind"], lambda t: 0.46 * math.cos(2 * math.pi * t / 12.0)),
        (170, 34, "M2 + S2" if es else "M2 + S2", COL["tide"],
         lambda t: math.cos(2 * math.pi * t / 12.42) + 0.46 * math.cos(2 * math.pi * t / 12.0))]
    f = QFont(FONTS['ui'])
    f.setPixelSize(11)
    p.setFont(f)
    for i, (yc, sc, name, col, fn) in enumerate(rows):
        p.setPen(QPen(QColor(COL["line"]), 1, Qt.DotLine))
        p.drawLine(QPointF(L, yc), QPointF(R, yc))
        path = QPainterPath()
        n = 1400
        for k in range(n + 1):
            d = days * k / n
            pt = QPointF(X(d), yc - sc * fn(d * 24))
            path.moveTo(pt) if k == 0 else path.lineTo(pt)
        p.setPen(QPen(QColor(col), 2.0 if i == 2 else 1.2))
        p.drawPath(path)
        p.setPen(QColor(col))
        p.drawText(QRectF(4, yc - 9, L - 10, 18), Qt.AlignRight | Qt.AlignVCenter, name)
    # envolvente de la suma y etiquetas vivas / muertas
    yc, sc = 170, 34
    p.setPen(QPen(QColor(COL["dim"]), 1, Qt.DashLine))
    for sgn in (1, -1):
        env = QPainterPath()
        for k in range(301):
            d = days * k / 300
            dphi = 2 * math.pi * d * 24 * (1 / 12.0 - 1 / 12.42)
            a = math.sqrt(1 + 0.46 ** 2 + 2 * 0.46 * math.cos(dphi))
            pt = QPointF(X(d), yc - sgn * sc * a)
            env.moveTo(pt) if k == 0 else env.lineTo(pt)
        p.drawPath(env)
    p.setPen(QColor(COL["fg"]))
    bf = QFont(f)
    bf.setBold(True)
    p.setFont(bf)
    spring, neap = ("VIVAS", "MUERTAS") if es else ("SPRINGS", "NEAPS")
    for d, txt in ((0.0, spring), (7.38, neap), (14.77, spring)):
        x = X(d)
        p.drawText(QRectF(x - 40, 112, 80, 14), Qt.AlignCenter, txt)
    p.setFont(f)
    p.setPen(QColor(COL["dim"]))
    for d in range(0, 16, 1):
        x = X(d)
        p.drawLine(QPointF(x, 214), QPointF(x, 218))
        if d % 2 == 0:
            p.drawText(QRectF(x - 15, 219, 30, 14), Qt.AlignCenter, str(d))
    p.drawText(QRectF(L, 233, R - L, 14), Qt.AlignCenter,
               "días · las dos notas se desfasan y se vuelven a juntar cada 14,8 días" if es else
               "days · the two notes drift apart and come back into step every 14.8 days")
    p.end()
    return img


class HelpDialog(Dialog):
    """Ayuda: temas a la izquierda, explicación a la derecha. Inglés / español."""
    def __init__(self, app, topic=0):
        super().__init__(app, "Help")
        self.lay.setSizeConstraint(QVBoxLayout.SetDefaultConstraint)
        self.setSizeGripEnabled(True)
        c = app.st.cfg
        self.lang = c.get("help_lang", "en") if c.get("help_lang") in HELP else "en"
        top = QHBoxLayout()
        self.title = self.label("", "title")
        top.addWidget(self.title)
        top.addStretch(1)
        self.lb = {}
        for code, txt in (("en", "English"), ("es", "Español")):
            b = QPushButton(txt)
            b.setCheckable(True)
            b.setMinimumWidth(92)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=code: self.set_lang(k))
            top.addWidget(b)
            self.lb[code] = b
        self.add(top)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.list = QListWidget()
        self.list.setFixedWidth(215)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setCursor(Qt.PointingHandCursor)
        self.list.currentRowChanged.connect(self.show_topic)
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(True)
        row.addWidget(self.list)
        row.addWidget(self.text, 1)
        self.add(row, 1)
        btns = self.buttons([("Close", self.close, True)])
        self.close_b = btns["Close"]
        self._base_css = self.styleSheet()
        self.retheme(render=False)
        for code in HELP:
            self.text.document().addResource(QTextDocument.ImageResource, QUrl(f"chord_{code}.png"),
                                             chord_image(code))
        self._topic = topic
        self.set_lang(self.lang)

    def retheme(self, render=True):
        """Colores de la paleta actual (también al cambiarla con la ayuda abierta)."""
        pass  # (from ui_dialogs import dialog_css: ya incluido)
        self._base_css = dialog_css()
        PN, LN, F = COL["panel2"], COL["line"], COL["fg"]
        self.setStyleSheet(self._base_css +
            f"QListWidget {{ background: {PN}; color: {F}; border: 1px solid {LN}; border-radius: 3px;"
            f" font-family: '{FONTS['ui']}'; font-size: 13px; padding: 4px; outline: none; }}"
            f"QListWidget::item {{ padding: 7px 8px; border-radius: 3px; }}"
            f"QListWidget::item:hover {{ background: {COL['hover']}; }}"
            f"QListWidget::item:selected {{ background: {COL['sel']}; color: {F}; }}"
            f"QTextBrowser {{ background: {PN}; color: {F}; border: 1px solid {LN}; border-radius: 3px;"
            f" padding: 6px 10px; }}"
            f"QPushButton:checked {{ background: {COL['wave']}; color: {COL['ink']}; font-weight: bold; }}"
            f"QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}"
            f"QScrollBar::handle:vertical {{ background: {COL['scroll']}; border-radius: 3px; min-height: 30px; }}"
            f"QScrollBar::handle:vertical:hover {{ background: {COL['wave']}; }}"
            f"QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}"
            f"QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}")
        self.text.document().setDefaultStyleSheet(
            f"body {{ font-family: '{FONTS['ui']}'; font-size: 13px; color: {F}; }}"
            f"h2 {{ font-size: 18px; margin: 4px 0 6px 0; }}"
            f"h3 {{ font-size: 14px; color: {mix(COL['fg'], COL['wave'], 0.45)}; margin: 14px 0 3px 0; }}"
            f"p, li {{ line-height: 135%; }}"
            f"td, th {{ padding: 3px 12px 3px 0; }}"
            f"th {{ color: {COL['dim']}; text-align: left; font-weight: normal; }}")
        if render:
            self.set_lang(self.lang)

    def set_lang(self, code):
        self.lang = code
        self.app.st.cfg["help_lang"] = code
        for k, b in self.lb.items():
            b.setChecked(k == code)
        title, close, _ = HELP_UI[code]
        self.title.setText(title)
        self.setWindowTitle(f"{APP_NAME} — {title}")
        self.close_b.setText(close)
        row = max(0, self.list.currentRow()) if self.list.count() else self._topic
        self.list.blockSignals(True)
        self.list.clear()
        for name, _ in HELP[code]:
            self.list.addItem(name)
        self.list.blockSignals(False)
        self.list.setCurrentRow(min(row, self.list.count() - 1))
        self.show_topic(self.list.currentRow())

    def show_topic(self, i):
        if i < 0:
            return
        html = HELP[self.lang][i][1]
        for k in ("wind", "cur", "wave", "tide", "dim", "err"):
            html = html.replace(f"@{k}@", COL[k])
        self.text.setHtml(html)
        self.text.verticalScrollBar().setValue(0)

    @classmethod
    def open_at(cls, app, topic):
        """Abre la ayuda en un tema (número de la lista)."""
        d = cls.open(app)
        d.list.setCurrentRow(max(0, min(topic, d.list.count() - 1)))
        return d

    def place(self):
        a = self.app.work_area(self.app.win)
        self.resize(min(860, a.width() - 40), min(640, a.height() - 60))
        box = self.app.win.geometry()
        x = box.left() - self.width() - 14
        if x < a.left():
            x = max(a.left() + 8, min(a.right() - self.width() - 8, box.right() + 14))
        self.move(x, max(a.top() + 8, min(box.top() + 20, a.bottom() - self.height() - 20)))

    def closeEvent(self, e):
        self.app.save()
        super().closeEvent(e)


class AboutDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, f"About {APP_NAME}")
        self.add(self.label(APP_NAME, "title"))
        self.add(self.label(f"Version {APP_VERSION}", "hint"))
        self.lay.addSpacing(8)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(4)
        for r, (k, v) in enumerate((("Author", APP_AUTHOR), ("Company", APP_COMPANY))):
            grid.addWidget(self.label(k, "hint"), r, 0)
            grid.addWidget(self.label(v, "bold"), r, 1)
        grid.setColumnStretch(2, 1)
        self.add(grid)
        self.lay.addSpacing(8)
        self.add(self.label("Wind, current, waves and tide for offshore work.\n"
                            "Data: Open-Meteo · Copernicus Marine (Mercator SMOC) · TotalTide harmonic analysis.",
                            "hint"))
        self.buttons([("Help…", self.help, False), ("Close", self.close, True)])

    def help(self):
        app = self.app
        self.close()
        QTimer.singleShot(120, lambda: HelpDialog.open(app))   # (tras cerrar About: encima de todo)

# ====================================================================== ui_report.py ===
class ExportDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Export data")
        d, c = app.st.data, app.st.cfg
        self.d = d
        off = d["off"]
        a, b = export_range(d)
        a = math.ceil((a + off) / 3600) * 3600 - off
        self.hours = list(range(int(a), int(b) + 1, 3600))
        labels = [fdate(t, off) for t in self.hours]
        self.now_i = min(range(len(self.hours)), key=lambda i: abs(self.hours[i] - d["now"]))
        self.add(self.label("Export data", "title"))
        self.add(self.label("Times are local at the point (UTC%+.1f)." % (off / 3600), "hint"))
        g = QGridLayout()
        self.c_from, self.c_to = QComboBox(), QComboBox()
        for cb in (self.c_from, self.c_to):
            cb.addItems(labels)
            cb.setMaxVisibleItems(16)
        g.addWidget(self.label("From", "bold"), 0, 0)
        g.addWidget(self.c_from, 0, 1)
        g.addWidget(self.label("To", "bold"), 1, 0)
        g.addWidget(self.c_to, 1, 1)
        self.add(g)
        pr = QHBoxLayout()
        for txt, h0, h1 in (("Next 24 h", 0, 24), ("Next 3 days", 0, 72), ("Past 24 h", -24, 0),
                            ("All available", None, None)):
            bt = QPushButton(txt)
            bt.clicked.connect(lambda _=False, h0=h0, h1=h1: self.preset(h0, h1))
            pr.addWidget(bt)
        pr.addStretch(1)
        self.add(pr)
        self.preset(0, 24)
        row = QHBoxLayout()
        row.addWidget(self.label("Every", "bold"))
        self.step = QButtonGroup(self)
        for h in (1, 3, 6):
            r = QRadioButton(f"{h} h")
            r.setProperty("v", h)
            r.setChecked(int(c.get("export_step", 1)) == h)
            self.step.addButton(r)
            row.addWidget(r)
        row.addStretch(1)
        self.add(row)
        self.add(self.label("Data", "bold"))
        saved = c.get("export_kinds") or [k for k, _ in EXPORT_KINDS]
        kg = QGridLayout()
        self.kinds = {}
        for i, (k, name) in enumerate(EXPORT_KINDS):
            cb = QCheckBox(name)
            cb.setChecked(k in saved)
            cb.setStyleSheet(f"color: {COL[k]}; font-weight: bold;")
            kg.addWidget(cb, i // 2, i % 2)
            self.kinds[k] = cb
        self.add(kg)
        self.add(self.label("Format", "bold"))
        self.fmt = QButtonGroup(self)
        for val, txt in (("xlsx", "Excel (.xlsx) — tables + charts"),
                         ("pdf", "PDF report — one page: charts, table, now values and sources"),
                         ("txt", "Text (.txt) — simple table")):
            r = QRadioButton(txt)
            r.setProperty("v", val)
            r.setChecked(c.get("export_fmt", "xlsx") == val)
            self.fmt.addButton(r)
            self.add(r)
        self.msg = self.add(self.label("", "hint", wrap=True))
        bs = self.buttons([("Open file", self.open_file, False), ("Close", self.close, False),
                           ("Export…", self.go, True)])
        self.op = bs["Open file"]
        self.op.setEnabled(False)
        self.path = None

    def preset(self, h0, h1):
        n = len(self.hours)
        i0 = 0 if h0 is None else max(0, min(n - 1, self.now_i + h0))
        i1 = n - 1 if h1 is None else max(i0, min(n - 1, self.now_i + h1))
        self.c_from.setCurrentIndex(i0)
        self.c_to.setCurrentIndex(i1)

    def go(self):
        app, c, d = self.app, self.app.st.cfg, self.d
        kinds = [k for k, _ in EXPORT_KINDS if self.kinds[k].isChecked()]
        if not kinds:
            say(self.msg, "Choose at least one type of data.", COL["err"])
            return
        i0, i1 = sorted((self.c_from.currentIndex(), self.c_to.currentIndex()))
        t0, t1 = self.hours[i0], self.hours[i1]
        step = self.step.checkedButton().property("v") if self.step.checkedButton() else 1
        ext = self.fmt.checkedButton().property("v") if self.fmt.checkedButton() else "xlsx"
        c.update(export_step=step, export_kinds=kinds, export_fmt=ext)
        app.save()
        off = d["off"]
        desk = os.path.join(os.path.expanduser("~"), "Desktop")
        name = "Marine_" + datetime.fromtimestamp(t0 + off, timezone.utc).strftime("%Y-%m-%d_%H%M") + "." + ext
        start = os.path.join(c.get("export_dir") or (desk if os.path.isdir(desk) else os.path.expanduser("~")), name)
        flt = {"xlsx": "Excel workbook (*.xlsx)", "pdf": "PDF report (*.pdf)", "txt": "Text file (*.txt)"}[ext]
        path, _ = QFileDialog.getSaveFileName(self, "Save export", start, flt)
        if not path:
            return
        if not path.lower().endswith("." + ext):
            path += "." + ext
        c["export_dir"] = os.path.dirname(path)
        app.save()
        tables = export_tables(d, kinds, t0, t1, step, c.get("tide_ref") or "MSL")
        lat, lon = d.get("pos") or (c["lat"], c["lon"])
        meta = [("Point", f"{c.get('name') or 'Selected point'} · {fpos(lat, lon)}"),
                ("Period", f"{fdate(t0, off)}  →  {fdate(t1, off)}"),
                ("Interval", f"every {step} h"),
                ("Time zone", f"local at the point, UTC{off / 3600:+.1f}"),
                ("Exported", fdate(time.time(), off)),
                ("Units", "speed kn · heights m · periods s · directions ° true (wind/waves: FROM, current: TO)")]
        say(self.msg, "Exporting…")
        if ext == "pdf":                                   # el informe se dibuja con Qt (hilo principal)
            try:
                make_pdf_report(app, path, kinds, t0, t1, step)
                self.finished_export(path, None)
            except Exception as e:                         # noqa: BLE001
                self.finished_export(path, str(e))
            return

        def work():
            try:
                if ext == "xlsx":
                    try:
                        import openpyxl  # noqa: F401
                    except ImportError:
                        self.app.bus.call.emit(lambda: say(self.msg, "Installing Excel support (openpyxl)…",
                                                         COL["cur"]))
                        app.pip_install("openpyxl")
                    write_xlsx(path, tables, meta)
                else:
                    write_txt(path, tables, meta)
                self.app.bus.call.emit(lambda: self.finished_export(path, None))
            except Exception as e:                             # noqa: BLE001
                err = str(e)
                self.app.bus.call.emit(lambda: self.finished_export(path, err))
        threading.Thread(target=work, daemon=True).start()

    def finished_export(self, path, err):
        if err:
            say(self.msg, f"Could not export: {err[:160]}", COL["err"])
            return
        say(self.msg, f"Saved ✓  {path}", COL["ok"])
        self.path = path
        self.op.setEnabled(True)

    def open_file(self):
        p = self.path
        if p and os.path.exists(p):
            try:
                if os.name == "nt":
                    os.startfile(p)                            # noqa: S606
                else:
                    subprocess.Popen(["xdg-open", p])
            except Exception as e:                             # noqa: BLE001
                say(self.msg, str(e), COL["err"])



# ============================================================ informe PDF ===
def chart_image(app, kind, t0, t1, w, h, scale=3.0):
    """Gráfico de una sección para el informe: el mismo dibujo del widget, en alta resolución."""
    st, d = app.st, app.st.data
    ch = Chart(kind, app)
    ch._force_win = (t0, t1)
    ch.resize(int(w), int(h))
    img = QImage(int(w * scale), int(h * scale), QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(scale)
    img.fill(qc(mix(COL["bg"], tint(COL[kind]), 0.7)))
    saved = (st.hover_t, st.pulse)
    st.hover_t, st.pulse = None, 0.0
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    try:
        if kind == "tide":
            ch._paint_tide(p, d, int(w), int(h), 1.0)
            ch._tide_dynamic(p, d, 1.0)
        else:
            ch._paint_series(p, d, int(w), int(h), 1.0)
            ch._series_dynamic(p, d, 1.0)
    finally:
        p.end()
        st.hover_t, st.pulse = saved
        ch.deleteLater()
    return img


def make_pdf_report(app, path, kinds, t0, t1, step):
    """Informe de una hoja (A4 apaisado): encabezado, valores de ahora, gráficos, tabla, fuentes."""
    from PySide6.QtGui import QPdfWriter, QPageSize, QPageLayout
    from PySide6.QtCore import QMarginsF
    st, d, c = app.st, app.st.data, app.st.cfg
    off = d["off"]
    pw = QPdfWriter(path)
    pw.setPageSize(QPageSize(QPageSize.A4))
    pw.setPageOrientation(QPageLayout.Landscape)
    pw.setPageMargins(QMarginsF(0, 0, 0, 0))
    pw.setResolution(300)
    pw.setTitle(f"Marine forecast report — {c.get('name') or 'Selected point'}")
    pw.setCreator(f"{APP_NAME} {APP_VERSION} · {APP_AUTHOR} · {APP_COMPANY}")
    p = QPainter(pw)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    sc = pw.resolution() / 72.0
    p.scale(sc, sc)                                       # a partir de aquí, unidades = puntos (1/72")
    PW, PH, M = 842.0, 595.0, 24.0
    NAVY, INK, GREY, LINE = "#0d1b2a", "#1d2b3a", "#6b7c8f", "#d5dde6"
    XL = {k: "#" + v for k, v in XL_COL.items()}          # colores oscuros (se leen sobre blanco)
    RED = "#c62828"

    def F(sz, bold=False):
        f = QFont(FONTS['ui'])
        f.setPointSizeF(sz / sc)                          # (el pintor ya está escalado a puntos)
        f.setBold(bold)
        return f

    def text(x, y, w, h, s, sz=8, bold=False, col=INK, align=Qt.AlignLeft | Qt.AlignVCenter):
        p.setFont(F(sz, bold))
        p.setPen(QColor(col))
        p.drawText(QRectF(x, y, w, h), align, s)

    def card(r, col):
        p.setPen(QPen(QColor(LINE), 0.6))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(r, 5, 5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(col))
        p.drawRoundedRect(QRectF(r.x(), r.y(), 3.2, r.height()), 1.6, 1.6)

    lat, lon = d.get("pos") or (c["lat"], c["lon"])
    p.fillRect(QRectF(0, 0, PW, PH), QColor("#f4f6f9"))

    # ---------------------------------------------------------------- encabezado
    p.fillRect(QRectF(0, 0, PW, 64), QColor(NAVY))
    p.fillRect(QRectF(0, 64, PW, 2.2), QColor(XL["wave"]))
    text(M, 9, 400, 12, "MARINE FORECAST REPORT", 7.5, True, "#8fb3d9")
    text(M, 21, 470, 22, c.get("name") or "Selected point", 16, True, "#ffffff")
    sst = f" · water {d['sst']:.1f} °C" if d.get("sst") is not None else ""
    text(M, 43, 470, 12, f"{fpos(lat, lon)}{sst}", 8.5, False, "#c9d6e3")
    tzname = "UTC" if c.get("tz") == "utc" else f"local, UTC{off / 3600:+.1f}"
    rows_h = [("Period", f"{fdate(t0, off)}  →  {fdate(t1, off)}"),
              ("Issued", f"{fdate(time.time(), off)}  ({tzname})"),
              ("Data", f"downloaded {fdate(d.get('data_t', d['now']), off)}"),
              ("Prepared by", f"{APP_AUTHOR} · {APP_COMPANY}")]
    for i, (k_, v_) in enumerate(rows_h):
        y = 9 + i * 12.5
        text(PW - M - 330, y, 70, 12, k_, 7.2, True, "#8fb3d9", Qt.AlignRight | Qt.AlignVCenter)
        text(PW - M - 254, y, 254, 12, v_, 7.6, False, "#ffffff")

    # ---------------------------------------------------------------- ahora
    y0 = 78
    cw = (PW - 2 * M - 3 * 8) / 4
    ws, wd, wg = d["wind"]
    z = d.get("wind_z", 10)
    ct, cd = d.get("cur_total"), d.get("cur_tide")
    hs, tp, dr = d["sea"]
    sw = d["swell"]
    ww = d.get("wind_wave") or (None, None, None)
    cx = crossed_at(d, d["now"])                 # mar cruzada: sin dirección ni periodo medios; las dos, abajo
    part = lambda lab, h_, t_, d_: (f"{lab} {fnum(h_, 1)} m {fnum(t_, 1)} s "     # noqa: E731
                                    f"{cardinal(d_) if d_ is not None else ''}").rstrip()
    wave_main = f"Hs {fnum(hs, 1)} m · crossed sea" if cx else f"Hs {fnum(hs, 1)} m  {fnum(tp, 1)} s  {fdir(dr)}"
    hm = hmax(hs, tp)
    if hm is not None:                           # ola máxima esperable (3 h)
        wave_main += f"  · max ≈ {fnum(hm, 1)} m"
    wave_sub = (part("Swell", *sw) + "  ·  " + part("Wind sea", *ww)) if cx else part("Swell", *sw)
    tn, rate = d.get("tide_now"), d.get("tide_rate")
    nxt = [e for e in d.get("tide_ext") or [] if e[0] > d["now"]][:2]
    cards = [
        ("wind", f"WIND {z} m", f"{fnum(ws, 1)} kn  {fdir(wd)}", f"Gusts {fnum(wg, 1)} kn",
         over(st, "wind", "wind", ws) or over(st, "wind", "gusts", wg)),
        ("cur", "CURRENT", f"{ct[0]:.2f} kn  {fdir(ct[1])}" if ct else "N/A",
         f"Tidal {cd[0]:.2f} kn {cardinal(cd[1])}" if cd else "",
         bool(ct) and over(st, "cur", "total", ct[0])),
        ("wave", "WAVES", wave_main, wave_sub, over(st, "wave", "total", hs)),
        ("tide", "TIDE", "N/A" if tn is None else f"{tn:+.2f} m  " + ("" if rate is None else (
            "≈ slack" if abs(rate) < 0.02 else f"{'▲' if rate > 0 else '▼'} {abs(rate):.2f} m/h")),
         "  ·  ".join(f"{kk} {local(t, off)} {v:.2f} m" for t, v, kk in nxt),
         over(st, "tide", None, tn))]
    for i, (kind, ttl, main, sub, alarm) in enumerate(cards):
        r = QRectF(M + i * (cw + 8), y0, cw, 50)
        card(r, XL[kind])
        text(r.x() + 11, r.y() + 5, cw - 16, 11, ttl + "  ·  NOW", 6.8, True, XL[kind])
        text(r.x() + 11, r.y() + 16, cw - 16, 18, main, 12, True, RED if alarm else INK)
        text(r.x() + 11, r.y() + 34, cw - 16, 11, sub, 7, False, GREY)

    # ---------------------------------------------------------------- gráficos
    top, bottom = y0 + 62, PH - 58
    kinds_c = [k for k in SECTION_ORDER if k in kinds]
    gx, gw = M, 470.0
    n = max(1, len(kinds_c))
    gap = 7
    gh = (bottom - top - gap * (n - 1)) / n
    units = {"wind": "kn", "cur": "kn", "wave": "m", "tide": "m"}
    for i, kind in enumerate(kinds_c):
        r = QRectF(gx, top + i * (gh + gap), gw, gh)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(mix(COL["bg"], tint(COL[kind]), 0.7)))
        p.drawRoundedRect(r, 5, 5)
        lab = {"wind": f"WIND {z} m", "cur": "CURRENT", "wave": "WAVES", "tide": "TIDE"}[kind]
        text(r.x() + 9, r.y() + 3, 200, 12, f"{lab}  ·  {units[kind]}", 7, True, COL[kind])
        ir = QRectF(r.x() + 2, r.y() + 15, r.width() - 4, r.height() - 17)
        img = chart_image(app, kind, t0, t1, ir.width() * 1.6, ir.height() * 1.6)
        p.save()
        path_c = QPainterPath()
        path_c.addRoundedRect(QRectF(r.x(), r.y(), r.width(), r.height()), 5, 5)
        p.setClipPath(path_c)
        p.drawImage(ir, img)
        p.restore()

    # ---------------------------------------------------------------- tabla
    tx = gx + gw + 12
    tw = PW - M - tx
    th_top = top
    max_rows = int((bottom - th_top - 70) // 11)
    stp = step
    while True:
        nrow = int((t1 - t0) // (stp * 3600)) + 1
        if nrow <= max_rows or stp >= 24:
            break
        stp = {1: 3, 3: 6, 6: 12, 12: 24}.get(stp, 24)
    tables = {tb["kind"]: tb for tb in export_tables(d, kinds, t0, t1, stp, c.get("tide_ref") or "MSL")}
    times = None
    for tb in tables.values():
        times = [r[0] for r in tb["rows"]]
        break
    times = times or []
    G = {"wind": XL["wind"], "cur": XL["cur"], "wave": XL["wave"], "tide": XL["tide"]}
    cols = [("Time", 76, None, None)]                     # (subtítulo, ancho, dato, grupo)
    if "wind" in tables:
        cols += [("Mean", 30, "wind", "wind"), ("Gust", 30, "gusts", "wind"), ("From", 46, "wdir", "wind")]
    if "cur" in tables:
        cols += [("Speed", 30, "cur", "cur"), ("To", 46, "cdir", "cur")]
    if "wave" in tables:
        cols += [("Hs", 26, "hs", "wave"), ("Tp", 22, "tp", "wave"), ("From", 46, "hdir", "wave")]
    if "tide" in tables:
        cols += [("Height", 40, "tide", "tide")]
    tot = sum(cc[1] for cc in cols)
    fx = (tw - 12) / tot
    cols = [(n_, w_ * fx, k_, g_) for n_, w_, k_, g_ in cols]
    card(QRectF(tx, th_top, tw, bottom - th_top), XL["wave"])
    text(tx + 10, th_top + 4, tw - 14, 12, f"FORECAST TABLE  ·  every {stp} h"
         + ("  (to fit one page)" if stp != step else ""), 6.8, True, XL["wave"])
    hy = th_top + 18
    gname = {"wind": f"WIND {z} m · kn", "cur": "CURRENT · kn", "wave": "WAVES · m, s", "tide": "TIDE · m"}
    x = tx + 6
    gi = 0
    while gi < len(cols):                                 # 1.ª fila: grupos, con su color
        g_ = cols[gi][3]
        gj = gi
        while gj + 1 < len(cols) and cols[gj + 1][3] == g_:
            gj += 1
        wg_ = sum(cc[1] for cc in cols[gi:gj + 1])
        if g_:
            p.fillRect(QRectF(x + 1, hy + 10.5, wg_ - 4, 0.9), QColor(G[g_]))
            text(x, hy, wg_ - 2, 10, gname[g_], 6.2, True, G[g_])
        x += wg_
        gi = gj + 1
    hy += 12
    p.fillRect(QRectF(tx + 4, hy, tw - 8, 11), QColor("#e9eef4"))
    x = tx + 6
    for nm, w_, key, g_ in cols:                          # 2.ª fila: qué es y su unidad
        text(x, hy, w_ - 2, 11, nm, 6.0, True, INK if key is None else GREY)
        x += w_
    avail = bottom - 62 - (hy + 12)
    rh = max(10.0, min(15.0, avail / max(1, len(times))))   # filas más altas si caben
    fs_t = min(6.9, 6.3 + (rh - 10) * 0.15)
    y = hy + 12

    def cell_vals(i):
        out = {}
        if "wind" in tables:
            rw = tables["wind"]["rows"][i]
            out["wind"], out["gusts"] = rw[1], rw[2]
            out["wdir"] = f"{rw[4]} {rw[3]:03.0f}" if rw[3] is not None else "—"
        if "cur" in tables:
            rc = tables["cur"]["rows"][i]
            out["cur"] = rc[1]
            out["cdir"] = f"{rc[3]} {rc[2]:03.0f}" if rc[2] is not None else "—"
        if "wave" in tables:
            rv = tables["wave"]["rows"][i]
            out["hs"], out["tp"] = rv[1], rv[2]
            out["hdir"] = ("crossed" if crossed(rv[4], rv[6], rv[7], rv[8]) else   # (mar cruzada: la media
                           f"{cardinal(rv[3])} {rv[3]:03.0f}" if rv[3] is not None else "—")   # no es real)
        if "tide" in tables:
            out["tide"] = tables["tide"]["rows"][i][1]
        return out
    alarm_of = {"wind": ("wind", "wind"), "gusts": ("wind", "gusts"), "cur": ("cur", "total"),
                "hs": ("wave", "total"), "tide": ("tide", None)}
    fmt = {"wind": 1, "gusts": 1, "cur": 2, "hs": 1, "tp": 0, "tide": 2}
    prev_day = None
    for i, tt in enumerate(times):
        if y + rh > bottom - 62:
            break
        if i % 2 == 0:
            p.fillRect(QRectF(tx + 4, y, tw - 8, rh), QColor("#f6f8fb"))
        day = tt.strftime("%a %d")
        if prev_day is not None and day != prev_day:          # cambio de día: línea fina
            p.fillRect(QRectF(tx + 4, y - 0.4, tw - 8, 0.8), QColor("#b9c6d4"))
        lbl = tt.strftime("%a %d %H:%M") if day != prev_day else tt.strftime("        %H:%M")
        prev_day = day
        vals = cell_vals(i)
        x = tx + 6
        for nm, w_, key, g_ in cols:
            if key is None:
                s_, col = lbl, INK
            else:
                v = vals.get(key)
                if isinstance(v, (int, float)):
                    s_ = f"{v:+.2f}" if key == "tide" else f"{v:.{fmt.get(key, 1)}f}"
                    a_ = alarm_of.get(key)
                    col = RED if a_ and over(st, a_[0], a_[1], v) else INK
                else:
                    s_, col = (v if v else "—"), GREY
            text(x, y, w_ - 2, rh, s_, fs_t, key is None or col == RED, col, Qt.AlignLeft | Qt.AlignVCenter)
            x += w_
        y += rh

    # pleamares / bajamares y límites, debajo de la tabla
    by = bottom - 58
    p.fillRect(QRectF(tx + 4, by - 2, tw - 8, 0.6), QColor(LINE))
    ext = [e for e in d.get("tide_ext") or [] if t0 <= e[0] <= t1][:8]
    if ext and "tide" in kinds:
        text(tx + 10, by, tw - 14, 10, "HIGH & LOW WATERS", 6.4, True, XL["tide"])
        s_ = "   ".join(f"{kk} {datetime.fromtimestamp(t + off, timezone.utc):%a %H:%M} {v:.2f} m"
                       for t, v, kk in ext)
        p.setFont(F(6.3))
        p.setPen(QColor(INK))
        p.drawText(QRectF(tx + 10, by + 10, tw - 16, 22), Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop, s_)
    lims = [f"{nm} {limit_of(st, kk, cc):g} {u}" for kk in LIMIT_ITEMS for cc, nm, u in LIMIT_ITEMS[kk]
            if limit_of(st, kk, cc) is not None]
    text(tx + 10, by + 33, tw - 14, 10, "SAFETY LIMITS", 6.4, True, RED)
    p.setFont(F(6.3))
    p.setPen(QColor(INK if lims else GREY))
    p.drawText(QRectF(tx + 10, by + 43, tw - 16, 14), Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop,
               "  ·  ".join(lims) + "   (values past a limit in red)" if lims else "None set")

    # ---------------------------------------------------------------- pie: fuentes
    fy = PH - 50
    p.fillRect(QRectF(0, fy, PW, 50), QColor("#e9eef4"))
    port = app.tide_port(c["lat"], c["lon"])
    tide_src = (f"harmonic analysis of TotalTide heights, port {port['name']} "
                f"(±{port.get('rms', 0) * 100:.0f} cm, {port.get('span_d', 0):.0f} days)" if port else
                "global tide model (Open-Meteo) with local calibration")
    xf = (d.get("tide_xfer") or {}).get("xfer")
    if port and xf:
        tide_src += (f", carried to this position with the model (HW {abs(xf['lag2']):.0f} min "
                     f"{'later' if xf['lag2'] > 0 else 'earlier'}, range ×{xf['r2']:.2f})")
    cur_src = ("Copernicus Marine — Mercator SMOC 1/12°, hourly" if d.get("cur_src") == "cmems" else
               "Open-Meteo Marine (tidal part estimated)")
    srcs = (f"Sources —  Wind: {d.get('wind_model') or 'ECMWF IFS'} via Open-Meteo, at {z} m"
            + (" (from the 10 m / 100 m profile)" if z != 10 else "")
            + f"  ·  Current: {cur_src}  ·  Waves: Open-Meteo Marine  ·  Tide: {tide_src}.")
    p.setFont(F(6.4))
    p.setPen(QColor(INK))
    p.drawText(QRectF(M, fy + 6, PW - 2 * M, 20), Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop, srcs)
    text(M, fy + 28, PW - 2 * M, 10,
         "Units: speed kn · heights m · periods s · directions ° true — wind and waves FROM, current TO.  "
         "Model forecast: not to be used as the sole source for navigation or operational decisions.",
         6.1, False, GREY)
    text(M, fy + 38, PW - 2 * M, 10, f"{APP_NAME} {APP_VERSION}  ·  {APP_AUTHOR}  ·  {APP_COMPANY}",
         6.1, True, GREY, Qt.AlignRight | Qt.AlignVCenter)
    p.end()

# ====================================================================== ui_compact.py ===
# ============================================================ modo compacto ===
class AllSegs(list):
    """2.ª línea cuyos datos deben verse TODOS (mar cruzada: swell y mar de viento): si no caben, la letra
    se encoge un poco antes de dejar alguno fuera."""


class StripCell(QWidget):
    """Una celda de la tira compacta, dibujada a mano para que la letra se adapte a su tamaño."""
    PAD_X = 10 + 7 + 8                 # borde de color + margen, hueco texto→flecha, margen derecho
    PAD_Y = 3
    BASE = (12, 19, 13)                # nombre, valor, segunda fila (px a escala 1)
    FIT_MIN = 0.78                     # 2.ª línea «todos a la vista»: la letra, como mucho, al 78 %

    def __init__(self, strip, kind):
        super().__init__(strip)
        self.strip, self.kind = strip, kind
        self.tag, self.tagcol = "", COL["dim"]
        self.val, self.valcol, self.sub, self.subcol, self.tw = "—", COL["fg"], "", COL["dim"], None
        self.mode, self.s = 3, 1.0
        self._nat = {}
        self.setMouseTracking(True)

    def set_data(self, tag, tagcol, val, valcol, sub, subcol, tw):
        """sub: texto, o [(texto, color)] — varios datos en la 2.ª línea, cada uno con su color."""
        segs = None
        fit = isinstance(sub, AllSegs)
        if isinstance(sub, (list, tuple)):
            segs = tuple(tuple(x) for x in sub)
            sub = " · ".join(t_ for t_, _c in segs)
        new = (tag, tagcol, val, valcol, sub, subcol, tw)
        if new == (self.tag, self.tagcol, self.val, self.valcol, self.sub, self.subcol, self.tw) \
                and segs == getattr(self, "segs", None) and fit == getattr(self, "fit_all", False):
            return False
        texts_changed = (tag, val, sub, fit) != (self.tag, self.val, self.sub, getattr(self, "fit_all", False))
        self.tag, self.tagcol, self.val, self.valcol, self.sub, self.subcol, self.tw = new
        self.segs, self.fit_all = segs, fit
        if texts_changed:
            self._nat = {}
        self.update()
        return texts_changed

    def set_scale(self, mode, s):
        if (mode, s) != (self.mode, self.s):
            self.mode, self.s = mode, s
            self.update()

    def _fonts(self, s):
        n, v, u = self.BASE
        return font(n * s, True, True), font(n * s, False), font(v * s, True, True), font(u * s, True)

    def _parts(self):
        name = TITLES[self.kind]
        return name, self.tag, self.val, self.sub

    def _right_units(self, mode):
        """Ancho (a escala 1) del hueco de la derecha: flecha, o el «—» de minimizar en la marea."""
        if self.kind == "tide":
            return 0.0
        return {3: 30.0, 2: 26.0, 1: 20.0, 0: 20.0}[mode]

    def natural(self, mode):
        """(ancho, alto) del contenido a escala 1 (sin márgenes fijos)."""
        if mode in self._nat:
            return self._nat[mode]
        fb, fn, fv, fs = self._fonts(4.0)                        # medido grande y dividido: más exacto
        mb, mn, mv, ms = (QFontMetricsF(f) for f in (fb, fn, fv, fs))
        name, tag, val, sub = self._parts()
        gap = 8 * 4.0
        w_name = mb.horizontalAdvance(name) + ((gap * 0.8 + mn.horizontalAdvance(tag)) if tag else 0)
        w_val, w_sub = mv.horizontalAdvance(val), (ms.horizontalAdvance(sub) if sub else 0)
        segs = getattr(self, "segs", None)
        if segs:                                  # varios datos debajo: el tamaño lo da el primero (el que
            w_sub = ms.horizontalAdvance(segs[0][0])     # manda); los demás, si caben
            if getattr(self, "fit_all", False):          # (todos a la vista: un poco más ancho si hace falta)
                w_sub = max(w_sub, ms.horizontalAdvance(sub) * self.FIT_MIN)
        if mode == 3:
            w = max(w_name, w_val, w_sub)
            h = mb.height() + mv.height() + ms.height() * 0.95
        elif mode == 2:
            w = max(w_name, w_val + (gap + w_sub if sub else 0))
            h = mb.height() + mv.height()
        else:
            w = mb.horizontalAdvance(name) + gap + w_val + (gap + w_sub if sub and mode == 1 else 0)
            h = mv.height()
        r = (w / 4.0 + self._right_units(mode), h / 4.0)
        self._nat[mode] = r
        return r

    def _arrow_rect(self):
        """Columna de la flecha, a la izquierda (junto a la barra de color), del alto de la celda."""
        rw = self._right_units(self.mode) * self.s
        return QRectF(self.width() - 8 - rw, 0, rw, self.height())

    def mousePressEvent(self, e):
        e.ignore()                                                  # el resto: lo maneja la tira

    def mouseMoveEvent(self, e):
        e.ignore()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        col = COL[self.kind]
        W, H = self.width(), self.height()
        par = self.parent()
        ga = par.glass_a() if hasattr(par, "glass_a") else GLASS["a"]      # (tira: la suya; cursor: la de la caja)
        if glass_theme():                                  # cristal: transparente, con un filo de luz arriba
            p.fillRect(self.rect(), qc("#ffffff", 0.40))  # (uniforme: sin sombras)
            p.fillRect(QRectF(3, 0, W - 3, 1), qc("#ffffff", 0.95))
        else:
            p.fillRect(self.rect(), bgq(mix(veil(ga), col, 0.04) if crystal(ga) else tint(col), a=ga))
        p.fillRect(QRectF(0, 0, 3, H), QColor(col))
        s, mode = self.s, self.mode
        fb, fn, fv, fs = self._fonts(s)
        mb, mn, mv, ms = (QFontMetricsF(f) for f in (fb, fn, fv, fs))
        name, tag, val, sub = self._parts()
        rr = self._arrow_rect()
        x0 = 10.0
        xr = rr.left() - 7 if rr.width() > 0 else W - 8             # límite derecho del texto
        gap = 8 * s

        def text(f, m, x, base, t, c, maxw=None):
            p.setFont(f)
            p.setPen(QColor(c))
            if maxw is not None and m.horizontalAdvance(t) > maxw:
                t = m.elidedText(t, Qt.ElideRight, max(0.0, maxw))
            glow_text(p, x, base, t, col, max(1.2, m.height() * 0.07), ga)    # halo «neón» (fondo transparente)
            p.setPen(QColor(c))
            p.drawText(QPointF(x, base), t)
            ends.append(x + m.horizontalAdvance(t))
            return ends[-1]

        ends = []

        def subtext(x, base, maxw):
            """La 2.ª línea: cada dato con su color, separados por «·» (si no cabe, se corta el último)."""
            segs = getattr(self, "segs", None)
            if not segs:
                return text(fs, ms, x, base, sub, self.subcol, maxw)
            f_, m_ = fs, ms
            if getattr(self, "fit_all", False) and maxw > 0 and ms.horizontalAdvance(sub) > maxw:
                # todos a la vista: la letra, algo menor (en píxeles enteros) y, si aún no caben, sin la «m»
                px0 = max(6, round(self.BASE[2] * s))
                px1 = max(6, math.ceil(self.BASE[2] * s * self.FIT_MIN))
                done = False
                for sg in (segs, tuple((t_.replace(TS + "m", ""), c_) for t_, c_ in segs)):
                    txt = " · ".join(t_ for t_, _c in sg)
                    for px in range(px0, min(px0, px1) - 1, -1):
                        f2 = fs if px == px0 else font(px, True)
                        m2 = QFontMetricsF(f2)
                        if m2.horizontalAdvance(txt) <= maxw:
                            segs, f_, m_, done = sg, f2, m2, True
                            break
                    if done:
                        break
            x_end = x + maxw
            for i, (t_, c_) in enumerate(segs):
                if i:                             # los siguientes, solo si caben enteros
                    if x + m_.horizontalAdvance(" · " + t_) > x_end:
                        break
                    x = text(f_, m_, x, base, " · ", COL["dim"])
                x = text(f_, m_, x, base, t_, c_, x_end - x)
            return x

        def name_tag(x, base):
            x = text(fb, mb, x, base, name, col, xr - x)
            if tag and x + gap * 0.8 < xr:
                text(fn, mn, x + gap * 0.8, base, tag, self.tagcol, xr - x - gap * 0.8)

        if mode == 3:
            hh = mb.height() + mv.height() + (ms.height() * 0.95 if sub else 0)
            y = (H - hh) / 2
            name_tag(x0, y + mb.ascent())
            y += mb.height()
            text(fv, mv, x0, y + mv.ascent(), val, self.valcol, xr - x0)
            y += mv.height()
            if sub:
                subtext(x0, y + ms.ascent(), xr - x0)
        elif mode == 2:
            hh = mb.height() + mv.height()
            y = (H - hh) / 2
            name_tag(x0, y + mb.ascent())
            y += mb.height()
            base = y + mv.ascent()
            x = text(fv, mv, x0, base, val, self.valcol, xr - x0)
            if sub and x + gap < xr:
                subtext(x + gap, base, xr - x - gap)
        else:
            base = (H - mv.height()) / 2 + mv.ascent()
            x = text(fb, mb, x0, base, name, col, xr - x0)
            x = text(fv, mv, x + gap, base, val, self.valcol, xr - x - gap)
            if sub and mode == 1 and x + gap < xr:
                subtext(x + gap, base, xr - x - gap)
        if self.kind != "tide" and self.tw is not None:
            a = min(rr.width(), H - 2 * self.PAD_Y)
            paint_dir(p, rr.center().x(), H / 2, self.tw, a * 0.86, col, max(1.7, a * 0.12))   # (o dos, en aspa)
        gp = getattr(self, "gauge_painter", None)                  # (en el mapa: la barrita del límite)
        if gp is not None:
            gp(p, W, H)
        p.end()


class CursorPanel(QWidget):
    """Al recorrer un gráfico con el cursor: los valores de TODAS las secciones en ese instante, juntos,
    con el mismo aspecto que el modo compacto (más una cabecera con la hora y un marco fino)."""
    def __init__(self, app):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.app = app
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.cells = {}
        self.when = ""
        self.s = 1.0
        self._hide_t = QTimer(self, singleShot=True, interval=180, timeout=self.hide)

    def _cells_for(self, kinds):
        if list(self.cells) != list(kinds):
            for c in self.cells.values():
                c.setParent(None)
                c.deleteLater()
            self.cells = {k: StripCell(self, k) for k in kinds}
            for c in self.cells.values():
                c.show()

    def _items(self, kind, d, t):
        """Datos de una sección en t: [(dato, magnitud, texto, hacia, pasa_límite)] en el orden de la caja."""
        st = self.app.st
        out = []
        if kind == "wind":
            ser = d.get("wind_series") or []
            ws = at([(r[0], r[1]) for r in ser], t)
            wg = at([(r[0], r[3]) for r in ser if r[3] is not None], t)
            wd = dir_interp([(r[0], r[2]) for r in ser], t)
            card = f" {cardinal(wd)}" if wd is not None else ""
            tw = None if wd is None else wd + 180
            if ws is not None:
                out.append(("wind", ws, f"{ws:.1f}{TS}kn{card}", tw, over(st, "wind", "wind", ws)))
            if wg is not None:
                out.append(("gusts", wg, f"{wg:.1f}{TS}kn", tw, over(st, "wind", "gusts", wg)))
        elif kind == "cur":
            ser = d.get("cur_series") or []
            tot = at([(r[0], r[1][0]) for r in ser if r[1]], t)
            tid = at([(r[0], r[2][0]) for r in ser if len(r) > 2 and r[2]], t)
            dirs = hover_dirs("cur", d)
            dt_ = dir_interp(dirs["total"], t) if dirs.get("total") else None
            dd_ = dir_interp(dirs["tidal"], t) if dirs.get("tidal") else None
            if tot is not None:
                out.append(("total", tot, f"{tot:.2f}{TS}kn" + (f" {cardinal(dt_)}" if dt_ is not None else ""),
                            dt_, over(st, "cur", "total", tot)))
            if tid is not None:
                out.append(("tidal", tid, f"{tid:.2f}{TS}kn" + (f" {cardinal(dd_)}" if dd_ is not None else ""),
                            dd_, over(st, "cur", "tidal", tid)))
        elif kind == "wave":
            ser = d.get("wave_series") or []
            for comp, ih, idr, itp in (("total", 1, 2, 3), ("swell", 6, 7, 8), ("windsea", 4, 5, 9)):
                h = at([(r[0], r[ih]) for r in ser if len(r) > ih and r[ih] is not None], t)
                if h is None or (comp != "total" and h < 0.05):
                    continue
                tp = at([(r[0], r[itp]) for r in ser if len(r) > itp and r[itp] is not None], t)
                dr = dir_interp([(r[0], r[idr]) for r in ser if len(r) > idr and r[idr] is not None], t)
                txt = fnum(h, 1, TS + "m") + (f" {fnum(tp, 0, TS + 's')}" if tp is not None else "")
                if comp != "total" and dr is not None:
                    txt += f" {cardinal(dr)}"
                out.append((comp, h, txt, None if dr is None else dr + 180, over(st, "wave", comp, h)))
        return out

    def values(self, d, t):
        """{kind: (valor, color, 2.ª línea, color, hacia)} en el instante t."""
        st = self.app.st
        out = {}
        fg, err = COL["fg"], COL["err"]
        sc = lambda kind: mix(COL[kind], COL["dim"], 0.3)
        for kind in self.app.shown_order():
            sub, a, a2, tw = "", False, False, None
            dimmed = False
            if kind in ("wind", "cur", "wave"):
                # cada dato encendido de la sección (el mismo interruptor que el gráfico y el mapa): el
                # principal arriba y los demás debajo, cada uno con su nombre y su color
                items = CursorPanel._items(self, kind, d, t)   # (también lo usa el mapa)
                on = [it for it in items if st.plotted(kind, it[0])]
                cx = crossed_at(d, t) if kind == "wave" else None   # mar cruzada: el total, sin periodo ni
                xtxt = lambda it: f"{fnum(it[1], 1, TS + 'm')} · crossed"   # noqa: E731  (dirección medios)
                if not items:
                    val = "N/A"
                elif not on:                                   # todo apagado: el valor, atenuado (como en
                    val = xtxt(items[0]) if cx and items[0][0] == "total" else items[0][2]   # la caja)
                    dimmed = True                                                            # y sin flecha
                else:
                    main_c = MAIN_COMP[kind]
                    if kind == "wave" and not any(it[0] == main_c for it in on):
                        on.sort(key=lambda it: -it[1])             # sin el total: manda el mayor
                    main = next((it for it in on if it[0] == main_c), on[0])
                    rest = [it for it in on if it is not main]
                    if kind == "wave":
                        rest.sort(key=lambda it: -it[1])           # el que manda, primero
                    val = main[2] if main[0] == main_c else f"{COMP_NAMES[(kind, main[0])]} {main[2]}"
                    a, tw = main[4], main[3]
                    if cx and main[0] == "total":             # mar cruzada: flechas en aspa y, debajo,
                        val, tw = xtxt(main), cross_arrows(cx)  # swell y mar de viento, los dos a la vista
                        sub = AllSegs((f"{COMP_NAMES[(kind, it[0])]} {fnum(cx[it[0]][0], 1, TS + 'm')} "
                                       f"{cardinal(cx[it[0]][1])}", err if it[4] else fg) for it in rest)
                        a2 = any(it[4] for it in rest)
                    elif rest:
                        sub = [(f"{COMP_NAMES[(kind, it[0])]} {it[2]}",    # (color de las líneas de
                                err if it[4] else sc(kind)) for it in rest]          #  abajo, como en la caja)
                        a2 = any(it[4] for it in rest)
            else:
                ser = d.get("tide_series") or []
                v = at(ser, t)
                v2 = at(ser, t + 1800)
                if v is None:
                    val = "N/A"
                else:
                    r = None if v2 is None else (v2 - v) * 2
                    val = f"{v:+.2f}{TS}m " + ("" if r is None else "≈" if abs(r) < 0.02 else "▲" if r > 0 else "▼")
                    a = over(st, "tide", None, v)
                nxt = [e for e in d.get("tide_ext") or [] if e[0] > t][:1]
                if nxt:
                    t_, v_, kk = nxt[0]
                    sub = f"Next {kk} {local(t_, d['off'])} · {v_:.2f}{TS}m"
            cmp_ = compare_at(kind, d, t)
            if cmp_ and cmp_[0][1] is not None and cmp_[1][1] is not None:   # dos fuentes: una por línea
                nd, un = (2, "kn") if kind == "cur" else (1, "kn") if kind == "wind" else (1, "m")
                mname = (d.get("model_names") or {}).get(kind, "")      # «Model ECMWF», «Model Copernicus»…
                who = lambda lab: (mname or lab) if lab == "Model" else lab     # «ECMWF», no «Model ECMWF»
                line = lambda c_: (f"{who(c_[0])} {c_[1]:.{nd}f}{TS}{un}"
                                   + (f" {cardinal(c_[2])}" if c_[2] is not None else ""))
                key = "wind" if kind == "wind" else "total"
                val, sub = line(cmp_[0]), line(cmp_[1])
                a, a2 = over(st, kind, key, cmp_[0][1]), over(st, kind, key, cmp_[1][1])
                out[kind] = (val, err if a else fg, sub, err if a2 else mix(fg, COL["dim"], 0.35), tw)
                continue
            out[kind] = (val, mix(fg, COL["bg"], 0.55) if dimmed else err if a else fg, sub,
                         err if a2 else sc(kind), tw)
        return out

    def update_at(self, t, sec):
        mw = getattr(self.app, "map_win", None)
        if mw is not None and self.app.st.cfg.get("map_on"):             # con el mapa encendido, nunca
            self.hide()
            return
        d = self.app.st.data
        if t is None or not d or sec is None or not sec.isVisible():
            self._hide_t.start()
            return
        self._hide_t.stop()
        vals = self.values(d, t)
        if not self.app.st.linked and sec is not None and sec.kind in vals:   # desvinculadas: solo esa
            vals = {sec.kind: vals[sec.kind]}
        self._cells_for(list(vals))
        for kind, (v, vc, sub, subc, tw) in vals.items():
            self.cells[kind].set_data("", COL["dim"], v, vc, sub, subc, tw)
        self.when = local(t, d["off"], "%a %d %b · %H:%M")
        if self.app.horizontal() and sec.window() is self.app.win:   # caja horizontal: encima / debajo
            n = max(1, len(self.cells))                              # (nunca con letra demasiado pequeña)
            k = max(0.8, self.app.st.k)
            need = n * max(StripCell.PAD_X + c.natural(3)[0] * 0.95 * k * 1.05 for c in self.cells.values()) + n + 1
            self._layout_h(int(max(240, sec.width(), need)))
            self._place_h(sec)
        else:
            self._layout(max(120, sec.height()))
            self._place(sec)
        if not self.isVisible():
            self.show()
        self.raise_()
        self.update()

    def _layout(self, H):
        """Alto = el de la sección que se mira; la letra (y las filas: 3, 2 o 1) se adaptan a ese alto."""
        cells = list(self.cells.values())
        n = max(1, len(cells))
        k = max(0.8, self.app.st.k)
        best = None
        for mode in (3,):                                  # siempre 3 filas: el cuadro estrecho, como antes
            nats = [c.natural(mode) for c in cells]
            hu = max(h for _, h in nats)
            head_u = QFontMetricsF(font(12, True)).height() + 10    # cabecera a escala 1
            # alto disponible: H = cabecera·s + n·(hu·s + 2·PAD_Y) + separaciones
            s = (H - 2 - (n - 1) - n * 2 * StripCell.PAD_Y) / (hu * n + head_u)
            s = max(0.45, min(s, 1.25 * k))
            if best is None or (s > best[1] * 1.3 and best[1] < 0.95 * k) or (mode == 3 and s >= 0.9 * k):
                best = (mode, s, nats, hu)
            if mode == 3 and s >= 0.9 * k:
                break
        mode, s, nats, hu = best
        self.s = s
        self._head_h = round(QFontMetricsF(font(12 * s, True)).height() + 10 * s)
        cw = max(StripCell.PAD_X + w * s * 1.05 for w, _ in nats)          # (+5 %: redondeo de la letra)
        cw = max(cw, QFontMetricsF(font(12 * s, True)).horizontalAdvance(self.when) + 24)
        W = int(math.ceil(cw)) + 2
        self.resize(W, H)
        ch = (H - self._head_h - 1 - (n - 1)) / n
        y = float(self._head_h)
        for i, c in enumerate(cells):
            y2 = H - 1 if i == n - 1 else y + ch
            c.setGeometry(1, int(round(y)), W - 2, int(round(y2)) - int(round(y)))
            c.set_scale(mode, s)
            y = y2 + 1

    def _layout_h(self, W):
        """Caja horizontal: las celdas en fila, con el ancho de la sección que se mira."""
        cells = list(self.cells.values())
        n = max(1, len(cells))
        k = max(0.8, self.app.st.k)
        cw = (W - 2 - (n - 1)) / n
        best = None
        for mode in (3, 2, 1, 0):
            nats = [c.natural(mode) for c in cells]
            s = min((cw - StripCell.PAD_X) / max(1.0, w * 1.05) for w, _ in nats)
            s = max(0.45, min(s, 1.25 * k))
            if best is None or s > best[1] * 1.3:
                best = (mode, s, nats)
            if mode == 3 and s >= 0.9 * k:
                break
        mode, s, nats = best
        self.s = s
        hu = max(h for _, h in nats)
        self._head_h = round(QFontMetricsF(font(12 * s, True)).height() + 10 * s)
        ch = int(math.ceil(hu * s + 2 * StripCell.PAD_Y + 4))
        H = self._head_h + ch + 1
        self.resize(W, H)
        x = 1.0
        for i, c in enumerate(cells):
            x2 = W - 1 if i == n - 1 else x + cw
            c.setGeometry(int(round(x)), self._head_h, int(round(x2)) - int(round(x)), ch)
            c.set_scale(mode, s)
            x = x2 + 1

    def _place_h(self, sec):
        """Fuera de la caja: encima si hay sitio (caja abajo), si no debajo; a la altura de la sección."""
        g = self.app.win.frameGeometry()
        scr = QGuiApplication.screenAt(g.center()) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        gap = 6
        y = g.top() - self.height() - gap
        if y < a.top():
            y = g.bottom() + gap
        x = sec.mapToGlobal(QPoint(sec.width() // 2, 0)).x() - self.width() // 2   # centrado sobre la sección
        x = max(a.left(), min(x, a.right() - self.width() + 1))
        y = max(a.top(), min(y, a.bottom() - self.height() + 1))
        m = self._map_rect()
        if m is not None and QRect(int(x), int(y), self.width(), self.height()).intersects(m):
            x = m.left() - self.width() - gap if m.left() - self.width() - gap >= a.left() else m.right() + gap
        self.move(int(x), int(y))

    def _map_rect(self):
        mw = getattr(self.app, "map_win", None)
        return mw.frameGeometry() if mw is not None and mw.isVisible() else None

    def _place(self, sec):
        """Pegado al lado libre de la ventana del gráfico, a la altura de la sección que se mira."""
        win = sec.window()
        g = win.frameGeometry()
        scr = QGuiApplication.screenAt(g.center()) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        gap = 6
        if g.center().x() > a.center().x():
            x = g.left() - self.width() - gap
            if x < a.left():
                x = g.right() + gap
        else:
            x = g.right() + gap
            if x + self.width() > a.right():
                x = g.left() - self.width() - gap
        y = sec.mapToGlobal(QPoint(0, 0)).y()
        y = max(a.top(), min(y, a.bottom() - self.height() + 1))
        x = max(a.left(), min(x, a.right() - self.width() + 1))
        m = self._map_rect()                             # el mapa al lado: el cuadro va a su otro lado
        if m is not None and QRect(int(x), int(y), self.width(), self.height()).intersects(m):
            if x < g.left():                             # (iba a la izquierda de la caja)
                x2 = m.left() - self.width() - gap
                x = x2 if x2 >= a.left() else g.right() + gap
            else:
                x2 = m.right() + gap
                x = x2 if x2 + self.width() <= a.right() else g.left() - self.width() - gap
            x = max(a.left(), min(x, a.right() - self.width() + 1))
        self.move(int(x), int(y))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), bgq(veil()))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.fillRect(QRectF(0, 0, W, self._head_h), bgq(veil()))      # (la cabecera, como las celdas: 2 capas)
        f = font(12 * self.s, True)
        p.setFont(f)
        p.setPen(QColor(mix(COL["fg"], COL["dim"], 0.15)))
        p.drawText(QRectF(10, 0, W - 20, self._head_h), Qt.AlignVCenter | Qt.AlignLeft, self.when)
        p.setPen(QPen(QColor(mix(COL["fg"], COL["bg"], 0.45)), 1))      # marco fino: «es el cursor»
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(0.5, 0.5, W - 1, H - 1))
        p.end()


class Strip(Frameless):
    """Tira con los 4 valores principales. Al pasar el ratón se despliega la caja junto a ella."""
    def __init__(self, app):
        super().__init__(app, tool=not app.st.cfg.get("alt_tab", True), top=True)   # la tira: siempre delante
        self.setWindowTitle(APP_NAME)
        self._top_t = QTimer(self, interval=1500, timeout=lambda: keep_on_top(self))
        self._top_t.start()
        self.glass()
        self.cells = {}
        self._lay = None
        self._out_t = 0
        self.setMinimumSize(70, 22)
        self._armed = False                          # se despliega al ENTRAR el ratón en la tira (ver watch)
        self._born = time.time()
        self.timer = QTimer(self, interval=120, timeout=self.watch)
        self.timer.start()

    def retire(self):
        """Fuera del modo compacto: la tira se quita del todo (sin temporizadores que la despierten)."""
        for t in (self.timer, self._top_t):
            t.stop()
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.hide()
        self.deleteLater()

    def live(self):
        """¿Sigue siendo LA tira del modo compacto? (una retirada no debe tocar nada)."""
        return self.app.strip is self and bool(self.app.st.cfg.get("compact"))

    def build(self):
        self._built_t = time.time()                  # (los cambios de tamaño de aquí no son del usuario)
        app, c = self.app, self.app.st.cfg
        horiz = c.get("compact_layout", "vertical") == "horizontal"
        old = self.frameGeometry() if self.isVisible() else None
        for w in self.cells.values():
            try:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            except RuntimeError:
                pass
        self.cells = {}
        for kind in app.shown_order():
            cell = StripCell(self, kind)
            self.cells[kind] = cell
            cell.show()
        if app.st.data:
            self.render(app.st.data, relayout=False)
        saved = (c.get("qt_strip_size") or {}).get("h" if horiz else "v")
        if saved:                                                     # el tamaño que dejó el usuario
            sz = QSize(max(self.minimumWidth(), saved[0]), max(self.minimumHeight(), saved[1]))
        else:
            sz = self.natural_size(max(0.85, app.st.k))
        self.resize(sz)
        self.relayout()
        key = "h" if horiz else "v"                                  # cada forma recuerda SU sitio
        own = (c.get("qt_strip_pos") or {}).get(key)
        g = own or c.get("qt_strip")
        a = app.work_area(app.win)
        bound = a                                              # al restaurar: se permite sobre la barra de tareas
        if g:
            scr = QGuiApplication.screenAt(QPoint(g[0] + 20, g[1] + 20))
            if scr is not None:
                a, bound = scr.availableGeometry(), scr.geometry()
            x, y = g[0], g[1]
        else:
            x, y = a.right() - self.width() - 8, a.top() + 8
        if not own and old is not None and old.right() >= a.right() - 30:   # pegada a la derecha: sigue pegada
            x = a.right() - self.width() + 1
        x = max(bound.left(), min(x, bound.right() - self.width() + 1))
        y = max(bound.top(), min(y, bound.bottom() - self.height() + 1))
        self._moving = True                                          # (colocarla no cuenta como «la movió»)
        self.move(x, y)
        self._moving = False
        if not self.isVisible() and self.app.st.cfg.get("compact"):
            self.show()

    # ---- tamaño de letra según el tamaño de la tira -----------------------------------------
    # Cada celda puede mostrarse en 3 filas (nombre / valor / ráfagas…), 2 filas (nombre / valor + ráfagas)
    # o 1 fila (todo en línea). Se elige la forma que deja el valor más grande, con la MISMA letra en las 4.
    SMAX = 2.6

    def _fit(self, W, H):
        """→ (filas, escala, medidas, escala sin margen de seguridad)."""
        cells = list(self.cells.values())
        if not cells:
            return 3, 1.0, [], 1.0
        horiz = self.app.st.cfg.get("compact_layout", "vertical") == "horizontal"
        n = len(cells)
        best = None
        for mode in (3, 2, 1, 0):                              # 0 = una fila sin ráfagas/swell…
            nats = [c.natural(mode) for c in cells]              # (ancho, alto) a escala 1, sin márgenes
            hu = max(h for _, h in nats)
            if horiz:                                            # todas del mismo ancho
                cw = (W - 2 - (n - 1)) / n
                s_w = min((cw - StripCell.PAD_X) / max(1.0, w) for w, _ in nats)
                s_h = (H - 2 - 2 * StripCell.PAD_Y) / hu
            else:
                hc = (H - 2 - (n - 1)) / n
                s_w = min((W - 2 - StripCell.PAD_X) / max(1.0, w) for w, _ in nats)
                s_h = (hc - 2 * StripCell.PAD_Y) / hu
            raw = max(0.3, min(s_w, s_h, self.SMAX))
            sc = raw * 0.97
            if mode == 0 and best[1] >= 0.8:                   # quitar ráfagas/swell: solo si no cabe de otra forma
                continue
            if best is None or sc > best[1] * 1.3:             # menos filas solo si se gana bastante
                best = (mode, sc, nats, raw)
        return best

    def size_for(self, nats, s):
        n = max(1, len(nats))
        horiz = self.app.st.cfg.get("compact_layout", "vertical") == "horizontal"
        hu = max(h for _, h in nats)
        if horiz:
            w = n * max(StripCell.PAD_X + nw * s for nw, _ in nats) + (n - 1) + 2
            h = hu * s + 2 * StripCell.PAD_Y + 2
        else:
            w = max(StripCell.PAD_X + nw * s for nw, _ in nats) + 2
            h = n * (hu * s + 2 * StripCell.PAD_Y) + (n - 1) + 2
        return QSize(int(math.ceil(w)), int(math.ceil(h)))

    def natural_size(self, s):
        nats = [c.natural(3) for c in self.cells.values()] or [(120, 50)]
        return self.size_for(nats, s)

    def snap(self):
        """Ajusta la tira a su contenido (sin huecos), con la letra que permite el tamaño que le diste."""
        if not self.cells:
            return
        if left_button_down():                              # aún cambiando el tamaño: espera a soltar
            QTimer.singleShot(200, self.snap)
            return
        mode, sc, nats, raw = self._fit(self.width(), self.height())
        sz = QSize(self.size_for(nats, raw).width(), self.height()).expandedTo(self.minimumSize())   # solo el ancho
        if sz != self.size():
            right = self.frameGeometry().right()
            a = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
            self.resize(sz)
            if right >= a.right() - 30:                        # pegada a la derecha: sigue pegada
                self.move(a.right() - self.frameGeometry().width() + 1, self.y())

    def relayout(self):
        cells = list(self.cells.values())
        if not cells:
            return
        W, H = self.width(), self.height()
        mode, s, nats, _ = self._fit(W, H)
        horiz = self.app.st.cfg.get("compact_layout", "vertical") == "horizontal"
        n = len(cells)
        if horiz:
            cw = (W - 2 - (n - 1)) / n
            x = 1.0
            for i, cell in enumerate(cells):
                x2 = W - 1 if i == n - 1 else x + cw
                cell.setGeometry(int(round(x)), 1, int(round(x2)) - int(round(x)), H - 2)
                x = x2 + 1
        else:
            hc = (H - 2 - (n - 1)) / n
            for i, cell in enumerate(cells):
                y = 1 + i * (hc + 1)
                y2 = H - 1 if i == n - 1 else y + hc
                cell.setGeometry(1, int(round(y)), W - 2, int(round(y2)) - int(round(y)))
        for cell in cells:
            cell.set_scale(mode, s)

    def render(self, d, relayout=True):
        st = self.app.st
        c = st.cfg
        port = self.app.tide_port(c["lat"], c["lon"]) if "lat" in c else None
        model_cal = (abs(float(c.get("tide_dz", 0) or 0)) > 1e-6 or abs(float(c.get("tide_dt", 0) or 0)) > 1e-6
                     or abs(float(c.get("tide_scale", 1) or 1) - 1) > 1e-6)
        dim = COL["dim"]
        tags = {"wind": (f"{d.get('wind_z', 10)} m", dim),
                "cur": ("Copernicus", COL["ok"]) if d.get("cur_src") == "cmems" else ("Open-Meteo", COL["cur"]),
                "wave": ("", dim),
                "tide": ("calibrated", COL["ok"]) if (port or model_cal) else ("not calibrated", COL["cur"])}
        changed = False
        vals = CursorPanel.values(self, d, d["now"])      # (los mismos datos encendidos que el gráfico y el mapa)
        for kind, cell in self.cells.items():
            sub, a_sub = "", False
            if kind in ("wind", "cur", "wave"):
                v = vals.get(kind)
                if v is None:
                    continue
                tg, tc = tags[kind]
                changed |= cell.set_data(tg, tc, *v)
                continue
            if kind == "tide":
                tn, rate = d["tide_now"], d["tide_rate"]
                txt = "N/A" if tn is None else f"{tn:+.2f}{TS}m " + ("" if rate is None else
                                                                     ("≈" if abs(rate) < 0.02 else
                                                                      ("▲" if rate > 0 else "▼")))
                tw = None
                alarm = over(st, "tide", None, tn)
                nxt = [e for e in d.get("tide_ext") or [] if e[0] > d["now"]][:1]
                if nxt:                                       # próxima pleamar / bajamar
                    t_, v_, kk = nxt[0]
                    sub = f"Next {kk} {local(t_, d['off'])} · {v_:.2f}{TS}m"
            tg, tc = tags[kind]
            changed |= cell.set_data(tg, tc, txt, COL["err"] if alarm else COL["fg"], sub,
                                     COL["err"] if a_sub else mix(COL[kind], COL["dim"], 0.3), tw)
        if changed and relayout:
            self.relayout()

    def glass_a(self):
        return GLASS["strip"]

    def glass(self):
        self.update()
        for c in getattr(self, "cells", {}).values():
            c.update()

    def wheelEvent(self, e):
        """Rueda sobre la tira: más o menos transparente (de 5 en 5 %). Solo la tira."""
        d = e.angleDelta().y() or e.angleDelta().x()
        if not d:
            return
        a = self.app.strip_alpha() + (0.05 if d > 0 else -0.05)
        self.app.set_strip_alpha(a)
        QToolTip.showText(QCursor.pos(), f"Background transparency: {int(round((1 - self.app.strip_alpha()) * 100))} %",
                          self)
        e.accept()

    # clic (sin arrastrar) en la tira: vertical ↔ horizontal; arrastrar: moverla
    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        ed = self._edges(e.position().toPoint())
        if ed:
            self.begin_edge(ed, e.globalPosition().toPoint())
            return
        self._press = e.globalPosition().toPoint()

    def mouseMoveEvent(self, e):
        pr = getattr(self, "_press", None)
        if pr is not None and (e.buttons() & Qt.LeftButton) and \
                (e.globalPosition().toPoint() - pr).manhattanLength() > 5:
            self._press = None
            self.windowHandle().startSystemMove()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._press = None                        # (un clic no hace nada: la forma se cambia en el menú)

    def mouseDoubleClickEvent(self, e):
        """Doble clic en la tira: vuelta a la caja normal, pegada a la derecha."""
        if e.button() != Qt.LeftButton:
            return
        self._press = None
        if time.time() - self._born < 0.8:       # el 2.º clic de un doble clic en el botón del compacto
            return                               # cayó sobre la tira recién salida: no es para ella
        QTimer.singleShot(0, lambda: self.app.set_compact(False) if self.app.strip is not None else None)

    def collapse_now(self):
        if not self.live():
            return
        self._out_t = 0
        self.app.win.hide()                      # las secciones sueltas se quedan donde están
        self.app.map_show(False)
        if self.app.st.cfg.get("quad"):          # 4 cuartos: se ocultan los 4 a la vez
            for fw in self.app.floats.values():
                fw.hide()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange and self.isMinimized() and self.live():
            self.collapse_now()                    # minimizada (barra de tareas, Win+↓): se lleva la caja,
            for fw in self.app.floats.values():    #  el mapa y las sueltas
                fw.hide()
            return
        if e.type() == QEvent.WindowStateChange and not self.isMinimized() and self.live():
            if self.app.st.cfg.get("quad"):        # 4 cuartos: siguen guardados hasta pasar el ratón
                return
            for k, fw in self.app.floats.items():  # vuelve de minimizada: las sueltas vuelven con ella
                if self.app.enabled(k):
                    show_up(fw)

    def tidy(self):
        """Recogida: solo la tira (y en modo normal de secciones, las sueltas). Si algo volvió a mostrar
        el mapa o los cuartos mientras la caja está recogida, se vuelve a guardar."""
        app = self.app
        if app.win.isVisible() or app._drag is not None:
            return
        mw = app.map_win
        if mw is not None and mw.isVisible():
            mw.hide()
        if app.st.cfg.get("quad"):
            for fw in app.floats.values():
                if fw.isVisible():
                    fw.hide()

    def watch(self):
        """Ratón sobre la tira: despliega la caja al lado (en el mismo monitor); al salir, la recoge."""
        if not self.live():                      # retirada (fuera del modo compacto): nada más que hacer
            return
        if not self.isVisible() or self.isMinimized():
            return
        app, pos = self.app, QCursor.pos()
        over_strip = self.frameGeometry().contains(pos)
        if not over_strip:
            self._armed = True                   # recién puesta bajo el ratón no se abre: hay que salir y entrar
        if app._drag is not None:                # arrastrando una sección: sobre la tira, se abre la caja
            if not app.win.isVisible() and self.frameGeometry().contains(pos):
                self.expand(box=True)
                fw = app.floats.get(app._drag["sec"].kind)
                if fw is not None:
                    fw.raise_()
            self._out_t = 0
            return
        mw = getattr(app, "map_win", None)
        peek_map = app.peek_mode() == "map"       # (solo el mapa: igual en 4 cuartos)
        if app.st.cfg.get("quad") and not peek_map:   # 4 cuartos: se asoman al pasar sobre la tira y se apagan
            # se quedan mientras el cursor esté sobre la tira o sobre cualquiera de los 4 cuadrantes
            wins = [app.win] + [fw for fw in app.floats.values()] + ([app.map_win] if app.map_win else [])
            over_any = over_strip or any(
                w.isVisible() and w.frameGeometry().adjusted(-6, -6, 6, 6).contains(pos) for w in wins)
            over_menu = QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None
            busy = left_button_down()
            if over_strip and not app.win.isVisible() and self._armed:
                self.expand()
                self._out_t = 0
            elif not app.win.isVisible():
                self.tidy()
            elif app.win.isVisible() and busy:
                self._out_t = 0
            elif app.win.isVisible() and not (over_any or over_menu):
                if not self._out_t:
                    self._out_t = time.time()
                elif time.time() - self._out_t > 0.45:
                    self._out_t = 0
                    self.collapse_now()
            else:
                self._out_t = 0
            return
        over_box = app.win.isVisible() and app.win.frameGeometry().adjusted(-6, -6, 6, 6).contains(pos)
        map_up = mw is not None and mw.isVisible()   # el mapa cuenta como parte de la caja
        over_box = over_box or (map_up and mw.frameGeometry().adjusted(-6, -6, 6, 6).contains(pos))
        over_menu = QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None
        busy = left_button_down()                 # moviendo / cambiando el tamaño de la caja (o del mapa)
        opened = app.win.isVisible() or (peek_map and map_up)   # lo desplegado: la caja, o solo el mapa
        if over_strip and not opened and self._armed:
            self.expand()
        elif not opened:
            self.tidy()
        elif busy or getattr(mw, "_rim", None) is not None:
            self._out_t = 0
        elif not (over_strip or over_box or over_menu):
            if not self._out_t:
                self._out_t = time.time()
            elif time.time() - self._out_t > 0.45:
                self._out_t = 0
                self.collapse_now()
        else:
            self._out_t = 0

    def box_rect(self):
        """Dónde se abre la caja: pegada a un lado de la tira (debajo, encima, derecha o izquierda), en
        el que mejor quepa, sin taparla nunca."""
        app = self.app
        g = app.st.cfg.get("qt_geom") or [0, 0, 586, 900]
        a = app.work_area(self)
        s = self.frameGeometry()
        gap = 4
        w0 = min(max(380, g[2] if g[2] < a.width() * 0.6 else round(a.width() * 0.305)), a.width())
        n = max(1, len(app.shown_order()))
        h0 = min(a.height(), max(300, 215 * n + 90))                     # alto cómodo para sus secciones
        if app.horizontal():                                             # caja apaisada: ancha y baja
            w0 = min(a.width(), max(380 * n, 760))
            h0 = min(a.height(), 340)
        fit_x = lambda x, w: min(max(a.left(), x), a.right() + 1 - w)
        fit_y = lambda y, h: min(max(a.top(), y), a.bottom() + 1 - h)
        below, above = a.bottom() - s.bottom() - gap, s.top() - a.top() - gap
        right, left = a.right() - s.right() - gap, s.left() - a.left() - gap
        xa = s.left() if s.left() + w0 <= a.right() + 1 else s.right() + 1 - w0   # alineada con la tira
        cands = [                                                        # (preferencia, rectángulo)
            (1.00, QRect(fit_x(xa, w0), s.bottom() + 1 + gap, w0, min(h0, below))),
            (0.97, QRect(fit_x(xa, w0), s.top() - gap - min(h0, above), w0, min(h0, above))),
            (0.94, QRect(s.right() + 1 + gap, fit_y(s.top(), h0), min(w0, right), h0)),
            (0.94, QRect(s.left() - gap - min(w0, left), fit_y(s.top(), h0), min(w0, left), h0)),
        ]
        ok = [(pref * r.width() * r.height(), r) for pref, r in cands if r.width() >= 300 and r.height() >= 240]
        if not ok:                                                       # pantalla muy pequeña: al lado que haya
            return QRect(fit_x(xa, w0), fit_y(s.bottom() + 1 + gap, h0), w0, h0)
        return max(ok, key=lambda q: q[0])[1]

    def expand(self, box=False):
        app = self.app
        if not self.live():
            return
        self._out_t = 0                          # (la cuenta para recogerla empieza de nuevo)
        if not box and app._drag is None and app.peek_mode() == "map":
            self.expand_map()
            return
        if app.st.cfg.get("quad"):               # 4 cuartos: se muestran los 4 en su sitio (sin recolocar)
            app._placing = True
            show_up(app.win)
            app.win.raise_()
            for k, fw in app.floats.items():
                if app.enabled(k):
                    show_up(fw)
                    fw.raise_()
            app.map_show(True)
            self.raise_()
            QTimer.singleShot(400, lambda: setattr(app, "_placing", False))
            return
        sg = app.st.cfg.get("qt_compact_geom")
        r = QRect(*sg) if sg else None
        if r is not None and QGuiApplication.screenAt(r.center()) is None:
            r = None                                  # ya no vale (esa pantalla ya no está)
        if r is None:
            r = self.box_rect()                       # posición automática: no se guarda como elegida
        app._placing = True
        if app.win.isMinimized():
            app.win.setWindowState(app.win.windowState() & ~Qt.WindowMinimized)
        app.win.setGeometry(r)
        app.win.show()
        app.box_off_strip(save=False)                 # (si la tira se movió encima de su sitio: se aparta)
        app.win.raise_()
        app.map_show(True)
        app.arrange_map()                             # el mapa, junto a la caja (sin tapar la tira)
        self.raise_()                                 # la tira, siempre a la vista
        QTimer.singleShot(400, lambda: setattr(app, "_placing", False))

    def expand_map(self):
        """Solo el mapa (sin la caja): pegado a la tira o donde el usuario lo dejó, delante de todo."""
        app = self.app
        mw = app.map_win
        if mw is None:
            return
        app._map_min = False
        app._placing = True
        r = app.map_peek_rect()
        mw._placed_rect = r

        if mw.isMinimized():
            mw.setWindowState(mw.windowState() & ~Qt.WindowMinimized)
        if mw.geometry() != r:
            mw.setGeometry(r)
        show_up(mw)
        mw.raise_()
        mw.ensure_coast()
        mw.refresh()
        self.raise_()                                 # la tira, siempre a la vista
        app.dialogs_front()
        QTimer.singleShot(400, lambda: setattr(app, "_placing", False))

    def beside(self, w0, h0, square=False):
        """Rectángulo de w0×h0 pegado a un lado de la tira (debajo, encima, derecha o izquierda), en el que
        mejor quepa, sin taparla. «square»: sigue cuadrado (el mapa redondo) aunque haya que achicarlo."""
        a = self.app.work_area(self)
        s = self.frameGeometry()
        gap = 4
        w0, h0 = min(w0, a.width()), min(h0, a.height())
        fit_x = lambda x, w: min(max(a.left(), x), a.right() + 1 - w)              # noqa: E731
        fit_y = lambda y, h: min(max(a.top(), y), a.bottom() + 1 - h)              # noqa: E731
        xa = lambda w: s.left() if s.left() + w <= a.right() + 1 else s.right() + 1 - w   # noqa: E731
        below, above = a.bottom() - s.bottom() - gap, s.top() - a.top() - gap
        right, left = a.right() - s.right() - gap, s.left() - a.left() - gap
        cands = []
        for pref, side, room in ((1.00, "below", below), (0.97, "above", above),
                                 (0.94, "right", right), (0.94, "left", left)):
            if side in ("below", "above"):
                w, h = w0, min(h0, room)
                if square:
                    w = h = min(w0, h)
                x = fit_x(xa(w), w)
                y = s.bottom() + 1 + gap if side == "below" else s.top() - gap - h
            else:
                w, h = min(w0, room), h0
                if square:
                    w = h = min(h0, w)
                y = fit_y(s.top(), h)
                x = s.right() + 1 + gap if side == "right" else s.left() - gap - w
            if w >= (min(320, w0) if square else 260) and h >= (min(320, h0) if square else 150):
                cands.append((pref * w * h, QRect(x, y, w, h)))
        if not cands:                                 # pantalla muy pequeña: encima de lo que haga falta
            return QRect(fit_x(xa(w0), w0), fit_y(s.bottom() + 1 + gap, h0), w0, h0)
        return max(cands, key=lambda q: q[0])[1]

    def keep_on_screen(self):
        """Si al cambiar de forma se sale de la pantalla, vuelve dentro (sin moverla si ya cabe)."""
        scr = self.screen() or QGuiApplication.primaryScreen()
        a = scr.geometry()                      # pantalla COMPLETA: puede quedar sobre la barra de tareas
        g = self.frameGeometry()
        x = max(a.left(), min(g.x(), a.right() - g.width() + 1))
        y = max(a.top(), min(g.y(), a.bottom() - g.height() + 1))
        if (x, y) != (g.x(), g.y()):
            self.move(x, y)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.relayout()
        QTimer.singleShot(0, self.keep_on_screen)
        if self.isVisible() and time.time() - getattr(self, "_built_t", 0) > 0.8:   # solo si lo cambió el usuario
            horiz = self.app.st.cfg.get("compact_layout", "vertical") == "horizontal"
            self.app.st.cfg.setdefault("qt_strip_size", {})["h" if horiz else "v"] = [self.width(), self.height()]
            if not hasattr(self.app, "_save_t"):
                self.app._save_t = QTimer(singleShot=True, timeout=self.app.save)
            self.app._save_t.start(600)
            # el tamaño es LIBRE: las 4 celdas se reparten por igual y la letra se ajusta (relayout); no se recorta

    def moveEvent(self, e):
        super().moveEvent(e)
        if self.isVisible() and not getattr(self, "_moving", False):
            c = self.app.st.cfg
            c["qt_strip"] = [self.x(), self.y()]
            key = "h" if c.get("compact_layout", "vertical") == "horizontal" else "v"
            c.setdefault("qt_strip_pos", {})[key] = [self.x(), self.y()]
            if not hasattr(self.app, "_save_t"):
                self.app._save_t = QTimer(singleShot=True, timeout=self.app.save)
            self.app._save_t.start(600)

# ====================================================================== ui_map.py ===
import itertools

MAP_VALID_KM = 10.0                     # zona donde vale el pronóstico del punto (celdas de ~9 km)
MAP_KM_CHOICES = (4, 6, 8, 10, 12, 15, 20, 25)   # radio que se ve (rueda del ratón); nunca más lejos
MAP_KM_DEFAULT = 12
COG_MIN_KN = 0.5                        # por debajo, el rumbo GPS (VTG/RMC) es ruido
COG_KEEP_S = 1800                       # parado: se sigue usando el último rumbo con arrancada (30 min)
REF_LIMIT = {"wind": 25.0, "cur": 1.5, "tidal": 1.5, "wave": 2.5, "swell": 2.0,
             "windsea": 2.0}                   # referencia si no hay límite propio
FORCE_COMP = {"cur": ("cur", "total"), "tidal": ("cur", "tidal"), "wave": ("wave", "total"),
              "swell": ("wave", "swell"), "windsea": ("wave", "windsea")}   # fuerza del mapa → su línea en la caja
MINOR = ("swell", "tidal", "windsea")   # parte de otra fuerza: marca más pequeña
DASHED = ("swell", "tidal")             # …y además clara y a trazos (el mar de viento, maciza: es el del momento)
FORCE_STOPS = ((0.00, "#2ec4b6"), (0.45, "#7fd35a"), (0.70, "#f4cf45"),
               (0.88, "#ff8c42"), (1.00, "#ff4d4d"), (1.35, "#d1146b"))


def force_color(r):
    """Color de la escala para una fracción del límite (1 = en el límite)."""
    r = max(0.0, r)
    for (a, ca), (b, cb) in zip(FORCE_STOPS, FORCE_STOPS[1:]):
        if r <= b:
            return mix(ca, cb, (r - a) / (b - a))
    return FORCE_STOPS[-1][1]


def sec_color(f):
    """Color de la fuerza en el mapa = el de su curva en el gráfico y su valor en la caja (mismo idioma)."""
    return comp_color(f["kind"], f.get("comp") or MAIN_COMP.get(f["kind"], f["kind"]))


def force_on(st, key):
    """¿Se dibuja esta fuerza en el mapa? Un solo interruptor para todo: el mapa sigue a la caja. Sección
    apagada (iconos de la barra) = fuera; y la marea, el swell… siguen a su línea en la sección."""
    if key == "wind":
        return st.plotted("wind", "wind") or st.plotted("wind", "gusts")
    return st.plotted(*FORCE_COMP[key]) if key in FORCE_COMP else True


def alarm_color(r):
    """Solo cerca del límite hay aviso en el mapa: naranja desde el 88 %, rojo desde el límite."""
    return "#ff4d4d" if r >= 1.0 else "#ff8c42" if r >= 0.88 else None


def rel_side(rel):
    """Por dónde le entra al barco (ángulo DESDE donde viene, relativo a la proa, −180…180), en 8 sectores
    de 45°: Bow · Stbd bow · Stbd · Stbd stern · Stern · Port stern · Port · Port bow."""
    a = abs(rel)
    if a <= 22.5:
        return "Bow"
    if a >= 157.5:
        return "Stern"
    side = "Stbd" if rel > 0 else "Port"
    if a < 67.5:
        return f"{side} bow"
    if a <= 112.5:
        return side
    return f"{side} stern"


def norm180(a):
    return (a + 180) % 360 - 180


_FV_MEMO = None     # durante un dibujo del mapa: las fuerzas ya calculadas (se piden varias veces)


def force_values(app, d, t):
    """Fuerzas en el instante t: [{key, kind, name, v, unit, nd, push, frm, ratio, L, own, extra}].
    Solo las de las secciones encendidas (y el swell, si se muestra en su sección)."""
    if _FV_MEMO is not None:
        key = (id(app), id(d), t)
        if key not in _FV_MEMO:
            _FV_MEMO[key] = _force_values(app, d, t)
        out = _FV_MEMO[key]
    else:
        out = _force_values(app, d, t)
    on = getattr(app, "enabled", lambda k: True)
    return [f for f in out if on(f["kind"])]


def map_forces(app, d, t):
    """Las fuerzas que se dibujan en el mapa: las de force_values que estén encendidas en el mapa."""
    return [f for f in force_values(app, d, t) if force_on(app.st, f["key"])]


def _force_values(app, d, t):
    st = app.st
    out = []

    def lim(kind, comp, refkey):
        L = limit_of(st, kind, comp)
        return (L, True) if L else (REF_LIMIT[refkey], False)

    ser = d.get("wind_series") or []
    if ser:
        v = at([(r[0], r[1]) for r in ser], t)
        dr = dir_interp([(r[0], r[2]) for r in ser if r[2] is not None], t)
        g = at([(r[0], r[3]) for r in ser if r[3] is not None], t)
        if v is not None and dr is not None:
            gon = st.plotted("wind", "gusts")
            if st.plotted("wind", "wind") or g is None:          # el viento medio (con las rachas, si están)
                L, own = lim("wind", "wind", "wind")
                out.append({"key": "wind", "kind": "wind", "comp": "wind", "name": f"Wind {d.get('wind_z', 10)} m",
                            "v": v, "unit": "kn", "nd": 1, "push": (dr + 180) % 360, "frm": dr, "ratio": v / L,
                            "L": L, "own": own, "extra": "" if g is None or not gon else f"gusts {g:.0f}"})
            else:                                                # solo las rachas encendidas: la marca, rachas
                L, own = lim("wind", "gusts", "wind")
                out.append({"key": "wind", "kind": "wind", "comp": "gusts", "name": "Gusts", "v": g,
                            "unit": "kn", "nd": 1, "push": (dr + 180) % 360, "frm": dr, "ratio": g / L,
                            "L": L, "own": own, "extra": ""})
    ser = d.get("cur_series") or []
    if ser:
        v = at([(r[0], r[1][0]) for r in ser if r[1]], t)
        dirs = hover_dirs("cur", d).get("total") or []
        dr = dir_interp([q for q in dirs if q[1] is not None], t) if dirs else None
        if v is not None and dr is not None:
            L, own = lim("cur", "total", "cur")
            out.append({"key": "cur", "kind": "cur", "comp": "total", "name": "Current", "v": v, "unit": "kn", "nd": 2,
                        "push": dr % 360, "frm": None, "ratio": v / L, "L": L, "own": own, "extra": ""})
        tv = at([(r[0], r[2][0]) for r in ser if len(r) > 2 and r[2]], t)
        td = hover_dirs("cur", d).get("tidal") or []
        tdr = dir_interp([q for q in td if q[1] is not None], t) if td else None
        if tv is not None and tdr is not None and tv >= 0.005:
            L, own = lim("cur", "tidal", "tidal")
            out.append({"key": "tidal", "kind": "cur", "comp": "tidal", "name": "Tidal current", "v": tv, "unit": "kn", "nd": 2,
                        "push": tdr % 360, "frm": None, "ratio": tv / L, "L": L, "own": own, "extra": ""})
    ser = d.get("wave_series") or []
    if ser:
        v = at([(r[0], r[1]) for r in ser if r[1] is not None], t)
        dr = dir_interp([(r[0], r[2]) for r in ser if r[2] is not None], t)
        tp = at([(r[0], r[3]) for r in ser if r[3] is not None], t)
        if v is not None and dr is not None:
            L, own = lim("wave", "total", "wave")
            out.append({"key": "wave", "kind": "wave", "comp": "total", "name": "Waves", "v": v, "unit": "m", "nd": 1,
                        "push": (dr + 180) % 360, "frm": dr, "ratio": v / L, "L": L, "own": own,
                        "extra": "" if tp is None else f"{tp:.0f} s",
                        "crossed": crossed_at(d, t)})      # mar cruzada: su dirección media no es real
        sv = at([(r[0], r[6]) for r in ser if len(r) > 7 and r[6] is not None], t)
        sd = dir_interp([(r[0], r[7]) for r in ser if len(r) > 7 and r[7] is not None], t)
        if sv is not None and sd is not None and sv >= 0.05:
            L, own = lim("wave", "swell", "swell")
            out.append({"key": "swell", "kind": "wave", "comp": "swell", "name": "Swell", "v": sv, "unit": "m", "nd": 1,
                        "push": (sd + 180) % 360, "frm": sd, "ratio": sv / L, "L": L, "own": own, "extra": ""})
        # mar de viento: el que levanta el viento de aquí y ahora (puede venir de otro lado que el swell)
        wv = at([(r[0], r[4]) for r in ser if len(r) > 5 and r[4] is not None], t)
        wd = dir_interp([(r[0], r[5]) for r in ser if len(r) > 5 and r[5] is not None], t)
        wp = at([(r[0], r[9]) for r in ser if len(r) > 9 and r[9] is not None], t)
        if wv is not None and wd is not None and wv >= 0.05:
            L, own = lim("wave", "windsea", "windsea")
            out.append({"key": "windsea", "kind": "wave", "comp": "windsea", "name": "Wind sea", "v": wv, "unit": "m", "nd": 1,
                        "push": (wd + 180) % 360, "frm": wd, "ratio": wv / L, "L": L, "own": own,
                        "extra": "" if wp is None else f"{wp:.0f} s"})
    return out


def land_mask(lines_px, w, h, seed, step=2):
    """Qué píxeles son tierra. Se pinta la costa, se rellena el mar desde el punto (que está en el agua) y
    se comprueba con el sentido de las líneas de OSM (tierra a la IZQUIERDA) qué lado es la tierra.
    Devuelve (bytearray W×H con 1 = tierra, W, H, step) o None si no hay costa a la vista."""
    if not lines_px:
        return None
    W, H = max(8, int(w / step) + 1), max(8, int(h / step) + 1)
    img = QImage(W, H, QImage.Format_Grayscale8)
    img.fill(0)
    p = QPainter(img)
    p.setPen(QPen(QColor(255, 255, 255), 1.6))
    for pts in lines_px:
        p.drawPolyline(QPolygonF([QPointF(x / step, y / step) for x, y in pts]))
    p.end()
    bpl = img.bytesPerLine()
    raw = bytes(img.constBits())[:bpl * H]
    wall = bytearray(W * H)
    for y in range(H):
        row = raw[y * bpl:y * bpl + W]
        for x, v in enumerate(row):
            if v > 40:
                wall[y * W + x] = 1
    sx, sy = int(min(W - 1, max(0, seed[0] / step))), int(min(H - 1, max(0, seed[1] / step)))
    if wall[sy * W + sx]:                                # el punto cae justo en la raya: uno al lado
        for dx, dy in ((2, 0), (-2, 0), (0, 2), (0, -2), (3, 3), (-3, -3)):
            x2, y2 = sx + dx, sy + dy
            if 0 <= x2 < W and 0 <= y2 < H and not wall[y2 * W + x2]:
                sx, sy = x2, y2
                break
    seen = bytearray(W * H)
    i0 = sy * W + sx
    seen[i0] = 1
    stack = [i0]
    while stack:
        i = stack.pop()
        x = i % W
        for j in (i - W, i + W, i - 1 if x > 0 else -1, i + 1 if x < W - 1 else -1):
            if 0 <= j < W * H and not seen[j] and not wall[j]:
                seen[j] = 1
                stack.append(j)
    # ¿lo rellenado es mar o tierra? votan los tramos de costa (OSM: tierra a la izquierda)
    v_land_seen = v_land_other = 0
    for pts in lines_px:
        stepn = max(1, len(pts) // 40)
        for k in range(0, len(pts) - 1, stepn):
            (x1, y1), (x2, y2) = pts[k], pts[k + 1]
            dx, dy = x2 - x1, y2 - y1
            n = math.hypot(dx, dy)
            if n < 1e-6:
                continue
            nx, ny = dy / n, -dx / n                     # izquierda (en el mapa) del sentido de la línea
            mx, my = (x1 + x2) / 2 + nx * 3.5 * step, (y1 + y2) / 2 + ny * 3.5 * step
            ix, iy = int(mx / step), int(my / step)
            if not (0 <= ix < W and 0 <= iy < H) or wall[iy * W + ix]:
                continue
            if seen[iy * W + ix]:
                v_land_seen += 1
            else:
                v_land_other += 1
    if v_land_seen + v_land_other == 0:
        return None
    land = bytearray(W * H)
    if v_land_seen > v_land_other:                       # el punto estaba en tierra: lo relleno es tierra
        for i in range(W * H):
            if seen[i]:
                land[i] = 1
    else:
        for i in range(W * H):
            if not seen[i] and not wall[i]:
                land[i] = 1
    return land, W, H, step


class SplitHandle(QWidget):
    """Divisor entre el mapa y los valores: se arrastra para dar más sitio a uno u otro."""

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self.setCursor(Qt.SizeVerCursor)
        self.setToolTip("Drag: more room for the map or for the values")
        self._grab = None

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        hot = self.underMouse() or self._grab is not None
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["fg"], 0.55 if hot else 0.28))
        w = min(46.0, W * 0.2)
        p.drawRoundedRect(QRectF((W - w) / 2, H / 2 - 1.5, w, 3), 1.5, 1.5)
        p.end()

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._grab = e.globalPosition().y()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._grab is None:
            return
        mw, k = self.mw, self.mw.app.st.k
        th = round(30 * k)
        avail = mw.height() - th - 12 * k
        y = mw.mapFromGlobal(e.globalPosition().toPoint()).y()
        vh = mw.height() - 6 * k - y - self.height() / 2
        vh = max(70 * k, min(vh, avail - 170 * k))
        mw.app.st.cfg["map_vals_frac"] = round(vh / max(1.0, avail), 4)
        mw._rz_t.start()                                    # (la tierra, al soltar)
        mw._relayout()
        mw.update()

    def mouseReleaseEvent(self, e):
        if self._grab is not None:
            self._grab = None
            self.mw.app.save()
            self.update()

    def mouseDoubleClickEvent(self, e):
        self.mw.app.st.cfg.pop("map_vals_frac", None)       # doble clic: reparto por defecto
        self.mw._relayout()
        self.mw.update()


class PartToggle(QWidget):
    """Botón de la barra de título: enciende / apaga una parte de la ventana («map» o «values»)."""

    def __init__(self, mw, part):
        super().__init__(mw)
        self.mw, self.part = mw, part
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip({"map": "Show / hide the map", "values": "Show / hide the values (all sections at the cursor time)"}[part])

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.mw.part_on(self.part)
        W, H = self.width(), self.height()
        col = COL["fg"] if on else COL["dim"]
        if on:
            p.setPen(Qt.NoPen)
            p.setBrush(qc(COL["fg"], 0.16))
            p.drawRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), H * 0.25, H * 0.25)
        s = min(W, H) * 0.68
        x, y = (W - s) / 2, (H - s) / 2
        if self.part == "map":
            paint_icon(p, "map", col, x, y, s)
        else:                                            # lista: tres filas con su barrita de color
            pen = QPen(qc(col), max(1.3, s * 0.09))
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            for i in range(3):
                yy = y + s * (0.2 + 0.3 * i)
                p.drawLine(QPointF(x + s * 0.30, yy), QPointF(x + s, yy))
            p.setPen(Qt.NoPen)
            for i, kk in enumerate(("wind", "cur", "wave")):
                p.setBrush(qc(COL[kk] if on else COL["dim"]))
                p.drawEllipse(QPointF(x + s * 0.1, y + s * (0.2 + 0.3 * i)), s * 0.08, s * 0.08)
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.mw.set_part(self.part, not self.mw.part_on(self.part))


class HeadingButton(QWidget):
    """El rumbo del mapa: a la izquierda un interruptor NMEA/GPS | MAN; a la derecha el valor.
    Clic en el interruptor = cambiar de fuente · clic en el valor = escribir el rumbo manual ·
    rueda (en manual) = ±5°."""

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setCursor(Qt.PointingHandCursor)

    def part(self, pos):
        """«auto», «manual» (mitades del interruptor) o «value»."""
        sw = self.mw._hdg_switch                          # (lo calcula el dibujo, relativo al botón)
        if self.mw.round_on():                            # redonda: clic en el origen (arriba) = alternar
            if pos.y() < self.height() * 0.38:
                return "manual" if self.mw.hdg_mode() == "auto" else "auto"
            return "value"
        if sw.contains(pos):
            return "auto" if pos.x() < sw.center().x() else "manual"
        return "value"

    def mouseMoveEvent(self, e):
        part = self.part(e.position())
        self.setToolTip({"auto": "Use the heading from NMEA (gyro) or, if there is none, the GPS course",
                         "manual": "Manual heading: type it, or click / drag on the map to point the bow",
                         "value": "Click: type the heading by hand (Esc or click outside = leave)"
                                  + ("  ·  Wheel: ±5°  ·  Click on the map: point the bow there"
                                     if self.mw.hdg_mode() == "manual" else "")}[part])
        self.mw.update()

    def enterEvent(self, e):
        self.mw.update()

    def leaveEvent(self, e):
        self.mw.update()

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        part = self.part(e.position())
        if part in ("auto", "manual"):
            self.mw.set_hdg_mode(part)
        else:
            self.mw.edit_heading()

    def wheelEvent(self, e):
        if self.mw.hdg_mode() != "manual":
            e.ignore()
            return
        h = self.mw.heading()[0] or 0.0
        step = 5 if e.angleDelta().y() > 0 else -5
        self.mw.set_manual_heading((round(h / 5) * 5 + step) % 360)
        e.accept()


class GpsButton(QWidget):
    """Zona pulsable sobre la pastilla del GPS (la dibuja el mapa): seguir / dejar de seguir al barco."""

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Forecast for the vessel's position (follow the GPS) or for the point chosen on the map")

    def enterEvent(self, e):
        self.mw.update()

    def leaveEvent(self, e):
        self.mw.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.mw.app.toggle_follow()
            self.mw.update()


class HeadingEdit(QLineEdit):
    """Casilla para escribir el rumbo (0–359). Intro = aplicar (vacío = quitar el manual).
    Esc, clic fuera o cambiar de ventana = salir sin cambiar nada."""

    def __init__(self, mw):
        super().__init__(mw)
        self.mw = mw
        self.setAlignment(Qt.AlignCenter)
        self.setMaxLength(5)
        self.setPlaceholderText("0–359°")
        self.setToolTip("Enter = apply  ·  Esc / click outside = leave without changes")
        self.setStyleSheet(f"QLineEdit {{ background: {COL['panel']}; color: {COL['hi']}; border: 2px solid {COL['amber']};"
                           f" border-radius: 12px; font-size: 15pt; font-weight: bold; }}")
        self.returnPressed.connect(lambda: self.mw._edit_done(True))

    def showEvent(self, e):
        super().showEvent(e)
        QApplication.instance().installEventFilter(self)

    def hideEvent(self, e):
        super().hideEvent(e)
        QApplication.instance().removeEventFilter(self)

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QEvent.KeyPress and ev.key() == Qt.Key_Escape:
            QTimer.singleShot(0, lambda: self.mw._edit_done(False))
            return True
        if t in (QEvent.MouseButtonPress, QEvent.NonClientAreaMouseButtonPress):
            gp = ev.globalPosition().toPoint() if hasattr(ev, "globalPosition") else QCursor.pos()
            if not QRect(self.mapToGlobal(QPoint(0, 0)), self.size()).contains(gp):
                QTimer.singleShot(0, lambda: self.mw._edit_done(False))
        if t == QEvent.ApplicationDeactivate:
            QTimer.singleShot(0, lambda: self.mw._edit_done(False))
        return False

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        QTimer.singleShot(0, lambda: self.mw._edit_done(False))


class MapWindow(Frameless):
    """Ventana del mapa de fuerzas (se mueve arrastrando; rueda = acercar / alejar dentro de la zona)."""

    def __init__(self, app):
        super().__init__(app, tool=True)
        self.setWindowTitle("Metocean map")
        self.setMinimumSize(300, 160)
        self.setMaximumSize(900, 1600)                  # (el alto lo da la colocación junto a la caja)
        self.coast = None
        self._coast_key = None
        self._fetching = False
        self._fetch_err = ""
        self._land_cache = (None, None)
        self._close_r = QRectF()
        self._hdg_switch = QRectF()
        self.parts = {k: PartToggle(self, k) for k in ("map", "values")}
        self._rose = None                                  # (cx, cy, R) de la rosa: clic = rumbo manual
        self._hdg_drag = False
        self.split = SplitHandle(self)
        self.cells = {}                                    # valores de las secciones (como la emergente)
        self._V = QRectF()
        self._rz_t = QTimer(self, singleShot=True, interval=180, timeout=self.update)
        self._now_dot = self._now_box = self._now_chip = None
        self.hdg_btn = HeadingButton(self)                 # el rumbo, arriba del mapa (pulsable)
        self.gps_btn = GpsButton(self)                     # la pastilla del GPS, abajo (pulsable)
        self.hdg_edit = HeadingEdit(self)
        self.hdg_edit.hide()
        self._poll = QTimer(self, interval=400, timeout=self._check_fetch)
        self._tick = QTimer(self, interval=2000, timeout=lambda: self.isVisible() and self.refresh())
        self._tick.start()                               # (el rumbo del barco cambia aunque no haya datos nuevos)
        g = app.st.cfg.get("qt_map_geom")
        if g:
            self._placed_size = QSize(g[2], g[3])
            self.setGeometry(QRect(*g))
        else:
            a = app.work_area(app.win)
            self.setGeometry(QRect(a.left() + 40, a.top() + 60, 420, 560))
        self.ensure_coast()

    # --------------------------------------------------------------- partes
    def part_on(self, part):
        return bool(self.app.st.cfg.get("map_part_" + part, True))

    def set_part(self, part, on):
        """Encender / apagar el mapa o los valores (siempre queda al menos una de las dos)."""
        c = self.app.st.cfg
        c["map_part_" + part] = bool(on)
        if not self.part_on("map") and not self.part_on("values"):
            c["map_part_" + ("values" if part == "map" else "map")] = True
        self.app.save()
        for b in self.parts.values():
            b.update()
        self.hdg_btn.setVisible(self.part_on("map"))
        self.gps_btn.setVisible(self.part_on("map"))
        cp = getattr(self.app, "cpanel", None)
        if cp is not None and self.part_on("values"):
            cp.hide()
        if c.get("quad"):
            self.app.quad_arrange()
        else:
            self.app.arrange_map()
        self.refresh()

    def preferred_height(self, w):
        """Alto que pide la ventana con ese ancho (no depende de los textos: la ventana no cambia sola)."""
        k = self.app.st.k
        th = round(30 * k)
        vh = self._nominal_vals_h() if self.part_on("values") else 0
        if not self.part_on("map"):
            return th + vh + round(14 * k)
        if vh:
            return th + round(w * 0.98) + vh + round(14 * k)
        return th + round(w * 1.05) + round(14 * k)

    def _nominal_vals_h(self):
        n = max(1, len(self.app.shown_order()))
        return math.ceil(n / 2) * round(64 * self.app.st.k) + round(4 * self.app.st.k)

    def _vals_layout(self, w, h):
        """(columnas, filas, alto de celda, escala): el texto se adapta al sitio que hay (dos columnas o una,
        lo que deje la letra más grande). El tamaño de la ventana no se toca."""
        k = max(0.8, self.app.st.k)
        cells = list(self.cells.values())
        if not cells:
            return 1, 1, h, k
        n = len(cells)
        nats = [c.natural(3) for c in cells]
        nw, nh = max(a for a, _ in nats), max(b for _, b in nats)
        best = None
        for cols in ((2, 1) if n > 1 else (1,)):
            rows = math.ceil(n / cols)
            cw = (w - (cols - 1)) / cols
            ch = (h - (rows - 1)) / rows
            sc = min(1.1 * k, (cw - StripCell.PAD_X) / max(1.0, nw), (ch - 2 * StripCell.PAD_Y - 12 * k) / max(1.0, nh))
            if best is None or sc > best[3] * 1.04:
                best = (cols, rows, ch, sc)
        cols, rows, ch, sc = best
        return cols, rows, ch, max(0.45 * k, sc)

    def glass_a(self):
        """Opacidad del fondo del mapa. Redondo con la paleta de cristal (día): Windows no lo desenfoca
        (se vería el cuadrado), así que manda la transparencia elegida, sin el esmerilado: apagada, opaco."""
        if glass_theme() and self.no_blur():
            return max(0.3, min(1.0, float(self.app.st.cfg.get("alpha", 1.0))))
        return GLASS["a"]

    def kinds_shown(self):
        """Secciones que se ven: todas; con las secciones desvinculadas y el cursor en una, solo esa."""
        st = self.app.st
        kinds = list(self.app.shown_order())
        if not st.linked and st.hover_t is not None and st.hover_kind in kinds:
            return [st.hover_kind]
        return kinds

    def _ensure_cells(self):
        kinds = self.kinds_shown()
        if list(self.cells) != kinds:
            for c in self.cells.values():
                c.setParent(None)
                c.deleteLater()
            self.cells = {k_: StripCell(self, k_) for k_ in kinds}
            for k_, c in self.cells.items():
                c.setVisible(self.part_on("values"))

    def refresh(self):
        """Valores al día (cursor o ahora), reparto de la ventana y repintado."""
        if not self.isVisible():
            return
        d = self.app.st.data
        self._ensure_cells()
        if d and self.part_on("values"):
            t, _ = self.time_shown()
            vals = CursorPanel.values(self, d, t)
            hdg = self.heading()[0]
            self._fv = {f["key"]: f for f in force_values(self.app, d, t)}
            for kind, c in self.cells.items():
                v = vals.get(kind)
                if v is None:
                    continue
                tag = ""
                fo = self._fv.get(kind)
                if hdg is not None and fo is not None and not fo.get("crossed"):   # (cruzada: dos lados)
                    frm = fo["frm"] if fo["frm"] is not None else (fo["push"] + 180) % 360   # (corriente: de dónde viene)
                    tag = rel_side(norm180(frm - hdg))
                c.set_data(tag, COL["dim"], *v)
        self._relayout()
        self.update()

    MINI_MIN = 150                   # (redonda) lado mínimo del mapa (en mini)

    def is_mini(self):
        """Mapa «mini»: tan pequeño que solo se dibujan los vectores (sin textos). Entra solo al encogerlo."""
        return bool(getattr(self, "_mini", False))

    def _calc_mini(self):
        k = self.app.st.k
        W, H = self.width(), self.height()
        cur = self.is_mini()
        if self.round_on():                                # redonda: por el diámetro
            val, t_in, t_out = min(W, H), 480 * k, 520 * k   # (por debajo, los rótulos ya no caben)
        else:                                              # cuadrada: por el hueco del mapa
            if not self.part_on("map"):
                return False
            th = 30 * k
            bottom = (self._V.top() - 6 * k) if (self.part_on("values") and self._V.height() > 0) else H - 6 * k
            val, t_in, t_out = min(W - 12 * k, bottom - th - 6 * k), 230 * k, 255 * k
        return val < (t_out if cur else t_in)             # (dos umbrales: no salta en el límite)

    def _relayout(self):
        was = self.is_mini()
        if self.round_on():
            self._mini = self._calc_mini()
        self._relayout_()
        if not self.round_on():
            self._mini = self._calc_mini()
        if self.is_mini():                                  # mini: sin rumbo ni GPS pulsables (no se ven)
            self.hdg_btn.hide()
            self.gps_btn.hide()
            self.hdg_edit.hide()
        if self.is_mini() != was:
            self._dirty = True
            if not self.is_mini():
                self.setToolTip("")

    def _relayout_(self):
        k = self.app.st.k
        W, H = self.width(), self.height()
        th = round(30 * k)
        bs = round(th * 0.72)                                       # botones de la barra de título
        cs = round(th * 0.62)
        x = W - cs - 6 * k - 6 * k - cs - 4 * k - cs - 4 * k     # (×, — y ☰, a la derecha)
        for part in ("values", "map"):
            x -= bs
            self.parts[part].setGeometry(int(x), int((th - bs) / 2), bs, bs)
            x -= 3 * k
        self._title_right = x
        if self.round_on():
            for b in self.parts.values():
                b.hide()
            for c in self.cells.values():
                c.hide()
            self.split.hide()
            self._V = QRectF()
            self.hdg_btn.show()
            self.gps_btn.show()
            self._round_geom_apply()
            return
        for b in self.parts.values():
            b.show()
        if not self.mask().isEmpty():
            self.clearMask()
        von = self.part_on("values")
        for c in self.cells.values():
            c.setVisible(von)
        self.hdg_btn.setVisible(self.part_on("map"))
        self.gps_btn.setVisible(self.part_on("map"))
        if not von:
            self._V = QRectF()
            self.split.hide()
            return
        avail = H - th - 12 * k
        if not self.part_on("map"):
            vh = avail
            self.split.hide()
        else:
            f = self.app.st.cfg.get("map_vals_frac")
            vh = f * avail if f else min(self._nominal_vals_h(), avail * 0.45)
            vh = max(70 * k, min(vh, avail - 170 * k))
            sh = round(8 * k)                                       # divisor arrastrable
            self.split.setGeometry(int(6 * k), int(H - 6 * k - vh - sh), int(W - 12 * k), sh)
            self.split.show()
            self.split.raise_()
        top = th + 6 * k if not self.part_on("map") else H - vh - 6 * k
        self._V = QRectF(6 * k, top, W - 12 * k, vh)
        cols, rows, ch, sc = self._vals_layout(self._V.width(), self._V.height())
        cw = (self._V.width() - (cols - 1)) / cols
        for i, c in enumerate(self.cells.values()):
            r, col_ = divmod(i, cols)
            c.setGeometry(int(self._V.left() + col_ * (cw + 1)), int(self._V.top() + r * (ch + 1)), int(cw), int(ch))
            c.set_scale(3, sc)

    # --------------------------------------------------------------- datos
    def km(self):
        v = self.app.st.cfg.get("map_km", MAP_KM_DEFAULT)
        return v if v in MAP_KM_CHOICES else MAP_KM_DEFAULT

    def center(self):
        d, c = self.app.st.data or {}, self.app.st.cfg
        return d.get("pos") or (c.get("lat"), c.get("lon"))

    def ensure_coast(self):
        lat, lon = self.center()
        if lat is None:
            return
        key = coast_key(lat, lon)
        if key == self._coast_key and (self.coast is not None or self._fetching or
                                       time.time() - getattr(self, "_fail_t", 0) < 600):
            return                                       # (sin internet: se reintenta cada 10 min)
        self._coast_key = key
        self.coast = coast_load(lat, lon)
        self._land_cache = (None, None)
        if self.coast is None and not self._fetching:
            self._fetching, self._fetch_err = True, ""
            self._result = None

            def work():
                try:
                    self._result = ("ok", coast_fetch(lat, lon))
                except Exception as ex:                  # noqa: BLE001
                    self._result = ("err", str(ex)[:120])
            threading.Thread(target=work, daemon=True).start()
            self._poll.start()

    def _check_fetch(self):
        res = getattr(self, "_result", None)
        if res is None:
            return
        self._poll.stop()
        self._fetching = False
        self._result = None
        if res[0] == "ok":
            self.coast = res[1]
            self._land_cache = (None, None)
        else:
            self._fetch_err = res[1]
            self._fail_t = time.time()
            print(f"coastline: {res[1]}", file=sys.stderr)
        self.update()

    def time_shown(self):
        """(instante de los VALORES, ¿es el del cursor?). Sin cursor: el «ahora» de los datos, el mismo de
        los valores principales de la caja (se renuevan a la vez, cada minuto del reloj del PC)."""
        st = self.app.st
        d = st.data or {}
        return (st.hover_t, True) if st.hover_t is not None else (d.get("now", time.time()), False)

    def clock_shown(self):
        """La hora que se ESCRIBE en el mapa: la del cursor o, sin él, la del reloj del PC en este momento."""
        t, cursor = self.time_shown()
        return (t if cursor else time.time()), cursor

    def heading(self):
        """(rumbo, de dónde sale) — giro/compás por NMEA; si no, rumbo sobre el fondo con el barco en marcha."""
        inst = getattr(self.app, "inst", None)
        if inst is None:
            return None, ""
        now = time.time()
        man = self.app.st.cfg.get("map_hdg_manual")
        if self.hdg_mode() == "manual" and man is not None:
            return float(man) % 360, "manual"
        h = inst._get("hdg", now)
        if h is not None:
            return h % 360, "NMEA"
        cog, sog = inst._get("cog", now), inst._get("sog", now)
        if cog is not None and sog is not None and sog >= COG_MIN_KN:
            self._cog_last = (cog % 360, now)                   # (se recuerda para cuando se pare)
            return cog % 360, "COG"
        last = getattr(self, "_cog_last", None)
        if last and now - last[1] <= COG_KEEP_S and (sog is not None or cog is not None):
            return last[0], "COG last"                          # parado: el último rumbo con arrancada
        return None, ""

    def hdg_input_problem(self):
        """Si la entrada propia del rumbo está encendida pero no da rumbo: por qué (o "")."""
        c = self.app.st.cfg
        if not c.get("hdg_on"):
            return ""
        now = time.time()
        inst = getattr(self.app, "inst", None)
        if inst is not None and inst._get("hdg", now) is not None:
            return ""
        lst = getattr(self.app, "aux", {}).get("hdg")
        err = getattr(self.app, "aux_err", {}).get("hdg") or (lst.err if lst else "")
        if err:
            return "heading input: " + err
        if lst and now - lst.last_rx < 15:
            return "heading input: no HDT / THS / HDG with variation"
        if lst:
            return f"heading input: no data ({lst.status or lst.describe()})"
        return "heading input: not started"

    def heading_reason(self):
        """Por qué no hay rumbo (para decirlo en el mapa)."""
        inst = getattr(self.app, "inst", None)
        now = time.time()
        c = self.app.st.cfg
        prob = self.hdg_input_problem()
        if prob:
            return prob
        sog = inst._get("sog", now) if inst else None
        cog = inst._get("cog", now) if inst else None
        if sog is None and cog is None:
            return ("no heading or course by NMEA" if c.get("hdg_on") else
                    "heading input off (menu ▸ Instruments (NMEA))")
        if sog is not None and sog < COG_MIN_KN:
            return f"GPS speed {sog:.1f} kn: course not reliable"
        return "GPS course without speed"

    def hdg_mode(self):
        """«auto» (NMEA o GPS) o «manual». Se elige en el propio mapa (interruptor GPS | MAN)."""
        c = self.app.st.cfg
        m = c.get("map_hdg_mode")
        if m in ("auto", "manual"):
            return m
        return "manual" if c.get("map_hdg_manual") is not None else "auto"

    def set_hdg_mode(self, mode):
        c = self.app.st.cfg
        c["map_hdg_mode"] = mode
        if mode == "manual" and c.get("map_hdg_manual") is None:
            self.app.save()
            self.edit_heading()                          # (aún no hay rumbo manual: se escribe)
            return
        self.app.save()
        self.update()

    def set_manual_heading(self, v):
        """Rumbo manual (y pasa a modo manual). None = se borra y vuelve a NMEA / GPS."""
        c = self.app.st.cfg
        if v is None:
            c.pop("map_hdg_manual", None)
            c["map_hdg_mode"] = "auto"
        else:
            c["map_hdg_manual"] = round(float(v)) % 360
            c["map_hdg_mode"] = "manual"
        self.app.save()
        self.update()

    def edit_heading(self):
        """Escribir el rumbo a mano (empieza con el que se ve ahora)."""
        ed = self.hdg_edit
        man = self.app.st.cfg.get("map_hdg_manual")
        h = man if self.hdg_mode() == "manual" and man is not None else self.heading()[0]
        ed.setText("" if h is None else f"{float(h):.0f}")
        if self.round_on():                                # redonda: una casilla pequeña sobre el valor
            cx, cy, R0, Ri, rtop, _rb = self._round_geom()
            k = self.app.st.k
            w_, h_ = round(96 * k), round(28 * k)
            ed.setGeometry(round(cx - w_ / 2), round(cy - rtop[1] - h_ * 0.75), w_, h_)
        else:
            ed.setGeometry(self.hdg_btn.geometry())
        ed.show()
        ed.raise_()
        self.activateWindow()
        ed.setFocus()
        ed.selectAll()

    def _edit_done(self, apply=True):
        ed = self.hdg_edit
        if not ed.isVisible():
            return
        ed.hide()
        if apply:
            t = ed.text().strip().replace("°", "")
            try:
                if t:
                    self.set_manual_heading(float(t) % 360)
            except ValueError:
                pass
        if self.app.st.cfg.get("map_hdg_manual") is None:   # se pidió manual pero no se escribió nada
            self.app.st.cfg["map_hdg_mode"] = "auto"
        self.update()

    def vessel_pos(self):
        g = getattr(self.app, "gps", None)
        if g and time.time() - g.get("t", 0) < 120:
            return g["lat"], g["lon"]
        return None

    # --------------------------------------------------------------- eventos
    def wheelEvent(self, e):
        """Rueda: adelante / atrás en el pronóstico, 1 h por golpe (Shift: 1 día), como en la caja; el
        valor, la rosa y la caja siguen esa hora. Ctrl + rueda: acercar / alejar el mapa."""
        if not (e.modifiers() & Qt.ControlModifier):       # fluido: 20 min por golpe de rueda (el
            raw = e.angleDelta().y() or e.angleDelta().x()  #  touchpad, continuo); Shift: 6 h por golpe
            if raw:
                per = 6.0 if e.modifiers() & Qt.ShiftModifier else 1 / 3
                self.app.step_time(-raw / 120.0 * per)
            e.accept()
            return
        ch = MAP_KM_CHOICES
        i = ch.index(self.km())
        i = max(0, min(len(ch) - 1, i + (-1 if e.angleDelta().y() > 0 else 1)))
        if ch[i] != self.km():
            self.app.st.cfg["map_km"] = ch[i]
            self._land_cache = (None, None)
            self.update()
            QToolTip.showText(QCursor.pos(), f"Radius {ch[i]} km  (Ctrl + wheel)", self)

    def mouseDoubleClickEvent(self, e):
        self._mv_press = None                               # (el doble clic no arrastra la ventana)
        rg = getattr(self, "_rgeom", None)
        if self.round_on() and rg is not None and (
                self.is_mini() or getattr(self, "_pre_full", None) is not None
                or math.hypot(e.position().x() - rg[0], e.position().y() - rg[1]) > rg[2]):
            self.toggle_full()                              # doble clic en el bisel (en el mini, en cualquier
            return                                          #  sitio): pantalla completa ↔ el tamaño de antes
        self.app.st.cfg["map_km"] = MAP_KM_DEFAULT
        self._land_cache = (None, None)
        self.update()

    def _hdg_at(self, pos):
        """Rumbo (°) que señala el punto `pos` visto desde el barco; None fuera de la rosa o sin modo manual."""
        ro = self._rose
        if ro is None or self.hdg_mode() != "manual" or not self.part_on("map"):
            return None
        dx, dy = pos.x() - ro[0], pos.y() - ro[1]
        r = math.hypot(dx, dy)
        if r > ro[2] or (r < 6 and not self._hdg_drag):
            return None
        return math.degrees(math.atan2(dx, -dy)) % 360

    def _point_heading(self, pos, save=False):
        h = self._hdg_at(pos)
        if h is None:
            return False
        c = self.app.st.cfg
        c["map_hdg_manual"] = round(h) % 360
        if self.hdg_edit.isVisible():                      # el cuadro abierto sigue al ratón
            self.hdg_edit.setText(f"{c['map_hdg_manual']:.0f}")
        if save:
            self.app.save()
        self.refresh()
        return True

    def _rim_at(self, pos):
        """¿El punto está en el filo del círculo (para cambiar el tamaño)?"""
        if not self.round_on():
            return False
        cx, cy, R0 = self.width() / 2, self.height() / 2, min(self.width(), self.height()) / 2
        return R0 - 8 * self.app.st.k <= math.hypot(pos.x() - cx, pos.y() - cy) <= R0 + 2

    def _edges(self, pos):
        if self.round_on():                               # (redonda: el tamaño, desde el filo del círculo)
            return Qt.Edges()
        return super()._edges(pos)

    def enterEvent(self, e):
        if self.round_on():                                 # (los botones del filo se ven al pasar)
            self._dirty = True
            self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self.round_on():
            self._dirty = True
            self.update()
        super().leaveEvent(e)

    def rim_edges(self, pos):
        """(redonda) Si el punto está en el filo: el «borde» que le toca según su rumbo (para la doble
        flecha: ↕ arriba y abajo, ↔ a los lados, diagonales entre medias); si no, None."""
        if not self._rim_at(pos):
            return None
        a = math.degrees(math.atan2(pos.x() - self.width() / 2, -(pos.y() - self.height() / 2))) % 360
        i = int(((a + 22.5) % 360) // 45)
        return (Qt.TopEdge, Qt.TopEdge | Qt.RightEdge, Qt.RightEdge, Qt.RightEdge | Qt.BottomEdge,
                Qt.BottomEdge, Qt.BottomEdge | Qt.LeftEdge, Qt.LeftEdge, Qt.LeftEdge | Qt.TopEdge)[i]

    def start_rim(self, gp):
        g = self.geometry()
        self._rim = (QPointF(g.center()), g)
        self._rim_p0 = QPointF(gp)                       # (hasta que el ratón se mueva de verdad, nada:
        self._rim_moved = False                          #  un clic o un doble clic no cambian el tamaño)

    def _screen_area(self, pt=None):
        sc = QGuiApplication.screenAt((pt or self.geometry().center()))
        return (sc or QGuiApplication.primaryScreen()).availableGeometry()

    def _fit_square(self, c, s_, a):
        """Cuadrado de lado s_ centrado en c, dentro de la pantalla (se corre si hace falta)."""
        s_ = int(max(self.MINI_MIN, min(s_, a.width(), a.height())))
        r = QRect(int(c.x() - s_ / 2), int(c.y() - s_ / 2), s_, s_)
        r.moveLeft(max(a.left(), min(r.left(), a.right() + 1 - s_)))
        r.moveTop(max(a.top(), min(r.top(), a.bottom() + 1 - s_)))
        return r

    def rim_move(self, gp):
        """Arrastrando el filo: el centro quieto y el radio hasta el ratón (siempre redonda), hasta el alto
        de la pantalla. Mientras se arrastra se pinta la imagen ya hecha, escalada (sin parpadeo); el
        dibujo completo, al soltar."""
        c0, _g0 = self._rim
        if not getattr(self, "_rim_moved", True):
            p0 = getattr(self, "_rim_p0", gp)
            if math.hypot(gp.x() - p0.x(), gp.y() - p0.y()) < 4:
                return
            self._rim_moved = True
        a = self._screen_area(c0.toPoint())
        r = self._fit_square(c0, 2 * math.hypot(gp.x() - c0.x(), gp.y() - c0.y()), a)
        if r != self.geometry():
            self.setGeometry(r)

    def toggle_full(self):
        """(redonda) Doble clic en el bisel (o en el mini): tan grande como la pantalla ↔ el tamaño y el
        sitio de antes. Es un estado pasajero: no cambia el tamaño recordado ni el sitio del mapa, y
        mientras dura nada lo recoloca (ni la caja al moverse)."""
        prev = getattr(self, "_pre_full", None)
        if prev is not None:
            self._pre_full = None
            self._placed_rect = prev                      # (no es un arrastre del usuario)
            self._placed_size = prev.size()               # (ni un tamaño elegido a mano)
            self.setGeometry(prev)
            if (self.app.map_free_rect() is None
                    or self.app.win.geometry() != getattr(self, "_pre_full_box", None)):
                self.app.arrange_map()                    # (pegado a la caja: a su lado, sin taparla)
        else:
            self._pre_full = self.geometry()
            self._pre_full_box = self.app.win.geometry()
            a = self._full_area()
            r = self._fit_square(QPointF(a.center()), min(a.width(), a.height()), a)
            self._placed_rect = r
            self._placed_size = r.size()
            self.setGeometry(r)
        self._dirty = True
        self.update()

    def _full_area(self):
        """Dónde cabe la «pantalla completa»: toda la pantalla, o —si la caja está a la vista en esa
        pantalla— el mayor hueco a su lado (izquierda, derecha, arriba o abajo), sin taparla nunca."""
        a = self._screen_area()
        win = self.app.win
        if not win.isVisible() or win.isMinimized():
            return a
        b = win.frameGeometry().intersected(a)
        if b.isEmpty():
            return a
        gap = 6
        cands = [QRect(a.left(), a.top(), b.left() - gap - a.left(), a.height()),          # izquierda
                 QRect(b.right() + 1 + gap, a.top(), a.right() - b.right() - gap, a.height()),   # derecha
                 QRect(a.left(), a.top(), a.width(), b.top() - gap - a.top()),           # arriba
                 QRect(a.left(), b.bottom() + 1 + gap, a.width(), a.bottom() - b.bottom() - gap)]   # abajo
        best = max(cands, key=lambda q: min(q.width(), q.height()))
        if min(best.width(), best.height()) < self.MINI_MIN:
            return a                                       # (no hay hueco: toda la pantalla)
        return best

    def leave_full(self):
        """Si está a pantalla completa (doble clic), vuelve a su tamaño de antes."""
        if getattr(self, "_pre_full", None) is not None:
            self.toggle_full()

    def end_rim(self):
        if getattr(self, "_rim", None) is None:
            return
        self._rim = None
        if not getattr(self, "_rim_moved", True):          # (solo un clic en el filo: nada cambió)
            return
        self._pre_full = None                              # (tamaño elegido a mano: ya no hay «antes»)
        self._dirty = True
        self._land_cache = (None, None)
        self._relayout()
        self.update()
        docked = self.app.map_free_rect() is None and self.app.win.isVisible() and not self.app.win.isMinimized()
        self._user_rz = True
        self._remember_size()
        self._user_rz = False
        if docked:                                         # pegado a la caja: sigue pegado, con el tamaño nuevo
            self.app.arrange_map()                         #  (el centro no se queda: se ajusta a su lado)
        self.app.save()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self._close_r.contains(e.position()):
            self.app.set_map(False)
            return
        if e.button() == Qt.LeftButton and getattr(self, "_min_r", QRectF()).contains(e.position()):
            self.app.map_minimize()                        # — : el mapa se minimiza (la caja se queda)
            return
        if e.button() == Qt.LeftButton and getattr(self, "_menu_r", QRectF()).contains(e.position()) \
                and not self.round_on():
            self.app.show_menu(e.globalPosition().toPoint())
            return
        if (e.button() == Qt.LeftButton and self.app.st.hover_t is not None
                and getattr(self, "_when_r", QRectF()).contains(e.position())):
            self.app.time_now()                            # clic en la hora (CURSOR): vuelve a «ahora»
            return
        if self.round_on() and e.button() == Qt.LeftButton:
            if getattr(self, "_menu_r", QRectF()).contains(e.position()):
                self.app.show_menu(e.globalPosition().toPoint())
                return
            if self._rim_at(e.position()):                 # arrastrar el filo: más grande / más pequeña
                self.start_rim(e.globalPosition())
                return
        if (e.button() == Qt.LeftButton and not self._edges(e.position().toPoint())
                and self._point_heading(e.position())):   # manual: la proa, hacia donde se pulsa
            self._hdg_drag = True
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._hdg_drag:
            self._point_heading(e.position())
            return
        if getattr(self, "_rim", None) is not None:        # redonda: el radio sigue al ratón (a ritmo fijo,
            return                                         #  desde el vigilante del cursor: sin parpadeo)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if getattr(self, "_rim", None) is not None:
            self.end_rim()
            return
        if self._hdg_drag:
            self._hdg_drag = False
            self.app.save()
            self.update()
            return
        super().mouseReleaseEvent(e)

    def moveEvent(self, e):
        super().moveEvent(e)
        self._remember()
        app = self.app
        if (self.isVisible() and not getattr(app, "_booting", False)
                and self.geometry() != getattr(self, "_placed_rect", None)):
            if not hasattr(self, "_side_t"):              # lo movió el usuario: al soltar, se pega a ese lado
                self._side_t = QTimer(self, singleShot=True, interval=350, timeout=self._side_check)
            self._side_t.start()

    def _side_check(self):
        if left_button_down():                              # (aún arrastrando: en Windows, Qt no se entera
                                                             #  de cuándo se suelta tras mover la ventana)
            self._side_t.start()
            return
        if (self.geometry() == getattr(self, "_placed_rect", None)
                or getattr(self, "_pre_full", None) is not None):
            return                                          # (lo colocó el programa, o a pantalla completa)
        self.app.map_moved_by_user()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._rz_t.start()                                 # (la tierra se recalcula al soltar)
        self._relayout()
        self._remember()
        self._remember_size()

    def _remember_size(self):
        """Tamaño elegido a mano (borde de la ventana): se guarda aparte para el modo normal y el compacto y
        se usa al colocar el mapa, también al volver a abrir la app. En 4 cuartos manda la columna."""
        app = self.app
        c = app.st.cfg
        if (not self.isVisible() or getattr(app, "_booting", False) or c.get("quad")
                or self.size() == getattr(self, "_placed_size", None)
                or not (left_button_down() or getattr(self, "_user_rz", False))):
            return                                         # (solo lo que el usuario cambia con el ratón)
        c["map_size_compact" if c.get("compact") else "map_size_normal"] = [self.width(), self.height()]
        if c.get(app.map_free_key()) or (c.get("compact") and not c.get("quad")):   # suelto: su sitio,
                                                                                     #  con el tamaño nuevo
            g = self.geometry()
            c[app.map_free_key()] = [g.x(), g.y(), g.width(), g.height()]
            self._placed_rect = g
        if not hasattr(app, "_save_t"):
            app._save_t = QTimer(singleShot=True, timeout=app.save)
        app._save_t.start(600)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.refresh)

    def hideEvent(self, e):
        super().hideEvent(e)
        prev = getattr(self, "_pre_full", None)
        if prev is not None and not getattr(self.app, "_booting", False):   # se oculta a pantalla completa:
                                                                            #  al volver, como antes
            self._pre_full = None
            self._placed_rect = prev
            self.setGeometry(prev)

    def _remember(self):
        if self.isVisible():
            g = self.geometry()
            self.app.st.cfg["qt_map_geom"] = [g.x(), g.y(), g.width(), g.height()]

    def glass(self):
        self.update()

    # --------------------------------------------------------------- dibujo
    # ---- dibujo en dos capas guardadas (debajo / encima del barco): la onda «en vivo» se anima entre
    #      ellas sin volver a dibujar todo el mapa (solo se recalcula cuando algo cambia)
    def update(self, *a):
        self._dirty = True
        super().update(*a)

    def repaint(self, *a):
        self._dirty = True
        super().repaint(*a)

    def anim_tick(self):
        """Paso de la animación (lo da el pulso de la app): solo la marca NOW, y solo con datos de ahora."""
        if not self.isVisible() or self.time_shown()[1]:
            return
        r = getattr(self, "_now_box", None)
        if r is None:
            return
        self._anim_pending = True
        QWidget.update(self, r.toAlignedRect().adjusted(-2, -2, 2, 2))

    def paintEvent(self, e):
        if not self.round_on():
            super().paintEvent(e)                        # fondo y marco, como las demás ventanas
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr)
        anim = getattr(self, "_anim_pending", False)       # solo un paso de la onda: capas guardadas
        self._anim_pending = False
        if getattr(self, "_rim", None) is not None and getattr(self, "_layers", None):   # arrastrando el filo:
            p = QPainter(self)                                                            #  la imagen hecha,
            p.setRenderHint(QPainter.SmoothPixmapTransform)                               #  escalada
            for pm in self._layers:
                p.drawPixmap(QRectF(0, 0, self.width(), self.height()), pm,
                             QRectF(0, 0, pm.width(), pm.height()))
            p.end()
            return
        now_ = time.perf_counter()
        lk = getattr(self, "_layers_key", None)
        if (getattr(self, "_layers", None) and lk is not None and lk != key and self._rz_t.isActive()
                and now_ - getattr(self, "_render_at", 0.0) < 0.3):
            p = QPainter(self)                             # cambiando de tamaño (borde de la ventana): la
            p.setRenderHint(QPainter.SmoothPixmapTransform)   # imagen hecha, estirada; al parar se rehace
            for pm in self._layers:
                p.drawPixmap(QRectF(0, 0, self.width(), self.height()), pm,
                             QRectF(0, 0, pm.width(), pm.height()))
            p.end()
            return
        if not anim or getattr(self, "_dirty", True) or getattr(self, "_layers_key", None) != key:
            self._render_at = now_
            layers = []
            for _ in range(2):
                pm = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
                pm.setDevicePixelRatio(dpr)
                pm.fill(Qt.transparent)
                layers.append(pm)
            pb, pt = QPainter(layers[0]), QPainter(layers[1])
            for q in (pb, pt):
                q.setRenderHint(QPainter.Antialiasing)
                q.setRenderHint(QPainter.TextAntialiasing)
            self._now_dot = self._now_box = self._now_chip = None
            try:
                self._render(pb, pt)
            finally:
                pb.end()
                pt.end()
            self._layers, self._layers_key, self._dirty = layers, key, False
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        sea = getattr(self, "_sea_path", None)
        if sea is not None and not self.round_on():        # (ventana cuadrada: bajo el mar, sin el fondo
            p.setCompositionMode(QPainter.CompositionMode_Clear)   #  de la ventana: el mar ya lleva el suyo)
            p.fillPath(sea, Qt.black)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.drawPixmap(0, 0, self._layers[0])
        p.drawPixmap(0, 0, self._layers[1])
        self._paint_now_pulse(p)
        p.end()

    def _paint_now_pulse(self, p):
        """La marca NOW «en vivo»: una onda verde que sale de su contorno y se apaga, y el punto que late."""
        nd, nb = getattr(self, "_now_dot", None), getattr(self, "_now_chip", None)
        if nd is None or nb is None or self.time_shown()[1]:
            return
        k, ph0 = self.app.st.k, self.app.st.pulse
        p.save()
        p.setBrush(Qt.NoBrush)
        for ph in (ph0, (ph0 + 0.5) % 1.0):
            g = (1.5 + 7.0 * ph) * k
            r = nb.adjusted(-g, -g, g, g)
            p.setPen(QPen(qc(COL["live"], 0.75 * (1 - ph) ** 1.3), (2.0 - 0.9 * ph) * k))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(QPen(qc(COL["bg"], 0.8 * (1 - ph0)), 1.3 * k))
        rr = (2.8 + 4.2 * ph0) * k
        p.drawEllipse(nd, rr, rr)
        p.restore()

    def _render(self, p, ptop):
        global _FV_MEMO
        _FV_MEMO = {}
        try:
            self._render_(p, ptop)
        finally:
            _FV_MEMO = None

    def _render_(self, p, ptop):
        self._ptop = ptop
        self._sea_path = None
        k = self.app.st.k
        W, H = self.width(), self.height()
        d = self.app.st.data or {}
        t, cursor = self.time_shown()
        ks = self.kinds_shown()
        forces = [f for f in map_forces(self.app, d, t) if f["kind"] in ks] if d else []

        if self.round_on():                                  # ventana redonda: bisel + mapa dentro
            off = 0 if self.app.st.cfg.get("tz") == "utc" else d.get("off", 0)
            self._when = ((local(self.clock_shown()[0], off, "%a %d %b  %H:%M") if d else ""), cursor)
            M = self._paint_round_frame(p, k)
            self._paint_map(p, M, d, forces, k)
            hb = self._hdg_rect(M, k).toAlignedRect()
            if hb != self.hdg_btn.geometry():
                QTimer.singleShot(0, lambda r=hb: self.hdg_btn.setGeometry(r))
            return
        # ---- barra de título
        th = round(30 * k)
        p.setPen(qc(COL["fg"]))
        p.setFont(font(TYPE["title"] * k, True))
        paint_icon(p, "map", COL["fg"], 10 * k, (th - 16 * k) / 2, 16 * k)
        title_w = QFontMetricsF(p.font()).horizontalAdvance("METOCEAN")
        off = 0 if self.app.st.cfg.get("tz") == "utc" else d.get("off", 0)
        when = (local(self.clock_shown()[0], off, "%a %d %b  %H:%M") + (" UTC" if off == 0 and self.app.st.cfg.get("tz") == "utc" else "")
                if d else "")
        cs = round(th * 0.62)
        self._close_r = QRectF(W - cs - 6 * k, (th - cs) / 2, cs, cs)
        self._min_r = QRectF(self._close_r.left() - 4 * k - cs, (th - cs) / 2, cs, cs)
        self._menu_r = QRectF(self._min_r.left() - 4 * k - cs, (th - cs) / 2, cs, cs)
        right = getattr(self, "_title_right", W - cs - 14 * k) - 6 * k
        self._when = (when, cursor)
        if self.part_on("map"):                                # con mapa: va debajo de la rosa
            p.setFont(font(TYPE["title"] * k, True))
            p.setPen(qc(COL["fg"]))
            p.drawText(QRectF(32 * k, 0, W, th), Qt.AlignVCenter | Qt.AlignLeft, "METOCEAN")
        else:
            self._paint_when(p, None, right, th, k, title_w)
        p.setPen(QPen(qc(COL["dim"]), max(1.3, 1.4 * k)))
        q = self._close_r.adjusted(cs * 0.28, cs * 0.28, -cs * 0.28, -cs * 0.28)
        p.drawLine(q.topLeft(), q.bottomRight())
        p.drawLine(q.topRight(), q.bottomLeft())
        q = self._min_r.adjusted(cs * 0.28, cs * 0.28, -cs * 0.28, -cs * 0.28)   # — (minimizar el mapa)
        p.drawLine(QPointF(q.left(), q.center().y() + 1), QPointF(q.right(), q.center().y() + 1))
        q = self._menu_r.adjusted(cs * 0.26, cs * 0.3, -cs * 0.26, -cs * 0.3)   # ☰ (el mismo menú)
        p.setPen(QPen(qc(COL["fg"]), max(1.2, 1.3 * k)))
        for i in range(3):
            yy = q.top() + q.height() * i / 2
            p.drawLine(QPointF(q.left(), yy), QPointF(q.right(), yy))
        p.setPen(QPen(qc(COL["line"]), 1))
        p.drawLine(QPointF(1, th), QPointF(W - 1, th))

        # ---- reparto: mapa arriba; abajo, los valores (o, sin ellos, la leyenda)
        if self.part_on("map"):
            vals = self.part_on("values") and self._V.height() > 0
            if vals:
                M = QRectF(6 * k, th + 6 * k, W - 12 * k, max(120.0, self._V.top() - th - 12 * k))
            else:                                       # sin los valores: solo el mapa, en toda la ventana
                M = QRectF(6 * k, th + 6 * k, W - 12 * k, max(120.0, H - th - 12 * k))
            self._paint_map(p, M, d, forces, k)
            hb = self._hdg_rect(M, k).toAlignedRect()
            if hb != self.hdg_btn.geometry():
                QTimer.singleShot(0, lambda r=hb: self.hdg_btn.setGeometry(r))

    def _gps_chip_info(self, lat0, lon0):
        """(línea 1, línea 2, color) de la pastilla del GPS: ¿el pronóstico es de donde está el barco?"""
        app, c = self.app, self.app.st.cfg
        if not c.get("gps_on"):
            return "GPS off", "click to set up", COL["dim"]
        vp = self.vessel_pos()
        if vp is None:
            return "GPS …", "no position yet", COL["dim"]
        if c.get("gps_follow"):
            return "GPS ✓ following", "click to stop", COL["live"]
        dist = km(lat0, lon0, *vp)
        if dist < 0.15:
            return "GPS · here", "click to follow", COL["amber"]
        brg = (math.degrees(math.atan2((vp[1] - lon0) * math.cos(math.radians(lat0)), vp[0] - lat0)) + 360) % 360
        return f"GPS {dist:.1f} km {cardinal(brg)}", "click to follow", COL["amber"]

    def _paint_gps_chip(self, p, k, cfont, sfont):
        r = getattr(self, "_gps_r", None)
        if r is None or r.isEmpty():
            return
        l1, l2, col = self._gps_chip
        if self.round_on():                                # redonda: botón redondo «GPS» (el texto, al pasar)
            hot = self.gps_btn.underMouse()
            p.setPen(QPen(qc(col, 1.0 if hot else 0.85), (1.8 if hot else 1.3) * k))
            p.setBrush(qc(mix(COL["bg"], col, 0.22 if hot else 0.10), 0.95))
            p.drawEllipse(r)
            p.setFont(font(TYPE["chart"] * k * 0.66, True))
            p.setPen(qc(col if col != COL["dim"] else COL["fg"]))
            p.drawText(r, Qt.AlignCenter, "GPS")
            self.gps_btn.setToolTip(f"{l1} · {l2}")
            gb = r.toAlignedRect()
            if gb != self.gps_btn.geometry():
                QTimer.singleShot(0, lambda g=gb: self.gps_btn.setGeometry(g))
            return
        h = r.height()
        hot = self.gps_btn.underMouse()
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["shade"], 0.30))
        p.drawRoundedRect(r.translated(1 * k, 1.6 * k), h / 2, h / 2)
        p.setPen(QPen(qc(col, 1.0 if hot else 0.85), (1.8 if hot else 1.3) * k))
        p.setBrush(qc(mix(COL["bg"], col, 0.18 if hot else 0.08), 0.92))
        p.drawRoundedRect(r, h / 2, h / 2)
        p.setFont(cfont)
        p.setPen(qc(col if col != COL["dim"] else COL["fg"]))
        p.drawText(r.adjusted(8 * k, 1 * k, -8 * k, -h * 0.42), Qt.AlignCenter,
                   QFontMetricsF(cfont).elidedText(l1, Qt.ElideRight, r.width() - 16 * k))
        p.setFont(sfont)
        p.setPen(qc(COL["dim"]))
        p.drawText(r.adjusted(8 * k, h * 0.52, -8 * k, -1 * k), Qt.AlignCenter,
                   QFontMetricsF(sfont).elidedText(l2, Qt.ElideRight, r.width() - 16 * k))
        gb = r.toAlignedRect()
        if gb != self.gps_btn.geometry():
            QTimer.singleShot(0, lambda g=gb: self.gps_btn.setGeometry(g))

    def _paint_when(self, p, cx, pos, yc, k, title_w=0.0, draw=True):
        """Marca «NOW» (verde, en vivo) o «CURSOR» (ámbar) con la fecha y la hora mostradas.
        cx None → en la barra de título, ajustada a la derecha de `pos` (y el título «METOCEAN» si cabe);
        si no → pastilla centrada en cx, debajo de la rosa. Devuelve su rectángulo."""
        when, cursor = getattr(self, "_when", ("", False))
        live = COL["live"] if not cursor else COL["amber"]          # verde = ahora · ámbar = instante del cursor
        tag = "NOW" if not cursor else "CURSOR"
        ft = font(TYPE["title"] * k * 0.9, True)
        fb = font(TYPE["chart"] * k * 0.9, True)
        tw_ = QFontMetricsF(ft).horizontalAdvance(when)
        bw = QFontMetricsF(fb).horizontalAdvance(tag) + (20 if not cursor else 12) * k
        bh = 18 * k
        gap = 8 * k
        if cx is None:
            right = pos
            br = QRectF(right - tw_ - gap - bw, yc / 2 - bh / 2, bw, bh)
            tr = QRectF(right - tw_, 0, tw_ + 2, yc)
            outer = br.united(tr)
            if br.left() > 32 * k + title_w + 6 * k:           # el título, solo si cabe
                p.setFont(font(TYPE["title"] * k, True))
                p.setPen(qc(COL["fg"]))
                p.drawText(QRectF(32 * k, 0, br.left(), yc), Qt.AlignVCenter | Qt.AlignLeft, "METOCEAN")
        else:
            pad = 4 * k
            ow = pad + bw + gap + tw_ + 12 * k
            oh = bh + 2 * pad
            outer = QRectF(cx - ow / 2, yc - oh / 2, ow, oh)
            if not draw:
                return outer
            p.setPen(Qt.NoPen)
            p.setBrush(qc(COL["shade"], 0.30))
            p.drawRoundedRect(outer.translated(1 * k, 1.6 * k), oh / 2, oh / 2)
            p.setPen(QPen(qc(live, 0.85), 1.3 * k))
            p.setBrush(qc(COL["bg"], 0.90))
            p.drawRoundedRect(outer, oh / 2, oh / 2)
            br = QRectF(outer.left() + pad, outer.top() + pad, bw, bh)
            tr = QRectF(br.right() + gap, outer.top(), tw_ + 2, oh)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(live))
        p.drawRoundedRect(br, bh / 2, bh / 2)
        if not cursor:                                         # punto «en vivo» (late: _paint_now_pulse)
            p.setBrush(qc(COL["bg"]))
            p.drawEllipse(QPointF(br.left() + 8 * k, br.center().y()), 2.8 * k, 2.8 * k)
            self._now_dot = QPointF(br.left() + 8 * k, br.center().y())
            self._now_chip = QRectF(br)
            self._now_box = br.adjusted(-11 * k, -11 * k, 11 * k, 11 * k)
        p.setFont(fb)
        p.setPen(qc(COL["bg"]))
        p.drawText(br.adjusted((12 if not cursor else 0) * k, 0, 0, 0), Qt.AlignCenter, tag)
        p.setFont(ft)
        p.setPen(qc(COL["fg"]))                           # (la fecha, en el color del texto también con cursor)
        p.drawText(tr, Qt.AlignVCenter | Qt.AlignLeft, when)
        return outer

    def _proj(self, M, lat0, lon0):
        R = min(M.width(), M.height()) / 2
        ppk = R / self.km()                              # píxeles por km
        cx, cy = M.center().x(), M.center().y()
        cl = math.cos(math.radians(lat0))

        def f(lat, lon):
            x = ((lon - lon0 + 180) % 360 - 180) * 111.32 * cl
            y = (lat - lat0) * 110.57
            return cx + x * ppk, cy - y * ppk
        return f, ppk, R, cx, cy

    def _land_image(self, M, lines_px, seed, cx, cy, ppk):
        """Tierra pintada (relleno de la costa). Calcularla cuesta: mientras se cambia el tamaño de la ventana
        se reutiliza la anterior, escalada a la proyección nueva (sin parpadeo), y al soltar se recalcula.
        Devuelve (imagen, rectángulo donde va)."""
        geo = (self.km(), self._coast_key, tuple(round(v, 5) for v in self.center()))
        key = (round(M.width()), round(M.height())) + geo
        c = self._land_cache
        if c[0] == key:
            return c[1], M
        if (self._rz_t.isActive() and c[0] is not None and c[0][2:] == geo and len(c) > 2
                and c[1] is not None):                           # redimensionando: la anterior, reescalada
            M0, cx0, cy0, ppk0 = c[2]
            s = ppk / ppk0
            dst = QRectF(cx + (M0.left() - cx0) * s, cy + (M0.top() - cy0) * s, M0.width() * s, M0.height() * s)
            return c[1], dst
        res = land_mask(lines_px, M.width(), M.height(), seed, step=2 if M.width() * M.height() < 260000 else 3)
        img = None
        if res is not None:
            land, Wm, Hm, step = res
            c = QColor(mix(COL["bg"], COL["land"], 0.42))
            px = bytes((c.blue(), c.green(), c.red(), 235))
            buf = bytearray(Wm * Hm * 4)
            for i in range(Wm * Hm):
                if land[i]:
                    buf[4 * i:4 * i + 4] = px
            img = QImage(bytes(buf), Wm, Hm, Wm * 4, QImage.Format_ARGB32).copy()
        self._land_cache = (key, img, (QRectF(M), cx, cy, ppk))
        return img, M

    def _paint_map(self, p, M, d, forces, k):
        lat0, lon0 = self.center()
        if lat0 is None:
            return
        hr = self._hdg_rect(M, k)                           # el dibujo empieza debajo del rumbo:
        # rosa + NOW/fecha dos líneas por debajo, como un solo bloque centrado en el hueco bajo el rumbo
        pill_h, gap = 26 * k, 20 * k
        chip = self._gps_chip_info(lat0, lon0)              # pie: escala · NOW · GPS (en 1 fila, o en 2)
        cfont, sfont = font(TYPE["chart"] * k * 0.9, True), font(TYPE["chart"] * k * 0.74)
        cw = max(QFontMetricsF(cfont).horizontalAdvance(chip[0]),
                 QFontMetricsF(sfont).horizontalAdvance(chip[1])) + 20 * k
        m8 = 8 * k
        ww = self._paint_when(p, 0.0, None, 0.0, k, draw=False).width()
        two = (M.width() - ww) / 2 - 2 * m8 < max(cw, 80 * k)
        row2 = pill_h + 6 * k if two else 0.0
        mini = self.is_mini()                               # mini: sin rumbo, pie ni rótulos; solo vectores
        if mini:
            pill_h = gap = row2 = 0.0
            tip = self._mini_tip(d, self.time_shown()[0])
            if tip != self.toolTip():
                self.setToolTip(tip)
        a_top, a_bot = (M.top() if mini else hr.bottom()) + 4 * k, M.bottom() - 4 * k
        Rg = max(20 * k, min(M.width() / 2, (a_bot - a_top - gap - pill_h - row2) / 2))
        top = a_top + max(0.0, (a_bot - a_top) - (2 * Rg + gap + pill_h + row2)) / 2
        fy = top + 2 * Rg + gap + pill_h / 2
        rg = self._rgeom if self.round_on() else None
        cxn = None                                          # (redonda: dónde va la pastilla NOW)
        if rg:                                              # ventana redonda: rumbo arriba y NOW · GPS abajo,
            rcx, rcy, Ri, R0 = rg                           #  en el bisel; la rosa, en todo el círculo de dentro
            gs = 26 * k                                     # GPS: un botón redondo junto a NOW
            w1 = ww + 6 * k + gs
            outer = R0 - 4 * k
            y1b = rcy + math.sqrt(max(0.0, outer * outer - (w1 / 2) ** 2))
            fy = y1b - pill_h / 2
            cxn = rcx - w1 / 2 + gs + 6 * k + ww / 2
            y_sc = y1b + 8 * k
            a_top = rcy - Ri + 4 * k                        # (rumbo, hora y GPS van escritos en el bisel)
            a_bot = rcy + Ri - 4 * k
            cyr = (a_top + a_bot) / 2
            Rg = max(20 * k, min((a_bot - a_top) / 2, Ri - 2 * k - abs(cyr - rcy)))
            top = cyr - Rg
        Mc = QRectF(M.left(), top, M.width(), 2 * Rg)
        proj, ppk, R, cx, cy = self._proj(Mc, lat0, lon0)
        R = min(R, (M.width() / 2), (Mc.height() / 2))
        p.save()
        clip = QPainterPath()
        if rg:
            clip.addEllipse(QPointF(rg[0], rg[1]), rg[2], rg[2])
            clip_top = QPainterPath()                        # (lo de encima puede ir en el bisel)
            clip_top.addEllipse(QPointF(rg[0], rg[1]), rg[3], rg[3])
        else:
            clip.addRoundedRect(M, 6 * k, 6 * k)
        p.setClipPath(clip)
        # mar: exactamente igual de transparente que el fondo de fuera (lo sustituye, no se le suma);
        # tierra, costa y la zona apagada van «encima» sin quitar transparencia
        p.setCompositionMode(QPainter.CompositionMode_Source)
        sea = mix(veil(), COL["sea"], 0.22) if crystal() else mix(COL["bg"], COL["sea"], 0.45)   # (cristal: poco color)
        p.fillPath(clip, qc(sea, self.frame_alpha()))
        p.setCompositionMode(QPainter.CompositionMode_SourceAtop)
        self._sea_path = None if rg else clip

        # ---- costa
        lines_px = []
        if self.coast:
            span = self.km() * 1.6 / 111.0
            for ln in self.coast["lines"]:
                if not any(abs(a - lat0) < span and abs(b - lon0) < span * 1.2 for a, b in ln):
                    continue
                lines_px.append([(x - M.left(), y - M.top()) for x, y in (proj(a, b) for a, b in ln)])
        img, dst = (self._land_image(M, lines_px, (cx - M.left(), cy - M.top()), cx, cy, ppk)
                    if lines_px else (None, None))
        if img is not None:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(dst, img)
        if lines_px:
            p.setPen(QPen(qc(mix(COL["fg"], COL["coast"], 0.5), 0.75), max(1.0, 1.2 * k)))
            for pts in lines_px:
                p.drawPolyline(QPolygonF([QPointF(x + M.left(), y + M.top()) for x, y in pts]))

        # ---- zona donde vale el pronóstico: fuera, apagado
        vr = MAP_VALID_KM * ppk
        outside = QPainterPath()
        outside.addRect(M)
        circ = QPainterPath()
        circ.addEllipse(QPointF(cx, cy), vr, vr)
        p.fillPath(outside.subtracted(circ), qc(COL["bg"], 0.60))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)

        # ---- rastro del barco (GPS): una línea fina que se apaga hacia lo más antiguo
        self._paint_track(p, M, proj, k)

        # ---- rosa de fuerzas: rumbos, barco en el centro y cada fuerza en su anillo
        placed = [self._hdg_rect(M, k).adjusted(-4, -4, 4, 4)]
        hdg, hsrc = self.heading()
        VL = max(40 * k, min(96 * k, R * 0.26))            # eslora dibujada (no a escala: para verse)
        if mini:
            VL = max(14 * k, R * 0.30)
        if mini:                                            # mini: ni pie ni escala (todo, en la ayuda)
            self._when_r = QRectF()
            self._gps_chip = chip
            self._foot = (fy, QRectF(), QRectF(), QRectF())
            if rg:
                placed = [QRectF(x0_, y0_, x1_ - x0_, y1_ - y0_) for x0_, y0_, x1_, y1_ in self._outside_round(rg, k)]
        else:
            # ---- pie, en una fila: escala (izq.) · NOW y fecha (centro) · GPS (der.)
            wr = self._paint_when(p, cxn if rg else cx, None, fy, k, draw=False)   # (se pinta al final)
            if not rg:
                self._when_r = QRectF(wr)
            placed.append(wr.adjusted(-3 * k, -3 * k, 3 * k, 3 * k))
            if rg:                                              # redonda: NOW · GPS juntos; la escala, debajo
                ry = fy
                lz = rz = QRectF(wr.left() - 6 * k - gs, fy - gs / 2, gs, gs)
                cw = gs
                two = False
                for x0_, y0_, x1_, y1_ in self._outside_round(rg, k):   # lo de fuera del círculo: ocupado
                    placed.append(QRectF(x0_, y0_, x1_ - x0_, y1_ - y0_))
            elif not two:                                       # todo en la fila de la pastilla
                ry = fy
                lz = QRectF(M.left() + m8, ry - pill_h / 2, wr.left() - m8 - M.left() - m8, pill_h)
                rz = QRectF(wr.right() + m8, ry - pill_h / 2, M.right() - m8 - wr.right() - m8, pill_h)
            else:                                               # estrecho: escala y GPS en la fila de debajo
                ry = wr.bottom() + 6 * k + pill_h / 2
                half = (M.width() - 3 * m8) / 2
                lz = QRectF(M.left() + m8, ry - pill_h / 2, half, pill_h)
                rz = QRectF(M.right() - m8 - half, ry - pill_h / 2, half, pill_h)
            cr = QRectF(rz.right() - min(cw, rz.width()), rz.top(), min(cw, rz.width()), pill_h)
            self._gps_chip = chip
            if rg:
                placed = [r_ for r_ in placed if r_ is not placed[0]]   # (el rumbo ya no está dentro)
                placed = [r_ for r_ in placed if not r_.intersects(wr.adjusted(-3 * k, -3 * k, 3 * k, 3 * k))]
            else:
                self._gps_r = cr
                placed.append(cr.adjusted(-3 * k, -3 * k, 3 * k, 3 * k))
            if rg:                                              # redonda: una línea pequeña abajo (radio y ©)
                note = f"radius {self.km()} km"
                if self.coast and lines_px:
                    note += "  ·  © OpenStreetMap"
                elif not self.coast and (self._fetching or self._fetch_err):
                    note += "  ·  " + ("loading coastline…" if self._fetching else "coastline offline")
                p.setFont(font(TYPE["chart"] * k * 0.78))
                fm_ = QFontMetricsF(p.font())
                nw = fm_.horizontalAdvance(note) + 4 * k
                nr = QRectF(rg[0] - nw / 2, y_sc - fm_.height() / 2, nw, fm_.height())
                self._round_note = (nr, note)
                placed.append(nr.adjusted(-2 * k, -2 * k, 2 * k, 2 * k))
            else:
                self._paint_scale(p, M, ppk, k, ry, lz.width(), placed)
            self._foot = (ry, lz, rz, wr)
        Rc = self._rose_geom(R, VL, k)[0]
        self._rose = (cx, cy, Rc)
        self._paint_rose(p, cx, cy, Rc, hdg, k, placed)
        # ---- referencias: estación de marea y punto DTN
        refs = []
        try:
            port = self.app.tide_port(lat0, lon0)
        except Exception:                                # noqa: BLE001
            port = None
        if port and port.get("lat") is not None and port.get("const"):
            refs.append(("tide", port["lat"], port["lon"], f"Tide · {port.get('name', '')}"))
        F = self.app.dtn_forecast() if hasattr(self.app, "dtn_forecast") else None
        cfg = self.app.st.cfg
        dtn_used = bool(F) and (cfg.get("dtn_src", "dtn") == "dtn" or cfg.get("dtn_compare"))
        if dtn_used and F.get("lat") is not None:                  # solo si se está usando DTN
            refs.append(("dtn", F["lat"], F["lon"], f"DTN {F.get('name', '')}".strip()))
        hl = VL * 0.55                                     # (el barco del centro: su sitio, reservado)
        placed.append(QRectF(cx - hl, cy - hl, 2 * hl, 2 * hl))
        for kind, la, lo, name in ([] if mini else refs):
            r_ = self._paint_ref(p, M, proj, cx, cy, kind, la, lo, name, lat0, lon0, k, placed)
            if r_ is not None:
                placed.append(r_)

        p.restore()                                        # ---- capa de encima (barco, fuerzas, rótulos)
        p = getattr(self, "_ptop", None) or p
        p.save()
        p.setClipPath(clip)
        if hdg is not None:
            self._paint_vessel(p, cx, cy, hdg, k, VL, bow=False)
        else:                                              # sin rumbo: el punto, bien visible
            r0 = VL * 0.22
            p.setPen(QPen(qc(COL["bg"]), 4.5 * k))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), r0, r0)
            p.setPen(QPen(qc(COL["fg"]), 2.2 * k))
            p.drawEllipse(QPointF(cx, cy), r0, r0)
            p.setBrush(qc(COL["fg"]))
            p.drawEllipse(QPointF(cx, cy), 3.2 * k, 3.2 * k)
        self._paint_forces(p, M, cx, cy, R, VL, forces, k, placed)
        if rg:
            p.setClipPath(clip_top)                          # (rumbo, NOW y GPS van en el bisel)

        if rg:                                              # redonda: línea de fe (proa) en el filo de la rosa
            if hdg is not None:
                tone = {"NMEA": COL["live"], "COG": COL["gps"], "COG last": COL["gps"],
                        "manual": COL["amber"]}.get(hsrc, COL["fg"])
                a_ = math.radians(hdg)
                rr_ = self._rose[2] + 2 * k
                tip = QPointF(cx + (rr_ - 9 * k) * math.sin(a_), cy - (rr_ - 9 * k) * math.cos(a_))
                bl = QPointF(cx + (rr_ + 2 * k) * math.sin(a_ - 0.045), cy - (rr_ + 2 * k) * math.cos(a_ - 0.045))
                br = QPointF(cx + (rr_ + 2 * k) * math.sin(a_ + 0.045), cy - (rr_ + 2 * k) * math.cos(a_ + 0.045))
                p.setPen(QPen(qc(COL["bg"]), 1.2 * k))
                p.setBrush(qc(tone))
                p.drawPolygon([tip, bl, br])
        elif not mini:
            self._paint_heading(p, M, k)
            self._paint_when(p, cx, None, fy, k)
            self._paint_gps_chip(p, k, cfont, sfont)

        msg = ""                                         # © de la costa (o aviso): una esquina libre
        if rg or mini:
            pass                                         # (radio y ©: en la línea del GPS, en el bisel)
        elif not self.coast:
            msg = ("Loading coastline…" if self._fetching else
                   "Coastline not available (offline)" if self._fetch_err else "")
        elif lines_px:
            msg = "© OpenStreetMap"
        if msg:
            p.setFont(font(TYPE["chart"] * k * 0.78))
            fm = QFontMetricsF(p.font())
            tw, th_ = fm.horizontalAdvance(msg) + 4 * k, fm.height()
            ry, lz, rz, wr = self._foot
            hr2 = self._hdg_rect(M, k)
            cands = [QRectF(M.right() - 6 * k - tw, M.bottom() - 4 * k - th_, tw, th_),        # abajo a la dcha.
                     QRectF(M.right() - 6 * k - tw, hr2.center().y() - th_ / 2, tw, th_),     # arriba, junto al rumbo
                     QRectF(M.right() - 6 * k - tw, hr2.bottom() + 6 * k, tw, th_),          # bajo el rumbo, dcha.
                     QRectF(M.left() + 6 * k, M.bottom() - 4 * k - th_, tw, th_),             # abajo a la izq.
                     QRectF(M.left() + 6 * k, hr2.bottom() + 6 * k, tw, th_),                 # bajo el rumbo, izq.
                     QRectF(M.right() - 6 * k - tw, rz.top() - 4 * k - th_, tw, th_)]         # encima del GPS
            spot = next((r for r in cands if M.contains(r) and not any(r.intersects(o) for o in placed)), cands[-1])
            p.setPen(qc(COL["dim"], 0.85))
            p.drawText(spot, Qt.AlignRight | Qt.AlignVCenter, msg)
        p.restore()
        if rg:
            return
        p.setBrush(Qt.NoBrush)
        if crystal():                                       # cristal: el filo del mapa, marcado
            p.setPen(QPen(qc("#000000", 0.40), 1))
            p.drawRoundedRect(M.adjusted(1, 1, -1, -1), 5 * k, 5 * k)
            p.setPen(QPen(qc("#ffffff", 0.55), 1))
        else:
            p.setPen(QPen(qc(COL["line"]), 1))
        p.drawRoundedRect(M, 6 * k, 6 * k)

    def _paint_track(self, p, M, proj, k):
        """Rastro del GPS, muy sutil: blanco azulado, fino, más tenue cuanto más antiguo."""
        tr = getattr(self.app, "track", None)
        if not tr or len(tr) < 2 or not self.app.st.cfg.get("track_show", True):
            return
        box = M.adjusted(-40, -40, 40, 40)
        pts = [proj(la, lo) for _, la, lo in tr]
        n = len(pts)
        p.setBrush(Qt.NoBrush)
        for i in range(1, n):
            (x0, y0), (x1, y1) = pts[i - 1], pts[i]
            if not (box.contains(QPointF(x0, y0)) or box.contains(QPointF(x1, y1))):
                continue
            age = 1 - i / (n - 1)                                   # 0 = lo último · 1 = lo más antiguo
            p.setPen(QPen(qc(COL["track"], 0.10 + 0.32 * (1 - age) ** 1.5), max(1.0, 1.4 * k),
                          Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(x0, y0), QPointF(x1, y1))

    def _paint_ref(self, p, M, proj, cx, cy, kind, la, lo, name, lat0, lon0, k, placed=()):
        x, y = proj(la, lo)
        dist = km(lat0, lon0, la, lo)
        col = COL["tide"] if kind == "tide" else COL["gps"] if kind == "gps" else COL["fg"]
        p.setFont(font(TYPE["chart"] * k, kind == "gps"))
        inner = M.adjusted(14 * k, 14 * k, -14 * k, -14 * k)
        if inner.contains(QPointF(x, y)):
            p.setPen(QPen(qc(COL["bg"]), 1.2))
            p.setBrush(qc(col))
            s = 5.5 * k
            if kind == "gps":                            # posición real: punto con mira (no otro barco)
                s = 7 * k
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(qc(COL["bg"]), 4 * k))
                p.drawEllipse(QPointF(x, y), s, s)
                p.setPen(QPen(qc(col), 2 * k))
                p.drawEllipse(QPointF(x, y), s, s)
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    p.drawLine(QPointF(x + dx * s * 0.45, y + dy * s * 0.45), QPointF(x + dx * s * 1.6, y + dy * s * 1.6))
                p.setPen(Qt.NoPen)
                p.setBrush(qc(col))
                p.drawEllipse(QPointF(x, y), 2.2 * k, 2.2 * k)
            elif kind == "tide":
                p.drawPolygon(QPolygonF([QPointF(x, y - s), QPointF(x + s, y + s * 0.8), QPointF(x - s, y + s * 0.8)]))
            else:
                p.drawPolygon(QPolygonF([QPointF(x, y - s), QPointF(x + s, y), QPointF(x, y + s), QPointF(x - s, y)]))
            fm = QFontMetricsF(p.font())
            tw, th_ = fm.horizontalAdvance(name), fm.height()
            best, best_ov = None, None                  # el nombre: a la derecha, izquierda, abajo o arriba
            o_ = 13 * k if kind == "gps" else 8 * k        # (la mira del GPS es más grande)
            for tx, ty in ((x + o_, y - th_ / 2), (x - o_ - tw, y - th_ / 2),
                           (x - tw / 2, y + o_ - 1 * k), (x - tw / 2, y - o_ + 1 * k - th_)):
                rect = QRectF(tx - 2, ty - 1, tw + 4, th_ + 2)
                ov = sum(rect.intersected(o).width() * rect.intersected(o).height() for o in placed if rect.intersects(o))
                if not M.contains(rect):
                    ov += 1e6
                if best is None or ov < best_ov:
                    best, best_ov = rect, ov
                if ov == 0:
                    break
            bx, by = best.left() + 2, best.top() + 1 + fm.ascent()
            glow_text(p, bx, by, name, col, 1.2, 0.5)
            p.setPen(qc(col))
            p.drawText(QPointF(bx, by), name)
            return best.united(QRectF(x - s, y - s, 2 * s, 2 * s))
        # fuera de la vista: en el borde, con la dirección y la distancia
        ang = math.atan2(y - cy, x - cx)
        rx = (inner.width() / 2) / max(1e-6, abs(math.cos(ang)))
        ry = (inner.height() / 2) / max(1e-6, abs(math.sin(ang)))
        rr = min(rx, ry)
        ex, ey = cx + rr * math.cos(ang), cy + rr * math.sin(ang)
        p.save()
        p.translate(ex, ey)
        p.rotate(math.degrees(ang))
        p.setPen(Qt.NoPen)
        p.setBrush(qc(col, 0.85))
        s = 6 * k
        p.drawPolygon(QPolygonF([QPointF(s, 0), QPointF(-s * 0.6, s * 0.7), QPointF(-s * 0.6, -s * 0.7)]))
        p.restore()
        txt = f"{name} · {dist:.0f} km"
        fm = QFontMetricsF(p.font())
        tw = fm.horizontalAdvance(txt)
        tx = min(max(M.left() + 4 * k, ex - tw / 2), M.right() - tw - 4 * k)
        ty = ey - 9 * k if ey > cy else ey + 16 * k
        p.setPen(qc(col))
        p.drawText(QPointF(tx, ty), txt)
        return QRectF(tx - 2, ty - fm.ascent() - 1, tw + 4, fm.height() + 2)

    def _hdg_rect(self, M, k):
        w, h = 250 * k, 40 * k
        rg = self._rgeom if self.round_on() else None
        if rg:                                              # redonda: el rumbo escrito en el bisel, arriba
            rcx, rcy, Ri, R0 = rg
            hw = getattr(self, "_hdg_arc_hw", 90 * k)
            return QRectF(rcx - hw, rcy - R0 + 2 * k, 2 * hw, R0 - Ri - 2 * k)
        return QRectF(M.center().x() - w / 2, M.top() + 8 * k, w, h)

    # --------------------------------------------------------------- ventana redonda
    def _round_geom_apply(self):
        """Cuadrada (el círculo, entero) y con máscara redonda: fuera del círculo no hay ventana."""
        W, H = self.width(), self.height()
        if self.minimumWidth() > self.MINI_MIN:
            self.setMinimumSize(self.MINI_MIN, self.MINI_MIN)   # (redonda: se puede encoger hasta el mini)
        if abs(W - H) > 1:
            s_ = max(self.MINI_MIN, min(W, H))
            QTimer.singleShot(0, lambda: self.round_on() and self.resize(s_, s_))
        if self.maximumWidth() < 4000:
            self.setMaximumSize(4000, 4000)                 # (redonda: hasta el alto de la pantalla)
        reg = QRegion(QRect(0, 0, W, H), QRegion.Ellipse)
        if self.mask() != reg:
            self.setMask(reg)
        cx, cy, R0, Ri, _t, _b = self._round_geom()
        self._rgeom = (cx, cy, Ri, R0)

    def set_round(self, on):
        """Menú: ventana redonda (bisel con los datos) o la de siempre."""
        c = self.app.st.cfg
        self.leave_full()                                  # (la pantalla completa es de la redonda)
        c["map_round"] = bool(on)
        self.app.save()
        self.hdg_edit.hide()
        if on:
            s_ = max(540, min(max(self.width(), self.height()), 680))   # (por encima del mini)
            self.resize(s_, s_)
        else:
            self.clearMask()
            self.setMinimumSize(300, 160)
            self.setMaximumSize(900, 1600)
            self.resize(min(900, max(self.width(), 420)), max(self.height(), 560))
        set_backdrop(self)
        self._dirty = True
        self.refresh()
        QTimer.singleShot(0, self.app.arrange_map)        # (otra forma, otro tamaño: a su sitio junto a la caja)

    def round_on(self):
        c = self.app.st.cfg
        return bool(c.get("map_round")) and not c.get("quad")

    def no_blur(self):                                     # (sin desenfoque de Windows: se vería el cuadrado)
        return self.round_on()

    @staticmethod
    def _outside_round(rg, k):
        """Rectángulos que cubren lo que queda FUERA del círculo interior (las etiquetas no van ahí)."""
        cx, cy, R = rg[:3]
        out = []
        n = 10
        for i in range(n):                                  # franjas horizontales, a cada lado del círculo
            y0 = cy - R + 2 * R * i / n
            y1 = cy - R + 2 * R * (i + 1) / n
            ym = min(abs(y0 - cy), abs(y1 - cy))
            hw = math.sqrt(max(0.0, R * R - ym * ym)) - 4 * k
            out.append((cx - R - 400, y0, cx - hw, y1))
            out.append((cx + hw, y0, cx + R + 400, y1))
        out.append((cx - R - 400, cy - R - 400, cx + R + 400, cy - R + 2))
        out.append((cx - R - 400, cy + R - 2, cx + R + 400, cy + R + 400))
        return out

    BEZEL = {"wind": 315, "cur": 45, "tide": 135, "wave": 225}   # centro de cada cuadrante del bisel (°)
    BEZEL_SPAN = 78

    SPLIT_DEG = 45.0                 # swell y mar de viento a más de esto: cada uno, su bloque en el bisel

    def bezel_title(self, kind):
        return {"swell": "SWELL", "windsea": "WIND SEA"}.get(kind) or TITLES.get(kind, kind.upper())

    def bezel_color(self, kind):
        if kind in ("swell", "windsea"):
            return comp_color("wave", kind)
        return COL[kind] if kind in COL else COL["fg"]

    def _split_waves(self, d, t, vals):
        """Olas: si swell y mar de viento llegan de lados distintos (> 45°), dos bloques (SWELL, WIND SEA),
        cada uno junto a su marca; la altura total va de detalle en el del mayor. Si no, el bloque WAVES."""
        if "wave" not in vals:
            return vals
        ds, dw = self.dominant_dir(d, t, "swell"), self.dominant_dir(d, t, "windsea")
        if ds is None or dw is None or abs((ds - dw + 180) % 360 - 180) <= self.SPLIT_DEG:
            return vals
        items = {it[0]: it for it in CursorPanel._items(self, "wave", d, t)}
        if "swell" not in items or "windsea" not in items:
            return vals
        out = {kk: v for kk, v in vals.items() if kk != "wave"}
        big = max(("swell", "windsea"), key=lambda c: items[c][1] or 0)
        tot = items.get("total")
        cx_ = crossed_at(d, t)
        for c in ("swell", "windsea"):
            it = items[c]
            sub = ""
            if c == big and tot is not None:
                sub = f"Waves {fnum(tot[1], 1, TS + 'm')}" + (" · crossed" if cx_ else "")
            out[c] = (it[2], COL["err"] if it[4] else COL["hi"], sub, self.bezel_color(c), it[3])
        return out

    def dominant_dir(self, d, t, kind):
        """Rumbo (desde, 0–360) donde está la marca dominante de la sección en el mapa, o None.
        Marea: hacia su estación de referencia (la marca «Tide · …» del borde de la rosa); solo modelo: None."""
        if kind == "tide":
            lat0, lon0 = self.center()
            try:
                port = self.app.tide_port(lat0, lon0) if lat0 is not None else None
            except Exception:                                # noqa: BLE001
                port = None
            if not port or port.get("lat") is None or port.get("lon") is None:
                return None
            if km(lat0, lon0, port["lat"], port["lon"]) < 0.5:
                return None
            return (math.degrees(math.atan2((port["lon"] - lon0) * math.cos(math.radians(lat0)),
                                            port["lat"] - lat0)) + 360) % 360
        if kind in ("swell", "windsea"):                    # (olas partidas: cada una, su marca)
            f = next((f for f in map_forces(self.app, d, t) if f["key"] == kind), None)
            if f is None:
                return None
            a = f["frm"] if f.get("frm") is not None else (None if f.get("push") is None else f["push"] + 180)
            return None if a is None else a % 360
        fs_ = [f for f in map_forces(self.app, d, t) if f["kind"] == kind]
        if not fs_:
            return None
        if kind == "wave":
            tot = next((f for f in fs_ if f["key"] == "wave"), None)
            parts = [f for f in fs_ if f["key"] in ("swell", "windsea")]
            if tot is not None and not tot.get("crossed"):
                f = tot
            else:                                           # mar cruzada (o sin el total): el mayor de los dos
                f = max(parts or fs_, key=lambda x: x["v"] or 0)
        else:
            f = max(fs_, key=lambda x: (x["key"] in ("wind", "cur"), x["v"] or 0))
        a = f["frm"] if f.get("frm") is not None else (None if f.get("push") is None else f["push"] + 180)
        return None if a is None else a % 360

    def _bezel_by_direction(self, d, t, vals, fonts, rtop, rbot, blocked):
        """Tramos del bisel: cada bloque centrado (lo más cerca posible) en la dirección de su marca dominante,
        sin montarse con otro bloque ni con el rumbo, NOW · GPS o los botones. La marea (sin dirección), en el
        hueco libre más grande. → {kind: (desde°, hasta°)} o None si no caben."""
        fn, fv, fs = (QFontMetricsF(f) for f in fonts)
        r_mid = (sum(rtop) + sum(rbot)) / 6

        def need(kind):                                     # ancho (°) que pide el texto del bloque
            val, _vc, sub, _sc, _tw = vals[kind]
            st = " · ".join(t_ for t_, _c in sub) if isinstance(sub, (list, tuple)) else (sub or "")
            w = max(fn.horizontalAdvance(self.bezel_title(kind)), fv.horizontalAdvance(val),
                    fs.horizontalAdvance(st) * 0.8)
            return max(34.0, min(80.0, math.degrees(w / max(40.0, r_mid)) + 5))

        def norm(a):
            return a % 360

        def dist(a, b):
            return abs((a - b + 180) % 360 - 180)

        taken = [(norm(a0), norm(a1)) for a0, a1 in blocked]

        def free(c, w):
            a0, a1 = c - w / 2, c + w / 2
            for b0, b1 in taken:
                bw = (b1 - b0) % 360
                bc = b0 + bw / 2
                if dist(c, bc) < (w + bw) / 2 + 1.5:
                    return False
            return a0 is not None

        kinds = list(vals)                                  # (olas partidas: «swell» y «windsea»)
        want1 = {kk: self.dominant_dir(d, t, kk) for kk in kinds}
        dirs = [kk for kk in ("wind", "cur", "wave", "swell", "windsea") if kk in kinds and want1.get(kk) is not None]
        rest = [(kk,) for kk in kinds if kk not in dirs]    # (la marea: después, lo más cerca de su estación)
        groups = []                                         # los que vienen del mismo lado (< 30°), juntos
        for kk in sorted(dirs, key=lambda x: want1[x]):
            for g in groups:
                if all(dist(want1[kk], want1[o]) < self.GROUP_DEG for o in g):   # (cerca de TODOS)
                    g.append(kk)
                    break
            else:
                groups.append([kk])
        groups = [tuple(g) for g in groups]
        want = {}
        for g in groups:                                    # dirección del grupo: la media (circular)
            sx = sum(math.sin(math.radians(want1[o])) for o in g)
            cy_ = sum(math.cos(math.radians(want1[o])) for o in g)
            want[g] = math.degrees(math.atan2(sx, cy_)) % 360
        for g in rest:
            if want1.get(g[0]) is not None:
                want[g] = want1[g[0]]

        def need_g(g):
            if len(g) == 1:
                return need(g[0])
            ws = []
            for line in range(3):
                parts = []
                for o in g:
                    val, _vc, sub, _sc, _tw = vals[o]
                    st = " · ".join(t_ for t_, _c in sub) if isinstance(sub, (list, tuple)) else (sub or "")
                    parts.append([fn.horizontalAdvance(self.bezel_title(o)), fv.horizontalAdvance(val),
                                  fs.horizontalAdvance(st) * 0.8][line])
                ws.append(sum(parts) + fs.horizontalAdvance(" · ") * (len(g) - 1))
            return max(34.0, min(170.0, math.degrees(max(ws) / max(40.0, r_mid)) + 6))
        base = list(taken)
        best = None
        for perm in itertools.permutations(groups):         # el orden que menos aparta a todos de su lado
            taken[:] = list(base)
            res = self._bezel_place(list(perm) + rest, want, need_g, free, taken, norm)
            if res is None:
                continue
            cost = 0.0
            for g, (a0, a1) in res.items():
                if g not in want or g in rest:
                    continue
                c_ = (a0 + a1) / 2
                wt = max(self.BEZEL_WEIGHT.get(o, 1.0) for o in g)   # (el viento, el que menos se aparta)
                cost += wt * dist(c_, want[g])
                sw, sc_ = math.sin(math.radians(want[g])), math.sin(math.radians(c_))
                if abs(sw) > 0.17 and sw * sc_ < 0:            # (en el otro lado: este ↔ oeste)
                    cost += wt * 70.0 * abs(sw)
            if best is None or cost < best[0] - 0.5:
                best = (cost, res)
        return None if best is None else best[1]

    BEZEL_WEIGHT = {"wind": 2.0, "wave": 1.4, "swell": 1.4, "windsea": 1.3, "cur": 1.0}   # si no caben todos junto a su marca: quién manda
    GROUP_DEG = 30.0                 # datos a menos de esto (en dirección): un solo bloque compartido

    def _bezel_place(self, order, want, need, free, taken, norm):
        out = {}
        for kk in order:
            w = need(kk)
            for _ in range(3):                              # si no cabe, un poco más estrecho
                spot = None
                if want.get(kk) is not None:
                    for off in range(0, 181, 2):            # lo más cerca de su dirección
                        for c in ((want[kk] + off), (want[kk] - off)):
                            if free(norm(c), w):
                                spot = norm(c)
                                break
                        if spot is not None:
                            break
                else:                                       # marea: el centro del hueco libre más grande
                    iv = sorted(((a0 % 360, (a1 - a0) % 360) for a0, a1 in taken), key=lambda x: x[0])
                    best = None
                    for i, (s0, w0) in enumerate(iv):
                        e0 = s0 + w0
                        s1 = iv[(i + 1) % len(iv)][0] + (360 if i + 1 >= len(iv) else 0)
                        gap_ = s1 - e0
                        if best is None or gap_ > best[0]:
                            best = (gap_, norm(e0 + gap_ / 2))
                    if not iv:
                        best = (360, 135.0)
                    spot = best[1] if best and best[0] >= w + 3 and free(best[1], w) else None
                if spot is not None:
                    break
                w *= 0.85
            if spot is None:
                return None
            taken.append((norm(spot - w / 2), norm(spot + w / 2)))
            out[kk] = (spot - w / 2, spot + w / 2)
        return out

    def _round_hdg_lines(self):
        """(redonda) Las 3 líneas del rumbo: origen (en su color) · «HDG 198° SSW» · detalle."""
        hdg, src = self.heading()
        mode = self.hdg_mode()
        tone = {"NMEA": COL["live"], "COG": COL["gps"], "COG last": COL["gps"], "manual": COL["amber"]}.get(src, COL["dim"])
        tag = {"NMEA": "NMEA", "COG": "GPS", "COG last": "GPS", "manual": "MAN"}.get(src, "MAN" if mode == "manual" else "AUTO")
        if hdg is None:
            return [[(tag, tone)], [("No heading", COL["fg"])], [("no heading input", COL["dim"])]]
        det = {"NMEA": "gyro / compass", "COG": "GPS course", "COG last": "last GPS course",
               "manual": "set by hand"}.get(src, "")
        return [[(tag, tone)], [(f"HDG {hdg:03.0f}° {cardinal(hdg)}", COL["hi"])], [(det, mix(tone, COL["dim"], 0.3))]]

    def _round_time_lines(self, d):
        """(redonda) Las 3 líneas de abajo: NOW / CURSOR · fecha y hora · GPS (y radio, ©)."""
        when, cursor = getattr(self, "_when", ("", False))
        live = COL["live"] if not cursor else COL["amber"]
        lat0, lon0 = self.center()
        l1, _l2, gcol = self._gps_chip_info(lat0, lon0) if lat0 is not None else ("GPS off", "", COL["dim"])
        g = [("● " + l1 if gcol != COL["dim"] else l1, gcol), (f"{self.km()} km", COL["dim"])]
        if self.coast:
            g.append(("© OpenStreetMap", COL["dim"]))
        # (la fecha y la hora, siempre en el color del texto —claro en oscuro, negro en el tema de día—:
        #  con el cursor solo cambia la palabra de arriba, para no confundirse con los colores de los datos)
        return [[(("● NOW" if not cursor else "CURSOR"), live)], [(when, COL["fg"])], g]

    def _round_fonts(self, D):
        f = self._round_scale(D)                            # (proporcional al tamaño: el anillo no se come el mapa)
        return font(11 * f, True), font(19 * f, True, True), font(12.5 * f, True)

    def _round_scale(self, D):
        """Escala del bisel (letras y márgenes) según el diámetro: más pequeño el mapa, más fino el anillo."""
        return max(0.55, min(1.1, D / 760.0)) * max(0.85, min(1.2, self.app.st.k))

    def _round_geom(self):
        """(cx, cy, R exterior, R interior, radios de las 3 líneas de arriba, de las 3 de abajo)."""
        W, H = self.width(), self.height()
        D = min(W, H)
        k = self.app.st.k
        cx, cy, R0 = W / 2, H / 2, D / 2 - 1.5
        if self.is_mini():                                  # mini: un filo fino (los arcos de color), sin textos
            return cx, cy, R0, R0 - 7 * k, [R0] * 3, [R0] * 3
        fn, fv, fs = (QFontMetricsF(f) for f in self._round_fonts(D))
        sc = self._round_scale(D)                           # (los márgenes del anillo, en proporción)
        pad, g = 6 * sc, 1.5 * sc
        top = []                                            # arriba: el nombre fuera, el detalle dentro
        r = R0 - pad - fn.ascent()
        top.append(r)
        r -= fn.descent() + g + fv.ascent()
        top.append(r)
        r -= fv.descent() + g + fs.ascent()
        top.append(r)
        inner_top = r - fs.descent()
        bot = []                                            # abajo (letra derecha): el detalle fuera
        r = R0 - pad - fs.descent()
        bs = r
        r -= fs.ascent() + g + fv.descent()
        bv = r
        r -= fv.ascent() + g + fn.descent()
        bn = r
        inner_bot = r - fn.ascent()
        bot = [bn, bv, bs]
        Ri = min(inner_top, inner_bot) - 4 * sc
        return cx, cy, R0, Ri, top, bot

    def frame_alpha(self):
        """Opacidad del fondo de la ventana del mapa (la misma con la que se pinta el mar por dentro)."""
        if glass_theme():
            return self.glass_a()
        return bgq(COL["bg"], a=self.glass_a()).alphaF()

    def _paint_round_frame(self, p, k):
        """Fondo redondo, bisel con los cuatro datos en arco y los botones (menú, cerrar) arriba."""
        cx, cy, R0, Ri, rtop, rbot = self._round_geom()
        D = 2 * (R0 + 1.5)
        p.setPen(Qt.NoPen)
        if glass_theme():
            p.setBrush(qc("#ffffff", self.glass_a()))
        else:
            p.setBrush(bgq(veil(self.glass_a()), a=self.glass_a()))
        p.drawEllipse(QPointF(cx, cy), R0, R0)
        p.setBrush(Qt.NoBrush)
        if crystal(self.glass_a()):                         # cristal: filos de luz (y sombra) bien marcados
            for rr, lw, sa in ((R0, 1.3, 0.62), (Ri + 2 * k, 1.1, 0.45)):
                p.setPen(QPen(qc("#000000", 0.40), 1.0))
                p.drawEllipse(QPointF(cx, cy), rr - 1.2, rr - 1.2)
                p.setPen(QPen(qc("#ffffff", sa), lw))
                p.drawEllipse(QPointF(cx, cy), rr, rr)
        else:
            p.setPen(QPen(qc(COL["line"]), 1.2))
            p.drawEllipse(QPointF(cx, cy), R0, R0)
            p.drawEllipse(QPointF(cx, cy), Ri + 2 * k, Ri + 2 * k)
        d = self.app.st.data or {}
        t, _cur = self.time_shown()
        if self.is_mini():
            return self._paint_round_mini(p, k, d, t, cx, cy, R0, Ri)
        vals = CursorPanel.values(self, d, t) if d else {}
        ks = self.kinds_shown()                             # (desvinculadas y el cursor en una sección: solo
        vals = {kk: v for kk, v in vals.items() if kk in ks}   #  esa, también en el bisel)
        fn, fv, fs = self._round_fonts(D)
        self._rgeom = (cx, cy, Ri, R0)
        rb_ = (R0 + Ri) / 2                                 # radio medio del bisel
        # rumbo (arriba) y hora · GPS (abajo): escritos en el bisel, como los datos (sin pastillas)
        hdg_l, time_l = self._round_hdg_lines(), self._round_time_lines(d)
        fvh = QFont(fv)                                     # (rumbo y hora: algo menores que los datos,
        fvh.setPixelSize(max(8, round(fv.pixelSize() * 0.84)))   #  para dejar más bisel a los datos)
        mfs = (QFontMetricsF(fn), QFontMetricsF(fvh), QFontMetricsF(fs))
        wid = lambda lines: max(sum(m.horizontalAdvance(t_) for t_, _c in ln) + m.horizontalAdvance(" · ") *   # noqa: E731
                                (len(ln) - 1) for ln, m in zip(lines, mfs))
        a_top = math.degrees(wid(hdg_l) / 2 / max(40.0, rb_)) + 2 + 9        # (+ ☰ — y × a sus lados)
        a_bot = math.degrees(wid(time_l) / 2 / max(40.0, rb_)) + 3
        a_top, a_bot = min(a_top, 60.0), min(a_bot, 60.0)
        self._hdg_arc_hw = rb_ * math.sin(math.radians(a_top - 9))
        side = 2.0                                                       # (los botones van junto al rumbo)
        arcs = {("wind",): (270 + side, 360 - a_top), ("cur",): (a_top, 90 - side),
                ("tide",): (90 + side, 180 - a_bot), ("wave",): (180 + a_bot, 270 - side)}
        arcs = {g: a for g, a in arcs.items() if g[0] in self.kinds_shown()}
        if self.app.st.cfg.get("map_round_follow", True) and d:      # cada dato, del lado de donde viene
            vals = self._split_waves(d, t, vals)
            arcs = self._bezel_by_direction(d, t, vals, (fn, fv, fs), rtop, rbot,
                                            [(-a_top, a_top), (180 - a_bot, 180 + a_bot)]) or arcs
        self._bezel_arcs = {}
        for grp, (a0, a1) in arcs.items():                  # un bloque por grupo (1, 2 o 3 datos del mismo lado)
            grp = tuple(g for g in (grp if isinstance(grp, tuple) else (grp,)) if g in vals)
            if not grp:
                continue
            mid, span = (a0 + a1) / 2, max(10.0, a1 - a0)
            self._bezel_arcs[grp] = (a0, a1)
            rr = R0 - 2.2 * k
            part = span / len(grp)
            lines = ([], [], [])
            for i, kind in enumerate(grp):
                col = self.bezel_color(kind)
                pen = QPen(qc(col, 0.95), 3.2 * k)           # arco de color en el borde (un tramo por dato)
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                s0 = a0 + i * part + (1.0 if i else 0.0)
                p.drawArc(QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr), int((90 - s0) * 16),
                          int(-(part - (1.0 if len(grp) > 1 else 0.0)) * 16))
                val, vcol, sub, subc, _tw = vals[kind]
                if isinstance(sub, (list, tuple)):
                    stext = " · ".join(t_ for t_, _c in sub)
                    scol = sub[0][1] if sub else subc
                else:
                    stext, scol = sub or "", subc
                lines[0].append((self.bezel_title(kind), col))
                lines[1].append((val, vcol))
                lines[2].append((stext, scol))
            bottom = 90 < mid < 270
            if bottom:                                      # (abajo se lee de izquierda a derecha: el orden,
                lines = tuple(list(reversed(ln)) for ln in lines)   #  el de los tramos de color de arriba)
            radii = rbot if bottom else rtop
            for segs, fnt, r in zip(lines, (fn, fv, fs), radii):
                paint_arc_text(p, cx, cy, r, mid, segs, fnt, COL["fg"], bottom, span)
        # rumbo, arriba; hora y GPS, abajo: en arco, con la misma letra que los datos
        span_t, span_b = 2 * (a_top - 9) - 2, 2 * a_bot - 2
        for segs, fnt, r in zip(hdg_l, (fn, fvh, fs), rtop):
            paint_arc_text(p, cx, cy, r, 0.0, segs, fnt, COL["fg"], False, span_t)
        for segs, fnt, r in zip(time_l, (fn, fvh, fs), rbot):
            paint_arc_text(p, cx, cy, r, 180.0, segs, fnt, COL["fg"], True, span_b)
        fmn, fmv = QFontMetricsF(fn), QFontMetricsF(fvh)
        tw_ = 2 * rbot[1] * math.sin(math.radians(min(a_bot, 40)))
        self._when_r = QRectF(cx - tw_ / 2, cy + rbot[0] - fmn.ascent(), tw_,
                              rbot[1] - rbot[0] + fmn.ascent() + fmv.descent())   # (pulsar: volver a «ahora»)
        gl = time_l[2][0][0] if time_l[2] else ""          # zona pulsable del GPS: la línea de abajo
        gw = min(QFontMetricsF(fs).horizontalAdvance(gl) + 10 * k, 2 * rbot[2] * math.sin(math.radians(a_bot)))
        gh = QFontMetricsF(fs).height() + 4 * k
        self._gps_r = QRectF(cx - gw / 2, cy + rbot[2] - QFontMetricsF(fs).ascent() - 2 * k, gw, gh)
        gb = self._gps_r.toAlignedRect()
        if gb != self.gps_btn.geometry():
            QTimer.singleShot(0, lambda g_=gb: self.gps_btn.setGeometry(g_))
        self.gps_btn.setToolTip("Click: follow the vessel (GPS) / stop following")
        # botones (menú y cerrar): dos puntitos en el filo, junto al rumbo; se ven al pasar el ratón
        bs = 14 * k
        hot_ = self.underMouse()
        rr_b = R0 - 4 * k - bs / 2
        for key, ang in (("menu", -(a_top - 2.5)), ("min", -(a_top - 6.5)), ("close", a_top - 2.5)):
            a = math.radians(ang)
            bx, by = cx + rr_b * math.sin(a), cy - rr_b * math.cos(a)
            r_ = QRectF(bx - bs / 2, by - bs / 2, bs, bs)
            if key == "close":
                self._close_r = r_
            elif key == "min":
                self._min_r = r_
            else:
                self._menu_r = r_
            if not hot_:
                p.setPen(Qt.NoPen)
                p.setBrush(qc(COL["dim"], 0.45))
                p.drawEllipse(QPointF(bx, by), 2.2 * k, 2.2 * k)
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(qc(COL.get("panel2", COL["bg"]), 0.95))
            p.drawEllipse(r_)
            p.setPen(QPen(qc(COL["dim"] if key == "close" else COL["fg"]), max(1.2, 1.3 * k)))
            q = r_.adjusted(bs * 0.3, bs * 0.3, -bs * 0.3, -bs * 0.3)
            if key == "close":
                p.drawLine(q.topLeft(), q.bottomRight())
                p.drawLine(q.topRight(), q.bottomLeft())
            elif key == "min":
                p.drawLine(QPointF(q.left(), q.center().y()), QPointF(q.right(), q.center().y()))
            else:
                for i in range(3):
                    yy = q.top() + q.height() * i / 2
                    p.drawLine(QPointF(q.left(), yy), QPointF(q.right(), yy))
        self._rgeom = (cx, cy, Ri, R0)
        return QRectF(cx - Ri, cy - Ri, 2 * Ri, 2 * Ri)

    def _paint_round_mini(self, p, k, d, t, cx, cy, R0, Ri):
        """Bisel del mini: sin textos; un arco de color corto en el filo, del lado de donde viene cada
        fuerza, y los botones (☰ — ×) arriba, al pasar el ratón. Los datos, en la ayuda emergente."""
        self._rgeom = (cx, cy, Ri, R0)
        self._hdg_arc_hw = 0.0
        self._bezel_arcs = {}
        self._when_r = QRectF()
        self._gps_r = QRectF()
        rr = R0 - 3.2 * k
        ks = self.kinds_shown()
        fs = [f for f in map_forces(self.app, d, t) if f["kind"] in ks] if d else []
        for f in fs:
            th = (f["push"] + 180) % 360                  # de donde viene
            pen = QPen(qc(sec_color(f), 0.95), 3.4 * k)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr), int((90 - th - 9) * 16), int(18 * 16))
        bs = 13 * k                                       # botones: arriba, juntos; se ven al pasar el ratón
        rr_b = R0 - 2 * k - bs / 2
        step = math.degrees((bs + 4 * k) / max(rr_b, 1.0))
        hot_ = self.underMouse()
        for key, ang in (("menu", -step), ("min", 0.0), ("close", step)):
            a = math.radians(ang)
            bx, by = cx + rr_b * math.sin(a), cy - rr_b * math.cos(a)
            r_ = QRectF(bx - bs / 2, by - bs / 2, bs, bs)
            setattr(self, {"close": "_close_r", "min": "_min_r", "menu": "_menu_r"}[key], r_)
            if not hot_:
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(qc(COL.get("panel2", COL["bg"]), 0.95))
            p.drawEllipse(r_)
            p.setPen(QPen(qc(COL["dim"] if key == "close" else COL["fg"]), max(1.1, 1.2 * k)))
            q = r_.adjusted(bs * 0.3, bs * 0.3, -bs * 0.3, -bs * 0.3)
            if key == "close":
                p.drawLine(q.topLeft(), q.bottomRight())
                p.drawLine(q.topRight(), q.bottomLeft())
            elif key == "min":
                p.drawLine(QPointF(q.left(), q.center().y()), QPointF(q.right(), q.center().y()))
            else:
                for i in range(3):
                    yy = q.top() + q.height() * i / 2
                    p.drawLine(QPointF(q.left(), yy), QPointF(q.right(), yy))
        return QRectF(cx - Ri, cy - Ri, 2 * Ri, 2 * Ri)

    def _mini_tip(self, d, t):
        """La ayuda emergente del mini: la hora y los valores (lo que no se ve escrito)."""
        if not d:
            return ""
        off = 0 if self.app.st.cfg.get("tz") == "utc" else d.get("off", 0)
        cursor = self.time_shown()[1]
        rows = [f"<b>{'CURSOR' if cursor else 'NOW'}</b> &nbsp;{local(self.clock_shown()[0], off, '%a %d %b  %H:%M')}"]
        vals = CursorPanel.values(self, d, t)
        if self.app.st.cfg.get("map_round_follow", True):
            vals = self._split_waves(d, t, vals)
        for kind in ("wind", "cur", "wave", "swell", "windsea", "tide"):
            if kind not in vals or kind not in self.kinds_shown() and kind not in ("swell", "windsea"):
                continue
            val, _vc, sub, _sc, _tw = vals[kind]
            if isinstance(sub, (list, tuple)):
                sub = " · ".join(t_ for t_, _c in sub)
            col = self.bezel_color(kind)
            rows.append(f"<span style='color:{col}'><b>{self.bezel_title(kind)}</b></span> &nbsp;{val}"
                        + (f" &nbsp;<span style='color:{COL['dim']}'>{sub}</span>" if sub else ""))
        hdg, hsrc = self.heading()
        if hdg is not None:
            rows.append(f"<span style='color:{COL['dim']}'>HDG {hdg:.0f}° · {hsrc}</span>")
        note = f"radius {self.km()} km" + ("  ·  © OpenStreetMap" if self.coast else "")
        rows.append(f"<span style='color:{COL['dim']}'>{note}</span>")
        return "<br>".join(rows)

    def _paint_heading(self, p, M, k):
        """Rumbo del barco, arriba y al centro del mapa: interruptor NMEA/GPS | MAN y el valor.
        Colores: verde = NMEA (giro/compás) · azul = rumbo GPS (COG) · ámbar = manual."""
        r = self._hdg_rect(M, k)
        hdg, src = self.heading()
        mode = self.hdg_mode()
        tone = {"NMEA": COL["live"], "COG": COL["gps"], "COG last": COL["gps"], "manual": COL["amber"]}.get(src, COL["dim"])
        h = r.height()
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["shade"], 0.35))
        p.drawRoundedRect(r.translated(1.5 * k, 2 * k), h / 2, h / 2)
        p.setPen(QPen(qc(tone), 2 * k if src else 1.4 * k, Qt.SolidLine if src else Qt.DashLine))
        p.setBrush(qc(COL["bg"], 0.92))
        p.drawRoundedRect(r, h / 2, h / 2)
        # interruptor
        sw = QRectF(r.left() + 5 * k, r.top() + 6 * k, min(108 * k, r.width() * 0.40), h - 12 * k)
        self._hdg_switch = sw.translated(-r.left(), -r.top())
        auto_lab = "NMEA" if src == "NMEA" or (mode == "manual" and self._nmea_alive()) else "GPS"
        auto_tone = COL["live"] if auto_lab == "NMEA" else COL["gps"]
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["panel"]))
        p.drawRoundedRect(sw, sw.height() / 2, sw.height() / 2)
        half = QRectF(sw.left(), sw.top(), sw.width() / 2, sw.height())
        act = half if mode == "auto" else half.translated(sw.width() / 2, 0)
        p.setBrush(qc(auto_tone if mode == "auto" else COL["amber"]))
        p.drawRoundedRect(act, sw.height() / 2, sw.height() / 2)
        p.setFont(font(TYPE["chart"] * k * 0.82, True))
        for rr, lab, on in ((half, auto_lab, mode == "auto"), (half.translated(sw.width() / 2, 0), "MAN", mode == "manual")):
            p.setPen(qc(COL["bg"] if on else COL["dim"]))
            p.drawText(rr, Qt.AlignCenter, lab)
        # valor
        vr = QRectF(sw.right() + 4 * k, r.top(), r.right() - sw.right() - 10 * k, h)
        if hdg is None:
            p.setFont(font(TYPE["line"] * k * 0.92, True))
            p.setPen(qc(COL["fg"]))
            p.drawText(vr.adjusted(0, -7 * k, 0, 0), Qt.AlignCenter, "no heading")
            p.setFont(font(TYPE["chart"] * k * 0.72))
            p.setPen(qc(COL["dim"]))
            p.drawText(vr.adjusted(0, 14 * k, 0, 0), Qt.AlignCenter,
                       QFontMetricsF(p.font()).elidedText(self.heading_reason(), Qt.ElideRight, vr.width()))
            return
        prob = self.hdg_input_problem() if src in ("COG", "COG last") else ""
        p.setFont(font(TYPE["value"] * k * 0.9, True))
        p.setPen(qc(COL["hi"]))
        p.drawText(vr.adjusted(0, -5 * k if src == "COG last" or prob else 0, 0, 0), Qt.AlignCenter,
                   f"{hdg:03.0f}° {cardinal(hdg)}")
        if prob:                                         # usando el rumbo GPS porque el girocompás falla
            p.setFont(font(TYPE["chart"] * k * 0.68))
            p.setPen(qc(COL["amber"]))
            p.drawText(vr.adjusted(0, 18 * k, 0, 0), Qt.AlignCenter,
                       QFontMetricsF(p.font()).elidedText(prob, Qt.ElideRight, vr.width()))
        elif src == "COG last":
            p.setFont(font(TYPE["chart"] * k * 0.7))
            p.setPen(qc(COL["dim"]))
            p.drawText(vr.adjusted(0, 18 * k, 0, 0), Qt.AlignCenter, "last course (stopped)")

    def _nmea_alive(self):
        inst = getattr(self.app, "inst", None)
        return inst is not None and inst._get("hdg", time.time()) is not None

    @staticmethod
    def _hull_path(VL):
        """Silueta del casco (proa hacia arriba, centrada en 0,0)."""
        L, B = VL, VL * 0.36
        hull = QPainterPath()
        hull.moveTo(0, -L * 0.52)                                       # proa
        hull.cubicTo(B * 0.55, -L * 0.34, B * 0.52, -L * 0.05, B * 0.5, L * 0.18)
        hull.lineTo(B * 0.47, L * 0.46)                                 # popa recta
        hull.lineTo(-B * 0.47, L * 0.46)
        hull.lineTo(-B * 0.5, L * 0.18)
        hull.cubicTo(-B * 0.52, -L * 0.05, -B * 0.55, -L * 0.34, 0, -L * 0.52)
        return hull

    def _paint_vessel(self, p, x, y, hdg, k, VL, dim=False, bow=True):
        """Silueta del barco (proa hacia el rumbo), grande y con contorno para verse sobre tierra o mar."""
        p.save()
        p.translate(x, y)
        p.rotate(hdg)                                    # 0 = norte (arriba); positivo = horario
        L, B = VL, VL * 0.36
        if bow and not dim:
            p.setPen(QPen(qc(COL["fg"], 0.45), max(1.2, 1.4 * k), Qt.DashLine))
            p.drawLine(QPointF(0, -L * 0.52), QPointF(0, -L * 1.25))    # hacia dónde apunta la proa
        hull = self._hull_path(VL)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["shade"], 0.35))
        p.drawPath(hull.translated(2 * k, 3 * k))                       # sombra
        p.setPen(QPen(qc(COL["bg"]), 4 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(hull)
        p.setPen(QPen(qc(COL["hull_edge"], 0.55 if dim else 0.95), 1.6 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(qc(COL["hull"], 0.45 if dim else 0.92))
        p.drawPath(hull)
        if not dim:                                                     # puente (para leer proa / popa)
            p.setPen(Qt.NoPen)
            p.setBrush(qc(COL["bg"], 0.55))
            p.drawRoundedRect(QRectF(-B * 0.3, L * 0.12, B * 0.6, L * 0.16), 2 * k, 2 * k)
        p.restore()

    RING_ORDER = ("tidal", "cur", "swell", "windsea", "wave", "wind")   # del barco hacia fuera: un anillo por fuerza

    def _rose_geom(self, R, VL, k, forces=()):
        """Radios de la rosa: el círculo de rumbos y un anillo para cada fuerza (en el orden de RING_ORDER),
        entre el casco y la rosa. Dos anillos vecinos cuyas fuerzas llegan casi de la misma dirección se
        separan lo justo para que una marca no toque a la otra; el sitio que sobra se reparte."""
        if self.is_mini():                                 # mini: anillos repartidos y marcas pequeñas, para
            Rc = R - 3 * k                                  #  que las flechas (los vectores) se vean bien
            pin = max(4.5 * k, min(9 * k, R * 0.085))
            n = len(forces)
            r_in = VL * 0.5 + pin * 2.6 + 5 * k
            r_out = max(r_in, Rc - pin * 1.25)
            if n <= 1:
                return Rc, [r_out] * n, pin
            return Rc, [r_in + (r_out - r_in) * j / (n - 1) for j in range(n)], pin
        Rc = R - 10 * k
        r_in = max(VL * 0.50 + 15 * k * 1.6 + 24 * k, R * 0.27)   # sitio para la flecha hasta el casco
        r_out = Rc - 12 * k
        n = len(forces)
        avail = r_out - r_in
        if n <= 0 or avail <= 0:
            return Rc, [r_in] * n, 8 * k
        ths = [(f["push"] + 180) % 360 for f in forces]

        def lay(pin):
            """Cada anillo, lo más cerca posible del anterior sin que su marca (con la punta) toque a
            ninguna de las de dentro: depende de lo parecidas que sean sus direcciones."""
            radii = []
            D = pin * 2.75
            for j in range(n):
                r = r_in if j == 0 else radii[-1] + 1.3 * pin
                for i in range(j):
                    dd = math.radians(abs(norm180(ths[j] - ths[i])))
                    h = radii[i] * math.sin(dd)
                    if D > h:
                        r = max(r, radii[i] * math.cos(dd) + math.sqrt(D * D - h * h))
                radii.append(r)
            return radii

        pin = 15 * k
        radii = lay(pin)
        while radii[-1] > min(r_out, Rc - pin) and pin > 6.5 * k:   # (la marca de fuera no pisa la rosa)
            pin = max(6.5 * k, pin * 0.92)
            radii = lay(pin)
        r_out = min(r_out, Rc - pin)
        if radii[-1] > r_out and n > 1:                       # ventana muy pequeña: se aprietan
            lo = min(radii[0], max(VL * 0.55 + pin * 1.6, R * 0.2))
            radii = [lo + (r - radii[0]) * (r_out - lo) / (radii[-1] - radii[0]) for r in radii]
        extra = max(0.0, r_out - radii[-1])                    # lo que sobra, repartido
        radii = [r + extra * (j + 1) / (n + 1) for j, r in enumerate(radii)]
        return Rc, radii, pin

    def _paint_rose(self, p, cx, cy, Rc, hdg, k, placed):
        """Rosa de rumbos fina (marcas cada 10°, más largas cada 30°) con N/E/S/W sobre el propio círculo y
        la línea de proa hasta el borde."""
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(qc(COL["shade"], 0.30), 3.0 * k))
        p.drawEllipse(QPointF(cx, cy), Rc, Rc)
        p.setPen(QPen(qc(COL["fg"], 0.42), 1.1 * k))
        p.drawEllipse(QPointF(cx, cy), Rc, Rc)
        if self.is_mini():                                          # mini: solo el norte (un triangulito)
            t_ = 4.5 * k
            p.setPen(QPen(qc(COL["bg"]), 1.0 * k))
            p.setBrush(qc(COL["hi"]))
            p.drawPolygon(QPolygonF([QPointF(cx, cy - Rc + t_ * 1.6), QPointF(cx - t_, cy - Rc - t_ * 0.2),
                                     QPointF(cx + t_, cy - Rc - t_ * 0.2)]))
            return
        small = Rc < 80 * k                                         # rosa pequeña: menos detalle
        for a in range(0, 360, 30 if small else 10):
            if a % 90 == 0:
                continue
            L = (6.5 if a % 30 == 0 else 3.5) * k
            s, c = math.sin(math.radians(a)), -math.cos(math.radians(a))
            p.setPen(QPen(qc(COL["fg"], 0.55 if a % 30 == 0 else 0.35), 1.1 * k))
            p.drawLine(QPointF(cx + s * Rc, cy + c * Rc), QPointF(cx + s * (Rc - L), cy + c * (Rc - L)))
        if hdg is not None:                                         # proa: su marca sobre el círculo
            s, c = math.sin(math.radians(hdg)), -math.cos(math.radians(hdg))
            t = 5.5 * k
            p.save()
            p.translate(cx + s * Rc, cy + c * Rc)
            p.rotate(hdg)
            p.setPen(QPen(qc(COL["bg"]), 1.2 * k))
            p.setBrush(qc(COL["hi"]))
            p.drawPolygon(QPolygonF([QPointF(0, 2 * k), QPointF(t, -t * 1.3), QPointF(-t, -t * 1.3)]))
            p.restore()
        fnt = font(TYPE["chart"] * k * 0.95, True)
        p.setFont(fnt)
        rr = 8.5 * k
        for a, lab in ((0, "N"),) if small else ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            s, c = math.sin(math.radians(a)), -math.cos(math.radians(a))
            q = QPointF(cx + s * Rc, cy + c * Rc)
            p.setPen(QPen(qc(COL["fg"], 0.45), 1.0 * k))
            p.setBrush(qc(mix(COL["bg"], COL["sea"], 0.30), 0.95))
            p.drawEllipse(q, rr, rr)
            p.setPen(qc(COL["hi"] if lab == "N" else COL["fg"]))
            p.drawText(QRectF(q.x() - rr, q.y() - rr, 2 * rr, 2 * rr), Qt.AlignCenter, lab)
            placed.append(QRectF(q.x() - rr, q.y() - rr, 2 * rr, 2 * rr))

    def _paint_forces(self, p, M, cx, cy, R, VL, forces, k, placed):
        """Rosa de fuerzas (como en las consolas de posicionamiento dinámico): cada fuerza en su propio anillo
        alrededor del barco, del barco hacia fuera corriente · swell · olas · viento. La marca (con el icono de
        la sección) está del lado de donde VIENE la fuerza y su punta apunta al barco = hacia donde empuja.
        Color = el de su sección (aro naranja/rojo si se acerca o pasa el límite). El valor va al lado de la marca, siguiendo el anillo, en un sitio
        libre: ninguna marca ni etiqueta tapa a otra."""
        self._pills = {}
        if not forces:
            return
        if self.is_mini():
            return self._paint_forces_mini(p, cx, cy, R, VL, forces, k)
        order = {key: i for i, key in enumerate(self.RING_ORDER)}
        fs = sorted(forces, key=lambda f: order.get(f["key"], 9))
        Rc, radii, pin = self._rose_geom(R, VL, k, fs)
        items = []
        for f, rr in zip(fs, radii):
            th = (f["push"] + 180) % 360                       # de donde viene
            s, c = math.sin(math.radians(th)), -math.cos(math.radians(th))
            pr = pin * (0.82 if f["key"] in MINOR else 1.0)
            items.append((f, rr, th, s, c, pr))
            f["differ"] = self._sources_differ(f["key"])
        # 1) pistas: el anillo de cada fuerza, muy suave, y la línea de su marca al casco (todo por debajo)
        for f, rr, th, s, c, pr in items:
            kc = sec_color(f)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(qc(kc, 0.13), max(1.0, 1.0 * k), Qt.SolidLine))
            p.drawEllipse(QPointF(cx, cy), rr, rr)
            for j, (span, al) in enumerate(((34, 0.22), (20, 0.30))):   # su tramo, más marcado cerca de la marca
                p.setPen(QPen(qc(kc, al), (1.6 + 0.8 * j) * k, Qt.SolidLine, Qt.RoundCap))
                box = QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr)
                p.drawArc(box, round((90 - th - span) * 16), round(2 * span * 16))
        hdg = self.heading()[0]

        def hull_r(th):
            """Distancia del centro al borde del casco en la dirección th (casco ≈ elipse)."""
            if hdg is None:
                return VL * 0.22 + 3 * k
            phi = math.radians(th - hdg)
            a_, b_ = VL * 0.50, VL * 0.18
            return a_ * b_ / math.hypot(b_ * math.cos(phi), a_ * math.sin(phi)) + 4 * k

        heads = []
        mini = self.is_mini()
        lw, ow = (2.6 * k, 5.0 * k) if mini else (2.0 * k, 4.2 * k)   # (mini: vectores más gruesos)
        for f, rr, th, s, c, pr in sorted(items, key=lambda it: -it[1]):   # de fuera hacia dentro
            col = sec_color(f)
            a0, a1 = rr - pr * 1.6, hull_r(th)                # de la punta de la marca al casco
            if a0 - a1 < (4 if mini else 10) * k or f.get("crossed"):   # (mar cruzada: el total no empuja)
                continue
            hl, hw_ = (8 * k, 5.5 * k) if mini else (10 * k, 6.5 * k)   # punta de flecha que toca el casco
            P = lambda r_: QPointF(cx + s * r_, cy + c * r_)   # noqa: E731
            g = QLinearGradient(P(a0), P(a1 + hl))
            g.setColorAt(0.0, qc(col, 0.55 if mini else 0.30))
            g.setColorAt(1.0, qc(col, 0.95))
            p.setPen(QPen(qc(COL["bg"], 0.55), ow, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(P(a0), P(a1 + hl * 0.6))
            p.setPen(QPen(QBrush(g), lw, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(P(a0), P(a1 + hl * 0.6))
            px_, py_ = -c, s                                   # perpendicular
            b = P(a1 + hl)
            heads.append((QPolygonF([P(a1), QPointF(b.x() + px_ * hw_, b.y() + py_ * hw_),
                                     P(a1 + hl * 0.68), QPointF(b.x() - px_ * hw_, b.y() - py_ * hw_)]), col))
        for poly, col in heads:                               # las puntas, por encima de las líneas
            p.setPen(QPen(qc(COL["bg"], 0.9), 1.4 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(qc(col))
            p.drawPolygon(poly)
        # 2) marcas
        for f, rr, th, s, c, pr in items:
            x, y = cx + s * rr, cy + c * rr
            self._paint_pin(p, f, x, y, th, pr, k)
            e_ = (7 if alarm_color(f["ratio"]) else 2) * k
            placed.append(QRectF(x - pr - e_, y - pr - e_, 2 * (pr + e_), 2 * (pr + e_)))
        # 3) valores, a un lado de su marca y sin chocar (mini: no; están en la ayuda emergente)
        for f, rr, th, s, c, pr in ([] if mini else items):
            self._paint_value(p, M, f, cx, cy, rr, th, pr, k, placed)

    def _paint_forces_mini(self, p, cx, cy, R, VL, forces, k):
        """Mini: cada fuerza, un vector limpio y bien visible: del filo de la rosa al casco (hacia donde
        empuja), con un punto de su color en la cola. Las que llegan casi de la misma dirección van en
        paralelo, un poco separadas (la dirección, exacta), para que se vean todas."""
        Rc = self._rose_geom(R, VL, k, forces)[0]
        hdg = self.heading()[0]

        def hull_r(th):
            if hdg is None:
                return VL * 0.22 + 3 * k
            phi = math.radians(th - hdg)
            a_, b_ = VL * 0.50, VL * 0.18
            return a_ * b_ / math.hypot(b_ * math.cos(phi), a_ * math.sin(phi)) + 3 * k

        order = {key: i for i, key in enumerate(self.RING_ORDER)}
        items = sorted(({"f": f, "th": (f["push"] + 180) % 360} for f in forces),
                       key=lambda it: (it["th"], order.get(it["f"]["key"], 9)))
        groups = []                                       # las de casi la misma dirección, juntas
        for it in items:
            if groups and abs(norm180(it["th"] - groups[-1][-1]["th"])) < 12:
                groups[-1].append(it)
            else:
                groups.append([it])
        if len(groups) > 1 and abs(norm180(groups[0][0]["th"] - groups[-1][-1]["th"])) < 12:
            groups[0] = groups.pop() + groups[0]          # (dando la vuelta por el norte)
        gap = 5.5 * k
        for g in groups:
            for i, it in enumerate(g):
                it["off"] = (i - (len(g) - 1) / 2) * gap
        r_tail = Rc - 7 * k
        dot = max(3.2 * k, min(5.0 * k, R * 0.05))
        segs = []
        for it in items:
            f, th = it["f"], it["th"]
            s_, c_ = math.sin(math.radians(th)), -math.cos(math.radians(th))
            px_, py_ = -c_, s_
            o = it["off"]
            P = lambda r_, s_=s_, c_=c_, px_=px_, py_=py_, o=o: QPointF(cx + s_ * r_ + px_ * o,   # noqa: E731
                                                                       cy + c_ * r_ + py_ * o)
            segs.append((f, th, P, px_, py_, hull_r(th)))
        hl, hw_ = 8 * k, 5.2 * k
        for f, th, P, px_, py_, a1 in segs:               # 1) contorno oscuro (se ven sobre cualquier fondo)
            if f.get("crossed") or r_tail - a1 < 6 * k:
                continue
            p.setPen(QPen(qc(COL["bg"], 0.60), 5.2 * k, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(P(r_tail), P(a1 + hl * 0.6))
        for f, th, P, px_, py_, a1 in segs:               # 2) el vector, de su color
            if f.get("crossed") or r_tail - a1 < 6 * k:
                continue
            col = alarm_color(f["ratio"]) or sec_color(f)
            g = QLinearGradient(P(r_tail), P(a1))
            g.setColorAt(0.0, qc(col, 0.60))
            g.setColorAt(1.0, qc(col, 1.0))
            pen = QPen(QBrush(g), 2.7 * k, Qt.DashLine if f["key"] in DASHED else Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(P(r_tail), P(a1 + hl * 0.6))
            b = P(a1 + hl)
            p.setPen(QPen(qc(COL["bg"], 0.9), 1.2 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(qc(col))
            p.drawPolygon(QPolygonF([P(a1), QPointF(b.x() + px_ * hw_, b.y() + py_ * hw_),
                                     P(a1 + hl * 0.68), QPointF(b.x() - px_ * hw_, b.y() - py_ * hw_)]))
        for f, th, P, px_, py_, a1 in segs:               # 3) la cola: un punto de su color (de donde viene)
            col = sec_color(f)
            q = P(r_tail)
            al = alarm_color(f["ratio"])
            if al:
                p.setPen(QPen(qc(al), 1.8 * k))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(q, dot + 2.8 * k, dot + 2.8 * k)
            p.setPen(QPen(qc(COL["bg"], 0.9), 1.4 * k))
            p.setBrush(qc(col, 0.35 if f.get("crossed") else 1.0))
            p.drawEllipse(q, dot, dot)

    def _paint_pin(self, p, f, x, y, th, r, k):
        """Marca tipo «alfiler»: círculo del color de su sección con el icono de la sección y una punta que
        apunta al barco (hacia donde empuja). El swell, más pequeño, translúcido y con borde a trazos."""
        col = sec_color(f)
        swell = f["key"] in DASHED
        faint = bool(f.get("crossed"))                          # mar cruzada: el total, tenue (la vista, a
        if faint:                                               #  las marcas del swell y del mar de viento)
            p.save()
            p.setOpacity(0.38)
        circ = QPainterPath()
        circ.addEllipse(QPointF(0, 0), r, r)
        d = r * 1.6                                             # la punta, hacia el centro
        sa = math.sqrt(max(0.0, 1 - (r / d) ** 2))
        tri = QPainterPath(QPointF(0, d))
        tri.lineTo(QPointF(r * sa, r * r / d))
        tri.lineTo(QPointF(-r * sa, r * r / d))
        tri.closeSubpath()
        shape = circ.united(tri)
        p.save()
        p.translate(x, y)
        p.rotate(th)                                            # +y local → hacia el barco
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["shade"], 0.30))
        p.drawPath(shape.translated(0.8 * k, 1.8 * k))
        p.setPen(QPen(qc(COL["bg"], 0.85), 3.2 * k, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(shape)
        g = QRadialGradient(QPointF(-r * 0.35, -r * 0.35), r * 2.2)
        g.setColorAt(0.0, qc(mix(col, "#ffffff", 0.30), 0.62 if swell else 1.0))
        g.setColorAt(1.0, qc(mix(col, "#000000", 0.18), 0.55 if swell else 1.0))
        p.setBrush(QBrush(g))
        p.setPen(QPen(qc(mix(col, "#ffffff", 0.55)), 1.1 * k, Qt.DashLine if swell else Qt.SolidLine,
                      Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(shape)
        al = alarm_color(f["ratio"])
        if al:                                                  # cerca / por encima del límite: aro de aviso
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(qc(al, 0.35), 6.0 * k))
            p.drawEllipse(QPointF(0, 0), r + 4.5 * k, r + 4.5 * k)
            p.setPen(QPen(qc(al), 2.2 * k))
            p.drawEllipse(QPointF(0, 0), r + 4.5 * k, r + 4.5 * k)
        p.restore()
        isz = r * 1.30                                          # el icono, siempre derecho
        paint_icon(p, f["kind"], "#0d1b26", x - isz / 2, y - isz / 2, isz)
        if faint:
            p.restore()
        if f.get("differ") and not self.is_mini():              # DTN ≠ modelo: punto ámbar
            q = QPointF(x + r * 0.78, y - r * 0.78)
            p.setPen(QPen(qc(COL["bg"]), 1.3 * k))
            p.setBrush(qc(COL["amber"]))
            p.drawEllipse(q, 4.6 * k, 4.6 * k)

    def _paint_value(self, p, M, f, cx, cy, rr, th, pr, k, placed):
        """Valor de la fuerza en una pastilla junto a su marca: primero a un lado u otro siguiendo el anillo,
        luego algo más lejos, luego fuera/dentro del anillo; se queda el primer sitio libre."""
        val = f"{f['v']:.{f['nd']}f} {f['unit']}" + (" · crossed" if f.get("crossed") else "")
        comp = f.get("comp") or MAIN_COMP.get(f["kind"])
        name = COMP_NAMES.get((f["kind"], comp), comp) + " "     # todas con su nombre (el mismo que en la
        txt = name + val                                         #  caja, el gráfico y la tira)
        rad = min(M.width(), M.height()) / 2                    # (un pelín más grandes; en mapas pequeños,
        fnt = font(TYPE["chart"] * k * 1.12 * max(0.82, min(1.0, rad / (260 * k))), True)   #  algo menos)
        fm = QFontMetricsF(fnt)
        h = fm.height() + 4 * k
        w = fm.horizontalAdvance(txt) + 10 * k
        cands = []
        for gap in (4 * k, 14 * k):
            for sgn in (1, -1):
                arc = (pr + gap + w / 2) / max(rr, 1.0)        # ángulo para quedar al lado, sobre el anillo
                a = math.radians(th) + sgn * arc
                cands.append((cx + math.sin(a) * rr, cy - math.cos(a) * rr))
        s, c = math.sin(math.radians(th)), -math.cos(math.radians(th))
        for dr in (pr + h * 0.5 + 6 * k, -(pr * 1.6 + h * 0.5 + 4 * k)):
            cands.append((cx + s * (rr + dr), cy + c * (rr + dr)))
        best, best_ov = None, None
        for x, y in cands:
            rect = QRectF(x - w / 2, y - h / 2, w, h)
            rect.moveLeft(min(max(M.left() + 3, rect.left()), M.right() - w - 3))
            rect.moveTop(min(max(M.top() + 3, rect.top()), M.bottom() - h - 3))
            ov = sum(rect.intersected(o).width() * rect.intersected(o).height() for o in placed if rect.intersects(o))
            if best is None or ov < best_ov:
                best, best_ov = rect, ov
            if ov == 0:
                break
        rect = best
        placed.append(rect.adjusted(-2 * k, -2 * k, 2 * k, 2 * k))
        al = alarm_color(f["ratio"])
        col = al or sec_color(f)
        p.setPen(Qt.NoPen)
        p.setBrush(qc(COL["shade"], 0.28))
        p.drawRoundedRect(rect.translated(0.8 * k, 1.5 * k), h / 2, h / 2)
        p.setPen(QPen(qc(col, 0.95 if al else 0.6), (1.8 if al else 1.0) * k))
        p.setBrush(qc(COL["bg"], 0.86))
        p.drawRoundedRect(rect, h / 2, h / 2)
        p.setFont(fnt)
        x0 = rect.center().x() - fm.horizontalAdvance(txt) / 2      # el nombre, de su color; el valor, claro
        wn = fm.horizontalAdvance(name)
        draw_glow_text(p, QRectF(x0, rect.top(), wn + 2 * k, h), Qt.AlignLeft | Qt.AlignVCenter, name,
                       mix(sec_color(f), COL["hi"], 0.30), k)       # (con fondo transparente, brillan)
        draw_glow_text(p, QRectF(x0 + wn, rect.top(), rect.right() - x0 - wn, h), Qt.AlignLeft | Qt.AlignVCenter,
                       val, COL["hi"], k)
        self._pills[f["key"]] = txt                              # (lo que dice cada pastilla)

    def _paint_scale(self, p, M, ppk, k, yc, room, placed, x_mid=None):
        """Escala gráfica abajo a la izquierda (en vez de anillos de distancia), centrada en la fila yc.
        (x_mid: centrada en esa x —ventana redonda—.)"""
        p.setFont(font(TYPE["chart"] * k * 0.9))
        lw = QFontMetricsF(p.font()).horizontalAdvance("20 km") + 8 * k
        room = max(30 * k, min(M.width() * 0.26, room - lw - 4 * k))
        km_ = next((s for s in (20, 15, 10, 8, 5, 4, 3, 2, 1, 0.5) if s * ppk <= room), 0.5)
        L = km_ * ppk
        x0, y0 = M.left() + 10 * k, yc + 3 * k
        if x_mid is not None:
            x0 = x_mid - (L + 6 * k + QFontMetricsF(font(TYPE["chart"] * k * 0.88)).horizontalAdvance(
                f"{km_:g} km")) / 2
        p.setPen(QPen(qc(COL["shade"], 0.45), 3.2 * k, Qt.SolidLine, Qt.FlatCap))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + L, y0))
        p.setPen(QPen(qc(COL["fg"], 0.85), 1.4 * k, Qt.SolidLine, Qt.FlatCap))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + L, y0))
        for xx in (x0, x0 + L / 2, x0 + L):
            p.drawLine(QPointF(xx, y0), QPointF(xx, y0 - (5 if xx != x0 + L / 2 else 3) * k))
        p.setFont(font(TYPE["chart"] * k * 0.88))
        p.setPen(qc(COL["fg"], 0.9))
        lab = f"{km_:g} km"
        p.drawText(QRectF(x0 + L + 6 * k, yc - 7 * k, lw, 16 * k), Qt.AlignLeft | Qt.AlignVCenter, lab)
        fm = QFontMetricsF(p.font())
        placed.append(QRectF(x0 - 2, yc - 9 * k, L + fm.horizontalAdvance(lab) + 12 * k, 18 * k))

    def _sources_differ(self, key):
        """DTN y el modelo no coinciden (más de 30° o de un 30 %) en esta fuerza, en el instante mostrado."""
        if key not in ("wind", "cur", "wave"):
            return False
        d = self.app.st.data or {}
        t, _ = self.time_shown()
        cmp_ = compare_at(key, d, t)
        if not cmp_ or cmp_[0][1] is None or cmp_[1][1] is None:
            return False
        (_, v1, d1), (_, v2, d2) = cmp_
        floor = {"wind": 3.0, "cur": 0.2, "wave": 0.3}[key]
        if abs(v1 - v2) / max(v1, v2, floor) > 0.30:
            return True
        return (d1 is not None and d2 is not None and min(v1, v2) >= floor
                and abs(norm180(d1 - d2)) > 30)


# ====================================================================== ui_app_window.py ===
class AppWindow:
    """Parte de App — Ventana: colocar la caja, pegarla a los bordes, sacar/devolver secciones, modo compacto."""

    def align_sections(self):
        """Fecha y valores del cursor en el mismo centro en todas las secciones de la caja (si alguna
        necesita correrlo para no pisar sus textos, se corre igual en todas). Las sueltas, cada una la suya."""
        if getattr(self, "_aligning", False) or not hasattr(self, "win"):
            return
        self._aligning = True
        try:
            docked = [s for k, s in self.secs.items() if self.is_docked(k) and s.isVisible()]
            if docked:
                sh = max(s.need_shift() for s in docked) if not self.horizontal() else None
                for s in docked:
                    s.place_center(sh if sh is not None else s.need_shift())
            for k, s in self.secs.items():
                if not self.is_docked(k):
                    s.place_center(s.need_shift())
        finally:
            self._aligning = False

    def align_sections_soon(self):
        """Lo mismo, una sola vez aunque lo pidan las cuatro secciones a la vez (al cambiar de tamaño)."""
        if getattr(self, "_align_soon", False):
            return
        self._align_soon = True

        def go():
            self._align_soon = False
            self.align_sections()
        QTimer.singleShot(0, go)

    def toggle_section(self, kind, on):
        off = set(self.st.cfg.get("sections_off") or [])
        if on:
            off.discard(kind)
        else:
            if len([k for k in SECTION_ORDER if k not in off]) <= 1:
                self.note("At least one section must stay visible")
                return
            off.add(kind)
        kinds_old = list(self.win.dock.slot_kinds())
        self.st.cfg["sections_off"] = [k for k in SECTION_ORDER if k in off]
        self.save()
        self.map_refresh()
        if self.st.cfg.get("quad") and not self.st.cfg.get("compact"):
            self.apply_sections(animate=False)       # en los 4 cuartos: se reparten de nuevo
            return self.quad_arrange()
        self.apply_sections(animate=True)
        if self.horizontal():
            self.fit_box(kinds_old)                  # en horizontal: cada sección conserva su ancho
        else:
            self.fit_box_pleasant()                  # en vertical: de arriba abajo, pero en proporción

    def fit_box_pleasant(self, animate=True):
        """Caja vertical al encender / apagar secciones: ocupa la altura de la pantalla, pero ninguna
        sección se estira más que su ancho (una sola sección no se hace una tira larguísima)."""
        w, dock = self.win, self.win.dock
        if self.st.cfg.get("compact") or self.st.cfg.get("quad") or not w.isVisible():
            return
        n = max(1, len(dock.slot_kinds()))
        a = self.work_area(w)
        g = w.geometry()
        sp = round(5 * self.st.k)
        chrome = w.height() - dock.height()
        max_h = max(175, round(w.width() * 0.92))      # alto máximo agradable de cada sección
        nh = min(a.height(), chrome + n * max_h + sp * (n - 1))
        y = a.top() if g.top() <= a.top() + 40 else g.y()     # pegada arriba: sigue pegada arriba
        if y + nh > a.bottom() + 1:
            y = a.bottom() + 1 - nh
        self.st.cfg.pop(dock._size_key(), None)          # todas del mismo alto: se reparten por igual
        r = QRect(g.x(), max(a.top(), y), g.width(), nh)
        self.animate_geometry(w, r, animate, ms=240, done=lambda: (dock.relayout(), self.remember_geometry()))

    def apply_sections(self, animate=False):
        """Muestra / oculta secciones; la caja reparte su sitio entre las que quedan."""
        try:
            self.win.header.paint_sections()
        except (AttributeError, KeyError):
            pass
        shown = set(self.shown_order())
        for kind in SECTION_ORDER:
            fw = self.floats.get(kind)
            if kind in shown:
                if fw is not None and not fw.isVisible() and not self.compact_folded():
                    show_up(fw)
            else:
                if fw is not None:
                    fw.hide()
                elif self.is_docked(kind):
                    self.secs[kind].hide()
                ph = self.win.dock.holes.get(kind)
                if ph is not None:
                    ph.hide()
        self.win.dock.relayout(animate=animate)
        self._styled = False
        self.rescale()
        if getattr(self, "strip", None) is not None:
            self.strip.build()

    # ------------------------------------------------------ tamaño y sitio
    def work_area(self, w):
        scr = w.screen() or QGuiApplication.primaryScreen()
        return scr.availableGeometry()

    def place_right(self, w, initial=False, animate=False):
        """Vertical, pegada al borde derecho de su monitor y de arriba abajo; ancho ~30 % de la pantalla."""
        cfg = self.st.cfg
        if cfg.get("quad") and not initial and w is getattr(self, "win", None):
            return self.toggle_quad()                # desde los 4 cuartos: todo vuelve a la caja
        if initial and cfg.get("qt_geom"):
            x, y, ww, hh = cfg["qt_geom"]
            scr = QGuiApplication.screenAt(QPoint(x + ww // 2, y + hh // 2))
            if scr is not None:
                w.setGeometry(x, y, ww, hh)
                return
        a = self.work_area(w)
        ww = max(380, min(720, round(a.width() * 0.305)))
        self.animate_geometry(w, QRect(a.right() - ww + 1, a.top(), ww, a.height()), animate)
        self.remember_geometry()

    # ---------------------------------------------- mover la caja a mano
    SNAP = 18                                      # px: distancia a la que el borde «atrae» la caja
    ZONE = 10                                      # px: llevar el cursor al borde de arriba/abajo/lados

    def drag_box(self, mv, gp):
        """La caja sigue al ratón; cerca de los bordes de la pantalla se pega (imán). Si el cursor llega
        arriba o abajo se anuncia la disposición horizontal (y a los lados, la vertical)."""
        if not mv["on"]:
            if (gp - mv["p0"]).manhattanLength() < 5:
                return
            mv["on"] = True
        w = self.win
        scr = QGuiApplication.screenAt(gp) or w.screen() or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        pos = mv["w0"] + (gp - mv["p0"])
        x, y, ww, hh = pos.x(), pos.y(), w.width(), w.height()
        S = self.SNAP
        if abs(x - a.left()) < S:
            x = a.left()
        elif abs((x + ww) - (a.right() + 1)) < S:
            x = a.right() + 1 - ww
        if abs(y - a.top()) < S:
            y = a.top()
        elif abs((y + hh) - (a.bottom() + 1)) < S:
            y = a.bottom() + 1 - hh
        w.move(x, y)
        Z = self.ZONE
        zone = ("top" if gp.y() <= a.top() + Z else "bottom" if gp.y() >= a.bottom() - Z else
                "left" if gp.x() <= a.left() + Z else "right" if gp.x() >= a.right() - Z else None)
        if self.st.cfg.get("compact"):                   # (en modo compacto solo se mueve)
            zone = None
        mv["zone"], mv["area"] = zone, a
        if zone:
            r = self.zone_rect(zone, a)
            if not hasattr(self, "_hint"):
                self._hint = SnapHint()
            self._hint.setGeometry(r)
            self._hint.show()
            self._hint.raise_()
        elif hasattr(self, "_hint"):
            self._hint.hide()

    def zone_rect(self, zone, a):
        if zone in ("top", "bottom"):
            hh = max(280, min(460, round(a.height() * 0.34)))
            return QRect(a.left(), a.top() if zone == "top" else a.bottom() - hh + 1, a.width(), hh)
        ww = max(380, min(720, round(a.width() * 0.305)))
        return QRect(a.left() if zone == "left" else a.right() - ww + 1, a.top(), ww, a.height())

    def drop_box(self, mv):
        if hasattr(self, "_hint"):
            self._hint.hide()
        zone = mv.get("zone")
        if zone:
            self.apply_layout_at("horizontal" if zone in ("top", "bottom") else "vertical",
                                 self.zone_rect(zone, mv["area"]))
        elif not self.box_off_strip(animate=True):
            self.remember_geometry()

    def box_off_strip(self, animate=False, save=True):
        """Modo compacto: si la caja queda debajo de la tira, se aparta al hueco libre más cercano (mismo
        tamaño si cabe; si no, algo más baja). La tira no se mueve. True si la ha movido."""
        st = getattr(self, "strip", None)
        if not self.st.cfg.get("compact") or st is None or not st.isVisible():
            return False
        b, s = self.win.geometry(), st.frameGeometry()
        if not b.intersects(s):
            return False
        scr = QGuiApplication.screenAt(b.center()) or self.win.screen() or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        soft = self.soft_obstacles()
        r = (self.free_spot(a, b, [s, *soft], shrink=False) or self.free_spot(a, b, [s], shrink=False)
             or self.free_spot(a, b, [s], min_h=min(300, b.height())))
        if r is None:
            return False

        def done():
            if save:
                self.remember_geometry()
            self.arrange_map()
        self.animate_geometry(self.win, r, animate, ms=200, done=done)
        return True

    def apply_layout_at(self, layout, rect):
        """Cambia la disposición (vertical / horizontal) y lleva la caja a «rect» con animación."""
        c = self.st.cfg
        if c.get("layout", "vertical") != layout:
            c.setdefault("qt_geoms", {})[c.get("layout", "vertical")] = c.get("qt_geom")
            c["layout"] = layout
            self._styled = False
        self.animate_geometry(self.win, rect, True, ms=260)
        self.save()
        QTimer.singleShot(290, lambda: (self.win.dock.relayout(), self.rescale(), self.remember_geometry()))

    def dock_right(self):
        """Vertical, pegada a la derecha de su pantalla y de arriba abajo (se adapta a la resolución)."""
        self.map_leave_full()                        # (recolocar todo: el mapa deja la pantalla completa)
        if self.st.cfg.get("quad"):                  # desde los 4 cuartos: todo vuelve a la caja
            return self.toggle_quad()
        a = self.work_area(self.win)
        self.apply_layout_at("vertical", self.zone_rect("right", a))

    def fit_mode(self):
        return bool(self.st.cfg.get("box_fit", True))

    def fit_box(self, kinds_old, animate=True):
        """La caja cambia de tamaño para tener tantas posiciones como secciones dentro (cada posición
        conserva su alto, o su ancho en horizontal). Devuelve la geometría final."""
        w, dock = self.win, self.win.dock
        g = w.geometry()
        if not self.fit_mode() or not w.isVisible() or getattr(self, "_booting", False):
            return g
        kinds_new = list(dock.slot_kinds())
        n_old, n_new = len(kinds_old), len(kinds_new)
        if kinds_new == kinds_old or n_old <= 0:
            dock.relayout(animate=True)
            return g
        sp = round(5 * self.st.k)
        a = self.work_area(w)
        so, sn = sum(dock.sizes(kinds_old)), sum(dock.sizes(kinds_new))
        if self.horizontal():
            chrome = w.width() - dock.width()
            f = (dock.width() - sp * (n_old - 1)) / max(1e-6, so)        # px por unidad de tamaño
            nw = round(chrome + f * sn + sp * (n_new - 1))
            nw = max(nw, chrome + n_new * 280 + sp * (n_new - 1))         # nunca secciones diminutas
            x = min(g.x(), a.right() + 1 - nw) if g.right() < a.right() - 2 else a.right() + 1 - nw
            r = QRect(max(a.left(), x), g.y(), min(nw, a.width()), g.height())
        else:
            chrome = w.height() - dock.height()
            f = (dock.height() - sp * (n_old - 1)) / max(1e-6, so)
            nh = round(chrome + f * sn + sp * (n_new - 1))
            nh = max(nh, chrome + n_new * 175 + sp * (n_new - 1))         # nunca secciones diminutas
            y = g.y()
            if y + nh > a.bottom() + 1:                   # sin salirse por abajo
                y = a.bottom() + 1 - nh
            r = QRect(g.x(), max(a.top(), y), g.width(), min(nh, a.height()))
        self.animate_geometry(w, r, animate, ms=220,
                              done=lambda: (dock.relayout(), self.remember_geometry()))
        return r

    def set_box_fit(self, on):
        self.st.cfg["box_fit"] = bool(on)
        self.save()
        self.win.dock.relayout(animate=True)

    def fit_to_range(self, h):
        """Más días → caja más ancha (pegada a la derecha, de arriba abajo). La semana: pantalla completa."""
        if self.st.cfg.get("compact") or self.st.cfg.get("quad") or not self.win.isVisible():
            return                                   # (en los 4 cuartos la caja no cambia de tamaño)
        a = self.work_area(self.win)
        res = self.map_reserve(a)                    # con el mapa: su columna, a la izquierda de la caja
        if h >= 168:
            r = QRect(a.left() + res, a.top(), a.width() - res, a.height())
        elif self.horizontal():
            return self.place_default(self.win, animate=True)
        else:
            base = max(380, min(720, round(a.width() * 0.305)))
            ww = min(a.width() - res, round(base * {24: 1.0, 48: 1.75, 72: 2.4}.get(h, 1.0)))
            r = QRect(a.right() - ww + 1, a.top(), ww, a.height())
        self.animate_geometry(self.win, r, True, ms=300)
        QTimer.singleShot(320, self.remember_geometry)

    def map_reserve(self, a):
        """Ancho que hay que dejar libre para el mapa al lado de la caja (0 si no está o no cabe)."""
        c = self.st.cfg
        if not c.get("map_on") or self.map_win is None or c.get("compact") or c.get("quad"):
            return 0
        free = self.map_free_rect()                       # (suelto: el tamaño con que lo dejó el usuario)
        mw = (free.width() if free is not None else self.map_size(a)[0]) + self.MAP_GAP
        return mw if a.width() - mw >= 380 else 0

    def animate_geometry(self, w, r, animate=True, ms=220, done=None):
        """Mueve/redimensiona una ventana con una animación suave."""
        old = getattr(w, "_geo_anim", None)
        if old is not None:
            old.stop()
        if not animate or not w.isVisible():
            w.setGeometry(r)
            if done:
                done()
            return
        a = QPropertyAnimation(w, b"geometry", w)
        a.setDuration(ms)
        a.setEasingCurve(QEasingCurve.OutCubic)
        a.setStartValue(w.geometry())
        a.setEndValue(r)
        if done:
            a.finished.connect(done)
        a.start()
        w._geo_anim = a

    def remember_geometry(self):
        g = self.win.geometry() if hasattr(self, "win") else None
        if g is None or not self.win.isVisible() or getattr(self, "_placing", False):
            return
        if self.st.cfg.get("compact"):       # modo compacto: la caja desplegada tiene su propio sitio y tamaño
            if g.width() > 0 and g.height() > 0:
                self.st.cfg["qt_compact_geom"] = [g.x(), g.y(), g.width(), g.height()]
                if not hasattr(self, "_save_t"):
                    self._save_t = QTimer(singleShot=True, timeout=self.save)
                self._save_t.start(500)
            return
        if True:
            self.st.cfg["qt_geom"] = [g.x(), g.y(), g.width(), g.height()]
            if not hasattr(self, "_save_t"):
                self._save_t = QTimer(singleShot=True, timeout=self.save)
            self._save_t.start(500)

    def rescale(self):
        """Letra proporcional al ancho de la caja (y al «Text size» elegido). No reconstruye nada."""
        if self.horizontal():                                 # cada posición: 1/4 del ancho, todo el alto
            w = max(300, self.win.width() / len(self.win.dock.slot_kinds()))
            h = max(200, self.win.height() - 30)
        else:
            w = max(300, self.win.width())
            h = max(200, self.win.height()) / len(self.win.dock.slot_kinds())   # alto de cada posición
        tk_ = float(self.st.cfg.get("text_k", 1.0))
        tk_ = min(SIZES, key=lambda x: abs(x[1] - tk_))[1]   # (valores de la versión anterior)
        # la letra sigue al ancho, pero nunca tanto que el gráfico se quede sin sitio
        k = min(max(0.75, min(1.2, w / 586.0)), max(0.7, min(1.2, h / 262.0))) * tk_
        if abs(k - self.st.k) < 0.01 and getattr(self, "_styled", False):
            return
        self.st.k = k
        self._styled = True
        self.win.setProperty("k", k)
        self.win.header.restyle()
        self.win.header_space()
        self.win._place_header()
        self.win.status.setFont(font(10.5 * k))
        for s in self.sections():
            s.restyle()
            if self.st.data:
                s.render(self.st.data)
        QTimer.singleShot(0, self.align_sections)

    # ------------------------------------------- secciones sueltas / caja

    def is_docked(self, kind):
        return self.secs[kind].parent() is self.win.dock

    def _make_float(self, kind, rect):
        """Pasa la sección (la misma, sin reconstruir) a su propia ventana."""
        sec = self.secs[kind]
        n_old = list(self.win.dock.slot_kinds())
        fw = FloatWindow(self, kind)
        fw.setGeometry(rect)
        fw.lay.addWidget(sec)                       # reparenta: la sección se mueve tal cual
        sec.show()
        self.floats[kind] = fw
        fw.show()                                   # Qt la pinta completa antes de mostrarla
        self.win.dock.relayout()
        self.remember_float(kind)
        self.fit_box(n_old)                         # la caja se ajusta a las que quedan
        return fw

    def _dock(self, kind, animate=True):
        """La ventana suelta se desliza hasta su hueco y la sección entra en la caja."""
        fw = self.floats.get(kind)
        if fw is None:
            return
        if not self.win.isVisible() and self.strip is not None:     # modo compacto: abre la caja y entra
            self.strip.expand()
            fw.raise_()
            QTimer.singleShot(60, lambda: self._dock(kind, animate))
            return
        dock = self.win.dock
        if self.fit_mode() and kind not in dock.incoming:          # la caja crece para recibirla
            n_old = list(dock.slot_kinds())
            dock.incoming.add(kind)
            final = self.fit_box(n_old)
        else:
            final = self.win.geometry()
        off = dock.mapTo(self.win, QPoint(0, 0))
        dw = final.width() - (self.win.width() - dock.width())
        dh = final.height() - (self.win.height() - dock.height())
        r = dock.slot_rects_for(dw, dh).get(kind) or QRect(0, 0, dw, dh)
        target = QRect(final.x() + off.x() + r.x() - 4, final.y() + off.y() + r.y() - 4,
                       r.width() + 8, r.height() + 8)

        def finish():
            sec = self.secs[kind]
            sec.setParent(self.win.dock)
            dock.incoming.discard(kind)
            self.win.dock.relayout()
            sec.show()
            self.floats.pop(kind, None)
            QTimer.singleShot(16, lambda: (fw.hide(), fw.deleteLater()))   # cuando la caja ya la pintó
            det = self.st.cfg.setdefault("qt_detached", {})
            det.pop(kind, None)
            self.save()
        self.animate_geometry(fw, target, animate, ms=200, done=finish)

    def toggle_float(self, kind):
        if self.is_docked(kind):
            sec = self.secs[kind]
            g = QRect(sec.mapToGlobal(QPoint(0, 0)), sec.size())
            a = self.work_area(self.win)
            w, h = max(420, g.width()), max(300, g.height())
            x = g.x() - w - 16 if g.x() - w - 16 >= a.left() else min(g.x() + 40, a.right() - w)
            r = QRect(x, max(a.top(), min(g.y(), a.bottom() - h)), w, h)
            fw = self._make_float(kind, QRect(g.x() - 4, g.y() - 4, g.width() + 8, g.height() + 8))
            self.animate_geometry(fw, r, True, ms=230)
        else:
            self._dock(kind)

    def remember_float(self, kind):
        fw = self.floats.get(kind)
        if fw is None or getattr(fw, "_geo_anim", None) is not None and \
                fw._geo_anim.state() == QPropertyAnimation.Running:
            return
        g = fw.geometry()
        self.st.cfg.setdefault("qt_detached", {})[kind] = [g.x(), g.y(), g.width(), g.height()]
        if not hasattr(self, "_save_t"):
            self._save_t = QTimer(singleShot=True, timeout=self.save)
        self._save_t.start(500)

    def snap_quadrant(self, kind):
        """Doble clic en una sección suelta: ocupa el cuarto de pantalla donde está (otra vez: vuelve)."""
        fw = self.floats.get(kind)
        if fw is None:
            return
        g = fw.geometry()
        a = self.work_area(fw)
        mx, my = a.left() + a.width() // 2, a.top() + a.height() // 2
        right, bottom = g.center().x() >= mx, g.center().y() >= my
        q = QRect(mx if right else a.left(), my if bottom else a.top(),
                  (a.right() + 1 - mx) if right else (mx - a.left()),
                  (a.bottom() + 1 - my) if bottom else (my - a.top()))
        prev = getattr(fw, "_quad_prev", None)
        if prev is not None and (g == q or g == getattr(fw, "_quad_target", None)):
            fw._quad_prev = None
            self.animate_geometry(fw, prev, True)
        else:
            fw._quad_prev = QRect(g)
            self.animate_geometry(fw, q, True)

    # --- arrastre de secciones (se sigue el ratón directamente: sirve aunque cambie de ventana)
    def start_drag(self, sec, e):
        self._drag = {"sec": sec, "p0": QCursor.pos(), "started": False}
        if not hasattr(self, "_drag_t"):
            self._drag_t = QTimer(interval=12, timeout=self._drag_tick)
        self._drag_t.start()

    def _drag_tick(self):
        dr = self._drag
        if dr is None:
            self._drag_t.stop()
            return
        pos = QCursor.pos()
        sec, kind = dr["sec"], dr["sec"].kind
        if not (QGuiApplication.mouseButtons() & Qt.LeftButton):
            self._drag_t.stop()
            self._drag = None
            if dr["started"]:
                self._drag_end(kind, pos, dr.get("zone"), dr.get("g0"))
            return
        if not dr["started"]:
            if (pos - dr["p0"]).manhattanLength() < 8:
                return
            dr["started"] = True
            if self.is_docked(kind):            # sale de la caja como ventana, justo donde estaba
                g = QRect(sec.mapToGlobal(QPoint(0, 0)), sec.size())
                fw = self._make_float(kind, QRect(g.x() - 4, g.y() - 4, g.width() + 8, g.height() + 8))
            fw = self.floats[kind]
            dr["off"] = pos - fw.pos()
            dr["g0"] = QRect(fw.geometry())
            prev, tgt = getattr(fw, "_quad_prev", None), getattr(fw, "_quad_target", None)
            if prev is not None and tgt is not None and fw.geometry() == tgt:   # sale de la esquina:
                o = dr["off"]                                                    # recupera su tamaño
                dr["off"] = QPoint(round(o.x() * prev.width() / max(1, tgt.width())),
                                   round(o.y() * prev.height() / max(1, tgt.height())))
                fw.resize(prev.size())
                dr["g0"] = QRect(prev)
                fw._quad_target = None
        fw = self.floats.get(kind)
        if fw is None:
            return
        # imán en los bordes de la pantalla (como la caja)
        scr = QGuiApplication.screenAt(pos) or fw.screen() or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        np_ = pos - dr["off"]
        x, y, ww, hh = np_.x(), np_.y(), fw.width(), fw.height()
        S = self.SNAP
        if abs(x - a.left()) < S:
            x = a.left()
        elif abs((x + ww) - (a.right() + 1)) < S:
            x = a.right() + 1 - ww
        if abs(y - a.top()) < S:
            y = a.top()
        elif abs((y + hh) - (a.bottom() + 1)) < S:
            y = a.bottom() + 1 - hh
        fw.move(x, y)
        r = self.float_zone(pos, a)                      # la esquina manda (aunque la caja esté ahí)
        dr["zone"] = r
        if r is not None:                                # cuadrante / media pantalla: se anuncia
            if not hasattr(self, "_fhint"):
                self._fhint = SnapHint()
            self._fhint.setGeometry(r)
            self._fhint.show()
            self._fhint.raise_()
            fw.raise_()
        elif hasattr(self, "_fhint"):
            self._fhint.hide()
        dock = self.win.dock
        if r is not None:                                # en una esquina no se mete en la caja
            if kind in dock.incoming:
                n_old = list(dock.slot_kinds())
                dock.incoming.discard(kind)
                self.fit_box(n_old)
            hole = dock.holes.get(kind)
            if hole is not None:
                hole.set_hot(False)
            dr["over"] = False
            return
        if self.fit_mode() and self.win.isVisible():     # sobre la caja: crece y le abre sitio
            near = self.win.geometry().adjusted(-20, -20, 20, 20).contains(pos)
            far = not self.win.geometry().adjusted(-60, -60, 60, 60).contains(pos)
            if near and kind not in dock.incoming:
                n_old = list(dock.slot_kinds())
                dock.incoming.add(kind)
                self.fit_box(n_old)
            elif far and kind in dock.incoming:
                n_old = list(dock.slot_kinds())
                dock.incoming.discard(kind)
                self.fit_box(n_old)
        over = (self.win.dock.slot_at(pos) if self.win.isVisible()
                and self.win.geometry().adjusted(-20, -20, 20, 20).contains(pos) else None)
        if over is not None and over != kind:     # reordenar: las demás se desplazan para abrir sitio
            o = self.order()
            o.remove(kind)
            o.insert(self.order().index(over), kind)
            self.st.cfg["order"] = o
            self.win.dock.relayout(animate=True)
        hole = self.win.dock.holes.get(kind)
        if hole is not None:
            hole.set_hot(over is not None)
        dr["over"] = over is not None

    def float_zone(self, gp, a):
        """Sección suelta llevada a una esquina → su cuarto de pantalla (solo cuadrantes)."""
        Z = self.ZONE
        cx, cy = round(a.width() * 0.18), round(a.height() * 0.18)      # tramo de esquina en cada borde
        L, T, R, B = gp.x() <= a.left() + Z, gp.y() <= a.top() + Z, gp.x() >= a.right() - Z, gp.y() >= a.bottom() - Z
        mx, my = a.left() + a.width() // 2, a.top() + a.height() // 2
        left_w, right_w = mx - a.left(), a.right() + 1 - mx
        top_h, bot_h = my - a.top(), a.bottom() + 1 - my
        in_top = gp.y() <= a.top() + cy
        in_bot = gp.y() >= a.bottom() - cy
        in_left = gp.x() <= a.left() + cx
        in_right = gp.x() >= a.right() - cx
        if (L and in_top) or (T and in_left):
            return QRect(a.left(), a.top(), left_w, top_h)
        if (R and in_top) or (T and in_right):
            return QRect(mx, a.top(), right_w, top_h)
        if (L and in_bot) or (B and in_left):
            return QRect(a.left(), my, left_w, bot_h)
        if (R and in_bot) or (B and in_right):
            return QRect(mx, my, right_w, bot_h)
        return None                                      # en medio de un borde: solo el imán

    def _drag_end(self, kind, pos, zone=None, g0=None):
        hole = self.win.dock.holes.get(kind)
        if hole is not None:
            hole.set_hot(False)
        if hasattr(self, "_fhint"):
            self._fhint.hide()
        if zone is None and self.win.isVisible() and self.win.geometry().adjusted(-20, -20, 20, 20).contains(pos):
            self._dock(kind)
        elif zone is not None and kind in self.floats:     # soltada en una esquina: se ajusta
            fw = self.floats[kind]
            if getattr(fw, "_quad_target", None) != QRect(g0) or getattr(fw, "_quad_prev", None) is None:
                fw._quad_prev = QRect(g0) if g0 is not None else None   # doble clic: vuelve a su tamaño
            fw._quad_target = QRect(zone)
            self.animate_geometry(fw, zone, True, done=lambda k=kind: (self.remember_float(k), self.save()))
            dock = self.win.dock
            if kind in dock.incoming:
                n_old = list(dock.slot_kinds())
                dock.incoming.discard(kind)
                self.fit_box(n_old)
        else:
            dock = self.win.dock
            if kind in dock.incoming:                    # no entró: la caja vuelve a su tamaño
                n_old = list(dock.slot_kinds())
                dock.incoming.discard(kind)
                self.fit_box(n_old)
            self.remember_float(kind)
        self.save()

    # --------------------------------------------- mapa de fuerzas
    def set_map(self, on):
        c = self.st.cfg
        c["map_on"] = bool(on)
        self.save()
        if not on and getattr(self, "_map_only", False):  # se cierra el mapa estando solo: vuelve la caja
            self.map_only(False)
        if on:
            self._map_min = False
        if on:
            if self.map_win is None:
                self.map_win = MapWindow(self)
                self._map_follow = MapFollow(self)
                self.win.installEventFilter(self._map_follow)
            if not c.get("compact") or self.win.isVisible():
                self.map_win.show()
                self.map_win.raise_()
            self.map_win.ensure_coast()
            self.map_win.refresh()
        elif self.map_win is not None:
            self.map_win.hide()
        if c.get("quad") and self.win.isVisible():
            self.quad_arrange()                          # 4 cuartos: se hace (o se quita) la columna del mapa
        else:
            if (not c.get("compact") and self.win.isVisible() and not self.horizontal()
                    and core.CHART_NEXT_H >= 48):         # caja ancha: se hace (o se devuelve) el sitio del mapa
                self.fit_to_range(core.CHART_NEXT_H)
            self.arrange_map()
        self.win.header.paint_map()

    # ------------------------------------------------ colocación del mapa
    MAP_GAP = 6

    def map_user_size(self, a):
        """Tamaño que el usuario le dio al mapa en este modo (normal o compacto), ajustado a la pantalla."""
        c = self.st.cfg
        s = c.get("map_size_compact" if c.get("compact") else "map_size_normal")
        if not s or c.get("quad"):
            return None
        rnd = self.map_win is not None and self.map_win.round_on()
        if rnd:                                           # redonda: también pequeña (el mini)
            m_ = MapWindow.MINI_MIN
            return max(m_, min(a.width(), int(s[0]))), max(m_, min(a.height(), int(s[1])))
        if int(s[1]) < 300 and (self.map_win is None or self.map_win.part_on("map")):
            return None                                   # (un alto así no es para la rosa: el automático)
        return max(260, min(a.width(), int(s[0]))), max(150, min(a.height(), int(s[1])))

    def map_size(self, a, user=True):
        us = self.map_user_size(a) if user else None
        if us:
            return us
        mw = self.map_win
        if mw is not None and mw.round_on():              # redonda: lo bastante grande para no ser el mini
            d = min(560, a.width(), a.height())
            return d, d
        w = max(380, min(520, round(a.width() * 0.23)))
        h = mw.preferred_height(w) if mw is not None else round(w * 1.5)
        return w, max(150, min(a.height(), h))

    def quad_map_width(self, a):
        """Ancho de la columna del mapa en 4 cuartos (0 si la pantalla no da para ella y los cuartos)."""
        W0, _ = self.map_size(a, user=False)
        W0 = min(W0, a.width() - 2 * 330)                # cada cuarto, al menos ~330 px de ancho
        return W0 if W0 >= 340 else 0

    def map_slot(self):
        """Dónde va el mapa para que todo quede ordenado: pegado a la caja por el lado con sitio (sin
        tapar la caja ni la tira), alineado arriba con ella. 4 cuartos: su propia columna, a la izquierda.
        Caja horizontal: encima de la caja, en su extremo."""
        c = self.st.cfg
        a = self.work_area(self.win)
        W0, H0 = self.map_size(a)
        gap = self.MAP_GAP
        if c.get("quad"):
            qw = self.quad_map_width(a)
            if qw:
                return QRect(a.left(), a.top(), qw, a.height())
            return QRect(a.left(), a.bottom() + 1 - H0, W0, H0)   # (pantalla pequeña: abajo a la izquierda)
        free = self.map_free_rect()
        covered = None
        if free is not None:                              # si la caja (o la tira) quedó encima de su sitio,
            st_ = getattr(self, "strip", None)            #  esta vez se aparta (sin olvidarlo)…
            if free.intersects(self.win.frameGeometry()) or (st_ is not None and st_.isVisible()
                                                              and free.intersects(st_.frameGeometry())):
                covered, free = free, None
        if free is not None:                              # el usuario lo dejó suelto: donde lo puso
            return free
        if covered is not None:                           # …con SU tamaño (no el de pegado, que puede ser
            W0, H0 = covered.width(), covered.height()    #  viejo: p. ej. el mini de otro día)
        b = self.win.frameGeometry()
        obst = [b]
        if getattr(self, "strip", None) is not None and self.strip.isVisible():
            obst.append(self.strip.frameGeometry())
        user = covered is not None or self.map_user_size(a) is not None
        rose = self.map_win is None or self.map_win.part_on("map")
        if self.horizontal() and not c.get("compact"):
            up, down = b.top() - a.top() - gap, a.bottom() - b.bottom() - gap
            H = H0 if user else max(380, min(H0, max(up, down)))
            x = b.right() + 1 - W0 if b.center().x() >= a.center().x() else b.left()
            mem = c.get(self.map_key("map_side"))
            along = c.get(self.map_key("map_along"))
            if mem in ("above", "below") and isinstance(along, (int, float)):   # donde lo dejó el usuario
                x = max(a.left(), min(b.left() + int(along), a.right() + 1 - W0))
            if mem == "below" and down >= 300:
                up = -1
            elif mem == "above" and up >= 300:
                down = -1
            if up >= min(H, 380) and (up >= down or up >= H):      # encima de la caja…
                H = min(H, up) if up >= 300 else H
                y = b.top() - gap - H
            else:                                                   # …o debajo, sin salirse de la pantalla
                H = min(H, down) if down >= 300 else H
                y = b.bottom() + 1 + gap
            r = QRect(x, y, W0, H)
            if r.bottom() > a.bottom():
                r.moveBottom(a.bottom())
            if r.top() < a.top():
                r.moveTop(a.top())
            return r
        H = H0 if (user or not rose) else max(300, min(H0, b.height() if b.height() >= 300 else H0))
        if rose:                                          # con la rosa a la vista, nunca aplastado
            H = max(H, min(300, a.height()))

        def fitv(r):
            if r.bottom() > a.bottom():
                r.moveBottom(a.bottom())
            if r.top() < a.top():
                r.moveTop(a.top())
            return r
        along = c.get(self.map_key("map_along"))
        mem0 = c.get(self.map_key("map_side"))
        along = int(along) if isinstance(along, (int, float)) else None

        def at_along(side, v0):                           # donde lo dejó el usuario a lo largo de la caja
            return v0 + along if along is not None and side == mem0 else v0

        def beside(side, narrow=False):                   # a un lado (si hace falta, algo más estrecho)
            room = (b.left() - gap - a.left()) if side == "left" else (a.right() - b.right() - gap)
            w = min(W0, room) if narrow and room >= min(W0, 340) else W0
            x = b.left() - gap - w if side == "left" else b.right() + 1 + gap
            return fitv(QRect(x, at_along(side, b.top()), w, H))

        def clampx(r):
            r.moveLeft(max(a.left(), min(r.left(), a.right() + 1 - r.width())))
            return r
        cands = {"left": beside("left"), "right": beside("right"),
                 "below": clampx(QRect(at_along("below", b.left()), b.bottom() + 1 + gap, W0,
                                       min(H, a.bottom() - b.bottom() - gap))),
                 "above": clampx(QRect(at_along("above", b.left()), b.top() - gap - H, W0, H))}
        order = ["left", "right"] if b.center().x() >= a.center().x() else ["right", "left"]
        order += ["below", "above"]
        mem = c.get(self.map_key("map_side"))
        if mem in order:                                  # el lado que eligió el usuario (arrastrando el mapa)
            order.remove(mem)
            order.insert(0, mem)
        sides = [cands[s] for s in order]
        soft = self.soft_obstacles() if c.get("compact") else []
        mh = min(300, H)
        def ok(r, ob):
            return r.height() >= mh and a.contains(r) and not any(r.intersects(o) for o in ob)

        def in_side(s, ob):                               # en ese lado: más estrecho, deslizándose o más bajo
            r = beside(s, narrow=True) if s in ("left", "right") else cands[s]
            if ok(r, ob):
                return r
            return self.free_spot(a, r, ob, min_h=mh, fix="x" if s in ("left", "right") else "y")
        for ob in ([*obst, *soft], obst) if soft else (obst,):
            if mem in order:                              # el lado elegido manda: antes de cambiar de lado,
                r = cands[mem] if ok(cands[mem], ob) else in_side(mem, ob)      # se adapta en él
                if r is not None:
                    return r
            for s in order:                               # sin elección: el primer lado donde cabe entero…
                if ok(cands[s], ob):
                    return cands[s]
            for s in order:                               # …o donde cabe adaptándose
                r = in_side(s, ob)
                if r is not None:
                    return r
            spot = self.free_spot(a, QRect(sides[0].topLeft(), QSize(W0, H)), ob, min_h=mh)
            if spot is not None:                          # pegado a la caja no cabe: el hueco libre más cercano
                return spot
        best, cost = None, None                           # sin sitio libre (pantalla pequeña): donde tape
        for r in sides:                                                     # menos (y la tira, nunca si se puede)
            r = QRect(r)
            if r.height() < min(300, H):
                continue
            r.moveLeft(max(a.left(), min(r.left(), a.right() + 1 - r.width())))
            fitv(r)
            ov = 0
            for i, o in enumerate(obst):
                q = r.intersected(o)
                ov += q.width() * q.height() * (4 if i else 1)
            if best is None or ov < cost:
                best, cost = r, ov
        return best or sides[0]

    def free_spot(self, a, pref, obst, min_h=300, shrink=True, fix=None):
        """Hueco libre más cercano a `pref` (mismo ancho) dentro de `a` sin tocar ninguna ventana de
        `obst` (con su separación). Primero a tamaño completo; si no cabe, recortando la altura (no menos
        de `min_h`). None si no hay ninguno."""
        gap = self.MAP_GAP
        W, H = pref.width(), pref.height()
        obst = [o for o in obst if o is not None and o.isValid()]
        grown = [o.adjusted(-gap, -gap, gap, gap) for o in obst]

        def free(r):
            return a.contains(r) and not any(r.intersects(o) for o in grown)

        def clamp_x(x):
            return max(a.left(), min(x, a.right() + 1 - W))

        xs = {clamp_x(x) for x in [pref.left(), a.left(), a.right() + 1 - W,
                                    *[o.right() + 1 + gap for o in obst], *[o.left() - gap - W for o in obst]]}
        ys = {pref.top(), a.top(), a.bottom() + 1 - H,
              *[o.bottom() + 1 + gap for o in obst], *[o.top() - gap - H for o in obst]}
        if fix == "x":                                    # (solo deslizarse arriba/abajo en su columna)
            xs = {clamp_x(pref.left())}
        elif fix == "y":                                  # (solo a los lados, en su fila)
            ys = {pref.top()}
        best = None
        for x in xs:                                      # 1) a tamaño completo
            for y in ys:
                r = QRect(x, y, W, H)
                if free(r):
                    cost = abs(x - pref.left()) + abs(y - pref.top())
                    if best is None or cost < best[0]:
                        best = (cost, r)
        if best is not None or not shrink:
            return best[1] if best is not None else None
        tops = {pref.top()} if fix == "y" else {a.top(), pref.top(), *[o.bottom() + 1 + gap for o in obst]}
        for x in xs:                                      # 2) más baja, en la columna que quede libre
            col = [g for g in grown if g.left() <= x + W - 1 and g.right() >= x]
            for y in tops:
                if y < a.top() or any(g.top() <= y <= g.bottom() for g in col):
                    continue
                lim = min([a.bottom(), *[g.top() - 1 for g in col if g.top() > y]])
                h = min(H, lim - y + 1)
                if h < min_h:
                    continue
                r = QRect(x, y, W, h)
                if free(r):
                    cost = abs(x - pref.left()) + abs(y - pref.top()) + 3 * (H - h)
                    if best is None or cost < best[0]:
                        best = (cost, r)
        return best[1] if best is not None else None

    def soft_obstacles(self):
        """Secciones sueltas a la vista: se evitan si se puede (no se mueven: las colocó el usuario)."""
        return [fw.frameGeometry() for fw in self.floats.values() if fw.isVisible()]

    def arrange_map(self):
        mw = self.map_win
        if mw is None or not mw.isVisible() or getattr(self, "_booting", False):
            return
        if getattr(self, "_map_only", False) or self.win.isMinimized() or not self.win.isVisible():
            return                                       # (solo el mapa: se queda donde está)
        if getattr(mw, "_pre_full", None) is not None:
            return                                       # (a pantalla completa por el usuario: así se queda)
        r = self.map_slot()
        if getattr(mw, "round_on", lambda: False)():      # redonda: siempre cuadrada (el círculo entero)
            b = self.win.frameGeometry()
            s_ = max(MapWindow.MINI_MIN if self.map_user_size(self.work_area(self.win)) else 320,
                     min(r.width(), r.height()))
            if r.width() > s_ and r.center().x() < b.center().x():   # (a la izquierda de la caja: pegada a ella)
                r.setLeft(r.right() - s_ + 1)
            r = QRect(r.left(), r.top(), s_, s_)
        w_ = max(mw.minimumWidth(), min(mw.maximumWidth(), r.width()))     # (lo que la ventana admite: si no,
        h_ = max(mw.minimumHeight(), min(mw.maximumHeight(), r.height()))  #  Windows la recorta y deja de
        if w_ != r.width() and r.center().x() < self.win.frameGeometry().center().x():   #  estar pegada)
            r.setLeft(r.right() - w_ + 1)
        r = QRect(r.left(), r.top(), w_, h_)
        mw._placed_rect = r
        if mw.geometry() != r:
            mw._placed_size = r.size()
            mw.setGeometry(r)
        mw._placed_rect = mw.geometry()                  # (lo que de verdad quedó: no es un arrastre)

    MAP_DOCK_PX = 36                 # soltado a menos de esto de la caja (o encima): se pega a ella

    def map_key(self, base):
        """Clave de la configuración del mapa para el modo de ahora: compacto, normal vertical u horizontal
        (cada uno recuerda su sitio, su lado y su posición a lo largo de la caja)."""
        if self.st.cfg.get("compact"):
            return base + ("_compact_map" if self.peek_mode() == "map" else "_compact")   # (cada uno el suyo:
                                                       #  junto a la caja no se pisan, junto a la tira tampoco)
        return base + "_normal" + ("_h" if self.horizontal() else "")

    def map_free_key(self):
        return self.map_key("map_free")

    def map_free_rect(self):
        """Sitio donde el usuario dejó el mapa suelto (en este modo), o None si va pegado a la caja."""
        c = self.st.cfg
        g = c.get(self.map_free_key())
        if not g or (c.get("quad") and not (c.get("compact") and self.peek_mode() == "map")):
            return None
        try:
            r = QRect(*[int(v) for v in g])
        except (TypeError, ValueError):
            r = QRect()
        for sc in QGuiApplication.screens():
            i = sc.availableGeometry().intersected(r)
            if i.width() >= 120 and i.height() >= 60:
                return r
        c.pop(self.map_free_key(), None)                  # su pantalla ya no está: vuelve a pegarse a la caja
        return None

    @staticmethod
    def touching_side(m, b, near):
        """¿Por qué lado de la caja «b» está la ventana «m» (a menos de «near» px y frente a ella)?"""
        if m.intersects(b):                               # encima de la caja: hacia donde más asoma
            d = {"left": b.left() - m.left(), "right": m.right() - b.right(),
                 "above": b.top() - m.top(), "below": m.bottom() - b.bottom()}
            return max(d, key=d.get)
        vy = min(m.bottom(), b.bottom()) - max(m.top(), b.top()) > 40       # frente a frente (en vertical)
        vx = min(m.right(), b.right()) - max(m.left(), b.left()) > 40       # (en horizontal)
        for side, gap, ok in (("left", b.left() - m.right(), vy), ("right", m.left() - b.right(), vy),
                              ("above", b.top() - m.bottom(), vx), ("below", m.top() - b.bottom(), vx)):
            if ok and -2 <= gap <= near:
                return side
        return None

    def map_moved_by_user(self):
        """El usuario soltó el mapa: junto a la caja se pega a ese lado (y la sigue); lejos de ella se queda
        exactamente donde lo dejó (y ya no se mueve solo)."""
        mw = self.map_win
        c = self.st.cfg
        st = getattr(self, "strip", None)
        if mw is not None and mw.isVisible() and c.get("compact") and not c.get("quad"):
            self._map_moved_peek(mw, st)                   # (compacto: siempre libre, donde lo dejó)
            return
        if mw is None or not mw.isVisible() or c.get("quad"):
            return
        if not self.win.isVisible() or self.win.isMinimized():   # solo el mapa (sin caja a la vista): lo
            g = mw.geometry()                                     #  que el usuario haga con él, se respeta;
            c[self.map_free_key()] = [g.x(), g.y(), g.width(), g.height()]   # al volver la caja, ahí sigue
            mw._placed_rect = g
            self.save()
            return
        m, b = mw.frameGeometry(), self.win.frameGeometry()
        side = self.touching_side(m, b, round(self.MAP_DOCK_PX * max(1.0, self.st.k)))
        if side is None:                                  # suelto: donde lo puso el usuario
            g = mw.geometry()
            c[self.map_free_key()] = [g.x(), g.y(), g.width(), g.height()]
            mw._placed_rect = g
            self.save()
            return
        c.pop(self.map_free_key(), None)
        c[self.map_key("map_side")] = side
        # dónde a lo largo de la caja lo dejó (arriba/abajo: desde su izquierda; a un lado: desde su arriba)
        c[self.map_key("map_along")] = (m.left() - b.left()) if side in ("above", "below") else (m.top() - b.top())
        self.save()
        self.arrange_map()

    def set_map_docked(self, on):
        """Menú: el mapa pegado a la caja (la sigue) o suelto donde está ahora."""
        mw = self.map_win
        if mw is None:
            return
        if on:
            self.st.cfg.pop(self.map_free_key(), None)
            self.arrange_map()
        else:
            g = mw.geometry()
            self.st.cfg[self.map_free_key()] = [g.x(), g.y(), g.width(), g.height()]
            mw._placed_rect = g
        self.save()

    # ------------------------------------- compacto: qué se asoma al pasar sobre la tira
    def peek_mode(self):
        """Lo que se despliega al pasar el ratón por la tira: «box» (la caja, con el mapa si está
        encendido) o «map» (solo el mapa). Sin mapa encendido, siempre la caja."""
        c = self.st.cfg
        if c.get("compact_peek") == "map" and c.get("map_on") and self.map_win is not None:
            return "map"
        return "box"

    def set_compact_peek(self, val):
        c = self.st.cfg
        val = "map" if val == "map" else "box"
        c["compact_peek"] = val
        if val == "map":
            self._map_min = False                         # (el mapa es lo que se asoma: nunca «minimizado»)
            if not c.get("map_on"):
                self.set_map(True)
        self.save()
        st = getattr(self, "strip", None)
        if c.get("compact") and st is not None and st.live():
            st.collapse_now()                             # lo de antes se recoge; al volver a pasar, lo nuevo
            st._armed = False

    def map_peek_rect(self):
        """Compacto, solo el mapa: donde el usuario lo dejó suelto o, si no, pegado a la tira por el lado
        con más sitio (sin taparla). Redondo: siempre cuadrado."""
        mw, st = self.map_win, self.strip
        rnd = getattr(mw, "round_on", lambda: False)()
        free = self.map_free_rect()
        if free is not None and free.intersects(st.frameGeometry()):
            free = None                                   # (la tira quedó encima de su sitio: esta vez, a su lado)
        if free is not None:
            if rnd:
                d = min(free.width(), free.height())
                free = QRect(free.left(), free.top(), d, d)
            return free
        a = self.work_area(st)
        us = self.map_user_size(a)
        if rnd:
            d = min(us) if us else max(540, min(640, round(min(a.width(), a.height()) * 0.55)))
            return st.beside(d, d, square=True)
        w, h = us if us else self.map_size(a, user=False)
        return st.beside(w, h)

    def peek_map_open(self):
        """¿Compacto con «solo el mapa» desplegado (sin la caja)?"""
        st = getattr(self, "strip", None)
        mw = self.map_win
        return bool(self.st.cfg.get("compact") and st is not None and self.peek_mode() == "map"
                    and mw is not None and mw.isVisible() and not self.win.isVisible())

    def _map_moved_peek(self, mw, st):
        """Compacto (con la caja o solo), movido por el usuario: queda libre donde lo dejó (con su tamaño)
        y ahí vuelve a salir la próxima vez, como la caja; ya no se pega ni sigue a nada."""
        g = mw.geometry()
        self.st.cfg[self.map_free_key()] = [g.x(), g.y(), g.width(), g.height()]
        mw._placed_rect = g
        self.save()

    def map_peek_beside(self):
        """Menú (compacto): olvidar el sitio del mapa y volver a ponerlo junto a la tira (solo el mapa) o
        junto a la caja (caja + mapa), hasta que el usuario lo vuelva a mover."""
        c = self.st.cfg
        c.pop(self.map_free_key(), None)
        mw = self.map_win
        if self.peek_map_open():
            r = self.map_peek_rect()
            mw._placed_rect = r
            mw.setGeometry(r)
        elif mw is not None and mw.isVisible() and self.win.isVisible():
            self.arrange_map()
        self.save()

    def map_leave_full(self):
        """Si el mapa está a pantalla completa (doble clic), vuelve a su tamaño de antes."""
        if self.map_win is not None:
            self.map_win.leave_full()

    def map_show(self, visible):
        """El mapa acompaña a la caja (modo compacto, minimizar): se oculta y vuelve con ella."""
        mw = self.map_win
        if mw is None or not self.st.cfg.get("map_on"):
            return
        if visible and getattr(self, "_map_min", False):  # (minimizado a propósito: se queda así)
            return
        if visible:
            show_up(mw)
            mw.raise_()
            self.dialogs_front()
        else:
            mw.hide()

    def dialogs_front(self):
        """Las ventanas de diálogo abiertas (ayuda, About, ajustes…) siempre por delante del widget: si la
        caja o el mapa vienen al frente, ellas vuelven a quedar encima."""
        pass  # (from ui_dialogs import Dialog: ya incluido)
        for d in list(Dialog._open.values()):
            try:
                if d is not None and d.isVisible() and not d.isMinimized():
                    d.raise_()
                    d._front(True)
            except RuntimeError:                          # (ya cerrado)
                pass

    def raise_group(self, active=None):
        """Todas las ventanas visibles del widget, al frente (sin quitar el foco a la que se pulsó)."""
        for w in self.all_windows():
            if w is not active and w.isVisible() and not w.isMinimized():
                w.raise_()
        if active is not None:
            active.raise_()
        st = getattr(self, "strip", None)
        if st is not None and st.isVisible():
            st.raise_()                                   # la tira compacta, siempre delante
        self.dialogs_front()                              # …y los diálogos, por encima de todo

    def map_refresh(self):
        mw = self.map_win
        if mw is not None and mw.isVisible():
            mw.ensure_coast()
            mw.refresh()

    def all_windows(self):
        ws = [self.win, *self.floats.values()]
        if self.map_win is not None:
            ws.append(self.map_win)
        if getattr(self, "strip", None) is not None:
            ws.append(self.strip)
        return ws

    # --------------------------------------------- minimizar / Alt+Tab
    def minimize(self):
        if self.st.cfg.get("compact") and getattr(self, "strip", None) is not None:
            self.strip.collapse_now()
            if not self.st.cfg.get("alt_tab", True):     # sin botón en la barra de tareas no habría cómo
                return                                   # volver: solo se recoge (queda la tira)
            for fw in self.floats.values():
                fw.hide()
            self.strip.showMinimized()
            return
        if not self.st.cfg.get("alt_tab", True):        # sin botón en la barra de tareas, minimizada no
            self.set_compact(True)                       #  tendría vuelta: se recoge en la tira compacta
            return
        for fw in self.floats.values():
            fw.hide()
        self.map_show(False)
        self.win.showMinimized()

    def map_only(self, on=True):
        """Solo el mapa: la caja de secciones (y las sueltas) se minimiza y el mapa se queda a la vista.
        Vuelve con «Show the box» (menú del mapa) o al pulsar la caja en la barra de tareas."""
        c = self.st.cfg
        if on:
            if c.get("compact"):
                self.set_compact(False)
            if not c.get("map_on"):
                self.set_map(True)
            self._map_min = False
            self._map_only = True
            for fw in self.floats.values():
                fw.hide()
            mw = self.map_win
            if mw is not None:
                show_up(mw)
                mw.raise_()
            if c.get("alt_tab", True):
                self.win.showMinimized()                     # (en la barra de tareas, para volver)
            else:
                self.win.hide()                              # (sin botón en la barra: vuelve desde el mapa)
            return
        self._map_only = False
        if self.map_win is not None:
            self.map_win.leave_full()                    # (a pantalla completa taparía la caja)
        if self.win.isMinimized():
            self.win.setWindowState(self.win.windowState() & ~Qt.WindowMinimized)
        show_up(self.win)
        self.win.raise_()
        for k, fw in self.floats.items():
            if self.enabled(k):
                show_up(fw)
        self.map_show(True)

    def map_minimize(self):
        """— del mapa: el mapa se minimiza y la caja se queda. Si la caja ya estaba minimizada, se
        minimiza el widget entero (vuelve todo al pulsarlo en la barra de tareas)."""
        mw = self.map_win
        if mw is None:
            return
        st = getattr(self, "strip", None)
        if self.st.cfg.get("compact") and st is not None and self.peek_mode() == "map":
            mw.hdg_edit.hide()                               # compacto, solo el mapa: se recoge en la tira
            st.collapse_now()                                #  (vuelve al pasar otra vez el ratón)
            st._armed = False
            return
        box_up = self.win.isVisible() and not self.win.isMinimized()
        if not box_up and not self.st.cfg.get("alt_tab", True):
            self.map_only(False)                             # (sin barra de tareas no habría cómo volver)
            return
        self._map_min = True
        mw.hdg_edit.hide()
        mw.hide()
        if not box_up:
            self._map_only = False
            if not self.win.isMinimized():
                self.win.showMinimized()

    def map_restore(self):
        """«Show the map»: vuelve el mapa minimizado."""
        self._map_min = False
        if self.st.cfg.get("compact") and not self.win.isVisible():
            return                                       # (compacto recogido: sale con la caja, al pasar)
        self.map_show(True)
        self.arrange_map()

    def taskbar_window(self):
        """La ventana del widget que tiene el botón en la barra de tareas (None si no hay botón)."""
        if not self.st.cfg.get("alt_tab", True):
            return None
        st = getattr(self, "strip", None)
        if self.st.cfg.get("compact") and st is not None:
            return st
        return self.win

    def taskbar_activation(self, w, active):
        """Clic en el botón del widget en la barra de tareas mientras se usaba OTRA ventana del widget (el
        mapa, una sección suelta…): Windows solo activaría la caja; como con cualquier programa, se minimiza.
        Se reconoce porque el clic que le quitó el foco a esa ventana fue en la barra de tareas, en el mismo
        sitio, hace un momento, con el widget a la vista. (Si la caja ya era la activa, lo hace Windows.)"""
        on_tb = getattr(self, "_on_taskbar", cursor_on_taskbar)
        if not active:
            tw = self.taskbar_window()
            if tw is not None and tw.isVisible() and not tw.isMinimized() and on_tb():
                self._tb_click = (time.time(), QCursor.pos())
            return
        tc = getattr(self, "_tb_click", None)
        self._tb_click = None
        if tc is None or w is not self.taskbar_window() or w.isMinimized():
            return
        t, pos = tc
        if time.time() - t > 1.5 or (QCursor.pos() - pos).manhattanLength() > 12 or not on_tb():
            return
        QTimer.singleShot(0, self.minimize)

    def on_box_state(self):
        """La caja se minimiza (clic en la barra de tareas, Win+↓): el mapa y las secciones sueltas se van con
        ella, salvo en «solo el mapa». Vuelve de minimizada: vuelve TODO lo que estaba minimizado (secciones
        sueltas y mapa). Otros cambios de estado de la caja no tocan nada."""
        was_min = getattr(self, "_box_was_min", False)
        self._box_was_min = self.win.isMinimized()
        if self.win.isMinimized() and not was_min:
            self._tb_click = None
            if not getattr(self, "_map_only", False) and not self.st.cfg.get("compact") \
                    and not getattr(self, "_booting", False):
                if self.map_win is not None:
                    self.map_win.leave_full()
                for fw in self.floats.values():
                    fw.hide()
                self.map_show(False)
            return
        if not was_min:
            return
        if not self.win.isMinimized() and not self.st.cfg.get("compact"):
            self._map_only = False
            self._map_min = False
            if self.map_win is not None:
                self.map_win.leave_full()                # (a pantalla completa taparía la caja)
            for k, fw in self.floats.items():
                if self.enabled(k):
                    show_up(fw)
            self.map_show(True)

    def _app_state(self, state):
        """Alt+Tab hacia otra ventana: también se oculta (si está en la barra de tareas para volver)."""
        if state == Qt.ApplicationActive or os.name != "nt":
            return
        c = self.st.cfg
        if not (c.get("alt_tab_hide", True) and c.get("alt_tab", True)) or self._drag is not None:
            return
        try:
            import ctypes
            u = ctypes.windll.user32
            alt = bool(u.GetAsyncKeyState(0x12) & 0x8000)
            buf = ctypes.create_unicode_buffer(128)
            u.GetClassNameW(u.GetForegroundWindow(), buf, 128)
            switcher = buf.value in ("MultitaskingViewFrame", "TaskSwitcherWnd", "TaskSwitcherOverlayWnd")
        except Exception:                                      # noqa: BLE001
            alt = switcher = False
        if alt or switcher:
            self.minimize()

    # --------------------------------------------- disposición y tamaños
    def horizontal(self):
        return self.st.cfg.get("layout", "vertical") == "horizontal"

    def place_default(self, w, animate=False):
        """Vertical: pegada a la derecha de arriba abajo. Horizontal: abajo, de lado a lado."""
        if not self.horizontal():
            return self.place_right(w, animate=animate)
        a = self.work_area(w)
        hh = max(280, min(460, round(a.height() * 0.34)))
        self.animate_geometry(w, QRect(a.left(), a.bottom() - hh + 1, a.width(), hh), animate)
        self.remember_geometry()

    def set_layout(self, layout):
        c = self.st.cfg
        self.map_leave_full()                        # (recolocar todo: el mapa deja la pantalla completa)
        old = c.get("layout", "vertical")
        if layout == old:
            return
        if c.get("quad"):                            # cambiar de disposición: primero, todo a la caja
            self.toggle_quad()
        c.setdefault("qt_geoms", {})[old] = c.get("qt_geom")
        c["layout"] = layout
        prev = (c.get("qt_geoms") or {}).get(layout)
        if prev:
            self.animate_geometry(self.win, QRect(*prev), True)
        else:
            self.place_default(self.win, animate=True)
        self.save()
        self._styled = False
        QTimer.singleShot(260, lambda: (self.win.dock.relayout(), self.rescale()))

    def reset_sizes(self):
        c = self.st.cfg
        self.map_leave_full()                        # (recolocar todo: el mapa deja la pantalla completa)
        if c.get("quad"):                            # en los 4 cuartos cada ventana ya tiene su sitio
            return
        c.pop("qt_geom", None)
        c.pop("qt_geoms", None)
        c.pop("qt_sizes_v", None)                    # las secciones vuelven a ser todas iguales
        c.pop("qt_sizes_h", None)
        for k in ("map_free", "map_side", "map_along"):  # y el mapa: pegado a la caja, con su tamaño de serie
            c.pop(self.map_key(k), None)
        c.pop("map_size_compact" if c.get("compact") else "map_size_normal", None)
        QTimer.singleShot(450, self.arrange_map)
        self.place_default(self.win, animate=True)
        self.win.dock.relayout(animate=True)
        if not self.horizontal():                    # y la caja, en proporción a cuántas hay
            QTimer.singleShot(300, self.fit_box_pleasant)
        a = self.work_area(self.win)
        for i, (kind, fw) in enumerate(self.floats.items()):
            r = QRect(a.left() + 40 + i * 30, a.top() + 60 + i * 30, 560, 320)
            self.animate_geometry(fw, r, True)
        self.save()

    def quad_rects(self, n, a):
        """Reparto de la pantalla para n secciones: 4 → cuartos, 3 → tres cuartos, 2 → mitades."""
        mx, my = a.left() + a.width() // 2, a.top() + a.height() // 2
        wl, wr_, ht, hb = mx - a.left(), a.right() + 1 - mx, my - a.top(), a.bottom() + 1 - my
        if n <= 1:
            return [QRect(mx, a.top(), wr_, a.height())]
        if n == 2:
            return [QRect(a.left(), a.top(), wl, a.height()), QRect(mx, a.top(), wr_, a.height())]
        return [QRect(a.left(), a.top(), wl, ht), QRect(mx, a.top(), wr_, ht),
                QRect(a.left(), my, wl, hb), QRect(mx, my, wr_, hb)][:n]

    def _box_to(self, rect):
        """Lleva la caja a «rect» en vertical, de una vez (sin animación ni reajustes intermedios)."""
        c = self.st.cfg
        if c.get("layout", "vertical") != "vertical":
            c.setdefault("qt_geoms", {})[c.get("layout", "vertical")] = c.get("qt_geom")
            c["layout"] = "vertical"
        self._styled = False
        old = getattr(self.win, "_geo_anim", None)
        if old is not None:
            old.stop()
        self.win.setGeometry(rect)
        self.win.dock.relayout()
        self.rescale()
        self.remember_geometry()

    def toggle_quad(self):
        """Icono de los 4 cuadros: cada sección en un cuarto de la pantalla (la caja, con el encabezado,
        ocupa el de arriba a la derecha con una sección dentro). Otra vez: todo a la caja, a la derecha.
        Se hace de un solo paso, sin animaciones: así no parpadea."""
        self.map_leave_full()                        # (recolocar todo: el mapa deja la pantalla completa)
        c = self.st.cfg
        if c.get("compact"):
            c["compact"] = False                     # del compacto directo a los 4 cuartos (sin pasar por la caja)
            self.exit_compact(to_quad=True)
            return
        if not c.get("quad"):
            c["quad"] = True
            return self.quad_arrange()
        a = self.work_area(self.win)
        self._booting = True                                 # (la caja no se reajusta sola en cada paso)
        self.win.setUpdatesEnabled(False)
        try:
            c["quad"] = False
            c.pop(self.win.dock._size_key(), None)           # todas del mismo alto
            for kind in list(self.floats):
                if self.enabled(kind):
                    self._dock(kind, animate=False)
            self._box_to(self.zone_rect("right", a))
        finally:
            self._booting = False
            self.win.setUpdatesEnabled(True)
        self._quad_done()

    def quad_arrange(self):
        """Reparte las secciones activas en los cuartos de la pantalla (también al encender o apagar una)."""
        a = self.work_area(self.win)
        mrect = None
        if self.st.cfg.get("map_on") and self.map_win is not None:   # el mapa: su columna a la izquierda
            W0 = self.quad_map_width(a)
            if W0:
                mrect = QRect(a.left(), a.top(), W0, a.height())
                a = QRect(a.left() + W0, a.top(), a.width() - W0, a.height())
        self._booting = True
        self.win.setUpdatesEnabled(False)
        try:
            if mrect is not None:
                self.map_win._placed_size = mrect.size()
                self.map_win.setGeometry(mrect)
            kinds = self.shown_order()
            rects = self.quad_rects(len(kinds), a)
            keep = kinds[min(1, len(kinds) - 1)]             # la que se queda en la caja (arriba a la derecha)
            if not self.is_docked(keep):
                self._dock(keep, animate=False)
            for kind, r in zip(kinds, rects):
                if kind == keep:
                    continue
                if self.is_docked(kind):
                    fw = self._make_float(kind, r)           # nace ya en su cuarto
                else:
                    fw = self.floats[kind]
                    old = getattr(fw, "_geo_anim", None)
                    if old is not None:
                        old.stop()
                    fw.setGeometry(r)
                    if not fw.isVisible():
                        fw.show()
                fw._quad_prev = None
                self.remember_float(kind)
            self._box_to(rects[kinds.index(keep)])
            if not self.win.isVisible():                     # (venía del compacto: ya en su sitio)
                self.win.show()
        finally:
            self._booting = False
            self.win.setUpdatesEnabled(True)
        self._quad_done()

    def _quad_done(self):
        for sec in self.sections():                          # todo en su sitio ya (sin esperar al reloj)
            sec.tick_clock()
        self.align_sections()
        self.win.header.paint_quad()
        self.win.header.paint_sections()
        self.win.update()
        self.save()

    def dock_all(self):
        for kind in list(self.floats):
            if self.enabled(kind):
                self._dock(kind)

    # ---------------------------------------------------- modo compacto
    def set_compact(self, on):
        """Modo compacto sí / no. Se puede pedir las veces que sea (botón, menú, doble clic en la tira):
        siempre deja las ventanas como corresponde a ese modo, aunque ya estuviera en él."""
        on = bool(on)
        self.st.cfg["compact"] = on
        self.save()
        self._mode_t = time.time()
        if on:
            self.enter_compact()
        else:
            self.exit_compact()

    def compact_folded(self):
        """Compacto con la caja recogida (solo se ve la tira)."""
        return bool(self.st.cfg.get("compact") and getattr(self, "strip", None) is not None
                    and not self.win.isVisible())

    def set_compact_layout(self, val):
        self.st.cfg["compact_layout"] = val
        self.save()
        if getattr(self, "strip", None) is not None:
            self.strip.build()

    def _retire_strips(self, keep=None):
        """Quita cualquier tira que no sea la actual (de un cambio de modo anterior)."""
        for w in QApplication.topLevelWidgets():
            if isinstance(w, Strip) and w is not keep and not getattr(w, "_retired", False):
                w._retired = True
                w.retire()

    def enter_compact(self):
        st = getattr(self, "strip", None)
        if st is None:
            st = self.strip = Strip(self)
        self._retire_strips(keep=st)
        self._placing = False
        c = self.st.cfg                              # la caja conserva su sitio y tamaño: al desplegarla desde
        if not c.get("quad") and self.win.isVisible() and not self.win.isMinimized():   # la tira se abre
            g = self.win.geometry()                                                       # justo donde estaba
            c["qt_compact_geom"] = [g.x(), g.y(), g.width(), g.height()]
            self.save()
        self._map_only = False                       # (lo de «solo el mapa» del modo normal no sigue aquí)
        st._armed = False                            # aunque salga bajo el ratón, no se despliega hasta entrar
        st._born = time.time()
        st.build()                                   # primero la tira, ya pintada…
        if self.st.data:
            st.render(self.st.data)
        show_up(st)
        st.raise_()
        st.repaint()
        if not st.timer.isActive():
            st.timer.start()
        if not st._top_t.isActive():
            st._top_t.start()
        self.win.hide()                              # …y luego se van las ventanas: nunca queda la pantalla vacía
        self.map_show(False)
        if c.get("quad"):                            # 4 cuartos: también se ocultan las 3 ventanas sueltas
            for fw in self.floats.values():
                fw.hide()

    def exit_compact(self, to_quad=False):
        """Del modo compacto al normal en un solo paso: la caja se coloca en su sitio final ANTES de
        mostrarse y se pinta; la tira se quita al final (sin hueco, sin deslizarse, sin reajustes después).
        Con «to_quad», directo a los 4 cuartos. Si ya estaba en modo normal, solo se asegura de que todo
        se vea (nada minimizado ni oculto, ninguna tira olvidada)."""
        st = getattr(self, "strip", None)
        self.strip = None                            # (ya no cuenta como compacto; se quita de la vista al final)
        self._placing = False
        if st is not None:
            st.timer.stop()                          # sus temporizadores ya no despliegan ni recogen nada
            st._top_t.stop()
        c = self.st.cfg
        if to_quad:
            c["quad"] = True
            self.quad_arrange()
        elif st is not None:                         # (venía del compacto: la caja, a su sitio)
            scr = QGuiApplication.screenAt(st.frameGeometry().center())
            g = c.get("qt_geom")
            if scr is None and g:
                scr = QGuiApplication.screenAt(QPoint(g[0] + g[2] // 2, g[1] + g[3] // 2))
            a = (scr or QGuiApplication.primaryScreen()).availableGeometry()
            self._booting = True
            try:
                if c.get("quad"):                    # salía de 4 cuartos → modo normal: caja única con todo
                    c["quad"] = False
                    c.pop(self.win.dock._size_key(), None)
                    for kind in list(self.floats):
                        if self.enabled(kind):
                            self._dock(kind, animate=False)
                if self.win.isMinimized():
                    self.win.setWindowState(self.win.windowState() & ~Qt.WindowMinimized)
                self._box_to(self.zone_rect("right", a))   # pegada a la derecha (como el doble clic)
            finally:
                self._booting = False
            self._quad_done()
        for k, fw in self.floats.items():
            if self.enabled(k):
                show_up(fw)
        show_up(self.win)
        self.win.raise_()
        self.map_show(True)
        self.win.repaint()                           # pintada ya, antes de quitar la tira
        self._retire_strips()
        self.save()

    def _mode_guard(self):
        """Red de seguridad (cada segundo): lo que se ve, siempre de acuerdo con el modo elegido."""
        if getattr(self, "_drag", None) is not None or getattr(self, "_booting", False):
            return
        self._topmost_guard()
        self._mode_guard_()

    def _topmost_guard(self):
        """(Windows) «Always on top» de verdad en cada ventana visible: si algo (otra app, el propio Qt al
        traerla delante) se lo quitó o se lo puso, se corrige. Solo actúa si no coincide (no molesta)."""
        if sys.platform != "win32":
            return
        top = bool(self.st.cfg.get("topmost", True))
        st = getattr(self, "strip", None)
        for w in self.all_windows():
            if w is None or not w.isVisible() or w.isMinimized():
                continue
            want = True if w is st else top                  # (la tira compacta, siempre delante)
            now = win_is_topmost(w)
            if now is not None and now != want:
                apply_topmost(w, want)

    def _mode_guard_(self):
        if self.st.cfg.get("compact"):
            st = getattr(self, "strip", None)
            if st is None or not (st.isVisible() or st.isMinimized()):
                self.enter_compact()
            return
        if getattr(self, "strip", None) is not None:
            self.exit_compact()
            return
        for w in QApplication.topLevelWidgets():     # una tira que sobrevivió a la salida del compacto
            if isinstance(w, Strip) and w.isVisible():
                self._retire_strips()
                break
        if not self.win.isVisible() and not getattr(self, "_map_only", False):   # modo normal: la caja
            self.exit_compact()                                                   #  siempre está

    @staticmethod
    def _reachable(w, full=False):
        """¿Se ve al menos un trozo útil de la ventana en algún monitor? «full»: cuenta la pantalla entera,
        barra de tareas incluida (la tira compacta puede ir encima de ella a propósito)."""
        r = w.frameGeometry()
        for sc in QGuiApplication.screens():
            i = (sc.geometry() if full else sc.availableGeometry()).intersected(r)
            if i.width() >= 60 and i.height() >= 30:
                return True
        return False

    def _screen_guard(self):
        """Monitor desconectado, portátil desacoplado o resolución cambiada: lo que se quedó fuera de las
        pantallas (invisible, aunque «abierto») vuelve a la principal, en su sitio de siempre."""
        if (getattr(self, "_drag", None) is not None or getattr(self, "_booting", False)
                or left_button_down()):
            return
        a = QGuiApplication.primaryScreen().availableGeometry()
        moved = False
        w = self.win
        if w.isVisible() and not w.isMinimized() and not self._reachable(w):
            if self.st.cfg.get("quad") and not self.st.cfg.get("compact"):
                self.quad_arrange()
            else:
                self._box_to(self.zone_rect("right", a))
            moved = True
        st = getattr(self, "strip", None)
        if st is not None and st.isVisible() and not st.isMinimized() and not self._reachable(st, full=True):
            st.move(a.right() - st.width() - 8, a.top() + 8)
            moved = True
        n = 0
        for fw in self.floats.values():
            if fw.isVisible() and not fw.isMinimized() and not self._reachable(fw):
                fw.resize(min(fw.width(), a.width() // 2), min(fw.height(), a.height() // 2))
                fw.move(a.left() + 40 + 30 * n, a.top() + 40 + 30 * n)
                n += 1
                moved = True
        pass  # (from ui_dialogs import Dialog: ya incluido)
        for d in list(getattr(Dialog, "_open", {}).values()):
            try:
                if d.isVisible() and not self._reachable(d):
                    d.move(a.center() - QPoint(d.width() // 2, d.height() // 2))
            except RuntimeError:
                pass
        mw = getattr(self, "map_win", None)
        if mw is not None and mw.isVisible() and (moved or not self._reachable(mw)):
            if self.win.isVisible():
                self.arrange_map()
            if not self._reachable(mw):
                mw.move(a.left() + 20, a.top() + 20)
        if moved:
            self.save()


class MapFollow(QObject):
    """El mapa sigue a la caja: cuando la caja se mueve o cambia de tamaño, el mapa se recoloca a su lado."""

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.t = QTimer(singleShot=True, interval=40, timeout=self._go)

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Move, QEvent.Resize, QEvent.Show):
            self.t.start()
        return False

    def _go(self):
        if not self.app.st.cfg.get("quad"):
            self.app.arrange_map()

# ====================================================================== ui_app_data.py ===
import traceback


class AppData:
    """Parte de App — Datos: descargar, caché, sin conexión, GPS y elegir el punto en el mapa."""

    # -------------------------------------------------------------- datos
    def tide_choice(self, lat, lon, raw=None):
        """(constantes con las que se predice —las de la estación llevadas al punto— o None = modelo, info).
        En automático, la estación de MAR ABIERTO más cercana (no la de una bahía o un estuario)."""
        c = self.st.cfg
        raw = self.raw if raw is None else raw
        ports = c.get("tide_ports") or []
        mode = c.get("tide_port_mode", "auto")
        xfer = bool(c.get("tide_xfer", True))
        key = (round(lat, 3), round(lon, 3), mode, xfer, id(raw), (raw or {}).get("tide_refs_t"),
               tuple((p.get("name"), p.get("lat"), p.get("lon"), len(p.get("const") or {})) for p in ports))
        cache = getattr(self, "_tide_choice", None)
        if cache is not None and cache[0] == key:
            return cache[1]
        try:
            res = tide_reference(ports, mode, lat, lon, raw, xfer, PORT_RADIUS_KM)
        except Exception:                                  # noqa: BLE001  (nunca deja sin marea)
            traceback.print_exc()
            res = (nearest_port(ports, lat, lon, PORT_RADIUS_KM) if mode == "auto" else None), {}
        self._tide_choice = (key, res)
        return res

    def tide_port(self, lat, lon):
        """La estación de referencia (el puerto tal cual, para nombres y distancias) o None."""
        _H, info = self.tide_choice(lat, lon)
        name = info.get("from") if info else None
        return next((p for p in self.st.cfg.get("tide_ports") or [] if p.get("name") == name), None)

    def tide_ref_list(self, lat, lon):
        """Estaciones con constantes alrededor del punto: el modelo se pide también junto a ellas."""
        out = []
        for p in self.st.cfg.get("tide_ports") or []:
            try:
                if p.get("const") and km(lat, lon, p["lat"], p["lon"]) <= TIDE_REF_KM:
                    out.append({"name": p["name"], "lat": float(p["lat"]), "lon": float(p["lon"])})
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def _build(self, raw, metar):
        c = self.st.cfg
        H, tinfo = self.tide_choice(c["lat"], c["lon"], raw)
        d = build(raw, c.get("tide_dz", 0.0), c.get("tide_dt", 0.0), c.get("tide_scale", 1.0), metar, H)
        d["tide_xfer"] = tinfo
        d = apply_wind_height(d, int(c.get("wind_z", 10)))
        return dtn_overlay(d, self.dtn_forecast(), c.get("dtn_src", "dtn"), bool(c.get("dtn_compare")),
                           int(c.get("wind_z", 10)))

    def show_cached(self):
        raw, metar = load_cache(self.st.cfg["lat"], self.st.cfg["lon"], max_km=60)   # (sin señal: lo más cercano)
        if not raw:
            return
        try:
            d = self._build(raw, metar)
        except Exception:                                  # noqa: BLE001
            return
        self.raw = raw
        self.render(d)
        age = (time.time() - raw['t']) / 60
        self.note(f"Showing saved data ({age:.0f} min old) · updating…" if age < 120 else
                  f"Showing saved data ({age / 60:.0f} h old) · updating…", keep=True)

    def download_due(self):
        """¿Toca descargar el pronóstico? (según «Download new forecast every», como poco cada 10 min)"""
        raw = self.raw
        if raw is None:
            return True
        age = time.time() - raw["t"]
        # (age < −5 min: descargado con el reloj del PC adelantado y luego corregido —sincronización con el
        #  GPS del barco—; sin esto no volvería a descargar hasta que el reloj alcanzara esa hora)
        if self.part_failed() and time.time() >= getattr(self, "_pf_next", 0):
            return True                                  # (una fuente falló: se reintenta antes, a su turno)
        return age >= max(FULL_EVERY_MIN, self.interval()) * 60 - 30 or age < -300

    # Si falla una sola fuente (viento u oleaje/marea) y las demás llegan, se reintenta cada vez más espaciado
    # —1, 2, 5, 10 y luego cada 15 min— en vez de esperar a la próxima descarga (30 min, o hasta 3 h). Sin
    # conexión sigue _retry_t (cada 2 min). Copernicus tiene su propio reintento (1 h).
    PART_RETRY_S = (60, 120, 300, 600, 900)

    def part_failed(self, raw=None):
        raw = self.raw if raw is None else raw
        if not raw:
            return []
        bad = set(raw.get("errs") or {}) | {k for k, v in (raw.get("kept") or {}).items() if v}
        return sorted(bad & {"marine", "wind"})

    def _note_part_fail(self, r, prev):
        """Tras una descarga: cuenta los reintentos de la fuente que falla (vuelve a 0 si todo llegó)."""
        if not self.part_failed(r):
            self._pf_n, self._pf_next = 0, 0.0
            return
        same = bool(prev) and km(prev["pos"][0], prev["pos"][1], r["pos"][0], r["pos"][1]) < REFETCH_KM
        n = min((getattr(self, "_pf_n", 0) if same and self.part_failed(prev) else 0) + 1, len(self.PART_RETRY_S))
        self._pf_n, self._pf_next = n, time.time() + self.PART_RETRY_S[n - 1]

    def auto_refresh(self):
        """Cada minuto: descarga solo si toca (también tras suspender el PC). Sin conexión ya reintenta
        _retry_t; «ahora» se recalcula cada minuto en _tick con lo descargado."""
        if not self.offline and (self.raw is None or self.download_due()):
            self.refresh()

    def refresh(self, force=False):
        c = self.st.cfg
        if "lat" not in c:
            return
        if self.loading:
            if time.time() - getattr(self, "_load_t", 0) < LOAD_HANG_S:
                if force:
                    self._pending_force = True               # (se hace al terminar la que está en curso)
                    self.note(f"Already downloading ({time.time() - self._load_t:.0f} s) · "
                              "the new request follows right after")
                return
            dlog("download hung for 5 min: starting a new one")   # (la colgada se ignora si acaba)
        lat, lon = c["lat"], c["lon"]
        raw = self.raw
        refs_want = self.tide_ref_list(lat, lon)
        full = (force or raw is None or self.download_due()
                or sorted(s["name"] for s in refs_want) != (raw.get("tide_refs_req") or [])   # estaciones nuevas
                or raw.get("days", 4) < CHART_DAYS + 1                   # datos guardados de menos días
                or raw.get("wave_req") != c.get("wave_model", WAVE_MODEL_DEFAULT)   # (otro modelo de olas, o
                                                                         #  guardados por una versión anterior)
                or km(raw["pos"][0], raw["pos"][1], lat, lon) >= REFETCH_KM)
        self.loading = True
        self._load_t = time.time()
        self._gen = gen = getattr(self, "_gen", 0) + 1
        if full:
            self.note("Updating model data…", keep=True)
        old_metar = (self.st.data or {}).get("metar")

        def work():
            try:
                step = lambda s: self.bus.note.emit(f"Updating model data… {s}", COL["dim"])
                r = fetch_raw(lat, lon, prev=raw, force=force, wave_model=c.get("wave_model", WAVE_MODEL_DEFAULT),
                              progress=step, tide_refs=refs_want, cm_later=True) if full else raw
            except Exception as e:                         # noqa: BLE001
                if not isinstance(e, (OSError, ValueError)):   # (no es la red: un fallo del programa)
                    traceback.print_exc()
                self.bus.error.emit(f"{gen}\t{e}")
                return
            metar = old_metar
            if full:                                       # (METAR: con cada descarga, no cada minuto)
                try:
                    metar = fetch_metar(lat, lon)
                except Exception:                          # noqa: BLE001
                    pass
            try:
                d = self._build(r, metar)
            except Exception as e:                         # noqa: BLE001  (los datos llegaron: no es «sin
                traceback.print_exc()                      #  conexión», es un fallo al prepararlos)
                self.bus.error.emit(f"{gen}\t!{type(e).__name__}: {e}")
                return
            d["_gen"] = gen
            self.bus.data.emit(d, r if full else None)
            if full and r.get("cm_pending"):               # Copernicus, aparte: lo demás ya está en pantalla
                try:
                    part = fetch_cm_part(r, raw)
                except Exception:                          # noqa: BLE001
                    traceback.print_exc()
                    part = {"pos": r["pos"], "cm": None, "cm_note": "Copernicus unavailable", "fetched": None,
                            "kept": None}
                    if r.get("cm"):                        # (se sigue con las que se estaban mostrando)
                        part.update(cm=r["cm"], fetched=r["cm"].get("fetched"), kept=r["cm"].get("fetched"))
                self.bus.cm.emit(part)
        threading.Thread(target=work, daemon=True).start()

    def _on_cm(self, part):
        """Llegaron (o no) las corrientes de Copernicus de la última descarga: se ponen en los datos y se
        recalcula. Si justo hay otra descarga en curso, se aplican cuando termine."""
        if self.loading:
            self._cm_late = part
            return
        self._cm_late = None
        if not apply_cm_part(self.raw, part):
            return                                         # (ya es otro sitio)
        threading.Thread(target=save_cache, args=(self.raw, (self.st.data or {}).get("metar")), daemon=True).start()
        self.refresh()                                     # (sin descargar: solo recalcula y pinta)

    RETRY_S = 120                                   # sin señal: se vuelve a probar cada 2 min

    def _on_error(self, msg):
        """Falló la descarga (sin señal): se siguen mostrando los datos guardados, se avisa de su
        antigüedad y se reintenta solo cada poco; en cuanto vuelva la conexión, todo se pone al día."""
        g, _, txt = str(msg).partition("\t")
        if g.isdigit():
            if int(g) != getattr(self, "_gen", 0):
                return                                   # (una descarga antigua que se dio por colgada)
            msg = txt
        self.loading = False
        if str(msg).startswith("!"):                     # fallo del programa, no de la red
            self.note(f"⚠ Error preparing the data ({str(msg)[1:80]}) · details in the log file · "
                      f"showing the last good data", COL["err"], keep=True)
            self._retry_t.start(self.RETRY_S * 1000)
            return
        self.offline = True
        self.offline_msg = str(msg)
        self.note(f"⚠ No connection — retrying every {self.RETRY_S // 60} min · keeping saved data", COL["err"],
                  keep=True)
        self.update_offline_line()
        self._retry_t.start(self.RETRY_S * 1000)

    def update_offline_line(self):
        """3.ª línea del encabezado: sin señal, de cuándo son los datos (y a qué distancia, si el barco se movió)."""
        d = self.st.data
        hd = self.win.header
        if not d:
            return
        g = d.get("grid") or {}
        normal = (f"{g['n']} model cell{'s' if g['n'] > 1 else ''} · nearest {g['near']:.1f} km"
                  if g.get("n") else "No sea cells nearby: move the point out to sea")
        if not self.offline:
            hd.grid.setText(normal)
            hd.grid.setStyleSheet(f"color: {COL['dim']};")
            return
        age = max(0, time.time() - d.get("data_t", d["now"]))
        h_, m_ = int(age // 3600), int(age % 3600 // 60)
        old = f"{h_ // 24} d {h_ % 24} h" if h_ >= 24 else (f"{h_} h {m_:02d} m" if h_ else f"{m_} min")
        txt = f"⚠ OFFLINE · data from {local(d.get('data_t', d['now']), d['off'])} ({old} old)"
        c = self.st.cfg
        pos = d.get("pos")
        if pos and "lat" in c:
            dist = km(pos[0], pos[1], c["lat"], c["lon"])
            if dist >= GPS_MOVE_KM:
                txt += f" · for a point {dist:.0f} km away"
        col = COL["dim"] if age < 6 * 3600 else COL["cur"] if age < 24 * 3600 else COL["err"]
        hd.grid.setText(txt)
        hd.grid.setStyleSheet(f"color: {col};")

    def _on_data(self, d, r):
        if d.get("_gen", getattr(self, "_gen", 0)) != getattr(self, "_gen", 0):
            return                                       # (una descarga antigua que se dio por colgada)
        self.loading = False
        if r is not None:                                # descarga completa: hay conexión
            self.offline = False
            self._retry_t.stop()
        pos = d.get("pos")
        c = self.st.cfg
        if pos and "lat" in c and km(pos[0], pos[1], c["lat"], c["lon"]) > REFETCH_KM:
            self.refresh(force=True)
            return
        if r is not None:
            if r is not self.raw:                        # (descarga nueva, no un recálculo)
                self._note_part_fail(r, self.raw)
            self.raw = r
            threading.Thread(target=save_cache, args=(r, d.get("metar")), daemon=True).start()
        self.render(d)
        self._upd_info = (d["now"], d["has_marine"])
        self.show_updated()
        late = getattr(self, "_cm_late", None)
        if late is not None and not (r is not None and r.get("cm_pending")):   # (Copernicus llegó durante
            QTimer.singleShot(0, lambda: self._on_cm(late))                    #  esta descarga)
        if getattr(self, "_pending_force", False):
            self._pending_force = False
            QTimer.singleShot(0, lambda: self.refresh(force=True))

    PART_NAMES = {"marine": "waves & tide", "wind": "wind", "cm": "Copernicus currents"}

    def show_updated(self):
        """«Updated 14:12 · 34 min ago» en la barra de abajo: la hora de la DESCARGA del pronóstico (no la
        del último recálculo), en la hora que se muestra (local o UTC). Ámbar si va con retraso o si una
        fuente no contestó y se mantienen sus datos anteriores; rojo si es muy viejo o falta algo."""
        info = getattr(self, "_upd_info", None)
        d = self.st.data
        if not info or not d:
            return
        _t, marine = info
        t = d.get("data_t", _t)
        off = d["off"]
        utc = self.st.cfg.get("tz") == "utc"
        age = max(0.0, time.time() - t)
        txt = f"Updated {local(t, off)}{' UTC' if utc else ''}"
        if age >= 90:
            txt += f" · {span_text(age)} ago"
        col = COL["dim"]
        if age > 6 * 3600:
            col = COL["err"]
        elif age > 2 * max(FULL_EVERY_MIN, self.interval()) * 60 + 600:
            col = COL["cur"]
        tips = []
        kept = {k: v for k, v in (d.get("kept") or {}).items() if v}
        if kept:
            txt += " · ⚠ " + ", ".join(f"{self.PART_NAMES.get(k, k)} from {local(v, off)}" for k, v in kept.items())
            col = COL["cur"] if col == COL["dim"] else col
        errs = d.get("errs") or {}
        if errs:
            txt += " · ⚠ no " + ", ".join(self.PART_NAMES.get(k, k) for k in errs)
            col = COL["err"]
        if self.part_failed() and getattr(self, "_pf_next", 0) > time.time():
            txt += f" · retry {local(self._pf_next, off)}"
        for k, e in errs.items():
            tips.append(f"{self.PART_NAMES.get(k, k)}: {e}")
        for k, v in kept.items():
            tips.append(f"{self.PART_NAMES.get(k, k)}: the server didn't answer — showing data downloaded at "
                        f"{local(v, off)}")
        if not marine and "marine" not in errs:
            txt += "   ⚠ No marine data here: choose a point at sea."
            col = COL["err"]
        self.note(txt, col, keep=True)
        self.win.status.setToolTip("<br>".join(html.escape(x) for x in tips) if tips else "")

    def render(self, d):
        d.setdefault("off_local", d["off"])              # «Times in UTC»: todas las horas en UTC
        d["off"] = 0 if self.st.cfg.get("tz") == "utc" else d["off_local"]
        sync_now_values(d)                               # valores principales = los del mapa y el cursor
        self.st.data = d
        self.st.rev += 1
        c = self.st.cfg
        hd = self.win.header
        lat, lon = d.get("pos") or (c["lat"], c["lon"])
        hd.name.setText(c.get("name") or "Selected point")
        sst = f" · water {d['sst']:.1f} °C" if d.get("sst") is not None else ""
        hd.sub.setText(f"{fpos(lat, lon)}{sst}")
        self.update_offline_line()
        for s in self.sections():
            s.render(d)
            s.tick_clock()
        QTimer.singleShot(0, self.align_sections)        # (cuando los textos ya tienen su tamaño)
        if self.strip is not None:
            self.strip.render(d)
        self.map_refresh()
        dlg = Dialog._open.get(CopernicusDialog)
        try:
            if dlg is not None and dlg.isVisible():
                dlg.show_status()
        except RuntimeError:
            pass

    def _tick(self):
        for s in self.sections():
            s.tick_clock()
        if self.st.cfg.get("gps_on"):
            self.win.header.paint_gps()
        if self.offline:                                 # la antigüedad de los datos avanza
            self.update_offline_line()
        m = int(time.time() // 60)                       # cambia el minuto del reloj del PC: «ahora» avanza y
        if m != getattr(self, "_min_shown", None):       # todo se renueva A LA VEZ (caja, tira y mapa)
            self._min_shown = m
            if self.st.cfg.get("theme") == "auto":       # paleta automática: sale o se pone el sol
                self.retheme()
            if self.win.status.text().startswith("Updated"):
                self.show_updated()                      # («… 35 min ago» avanza)
            done = False
            if self.st.data and self.raw is not None and not self.loading:
                try:
                    self.render(self._build(self.raw, self.st.data.get("metar")))
                    done = True
                except Exception:                          # noqa: BLE001
                    pass
            if not done:
                self.map_refresh()                       # (al menos la hora del mapa)

    def _pulse(self):
        self.st.pulse = (self.st.pulse + 0.035) % 1.0
        for s in self.sections():
            if self.st.vw(s.kind).day == 0 or self.st.vw(s.kind).zoom:
                s.chart.update()
        mw = getattr(self, "map_win", None)
        if mw is not None and mw.isVisible():
            mw.anim_tick()                                 # la onda «en vivo» del barco

    # ------------------------------------------------------ ubicación
    def _open_server(self):
        """Cierra otra copia del widget (si la hay) y abre el servidor local. Puede tardar unos segundos si
        la otra copia tarda en soltar el puerto: por eso al arrancar va en otro hilo. No toca la interfaz."""
        srv = None
        ports = list(dict.fromkeys((47615, self.st.cfg.get("port", 47615))))
        for p in ports:
            core._ask_old_widget_to_quit(p)
        for port in ports + [0]:
            for _ in range(8 if port else 1):
                try:
                    srv = core._PickerServer(("127.0.0.1", port), core._PickerHandler)
                    break
                except OSError:
                    time.sleep(0.25)
            if srv is not None:
                break
        return srv

    def _start_server(self, background=False):
        if self.server is not None:
            return
        if getattr(self, "_srv_thread", None) is not None and self._srv_thread.is_alive():
            if not background:                             # (hace falta ya: se espera a que termine de abrir)
                self._srv_thread.join(8.0)
                self._adopt_server(getattr(self, "_srv_ready", None))
            return
        if background:
            def work():
                self._srv_ready = self._open_server()
                self.bus.server.emit(self._srv_ready)
            self._srv_thread = threading.Thread(target=work, daemon=True)
            self._srv_thread.start()
            return
        self._adopt_server(self._open_server())

    def _adopt_server(self, srv):
        if srv is None or srv is self.server:
            return
        if self.server is not None or getattr(self, "_closing", False):   # (ya hay uno, o se está cerrando)
            try:
                srv.server_close()
            except Exception:                              # noqa: BLE001
                pass
            return
        srv.on_select = lambda d: self.bus.loc.emit(d)
        srv.on_quit = lambda: self.bus.quit.emit()
        self.server = srv
        self._update_page()
        if self.st.cfg.get("port") != srv.server_address[1]:
            self.st.cfg["port"] = srv.server_address[1]
            self.save()
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    def _update_page(self):
        if self.server is None:
            return
        c = self.st.cfg
        init = {"lat": c.get("lat", 20.0), "lon": c.get("lon", -40.0), "zoom": 9 if "lat" in c else 3,
                "has": "lat" in c, "name": c.get("name", "")}
        self.server.page = PICKER_HTML.replace("__INIT__", json.dumps(init).replace("</", "<\\/"))

    def pick_location(self):
        self._start_server()
        if self.server is None:
            return
        url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        self.note(f"Map opened in your browser ({url}). Choose the point there.")

    def _on_loc(self, d):
        self.st.cfg["gps_follow"] = False
        self.st.cfg.update(d)
        self.save()
        self._update_page()
        self.raw = None
        self.refresh(force=True)

    # ------------------------------------------------------------- GPS
    def start_gps(self):
        self.stop_gps()
        try:
            self.gps_listener = NmeaSource(self.st.cfg, _GpsQueue(self.bus), inst=self.inst)
            self.gps_err = ""
        except OSError as e:
            self.gps_listener = None
            self.gps_err = f"cannot listen on UDP {self.st.cfg.get('gps_port', NMEA_PORT)}: {e.strerror or e}"

    def start_aux(self, px=None):
        """Entradas propias del anemómetro («anm») y del correntímetro/ADCP («adcp»)."""
        for p in ([px] if px else list(AUX_PORTS)):
            old = self.aux.pop(p, None)
            if old:
                old.stop()
            self.aux_err[p] = ""
            if not self.st.cfg.get(p + "_on"):
                continue
            try:
                self.aux[p] = NmeaSource(self.st.cfg, None, px=p, inst=self.inst)
            except OSError as e:
                self.aux_err[p] = f"cannot listen on UDP {self.st.cfg.get(p + '_port', AUX_PORTS[p])}: {e.strerror or e}"

    def stop_gps(self):
        lst = getattr(self, "gps_listener", None)
        if lst:
            lst.stop()
        self.gps_listener = None

    def gps_error(self):
        if getattr(self, "gps_err", ""):
            return self.gps_err
        lst = getattr(self, "gps_listener", None)
        if lst is not None and lst.err and (not self.gps or time.time() - self.gps["t"] > 10):
            return lst.err
        return ""

    TRACK_STEP_KM = 0.03            # un punto del rastro cada 30 m recorridos…
    TRACK_KEEP_S = 12 * 3600        # …de las últimas 12 h (como mucho 4000 puntos)

    def _on_gps(self, g):
        self.gps = g
        self._track_add(g)
        c = self.st.cfg
        if not c.get("gps_follow"):
            return
        c["lat"], c["lon"] = round(g["lat"], 6), round(g["lon"], 6)
        lp = getattr(self, "_last_fetch_pos", None)
        moved = km(lp[0], lp[1], g["lat"], g["lon"]) if lp else 1e9
        if moved >= REFETCH_KM and time.time() - getattr(self, "_last_fetch_t", 0) >= GPS_MIN_GAP_S:
            self._last_fetch_pos, self._last_fetch_t = (g["lat"], g["lon"]), time.time()
            self.save()
            self._update_page()
            self.refresh()

    def _track_add(self, g):
        """Rastro del barco (para el mapa): posiciones del GPS cada 30 m, solo en memoria."""
        tr = self.__dict__.setdefault("track", [])
        t = g.get("t", time.time())
        if tr and km(tr[-1][1], tr[-1][2], g["lat"], g["lon"]) < self.TRACK_STEP_KM:
            return
        tr.append((t, g["lat"], g["lon"]))
        while tr and (t - tr[0][0] > self.TRACK_KEEP_S or len(tr) > 4000):
            tr.pop(0)

    def toggle_follow(self, on=None):
        c = self.st.cfg
        if on is None:
            on = not (c.get("gps_follow") and c.get("gps_on"))
        if on and not c.get("gps_on"):
            self.gps_settings()                                # primero hay que activar la escucha NMEA
            return
        c["gps_follow"] = bool(on)
        self.save()
        if on and self.gps:
            self._last_fetch_pos = None
            self._last_fetch_t = 0
            self._on_gps(self.gps)
        self.win.header.paint_gps()
        self.note("Following the vessel (NMEA position)" if on else
                  "Not following the vessel: using the point chosen on the map")

    def gps_line(self):
        c = self.st.cfg
        if not c.get("gps_on"):
            return "", COL["dim"]
        err = self.gps_error()
        if err:
            return f"GPS ✕ {err}", COL["err"]
        if not self.gps:
            lst = getattr(self, "gps_listener", None)
            return (f"GPS … waiting for NMEA on {lst.describe() if lst else '—'}",
                    COL["cur"] if c.get("gps_follow") else COL["dim"])
        age = time.time() - self.gps["t"]
        on = bool(c.get("gps_follow"))
        follow = "following vessel" if on else "not following"
        if age < 10:                                     # sin seguir al barco: en gris
            return f"GPS ● live · {follow}", COL["ok"] if on else COL["dim"]
        return f"GPS ✕ no data for {age:.0f} s · last fix kept", COL["err"]

    def pip_install(self, pkg):
        """Instala un paquete con el mismo Python del widget (sin ventana de consola)."""
        if FROZEN:
            raise RuntimeError(f"«{pkg}» is not included in this .exe. Rebuild it after:  pip install {pkg}")
        exe = sys.executable or "python"
        if os.path.basename(exe).lower() == "pythonw.exe":
            alt = os.path.join(os.path.dirname(exe), "python.exe")
            exe = alt if os.path.exists(alt) else exe
        flags = 0x08000000 if os.name == "nt" else 0
        r = subprocess.run([exe, "-m", "pip", "install", "--user", pkg], capture_output=True, text=True,
                           creationflags=flags, timeout=300)
        if r.returncode != 0:
            raise RuntimeError(f"pip install {pkg} failed: " + (r.stderr or r.stdout)[-200:])
        import importlib
        import site
        importlib.invalidate_caches()
        try:
            sp = site.getusersitepackages()
            if sp not in sys.path:
                sys.path.append(sp)
        except Exception:                                      # noqa: BLE001
            pass

# ====================================================================== ui_app_view.py ===
class AppView:
    """Parte de App — Vista: cursor, día, zoom y desplazamiento de los gráficos (enlazados o no)."""

    # ---------------------------------------------------- cursor y días
    def set_hover(self, t, kind=None):
        if t == self.st.hover_t and (t is None or kind == self.st.hover_kind):
            return
        self.st.hover_t = t
        self.st.hover_kind = kind if t is not None else None
        if kind:
            self._last_kind = kind
        if self.st.cfg.get("cursor_panel", True):          # cuadro con los valores de todas, en ese instante
            if not hasattr(self, "cpanel"):
                self.cpanel = CursorPanel(self)
            sec = self.secs.get(kind) if (t is not None and kind) else None
            self.cpanel.update_at(t, sec)
        for s in self.sections():
            s.update_dates()
            s.chart.update()
            y0 = s.divider.mapTo(s.body, QPoint(0, 0)).y()          # tramo entre la divisoria y el gráfico
            y1 = s.chart.mapTo(s.body, QPoint(0, 0)).y()
            s.body.update(QRect(0, y0, s.body.width(), y1 - y0 + 2))
        mw = self.map_win
        if mw is not None and mw.isVisible():               # el mapa (y sus valores) siguen al cursor
            mw.refresh()

    def step_time(self, hours, smooth=True):
        """Adelante / atrás en el pronóstico (rueda o ← → en el mapa o la caja): mueve el cursor común; la
        caja y el mapa lo siguen. Fluido: el cursor se desliza hasta la nueva hora (los valores van por las
        curvas, no a saltos de hora). Sin cursor, parte de «ahora»."""
        d = self.st.data
        if not d:
            return
        now = d["now"]
        base = getattr(self, "_time_target", None)
        if base is None:
            base = self.st.hover_t if self.st.hover_t is not None else now
        ends = [r[0] for r in (d.get("wind_series") or [])] or [now + 7 * DAY_S]
        t = max(now, min(base + hours * 3600, max(ends)))
        self._time_target = t
        if not smooth:
            self._time_target = None
            return self._time_go(t)
        cur = self.st.hover_t if self.st.hover_t is not None else now
        self._time_from, self._time_t0 = cur, time.monotonic()   # (cada golpe: un deslizamiento nuevo)
        if not hasattr(self, "_time_anim"):
            self._time_anim = QTimer(self.win, interval=25, timeout=self._time_tick)
        if not self._time_anim.isActive():
            self._time_anim.start()
            self._time_tick()

    def _time_tick(self):
        d, tgt = self.st.data, getattr(self, "_time_target", None)
        if not d or tgt is None:
            self._time_anim.stop()
            return
        f = (time.monotonic() - self._time_t0) / self.TIME_GLIDE_S
        if f >= 1.0:                                        # llegó (siempre en el mismo tiempo)
            self._time_anim.stop()
            self._time_target = None
            self._time_go(tgt)
            return
        e = 1 - (1 - f) ** 3                                # (suave, más despacio al final)
        self._time_go(self._time_from + (tgt - self._time_from) * e)

    TIME_GLIDE_S = 0.22                  # lo que tarda el cursor en deslizarse a la nueva hora

    def _time_go(self, t):
        d = self.st.data
        now = d["now"]
        if abs(t - now) < 60:
            self.set_hover(None)
            return
        kind = self.st.hover_kind or (self.shown_order() or ["wind"])[0]
        self.set_hover(t, kind)
        for kk in self.shown_order():                      # (la caja: el día que toca, a la vista)
            v = self.st.vw(kk)
            if not v.zoom:
                b0 = now - core.CHART_PAST_H * 3600 + v.day * DAY_S
                b1 = now + core.CHART_NEXT_H * 3600 + v.day * DAY_S
                if not (b0 <= t <= b1):                     # (fuera de lo que se ve: el día que lo enseña)
                    if t > b1:
                        dd = max(0, math.ceil((t - now - core.CHART_NEXT_H * 3600 + 1800) / DAY_S))
                    else:
                        dd = max(0, math.floor((t - now + core.CHART_PAST_H * 3600) / DAY_S))
                    self.set_day(min(dd, self.st.max_day()), kk)
            if self.st.linked:
                break

    def time_now(self):
        """Volver a «ahora» (Esc, Inicio, o clic en CURSOR del mapa)."""
        self._time_target = None
        if hasattr(self, "_time_anim"):
            self._time_anim.stop()
        self.set_hover(None)
        if self.st.data:
            for kk in self.shown_order():
                if self.st.vw(kk).day and not self.st.vw(kk).zoom:
                    self.set_day(0, kk)
                if self.st.linked:
                    break

    def time_key(self, e):
        k_ = e.key()
        shift = bool(e.modifiers() & Qt.ShiftModifier)
        if k_ in (Qt.Key_Right, Qt.Key_Left):
            self.step_time((24 if shift else 1) * (1 if k_ == Qt.Key_Right else -1))
            return True
        if k_ in (Qt.Key_Home, Qt.Key_Escape) and self.st.hover_t is not None:
            self.time_now()
            return True
        return False

    def _targets(self, kind):
        """Vistas que cambian: la común si están enlazadas; si no, la de esa sección (o todas)."""
        if self.st.linked:
            return [self.st.views["all"]]
        if kind in SECTION_ORDER:
            return [self.st.views[kind]]
        return list(self.st.views.values())

    def change_view(self, kind, fn, ms=420):
        """Cambia la vista (día / zoom) y los gráficos se deslizan hasta ella, sin saltos."""
        now = self.st.data["now"] if self.st.data else time.time()
        if not hasattr(self, "_anims"):
            self._anims = {}
        for v in self._targets(kind):
            f = v.window(now)
            old = self._anims.pop(id(v), None)
            if old is not None:
                old.stop()
            fn(v)
            v.anim = (f[0], f[1], 0.0)
            a = QVariantAnimation()
            a.setStartValue(0.0)
            a.setEndValue(1.0)
            a.setDuration(ms)
            a.setEasingCurve(QEasingCurve.OutCubic)

            def step(u, v=v):
                if v.anim:
                    v.anim = (v.anim[0], v.anim[1], float(u))
                self._repaint_charts()

            def done(v=v):
                v.anim = None
                self._repaint_charts()
                if hasattr(self, "win"):
                    self.win.header.paint_days()
            a.valueChanged.connect(step)
            a.finished.connect(done)
            a.start()
            self._anims[id(v)] = a
        for s in self.sections():
            s.update_dates()

    def _repaint_charts(self):
        for s in self.sections():
            s.chart.update()

    def set_day(self, day, kind=None):
        day = max(0, min(self.st.max_day(), day))

        def fn(v):
            v.day, v.zoom = day, None
        if any(v.day != day or v.zoom for v in self._targets(kind)):
            self.change_view(kind, fn)

    def set_zoom(self, kind, t0, t1, ms=320, wheel=False):
        """Zoom horizontal a [t0, t1] (dentro de los 7 días). Alejar más allá del día = sin zoom."""
        if not self.st.data:
            return
        now = self.st.data["now"]
        f0, f1 = self.st.full(now)
        v = self.st.vw(kind)
        b0 = now - core.CHART_PAST_H * 3600 + v.day * DAY_S
        b1 = now + core.CHART_NEXT_H * 3600 + v.day * DAY_S
        w = max(View.MIN_ZOOM, t1 - t0)
        if wheel and w >= (b1 - b0) * 0.999:                 # la rueda alejó hasta el día: sin zoom
            return self.reset_zoom(kind, ms)
        w = min(w, f1 - f0)
        c = (t0 + t1) / 2
        z0 = min(max(c - w / 2, f0), f1 - w)
        z = (z0, z0 + w)

        def fn(v):
            v.zoom = z
        self.change_view(kind, fn, ms)

    def reset_zoom(self, kind=None, ms=360):
        def fn(v):
            v.zoom = None
        if any(v.zoom for v in self._targets(kind)):
            self.change_view(kind, fn, ms)

    def go_now(self):
        """Vuelve al momento actual: hoy y sin zoom, en todas las secciones (se deslizan hasta ahí)."""
        def fn(v):
            v.day, v.zoom = 0, None
        if any(v.day or v.zoom for v in self.st.views.values()):
            self.change_view(None, fn)

    def scroll_time(self, kind, notches):
        """Ctrl + rueda: corre el gráfico 1 h por golpe (con zoom cerrado, 15 / 30 min)."""
        if not self.st.data:
            return
        v = self.st.vw(kind)
        t0, t1 = v.zoom or v.base(self.st.data["now"])
        w = t1 - t0
        step = 3600 if w >= 10 * 3600 else 1800 if w >= 4 * 3600 else 900
        self.set_zoom(kind, t0 + step * notches, t1 + step * notches, ms=140)

    def scroll_day(self, kind, direction):
        """Rueda: un día adelante / atrás. Con zoom, el mismo tramo horario del día siguiente / anterior."""
        if not self.st.data:
            return
        v = self.st.vw(kind)
        if not v.zoom:
            return self.set_day(v.day + direction, kind)
        f0, f1 = self.st.full(self.st.data["now"])
        z0, z1 = v.zoom[0] + direction * DAY_S, v.zoom[1] + direction * DAY_S
        if z0 >= f0 - 60 and z1 <= f1 + 60:
            self.set_zoom(kind, z0, z1)

    def pan(self, kind, direction):
        """‹ ›: sin zoom pasa de día; con zoom corre la ventana media anchura."""
        v = self.st.vw(kind)
        if not v.zoom:
            return self.set_day(v.day + direction, kind)
        w = v.zoom[1] - v.zoom[0]
        self.set_zoom(kind, v.zoom[0] + direction * w / 2, v.zoom[1] + direction * w / 2)

    def set_linked(self, on):
        """Enlazar: todas siguen a la sección donde estaba el ratón. Desenlazar: cada una sigue sola."""
        on = bool(on)
        if on == self.st.linked:
            return
        V = self.st.views
        if on:
            src = V.get(getattr(self, "_last_kind", None) or "", None) or next(
                (V[k] for k in SECTION_ORDER if self.enabled(k)), V["all"])
            V["all"].copy_from(src)
        else:
            for k in SECTION_ORDER:
                V[k].copy_from(V["all"])
        self.st.cfg["linked"] = on
        self.save()
        self.win.header.paint_link()
        for s in self.sections():
            s.update_dates()
        self._repaint_charts()

# ====================================================================== ui_app_menu.py ===
class AppMenu:
    """Parte de App — Menú, iconos del encabezado y todos los ajustes (set_…)."""

    def open_source(self, kind):
        d = self.st.data
        if not d:
            return
        lat, lon = d.get("pos") or (self.st.cfg.get("lat", 0), self.st.cfg.get("lon", 0))
        pt = f"latitude={lat:.4f}&longitude={lon:.4f}"
        om = "https://open-meteo.com/en/docs/"
        urls = {"wind": om + "?" + pt + "&hourly=wind_speed_10m,wind_direction_10m,wind_gusts_10m",
                "cur": (("https://data.marine.copernicus.eu/product/GLOBAL_ANALYSISFORECAST_PHY_001_024/description")
                        if d.get("cur_src") == "cmems" else
                        om + "marine-weather-api?" + pt + "&hourly=ocean_current_velocity,ocean_current_direction"),
                "wave": om + "marine-weather-api?" + pt + "&hourly=wave_height,wave_period,wave_direction",
                "tide": om + "marine-weather-api?" + pt + "&hourly=sea_level_height_msl"}
        threading.Thread(target=webbrowser.open, args=(urls[kind],), daemon=True).start()

    # ------------------------------------------------------------- menú
    def header_button(self, key, e=None):
        if key == "gps":
            if e is not None and e.button() == Qt.RightButton:
                self.gps_settings()
            else:
                self.toggle_follow()
            return
        if key == "windy":
            self.open_windy()
            return
        if key == "compact":
            if time.time() - getattr(self, "_mode_t", 0) < 0.6:    # doble clic en el botón: cuenta como uno
                return
            self.set_compact(not self.st.cfg.get("compact"))
            return
        if key == "link":
            self.set_linked(not self.st.linked)
            return
        if key == "autohide":
            self.set_autohide(not self.st.cfg.get("autohide", True))
            return
        if key == "now":
            self.go_now()
            return
        if key == "sizes":
            self.reset_sizes()
            return
        if key == "quad":
            self.toggle_quad()
            return
        if key == "map":
            self.set_map(not self.st.cfg.get("map_on"))
            return
        if key == "zoomreset":
            self.reset_zoom(None)
            return
        if key == "days":                                  # clic: la lista de 1, 2, 3, 7 días
            self.days_menu()
            return
        if key.startswith("sec_"):
            kind = key[4:]
            self.toggle_section(kind, not self.enabled(kind))
            self.win.header.paint_sections()
            return
        if key == "pin":
            self.pick_location()
        elif key == "refresh":
            self.refresh(force=True)
        elif key == "min":                                   # con el mapa abierto: se minimiza la caja
            c = self.st.cfg                                  #  sola y el mapa se queda (como «Map only»)
            if (c.get("map_on") and not c.get("compact") and not c.get("quad") and self.map_win is not None
                    and not getattr(self, "_map_min", False)):
                self.map_only(True)
            else:
                self.minimize()
        elif key == "close":
            self.quit()

    def set_cursor_panel(self, on):
        self.st.cfg["cursor_panel"] = bool(on)
        self.save()
        if not on and hasattr(self, "cpanel"):
            self.cpanel.hide()

    def days_menu(self):
        """Menú pequeño bajo el calendario: 1, 2, 3 o 7 días a la vista."""
        b = self.win.header.buttons["days"]
        m = QMenu()
        m.setStyleSheet(menu_css())
        g = QActionGroup(m)
        for h in CHART_RANGES:
            n = h // 24
            a = m.addAction(f"{n} day" + ("s" if n > 1 else "") + ("  (whole week)" if n == 7 else ""))
            a.setCheckable(True)
            a.setChecked(h == core.CHART_NEXT_H)
            g.addAction(a)
            a.triggered.connect(lambda _=False, h=h: self.set_days(h))
        menu_on_top(m)
        m.exec(b.mapToGlobal(QPoint(0, b.height() + 2)))

    def set_days(self, h):
        if h != core.CHART_NEXT_H:
            self.set_range(h)
        if hasattr(self, "win"):
            self.win.header.paint_days()

    def show_menu(self, pos):
        """Menú del clic derecho, por función: lo más usado · Fuentes del pronóstico · Avisos · A bordo (entra /
        sale) · Gráficos y mapa · Ventana · Ayuda."""
        c = self.st.cfg
        m = QMenu()
        m.setStyleSheet(menu_css())

        def check(menu, label, on, fn):
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(bool(on))
            a.triggered.connect(fn)
            return a

        def radio(menu, items, current, fn):
            g = QActionGroup(menu)
            for val, label in items:
                a = menu.addAction(label)
                a.setCheckable(True)
                a.setChecked(val == current)
                g.addAction(a)
                a.triggered.connect(lambda _=False, v=val: fn(v))

        def header(menu, text):                     # título de grupo (gris, no se puede pulsar)
            h = menu.addAction(text.upper().replace("&", "&&"))
            h.setEnabled(False)

        # ================= ARRIBA: lo que más se usa
        m.addAction("Refresh now", lambda: self.refresh(force=True))
        m.addAction("Choose point on the map…", self.pick_location)
        fv = check(m, "Follow vessel (GPS)", c.get("gps_follow") and c.get("gps_on"), self.toggle_follow)
        fv.setToolTip("The forecast point moves with the vessel")
        check(m, "Metocean map", c.get("map_on"), self.set_map)
        if c.get("compact"):                          # compacto: qué se asoma al pasar sobre la tira
            pk = m.addMenu("Strip hover shows")
            radio(pk, [("box", "The box (with the map)"), ("map", "The map only")],
                  c.get("compact_peek", "box") if c.get("map_on") else "box", self.set_compact_peek)
            if getattr(self, "_map_min", False) and c.get("map_on") and self.peek_mode() == "box":
                m.addAction("Show the map", self.map_restore)
        elif getattr(self, "_map_only", False):
            m.addAction("Show the box (sections)", lambda: self.map_only(False))
        elif getattr(self, "_map_min", False) and c.get("map_on"):
            m.addAction("Show the map", self.map_restore)
        elif c.get("map_on") and not c.get("quad"):
            m.addAction("Map only (minimize the box)", lambda: self.map_only(True))
        m.addSeparator()

        # ================= PRONÓSTICO: de dónde salen los datos
        fs = m.addMenu("Forecast sources")
        F = self.dtn_forecast()
        if F:                                         # (se cambia a menudo: a mano, sin submenú)
            dt = (self.st.data or {}).get("dtn") or {}
            iss = time.strftime("%d %b %H:%M UTC", time.gmtime(F["issued"])) if F.get("issued") else "?"
            state = ("  ⚠ old" if dt.get("stale") else "") + ("  ⚠ ended" if dt.get("ended") else "")
            radio(fs, [("model", "Models (ECMWF · Copernicus · Open-Meteo)"),
                      ("dtn", f"DTN {F.get('name', '')} · issued {iss}{state}")],
                  c.get("dtn_src", "dtn"), self.set_dtn_src)
            check(fs, "Compare both (the other one as a dotted line)", c.get("dtn_compare"), self.set_dtn_compare)
        wm = fs.addMenu("Wave model")
        cur_wm = c.get("wave_model", WAVE_MODEL_DEFAULT)
        g = QActionGroup(wm)
        for key, (name, detail) in WAVE_MODELS.items():
            a = wm.addAction(f"{name}   ·   {detail}")
            a.setCheckable(True)
            a.setChecked(key == cur_wm)
            g.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.set_wave_model(k))
        wm.addSeparator()
        hint = wm.addAction("Currents, model tide and water temperature: MeteoFrance SMOC")
        hint.setEnabled(False)
        ts = fs.addMenu("Tide")
        ts.addAction("Calibrate tide (TotalTide)…", self.tide_settings)
        ts.addSeparator()
        header(ts, "Tide source")
        ports = c.get("tide_ports") or []
        _H, tinfo = self.tide_choice(c["lat"], c["lon"]) if "lat" in c else (None, {})
        checks = (tinfo or {}).get("checks") or {}

        def verdict(name):
            ch = checks.get(name)
            if not ch:
                return ""
            return "   ✓ open coast" if ch["open"] else "   ⚠ sheltered (bay / estuary)"
        items = [("auto", f"Auto: nearest OPEN-COAST station (≤ {TIDE_REF_KM} km)"),
                 ("model", "Model only (with calibration)")]
        items += [(p["name"], f"{p['name']}  ({p.get('span_d', 0):.0f} d, ±{p.get('rms', 0) * 100:.0f} cm)"
                              + verdict(p["name"])) for p in ports]
        radio(ts, items, c.get("tide_port_mode", "auto"), self.set_tide_mode)
        ts.addSeparator()
        check(ts, "Carry the station tide to my position (time lag and range from the model)",
              c.get("tide_xfer", True), self.set_tide_xfer)
        if ports:
            ts.addSeparator()
            dl = ts.addMenu("Delete port")
            for p in ports:
                dl.addAction(p["name"], lambda n=p["name"]: self.delete_port(n))
        cu = cm_user()
        fs.addAction("Copernicus account (currents)…" + ("   ✓ logged in" if cu is not None else "   · not logged in"),
                    self.copernicus_dialog)
        dm = fs.addMenu("DTN forecast (PDF)")
        dm.addAction("Import PDF…" if not F else "Import a newer PDF…", self.dtn_import)
        if F:
            dm.addAction("Details and meteorological situation…", self.dtn_situation)
            dm.addSeparator()
            dm.addAction("Remove this forecast", self.dtn_remove)
        every = fs.addMenu("Download new forecast every")
        radio(every, [(mins, f"{mins // 60} h" if mins >= 60 else f"{mins} min") for mins in REFRESH_CHOICES],
              self.interval(), self.set_interval)
        every.addSeparator()
        hint = every.addAction("Values for «now» are recalculated every minute")
        hint.setEnabled(False)
        fs.addAction("Open this point in Windy", lambda: self.open_windy("wind"))
        
        # ================= AVISOS: lo que vigila el widget por ti
        wr = m.addMenu("Warnings")
        nlim = sum(1 for kk in LIMIT_ITEMS for cc, _, _ in LIMIT_ITEMS[kk] if limit_of(self.st, kk, cc) is not None)
        wr.addAction(f"Safety limits…   ({nlim} on)" if nlim else "Safety limits…", lambda: LimitsDialog.open(self))
        cs = wr.addMenu("Crossed sea" + ("" if CROSS["on"] else "   (off)"))
        check(cs, "Warn of crossed sea", CROSS["on"], lambda on: self.set_crossed(on=bool(on)))
        cs.addSeparator()
        header(cs, "Swell and wind sea more than … apart")
        radio(cs, [(float(v), f"{v}°") for v in CROSS_DEG_CHOICES], CROSS["deg"], lambda v: self.set_crossed(deg=v))
        header(cs, "The smaller one at least … of the larger")
        radio(cs, CROSS_RATIO_CHOICES, CROSS["ratio"], lambda v: self.set_crossed(ratio=v))
        header(cs, "Both at least")
        radio(cs, [(v, f"{v:g} m") for v in CROSS_MIN_CHOICES], CROSS["min"], lambda v: self.set_crossed(min=v))
        cs.addSeparator()
        rs = cs.addAction("Back to the usual (45° · half · 0.2 m)")
        rs.triggered.connect(lambda: self.set_crossed(reset=True))
        rs.setEnabled(CROSS != CROSS_DEFAULT)
        
        # ================= A BORDO: instrumentos que entran y datos que salen
        ob = m.addMenu("On board · data in / out")
        ins = ob.addMenu("Instruments (NMEA)")
        ins.addAction("GPS position…" + ("   ✓" if c.get("gps_on") else ""), self.gps_settings)
        ins.addAction("Heading (gyro / compass)…" + ("   ✓" if c.get("hdg_on") else ""), self.heading_settings)
        ins.addAction("Anemometer…" + ("   ✓" if c.get("anm_on") else ""), self.anemo_settings)
        ins.addAction("Current meter / ADCP…" + ("   ✓" if c.get("adcp_on") else ""), self.adcp_settings)
        ins.addSeparator()
        a = ins.addAction("Show measured wind and current")
        a.setCheckable(True)
        a.setChecked(bool(c.get("meas_show", True)))
        a.toggled.connect(self.set_meas_show)
        ob.addAction("Forecast vs measured (instruments)…", self.obs_report)
        nu = sum(1 for o in self.udp_outs() if o.get("on"))
        ob.addAction("Send data by UDP…" + ("   ✓ sending" if nu else ""), self.udp_settings)
        ob.addAction("Export data (Excel / text)…", self.export_dialog)
        
        # ================= VISTA: gráficos y mapa
        cv = m.addMenu("Charts and map")
        if c.get("map_on") and not c.get("quad") and self.map_win is not None:
            rd = check(cv, "Round map window", c.get("map_round"), lambda on: self.map_win.set_round(on))
            rd.setToolTip("The map as a round window: the four values around the edge, no square background")
            if c.get("map_round"):
                fd = check(cv, "      Values on the side they come from", c.get("map_round_follow", True),
                           lambda on: (c.__setitem__("map_round_follow", bool(on)), self.save(),
                                       self.map_win.refresh()))
                fd.setToolTip("Each value sits on the edge where its main arrow is (wind, current, waves);\n"
                              "off: fixed corners (wind NW, current NE, tide SE, waves SW)")
            if c.get("compact") and not c.get("quad"):           # compacto: el mapa siempre libre
                pm = self.peek_mode() == "map"
                bs = cv.addAction("Put the map back beside the " + ("strip" if pm else "box"),
                                  self.map_peek_beside)
                bs.setToolTip("In compact mode the map is free: it comes out where you last left it,\n"
                              "with its size. This puts it next to the " + ("strip" if pm else "box") + " again.")
            else:
                dk = check(cv, "Map stuck to the box", self.map_free_rect() is None, self.set_map_docked)
                dk.setToolTip("On: the map follows the box. Off: it stays where you put it.\n"
                              "Drag it away from the box to leave it loose; drop it touching the box to stick it again.")
            cv.setToolTipsVisible(True)
            cv.addSeparator()
        secm = cv.addMenu("Sections")                 # una entrada por sección: verla, qué datos, sacarla
        for kind in self.order():
            on = self.enabled(kind)
            sub = secm.addMenu(TITLES[kind].title() + ("" if on else "   (hidden)"))
            check(sub, "Show this section", on, lambda v, k=kind: self.toggle_section(k, v))
            items = SHOW_COMPS.get(kind) or []
            if items:
                header(sub, "Data shown")
                for comp, label in items:
                    a = check(sub, label, self.st.plotted(kind, comp),
                              lambda v, k=kind, cc=comp: self.toggle_comp(k, cc, v))
            if kind == "wind":
                sub.addSeparator()
                header(sub, "Wind height")
                radio(sub, [(10, "10 m (standard)"), (50, "50 m (deck / crane height)")],
                      int(c.get("wind_z", 10)), self.set_wind_z)
            if kind == "cur":
                sub.addSeparator()
                sub.addAction("Compare in Windy: total current", lambda: self.open_windy("currents"))
                sub.addAction("Compare in Windy: tidal current", lambda: self.open_windy("currentsTide"))
            if on:
                sub.addSeparator()
                sub.addAction("Pop out to its own window" if self.is_docked(kind) else "Dock back into the box",
                              lambda k=kind: self.toggle_float(k))
        if any(self.enabled(k) for k in self.floats):
            secm.addSeparator()
            secm.addAction("Dock all sections", self.dock_all)
        rng = cv.addMenu("Days on screen")
        radio(rng, [(h, {24: "1 day", 48: "2 days", 72: "3 days", 168: "7 days (whole week)"}.get(h, f"{h} h"))
                    for h in CHART_RANGES], core.CHART_NEXT_H, self.set_range)
        tzm = cv.addMenu("Times in")
        offl = (self.st.data or {}).get("off_local", (self.st.data or {}).get("off", 0)) or 0
        sg = "+" if offl >= 0 else "−"
        radio(tzm, [("local", f"Local time (UTC{sg}{abs(offl) // 3600}:{abs(offl) % 3600 // 60:02d})"),
                    ("utc", "UTC")], c.get("tz", "local"), self.set_tz)
        cp = check(cv, "Cursor panel (in the metocean map)" if c.get("map_on") else "Cursor panel (all values together)",
                   c.get("cursor_panel", True) and not c.get("map_on"), self.set_cursor_panel)
        cp.setEnabled(not c.get("map_on"))                 # con el mapa, los valores van en el mapa
        check(cv, "Link all sections (day, zoom, cursor)", self.st.linked, self.set_linked)
        rz = cv.addAction("Reset zoom", lambda: self.reset_zoom(None))     # los días: rueda y ‹ › del gráfico
        rz.setEnabled(any(v.zoom for v in self.st.views.values()))
        tr = cv.addMenu("Vessel track (map)")
        check(tr, "Show the track", c.get("track_show", True), self.set_track_show)
        ct = tr.addAction("Clear the track", self.clear_track)
        ct.setEnabled(bool(getattr(self, "track", None)))
        
        # ================= VENTANA
        wn = m.addMenu("Window")
        lay = wn.addMenu("Layout")
        radio(lay, [("vertical", "Vertical (sections stacked)"), ("horizontal", "Horizontal (side by side)")],
              c.get("layout", "vertical"), self.set_layout)
        lay.addSeparator()
        check(lay, "Four quarters of the screen", c.get("quad"), lambda _=False: self.toggle_quad())
        check(lay, "Compact mode (strip)", c.get("compact"), self.set_compact)
        cl = lay.addMenu("Compact strip")
        header(cl, "Shape")
        radio(cl, [("vertical", "Vertical"), ("horizontal", "Horizontal")],
              c.get("compact_layout", "vertical"), self.set_compact_layout)
        cl.addSeparator()
        header(cl, "On hover, show")
        radio(cl, [("box", "The box (with the map)"), ("map", "The map only")],
              c.get("compact_peek", "box") if c.get("map_on") else "box", self.set_compact_peek)
        lay.addSeparator()
        lay.addAction("Reset window sizes", self.reset_sizes).setEnabled(not c.get("quad"))
        lay.addAction("Fit to the screen edge", lambda: self.place_default(self.win, animate=True))
        check(lay, "Box shrinks when a section is popped out", self.fit_mode(), self.set_box_fit)

        look = wn.addMenu("Appearance")
        th = look.addMenu("Colors: day / dusk / night")
        radio(th, list(THEME_NAMES) + [("auto", "Automatic (by the sun at the point)")],
              c.get("theme", "dusk"), self.set_theme_mode)
        fo = look.addMenu("Font")
        g = QActionGroup(fo)
        for key, label in FONT_CHOICES:
            ok = font_choice_ok(key)
            a = fo.addAction(label + ("" if ok else "   (not installed)"))
            a.setCheckable(True)
            a.setChecked(key == FONTS["choice"])
            a.setEnabled(ok)
            g.addAction(a)
            a.triggered.connect(lambda _=False, kk=key: self.set_font_choice(kk))
        size = look.addMenu("Text size")
        cur_k = min(SIZES, key=lambda x: abs(x[1] - float(c.get("text_k", 1.0))))[1]
        radio(size, [(kk, name) for name, kk in SIZES], cur_k, self.set_text_k)
        al = look.addMenu("Background transparency")
        lv = (1.0, 0.9, 0.8, 0.7, 0.6, 0.5, 0.4)
        radio(al, [(a, "Off (solid)" if a == 1.0 else f"{int(round((1 - a) * 100))} %") for a in lv],
              min(lv, key=lambda a: abs(a - float(c.get("alpha", 1.0)))), self.set_alpha)
        sa = look.addMenu("Compact strip transparency")
        radio(sa, [(a, "Off (solid)" if a == 1.0 else f"{int(round((1 - a) * 100))} %") for a in lv],
              min(lv, key=lambda a: abs(a - self.strip_alpha())), self.set_strip_alpha)
        sa.addSeparator()
        hint = sa.addAction("Tip: mouse wheel over the strip")
        hint.setEnabled(False)
        gr = look.addMenu("Grid lines")
        check(gr, "Vertical (hours)", c.get("grid_x", False), lambda on: self.set_grid("grid_x", on))
        check(gr, "Horizontal (values)", c.get("grid_y", True), lambda on: self.set_grid("grid_y", on))
        look.addAction("Section colors…", self.colors_dialog)
        look.addSeparator()
        check(look, "Auto-hide header", c.get("autohide", True), self.set_autohide)


        beh = wn.addMenu("Behaviour")
        check(beh, "Always on top", c.get("topmost", True), self.set_topmost)
        check(beh, "Show in Alt+Tab and taskbar", c.get("alt_tab", True), self.set_alt_tab)
        check(beh, "Alt+Tab away also hides it", c.get("alt_tab_hide", True),
              lambda on: (c.__setitem__("alt_tab_hide", bool(on)), self.save()))
        if os.name == "nt":
            beh.addSeparator()
            check(beh, "Start with Windows", os.path.exists(startup_link()), self.set_boot)
            beh.addAction("Create desktop shortcut", self.desktop_shortcut)
        beh.addSeparator()
        beh.addAction("Reset everything to defaults…", lambda: ResetDialog.open(self))
        hm = m.addMenu("Help")
        rp = hm.addAction(f"Report a window problem\t{HOTKEY_TEXT}", self.window_report)
        rp.setToolTip("Saves what the windows did in the last 30 seconds, plus a screenshot,\n"
                      "to the Metocean_reports folder in your user folder. Send it to fix the problem.")
        hm.addAction("How to read it…", lambda: HelpDialog.open(self))
        hm.addAction("Mouse & keyboard tricks…", lambda: HelpDialog.open_at(self, len(HELP["en"]) - 1))
        hm.addSeparator()
        hm.addAction(f"About {APP_NAME}…", lambda: AboutDialog.open(self))
        m.addSeparator()
        m.addAction("Minimize", lambda: self.header_button("min"))
        m.addAction("Exit", self.quit)
        menu_on_top(m)
        m.exec(pos)

    # --------------------------------------------------------- opciones
    def toggle_comp(self, kind, comp, on):
        """Encender / apagar un dato (Gusts, Tidal, Swell, Wind sea…): UN interruptor, el mismo que el clic
        en su valor. Se aplica a la vez en el gráfico, el mapa, la tira y el cuadro del cursor."""
        po = self.st.cfg.setdefault("plot_off", {}).setdefault(kind, {})
        if on:
            po.pop(comp, None)
        else:
            po[comp] = True
        self.save()
        self.st.rev += 1
        if self.st.data:
            self.render(self.st.data)                    # caja, tira y mapa, todo a la vez

    def set_font_choice(self, key):
        """Appearance ▸ Font: se aplica al momento en todo (como el tamaño del texto)."""
        self.st.cfg["font"] = key
        set_fonts(key)
        self.save()
        self.qapp.setStyleSheet(tooltip_css())
        self._styled = False
        self.rescale()
        pass  # (from ui_compact import StripCell: ya incluido)
        for host in (getattr(self, "strip", None), getattr(self, "map_win", None),
                     getattr(self, "cpanel", None)):
            if host is None:
                continue
            for cell in host.findChildren(StripCell):   # (los anchos medidos con la letra anterior)
                cell._nat = {}
                cell.update()
        st = getattr(self, "strip", None)
        if st is not None and self.st.data and st.isVisible():
            st.render(self.st.data)
        mw = getattr(self, "map_win", None)
        if mw is not None and mw.isVisible():
            mw.refresh()

    def set_text_k(self, v):
        self.st.cfg["text_k"] = v
        self.save()
        self._styled = False
        self.rescale()

    def set_range(self, h):
        self.st.cfg["chart_hours"] = h
        self.save()
        set_chart_hours(h)
        self.fit_to_range(h)
        for v in self.st.views.values():
            v.day, v.zoom, v.anim = min(v.day, self.st.max_day()), None, None
        for s in self.sections():
            s.update_dates()
            s.chart.update()
        if hasattr(self, "win"):
            self.win.header.paint_days()

    def set_crossed(self, reset=False, **kw):
        """Umbrales de la mar cruzada (menú): se guardan y se ve al momento en caja, gráfico, tira y mapa."""
        c = self.st.cfg
        g = {} if reset else dict(c.get("crossed") or {})
        g.update(kw)
        c["crossed"] = g
        set_cross(c)
        self.save()
        self.st.rev = getattr(self.st, "rev", 0) + 1
        if self.st.data:
            self.render(self.st.data)
        mw = getattr(self, "map_win", None)
        if mw is not None and mw.isVisible():
            mw.refresh()

    def set_wave_model(self, key):
        if key == self.st.cfg.get("wave_model", WAVE_MODEL_DEFAULT):
            return
        self.st.cfg["wave_model"] = key
        self.save()
        self.note(f"Wave model: {WAVE_MODELS[key][0]} · downloading…")
        self.refresh(force=True)

    def set_interval(self, mins):
        self.st.cfg["refresh_min"] = mins
        self.save()
        self.note(f"New forecast downloaded every {mins // 60} h" if mins >= 60 else
                  f"New forecast downloaded every {mins} min")

    def set_tide_mode(self, mode):
        self.st.cfg["tide_port_mode"] = mode
        self.save()
        self.refresh()

    def set_tide_xfer(self, on):
        self.st.cfg["tide_xfer"] = bool(on)
        self.save()
        self.refresh()

    def delete_port(self, name):
        c = self.st.cfg
        c["tide_ports"] = [p for p in (c.get("tide_ports") or []) if p.get("name") != name]
        if c.get("tide_port_mode") == name:
            c["tide_port_mode"] = "auto"
        self.save()
        self.refresh()

    def toggle_plot(self, kind, comp):
        self.toggle_comp(kind, comp, not self.st.plotted(kind, comp))

    def set_wind_z(self, z):
        self.st.cfg["wind_z"] = int(z)
        self.save()
        if self.raw is not None:
            self.render(self._build(self.raw, (self.st.data or {}).get("metar")))

    def set_grid(self, key, on):
        self.st.cfg[key] = bool(on)
        self.save()
        self.st.rev += 1
        self._repaint_charts()

    def set_track_show(self, on):
        self.st.cfg["track_show"] = bool(on)
        self.save()
        if self.map_win is not None:
            self.map_win.update()

    def clear_track(self):
        self.track = []
        if self.map_win is not None:
            self.map_win.update()
        self.note("Vessel track cleared")

    def set_tz(self, tz):
        self.st.cfg["tz"] = tz
        self.save()
        if self.st.data:
            self.render(self.st.data)
            self.show_updated()                        # (la hora de «Updated» también cambia)

    def apply_limits(self):
        if self.st.data:
            self.render(self.st.data)
        for s in self.sections():
            s.update_dates()

    def set_autohide(self, on):
        self.st.cfg["autohide"] = bool(on)
        self.save()
        self.win.header_space()
        self.win.header.paint_autohide()
        self.win.header.restyle()                    # (su fondo depende de si va encima de las secciones)

    def set_alpha(self, a):
        """Transparencia del FONDO de la caja, las secciones sueltas y el cuadro del cursor (la tira
        compacta tiene la suya). Los números y letras no se transparentan: llevan un halo."""
        a = round(max(0.3, min(1.0, float(a))), 2)
        self.st.cfg["alpha"] = a
        self.apply_glass()
        if not hasattr(self, "_save_t"):
            self._save_t = QTimer(singleShot=True, timeout=self.save)
        self._save_t.start(600)

    def apply_glass(self):
        GLASS["a"] = glass_alpha(float(self.st.cfg.get("alpha", 1.0)))
        GLASS["strip"] = glass_alpha(self.strip_alpha())
        if not hasattr(self, "win"):
            return
        self.win.glass()
        self.win.header.restyle()
        for fw in self.floats.values():
            fw.glass()
        for s in self.sections():
            s.restyle()
        if getattr(self, "strip", None) is not None:
            self.strip.glass()
        cp = getattr(self, "cpanel", None)
        if cp is not None:
            cp.update()
        mw = getattr(self, "map_win", None)
        if mw is not None:
            mw._dirty = True                                 # (el mar y los textos del mapa, de nuevo)
        for w in self.all_windows():
            w.setWindowOpacity(1.0)
            w.update()

    def strip_alpha(self):
        """Transparencia del fondo de la tira compacta (propia; si no se eligió, la de la caja)."""
        c = self.st.cfg
        return max(0.3, min(1.0, float(c.get("strip_alpha", c.get("alpha", 1.0)))))

    def set_strip_alpha(self, a):
        a = round(max(0.3, min(1.0, float(a))), 2)
        self.st.cfg["strip_alpha"] = a
        GLASS["strip"] = glass_alpha(a)
        if getattr(self, "strip", None) is not None:
            self.strip.glass()
        if not hasattr(self, "_save_t"):
            self._save_t = QTimer(singleShot=True, timeout=self.save)
        self._save_t.start(600)

    def _reflag(self, w, flag, on):
        """Cambia un atributo de ventana sin alterar lo que se ve: la que estaba minimizada sigue
        minimizada, la oculta sigue oculta (p. ej. la caja en «solo el mapa» o en el modo compacto) y nada
        se recoloca mientras tanto."""
        want = w.windowFlags()
        want = (want | flag) if on else (want & ~flag)
        if w is not getattr(self, "strip", None):              # (y la marca «siempre visible», al día)
            top = bool(self.st.cfg.get("topmost", True))
            want = (want | Qt.WindowStaysOnTopHint) if top else (want & ~Qt.WindowStaysOnTopHint)
        else:
            want |= Qt.WindowStaysOnTopHint                    # la tira compacta, siempre delante
        cur_w = w.windowFlags()
        if want == cur_w:
            return
        g, vis, mn = w.geometry(), w.isVisible(), w.isMinimized()
        self._booting = True                                   # (nada se recoloca mientras tanto)
        try:
            w.setWindowFlags(want)
            w.setGeometry(g)
            if vis:
                if mn:
                    w.showMinimized()
                else:
                    w.show()
        finally:
            QTimer.singleShot(300, lambda: setattr(self, "_booting", False))

    def window_report(self):
        """Help ▸ Report a window problem: el informe de los últimos 30 s (y abre la carpeta)."""
        path = self.trace.report()
        if sys.platform == "win32":
            try:
                os.startfile(os.path.dirname(path))
            except Exception:                            # noqa: BLE001
                pass

    def set_topmost(self, on):
        self.st.cfg["topmost"] = bool(on)
        self.save()
        if sys.platform == "win32":                        # Windows: en el sitio, sin rehacer las ventanas
            for w in self.all_windows():                   #  (al volver a mostrarse, cada una lo reafirma)
                if w is not getattr(self, "strip", None):
                    apply_topmost(w, on)
            return
        for w in self.all_windows():
            if w is not getattr(self, "strip", None):         # la tira compacta, siempre delante
                self._reflag(w, Qt.WindowStaysOnTopHint, on)

    def set_alt_tab(self, on):
        """En la barra de tareas y en Alt+Tab (o no: entonces es una «ventana de herramienta»)."""
        self.st.cfg["alt_tab"] = bool(on)
        self.save()
        self._reflag(self.win, Qt.Tool, not on)
        if getattr(self, "strip", None) is not None:
            self._reflag(self.strip, Qt.Tool, not on)

    def set_boot(self, on):
        def work():
            try:
                if on:
                    make_shortcut("Startup")
                    msg = "✓ The widget will open automatically when Windows starts."
                else:
                    if os.path.exists(startup_link()):
                        os.remove(startup_link())
                    msg = "✓ The widget will no longer open when Windows starts."
                self.bus.note.emit(msg, COL["ok"])
            except Exception as e:                             # noqa: BLE001
                self.bus.note.emit(f"⚠ Could not change startup: {e}", COL["err"])
        threading.Thread(target=work, daemon=True).start()

    def desktop_shortcut(self):
        def work():
            try:
                folder = make_shortcut("Desktop")
                self.bus.note.emit(f"✓ Shortcut «{APP_NAME}» created on the desktop ({folder}).", COL["ok"])
            except Exception as e:                             # noqa: BLE001
                self.bus.note.emit(f"⚠ Could not create the shortcut: {e}", COL["err"])
        threading.Thread(target=work, daemon=True).start()

    def open_windy(self, layer="wind"):
        """Windy en el MISMO punto del widget (con su ficha abierta), para comparar.
        layer: currents (corriente total) · currentsTide (solo marea) · wind · waves."""
        c = self.st.cfg
        if "lat" in c:
            la, lo = c["lat"], c["lon"]
            url = f"https://www.windy.com/{la:.3f}/{lo:.3f}?{layer},{la:.3f},{lo:.3f},11,d:picker"   # d:picker: la banderita con los valores
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

    def gps_settings(self):
        GpsDialog.open(self)

    def tide_settings(self):
        TideDialog.open(self)

    def export_dialog(self):
        if not self.st.data:
            self.note("No data to export yet", COL["err"])
            return
        ExportDialog.open(self)

    def copernicus_dialog(self):
        CopernicusDialog.open(self)

    def colors_dialog(self):
        ColorsDialog.open(self)

# ====================================================================== ui_app_obs.py ===
from PySide6.QtGui import QDesktopServices

OBS_SHOW_S = 1800              # una observación a mano se muestra 30 min
OBS_MIN_N = 30                 # muestras mínimas (≈30 s de datos) para registrar una media de 10 min


def _vec_interp(pts, t):
    """pts: [(t, velocidad, dirección)] ordenados. Interpola como vector. (velocidad, dirección) o None."""
    pts = [p for p in pts if p[1] is not None and p[2] is not None]
    if not pts or t < pts[0][0] - 3600 or t > pts[-1][0] + 3600:
        return None
    b = next((i for i, p in enumerate(pts) if p[0] >= t), len(pts) - 1)
    a = max(0, b - 1)
    (ta, sa, da), (tb, sb, db) = pts[a][:3], pts[b][:3]
    f = 0.0 if tb == ta else min(1.0, max(0.0, (t - ta) / (tb - ta)))
    ua, va = sa * math.sin(math.radians(da)), sa * math.cos(math.radians(da))
    ub, vb = sb * math.sin(math.radians(db)), sb * math.cos(math.radians(db))
    u, v = ua + (ub - ua) * f, va + (vb - va) * f
    return sa + (sb - sa) * f, math.degrees(math.atan2(u, v)) % 360


class AppObs:
    def init_obs(self):
        self.obs_pts = {"wind": [], "cur": []}                   # (t, kn, dir, cómo) para los puntos del gráfico
        self._obs_b = int(time.time() // OBS_STEP_S)
        try:
            for r in obs_load(since=time.time() - 9 * 86400):
                if r["kind"] in self.obs_pts and r["meas_kn"] is not None:
                    self.obs_pts[r["kind"]].append((r["t"], r["meas_kn"], r["meas_dir"], r.get("how") or "nmea"))
        except Exception:                                        # noqa: BLE001
            pass
        self.obs_timer = QTimer(interval=20000, timeout=self.obs_tick)
        self.obs_timer.start()

    def instruments(self):
        return getattr(self, "inst", None)

    def forecast_at(self, kind, t):
        """(velocidad, dirección, fuente, altura) del pronóstico mostrado, en el instante t."""
        d = self.st.data
        if not d:
            return None
        dn = f"DTN {d['dtn']['name']}" if (d.get("dtn") or {}).get("on") else ""
        if kind == "wind":
            v = _vec_interp([(p[0], p[1], p[2]) for p in d.get("wind_series") or []], t)
            return v and (v[0], v[1], dn or "ECMWF IFS (Open-Meteo)", d.get("wind_z", 10))
        v = _vec_interp([(p[0], p[1][0], p[1][1]) for p in d.get("cur_series") or [] if p[1]], t)
        return v and (v[0], v[1], dn or ("Copernicus SMOC" if d.get("cur_src") == "cmems" else "Open-Meteo marine"), "")

    def measured(self, kind):
        """Lo último medido: media de 10 min de los instrumentos, o la observación a mano reciente."""
        if not self.st.cfg.get("meas_show", True):
            return None
        now = time.time()
        inst = self.instruments()
        if inst:
            m = inst.mean(kind, now)
            if m and now - m["t"] <= 120:
                return dict(m, how="nmea")
        pts = self.obs_pts.get(kind) or []
        if pts and pts[-1][3] == "manual" and now - pts[-1][0] <= OBS_SHOW_S:
            t, s, dr, how = pts[-1]
            return {"speed": s, "dir": dr, "gust": None, "t": t, "how": how}
        return None

    def _obs_row(self, kind, t, kn, dr, how):
        c = self.st.cfg
        fc = self.forecast_at(kind, t)
        row = {"t": round(t), "lat": c.get("lat"), "lon": c.get("lon"), "kind": kind, "how": how,
               "meas_kn": round(kn, 2), "meas_dir": "" if dr is None else round(dr, 1),
               "fc_kn": round(fc[0], 2) if fc else "", "fc_dir": round(fc[1], 1) if fc else "",
               "source": fc[2] if fc else "", "z": fc[3] if fc else ""}
        self.obs_pts[kind].append((t, kn, dr, how))
        return row

    def obs_tick(self):
        now = time.time()
        b = int(now // OBS_STEP_S)
        inst = self.instruments()
        if b != self._obs_b:
            self._obs_b = b
            rows = []
            if inst:
                for kind in ("wind", "cur"):
                    m = inst.mean(kind, b * OBS_STEP_S, OBS_STEP_S)
                    if m and m["n"] >= OBS_MIN_N:
                        rows.append(self._obs_row(kind, b * OBS_STEP_S - OBS_STEP_S / 2, m["speed"], m["dir"], "nmea"))
            if rows:
                try:
                    obs_append(rows)
                except OSError:
                    pass
        self.refresh_measured()

    def refresh_measured(self):
        for kind in ("wind", "cur"):
            s = self.secs.get(kind)
            if s is not None:
                s.render_meas()
                s.chart.update()

    def set_meas_show(self, on):
        self.st.cfg["meas_show"] = bool(on)
        self.save()
        self.refresh_measured()

    def anemo_settings(self):
        AnemoDialog.open(self)

    def adcp_settings(self):
        AdcpDialog.open(self)

    def heading_settings(self):
        HeadingDialog.open(self)

    def obs_report(self):
        ObsStatsDialog.open(self)


class ObsStatsDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Forecast vs measured")
        self.add(self.label("Forecast vs measured", "title"))
        self.add(self.label("How far the forecast has been from what was measured on board (same time and place).\n"
                            "Bias = measured − forecast. With few points, read it as a hint, not as proof.", "hint"))
        rows = obs_load()
        txt = []
        for kind, name in (("wind", "WIND"), ("cur", "CURRENT")):
            for days, lab in ((1, "last 24 h"), (7, "last 7 days"), (None, "all")):
                rs = rows if days is None else [r for r in rows if r["t"] >= time.time() - days * 86400]
                s = obs_stats(rs, kind)
                if not s:
                    continue
                dd = ("" if s["dir_bias"] is None else
                      f" · direction {s['dir_bias']:+.0f}° (typical error {s['dir_mae']:.0f}°)")
                rel = "" if s["rel_bias"] is None else f" ({s['rel_bias'] * 100:+.0f} %)"
                txt.append(f"{name} · {lab} · {s['n']} points\n"
                           f"   measured {s['meas_mean']:.1f} kn · forecast {s['fc_mean']:.1f} kn · "
                           f"bias {s['bias']:+.1f} kn{rel} · RMS {s['rms']:.1f} kn{dd}")
            if not any(t.startswith(name) for t in txt):
                txt.append(f"{name} · no measurements yet")
        lab = self.add(self.label("\n".join(txt)))
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.add(self.label(f"{len(rows)} rows in {OBS_FILE}\n"
                            "It is a CSV file: it opens in Excel, one row every 10 minutes with instruments.", "hint"))
        self.buttons([("Open folder", self._folder, False), ("Close", self.close, True)])

    def _folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(OBS_FILE)))

# ====================================================================== ui_app_dtn.py ===
class AppDtn:
    def dtn_forecast(self):
        """El último pronóstico importado (se lee una vez del disco)."""
        if not hasattr(self, "_dtn"):
            self._dtn = dtn_load()
        return self._dtn

    def dtn_redraw(self):
        if self.raw is not None:
            try:
                self.render(self._build(self.raw, (self.st.data or {}).get("metar")))
            except Exception as e:                           # noqa: BLE001
                self.note(f"DTN forecast: {str(e)[:80]}")
        for s in self.sections():
            s.chart._ckey = None
            s.chart.update()

    def dtn_import(self, path=None):
        """Elegir el PDF de DTN, leerlo y usarlo. Si falta «pypdf», se instala primero."""
        if not path:
            start = self.st.cfg.get("dtn_dir") or os.path.join(os.path.expanduser("~"), "Downloads")
            path, _ = QFileDialog.getOpenFileName(None, "DTN forecast (PDF)", start, "PDF (*.pdf)")
        if not path:
            return
        try:
            import pypdf  # noqa: F401
        except ImportError:
            self.note("Installing PDF support (pypdf)…")

            def inst():
                try:
                    self.pip_install("pypdf")
                    self.bus.call.emit(lambda: self.dtn_import(path))
                except Exception as e:                       # noqa: BLE001
                    msg = str(e)[:160]
                    self.bus.call.emit(lambda: self.note(msg))
            threading.Thread(target=inst, daemon=True).start()
            return
        try:
            F = parse_dtn(pdf_text(path))
        except Exception as e:                               # noqa: BLE001
            F = None
            print(f"DTN import error: {e!r}", file=sys.stderr)
        if not F:
            self.note("This PDF was not recognised as a DTN fixed-location forecast")
            return
        F["file"] = os.path.basename(path)
        try:
            dtn_save(F)
        except OSError:
            pass
        self._dtn = F
        c = self.st.cfg
        c["dtn_dir"] = os.path.dirname(path)
        c["dtn_src"] = "dtn"
        self.save()
        self.dtn_redraw()
        iss = time.strftime("%d %b %H:%M UTC", time.gmtime(F["issued"])) if F.get("issued") else "?"
        self.note(f"DTN {F.get('name', '')}: {len(F['rows'])} rows, issued {iss}")

    def set_dtn_src(self, src):
        self.st.cfg["dtn_src"] = src
        self.save()
        self.dtn_redraw()

    def set_dtn_compare(self, on):
        self.st.cfg["dtn_compare"] = bool(on)
        self.save()
        self.dtn_redraw()

    def dtn_remove(self):
        self._dtn = None
        try:
            os.remove(DTN_FILE)
        except OSError:
            pass
        self.dtn_redraw()

    def dtn_situation(self):
        DtnInfoDialog.open(self)


class DtnInfoDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "DTN forecast")
        F = app.dtn_forecast() or {}
        c = app.st.cfg
        self.add(self.label(f"DTN forecast · {F.get('name', '')}", "title"))
        iss = time.strftime("%d %B %Y, %H:%M UTC", time.gmtime(F["issued"])) if F.get("issued") else "?"
        rows = F.get("rows") or []
        end = time.strftime("%d %B %H:%M UTC", time.gmtime(rows[-1]["t"])) if rows else "?"
        dist = (f"{km(c['lat'], c['lon'], F['lat'], F['lon']):.0f} km from the current point"
                if None not in (c.get("lat"), F.get("lat")) else "")
        pos = fpos(F["lat"], F["lon"]) if F.get("lat") is not None else ""
        self.add(self.label(f"{F.get('project', '')}\nIssued {iss} · valid until {end}\n"
                            f"Forecast point: {pos} · {dist}\nFile: {F.get('file', '')}", "hint"))
        self.add(self.label("Meteorological situation", "bold"))
        lab = self.add(self.label(F.get("situation") or "—", wrap=True))
        lab.setMinimumWidth(560)
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.add(self.label("The forecast is for that fixed point, not for the vessel position. Wind, waves and "
                            "current come from the PDF;\nthe tide does not (the PDF has no tide). Directions come "
                            "in 16 compass points (steps of 22.5°).", "hint"))
        self.buttons([("Close", self.close, True)])

# ====================================================================== ui_app_udp.py ===
"""Parte de App — Salida de datos por UDP, cada segundo.

Varias salidas, cada una a su IP:puerto, con los datos elegidos y en el orden elegido. Formato de línea:
  · solo valores:   $PMETO,9.7,2,0.46,201,0.4,2.53*5C
  · con etiquetas:  $PMETO,WSPD=9.7,WDIR=2,CSPD=0.46,CDIR=201,HS=0.4,TIDE=2.53*1F
La cabecera (p. ej. $PMETO) y el checksum NMEA (*hh) son opcionales. Dato que falta: campo vacío.
Unidades fijas: nudos, metros, segundos, grados (viento y olas: DE dónde vienen; corriente: HACIA dónde va).
"""
import html
import os
import socket


# (clave, etiqueta corta, nombre en el diálogo, decimales)
UDP_FIELDS = (
    ("time", "TIME", "Time UTC (hhmmss)", None),
    ("date", "DATE", "Date UTC (ddmmyy)", None),
    ("lat", "LAT", "Latitude of the point (°)", 5),
    ("lon", "LON", "Longitude of the point (°)", 5),
    ("wind_spd", "WSPD", "Wind speed (kn)", 1),
    ("wind_dir", "WDIR", "Wind direction, from (°)", 0),
    ("gust", "GUST", "Wind gusts (kn)", 1),
    ("cur_spd", "CSPD", "Current speed, total (kn)", 2),
    ("cur_dir", "CDIR", "Current direction, towards (°)", 0),
    ("tidal_spd", "TSPD", "Tidal current speed (kn)", 2),
    ("tidal_dir", "TDIR", "Tidal current direction, towards (°)", 0),
    ("hs", "HS", "Waves Hs, total sea (m)", 2),
    ("tp", "TP", "Waves period (s)", 1),
    ("wave_dir", "WVDIR", "Waves direction, from (°)", 0),
    ("swell_h", "SWH", "Swell height (m)", 2),
    ("swell_tp", "SWP", "Swell period (s)", 1),
    ("swell_dir", "SWDIR", "Swell direction, from (°)", 0),
    ("wsea_h", "WSH", "Wind sea height (m)", 2),
    ("wsea_dir", "WSDIR", "Wind sea direction, from (°)", 0),
    ("tide", "TIDE", "Tide height (m)", 2),
    ("tide_rate", "TRATE", "Tide rate (m/h, + rising)", 2),
)
UDP_FIELD = {k: (tag, name, nd) for k, tag, name, nd in UDP_FIELDS}
UDP_DEFAULT_FIELDS = ["wind_spd", "wind_dir", "cur_spd", "cur_dir", "hs", "tide"]
UDP_PORT0 = 10120


def udp_new(n=1, port=UDP_PORT0):
    return {"on": False, "name": f"Output {n}", "host": "127.0.0.1", "port": port, "header": "$PMETO",
            "labels": False, "checksum": True, "fields": list(UDP_DEFAULT_FIELDS)}


def udp_values(d, t, cfg):
    """Todos los datos en el instante t, sacados de las mismas curvas que los gráficos y el mapa."""
    v = {"time": time.strftime("%H%M%S", time.gmtime(t)), "date": time.strftime("%d%m%y", time.gmtime(t)),
         "lat": cfg.get("lat"), "lon": cfg.get("lon")}
    if not d:
        return v
    ws = d.get("wind_series") or []
    v["wind_spd"] = at([(r[0], r[1]) for r in ws], t)
    v["wind_dir"] = dir_interp([(r[0], r[2]) for r in ws], t)
    v["gust"] = at([(r[0], r[3]) for r in ws], t)
    cs = d.get("cur_series") or []
    for i, (ks, kd) in ((1, ("cur_spd", "cur_dir")), (2, ("tidal_spd", "tidal_dir"))):
        rows = [(r[0], r[i]) for r in cs if len(r) > i and r[i]]
        v[ks] = at([(a, b[0]) for a, b in rows], t)
        v[kd] = dir_interp([(a, b[1]) for a, b in rows], t)
    wv = d.get("wave_series") or []
    for key, i in (("hs", 1), ("wave_dir", 2), ("tp", 3), ("wsea_h", 4), ("wsea_dir", 5),
                   ("swell_h", 6), ("swell_dir", 7), ("swell_tp", 8)):
        rows = [(r[0], r[i]) for r in wv if len(r) > i]
        v[key] = (dir_interp if key.endswith("_dir") else at)(rows, t)
    ts = d.get("tide_series") or []
    v["tide"] = at(ts, t)
    t2 = at(ts, t + 1800)
    v["tide_rate"] = None if v["tide"] is None or t2 is None else (t2 - v["tide"]) * 2
    return v


UDP_SEND_EVERY = ((1, "every second"), (10, "every 10 s"), (60, "every minute"), (300, "every 5 min"),
                  (900, "every 15 min"), (1800, "every 30 min"))
UDP_LOG_EVERY = ((60, "every minute"), (300, "every 5 min"), (900, "every 15 min"), (1800, "every 30 min"))


def udp_every(o, what):
    """Cada cuántos segundos se envía («send», 1 s por defecto) o se guarda en el texto («log», 5 min)."""
    opts, dflt = (UDP_SEND_EVERY, 1) if what == "send" else (UDP_LOG_EVERY, 300)
    try:
        v = int(o.get("every" if what == "send" else "log_every") or dflt)
    except (TypeError, ValueError):
        v = dflt
    return v if v in [x for x, _t in opts] else dflt


def nmea_checksum(body):
    cs = 0
    for ch in body.encode("ascii", "replace"):
        cs ^= ch
    return f"{cs:02X}"


def udp_line(out, vals):
    """La línea de texto de una salida (sin el fin de línea)."""
    parts = []
    for k in out.get("fields") or []:
        if k not in UDP_FIELD:
            continue
        tag, _name, nd = UDP_FIELD[k]
        x = vals.get(k)
        if x is None:
            s = ""
        elif isinstance(x, str):
            s = x
        else:
            s = f"{x:.{nd}f}" if nd else f"{round(x) % 360 if k.endswith('_dir') else round(x)}"
        parts.append(f"{tag}={s}" if out.get("labels") else s)
    head = (out.get("header") or "").strip()
    line = ",".join(([head] if head else []) + parts)
    if out.get("checksum"):
        body = line[1:] if line[:1] in "$!" else line
        line += "*" + nmea_checksum(body)
    return line


BROADCAST = "255.255.255.255"


def local_subnets():
    """[(ip, máscara)] de las tarjetas de red con IPv4 de este PC (sin 127.x ni 169.254.x)."""
    import struct
    out = []
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class Row(ctypes.Structure):
                _fields_ = [("addr", wintypes.DWORD), ("index", wintypes.DWORD), ("mask", wintypes.DWORD),
                            ("bcast", wintypes.DWORD), ("reasm", wintypes.DWORD), ("unused", wintypes.USHORT),
                            ("type", wintypes.USHORT)]
            fn = ctypes.windll.iphlpapi.GetIpAddrTable
            size = wintypes.ULONG(0)
            fn(None, ctypes.byref(size), False)
            buf = ctypes.create_string_buffer(size.value)
            if fn(buf, ctypes.byref(size), False) == 0:
                n = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0]
                rows = ctypes.cast(ctypes.addressof(buf) + 4, ctypes.POINTER(Row))
                for k in range(n):
                    out.append((socket.inet_ntoa(struct.pack("<I", rows[k].addr)),
                                socket.inet_ntoa(struct.pack("<I", rows[k].mask))))
        else:
            import fcntl
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            for _i, name in socket.if_nameindex():
                req = struct.pack("256s", name.encode()[:15])
                try:
                    ip = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x8915, req)[20:24])      # SIOCGIFADDR
                    mask = socket.inet_ntoa(fcntl.ioctl(s.fileno(), 0x891b, req)[20:24])    # SIOCGIFNETMASK
                except OSError:
                    continue
                out.append((ip, mask))
            s.close()
    except Exception:                                    # noqa: BLE001
        pass
    return [(ip, m) for ip, m in out if not ip.startswith(("127.", "169.254.", "0."))]


def subnet_broadcasts():
    """Las direcciones de difusión de cada red de este PC (p. ej. 10.11.10.255). Windows manda
    255.255.255.255 solo por UNA tarjeta (a menudo la equivocada): así sale por todas."""
    import struct
    res = []
    for ip, mask in local_subnets():
        a, m = struct.unpack("!I", socket.inet_aton(ip))[0], struct.unpack("!I", socket.inet_aton(mask))[0]
        b = socket.inet_ntoa(struct.pack("!I", (a & m) | (~m & 0xFFFFFFFF)))
        if b not in res and m != 0xFFFFFFFF:
            res.append(b)
    return res


def udp_targets(o):
    """Direcciones reales a las que se envía una salida."""
    host = str(o.get("host") or "127.0.0.1").strip()
    if host == BROADCAST:
        return subnet_broadcasts() or [BROADCAST]
    return [host]


def udp_fmt(o):
    if o.get("labels"):
        return "labels"
    return "nmea" if (o.get("header") or o.get("checksum")) else "values"


def udp_set_fmt(o, fmt, header=None):
    o["labels"] = fmt == "labels"
    o["checksum"] = fmt == "nmea"
    o["header"] = ((header or "").strip() or "$PMETO") if fmt == "nmea" else ""


class AppUdp:
    """Parte de App: envía las salidas UDP encendidas cada segundo (lo llama el reloj de la app)."""

    def udp_outs(self):
        return [o for o in (self.st.cfg.get("udp_outs") or []) if isinstance(o, dict)]

    def udp_listen(self, fn, on=True):
        """Quien quiera ver lo que sale (el monitor del diálogo): fn(hora, nombre, destino, línea, error)."""
        ls = self.__dict__.setdefault("_udp_listeners", [])
        if on and fn not in ls:
            ls.append(fn)
        elif not on and fn in ls:
            ls.remove(fn)

    def udp_paint(self, err=False):
        outs = [o for o in self.udp_outs() if o.get("on")]
        try:
            self.win.header.paint_udp(outs, err, any(o.get("log") for o in outs))
        except AttributeError:                           # (aún sin ventana)
            pass

    def udp_log_dir(self):
        d = self.st.cfg.get("udp_log_dir")
        if not d:
            docs = os.path.join(os.path.expanduser("~"), "Documents")
            d = os.path.join(docs if os.path.isdir(docs) else os.path.expanduser("~"), "Metocean UDP")
        return d

    def udp_log_file(self, o, t=None):
        """Un archivo por salida y por día: «Output 1_2026-11-25.txt»."""
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in (o.get("name") or "Output")).strip()
        return os.path.join(self.udp_log_dir(), f"{safe or 'Output'}_{time.strftime('%Y-%m-%d', time.localtime(t))}.txt")

    def udp_log(self, o, line, t):
        """Guarda la línea con la fecha y hora del PC (texto plano, una línea cada «log_every»)."""
        path = self.udp_log_file(o, t)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8", newline="\r\n") as f:
            if new:
                off = -time.altzone if time.localtime(t).tm_isdst > 0 else -time.timezone
                f.write(f"# Metocean UDP output «{o.get('name')}» · time = PC local time "
                        f"(UTC{off // 3600:+03d}:{abs(off) % 3600 // 60:02d})\n")
            f.write(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) + "\t" + line + "\n")

    def udp_due(self, o, what, t):
        """¿Toca enviar / guardar esta salida ahora? Cada N segundos, en horas «redondas» del reloj (las
        :00, :05, :10… con 5 min); la primera vez, enseguida (quien escucha tiene un dato desde el principio)."""
        iv = udp_every(o, what)
        if iv <= 1:
            return True
        last = self.__dict__.setdefault("_udp_slot", {})
        key = (what, o.get("name"), str(o.get("host")), o.get("port"))
        slot = int((t + pc_utc_offset(t)) // iv)        # (en hora local: las :00, :15, :30, :45 del PC)
        if last.get(key) == slot:
            return False
        last[key] = slot
        return True

    def udp_tick(self):
        outs = [o for o in self.udp_outs() if o.get("on")]
        if not outs:
            if getattr(self.win.header, "udpl", None) is not None and self.win.header.udpl.isVisible():
                self.udp_paint()
            return
        live = {(o.get("name"), str(o.get("host")), o.get("port")) for o in outs}
        slots = self.__dict__.setdefault("_udp_slot", {})
        for k in [k for k in slots if k[1:] not in live]:     # parada: al volver a enviar, sale enseguida
            del slots[k]
        if getattr(self, "_udp_sock", None) is None:
            self._udp_open()
        t = time.time()
        vals = udp_values(self.st.data, t, self.st.cfg)
        now = time.strftime("%H:%M:%S", time.localtime(t))
        failed = False
        for o in outs:
            send = self.udp_due(o, "send", t)
            save = bool(o.get("log")) and self.udp_due(o, "log", t)
            if not (send or save):
                continue
            line, err, dests = "", None, []
            targets = udp_targets(o) if send else []
            try:
                line = udp_line(o, vals)
                msg = (line + "\r\n").encode("ascii", "replace")
                port = int(o.get("port"))
                if save:
                    try:
                        self.udp_log(o, line, t)
                    except OSError as e:
                        err = f"can't save to file: {e}"
                # Cada destino por separado: si una red no deja enviar (la de la VPN, un cable suelto),
                # las demás redes y las demás salidas siguen recibiendo.
                bad = []
                for h in targets:
                    if getattr(self, "_udp_sock", None) is None:
                        self._udp_open()
                    try:
                        self._udp_sock.sendto(msg, (h, port))
                        dests.append(h)
                    except BlockingIOError:                # (cola llena un instante: la próxima línea sale)
                        dests.append(h)
                    except OSError as e:
                        bad.append(f"{h}: {e.strerror or e}")
                        if getattr(e, "winerror", None) in (10038, 10009) or getattr(e, "errno", None) == 9:
                            self.udp_close()               # (socket inservible tras suspender: uno nuevo)
                if bad and not dests:
                    err = "; ".join(bad)
                elif bad:                                  # unas sí y otras no: aviso en el monitor
                    seen = self.__dict__.setdefault("_udp_bad_t", {})    # (como mucho cada 30 s)
                    key = (o.get("name"), tuple(bad))
                    if t - seen.get(key, 0) >= 30:
                        seen[key] = t
                        for fn in list(getattr(self, "_udp_listeners", [])):
                            try:
                                fn(now, o.get("name") or "", "some networks", "", "not sent to " + "; ".join(bad))
                            except RuntimeError:
                                self.udp_listen(fn, False)
            except (ValueError, TypeError, OverflowError) as e:   # (puerto o dato imposible: solo esta salida)
                err = str(e)
            failed = failed or bool(err)
            dest = (", ".join(dests or targets) + f" : {o.get('port')}") if send else "text file only"
            for fn in list(getattr(self, "_udp_listeners", [])):
                try:
                    fn(now, o.get("name") or "", dest, line, err)
                except RuntimeError:                       # (el monitor ya se cerró)
                    self.udp_listen(fn, False)
        self.udp_paint(failed)

    def _udp_open(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.setblocking(False)
        self._udp_sock = s

    def udp_close(self):
        s = getattr(self, "_udp_sock", None)
        if s is not None:
            try:
                s.close()
            except OSError:
                pass
            self._udp_sock = None

    def udp_settings(self):
        UdpDialog.open(self)


class UdpDialog(Dialog):
    """Salida UDP, lo más simple posible: a quién, en qué formato, qué datos; y un monitor con un solo
    botón para enviar / parar. Todo se aplica al momento."""
    DEST = (("pc", "This PC"), ("all", "All PCs on the network"), ("one", "One PC (IP address)"))
    FMT = (("nmea", "NMEA sentence    $PMETO,15.6,15,0.23*4C"), ("values", "Values only    15.6,15,0.23"),
           ("labels", "With labels    WSPD=15.6,WDIR=15"))

    def __init__(self, app):
        import copy
        super().__init__(app, "UDP data output")
        app.st.cfg.pop("udp_paused", None)               # (versión anterior: «Stop» general)
        self.outs = copy.deepcopy(app.udp_outs()) or [udp_new()]
        self.idx = 0
        self._loading = False
        self.add(self.label("Send data to other programs", "title"))
        self.add(self.label("One line with the values of now, as often as you choose.", "hint"))
        self.lay.addSpacing(4)

        row = QHBoxLayout()                              # salidas (casi siempre una sola)
        self.combo = QComboBox()
        row.addWidget(self.combo, 1)
        self.add_b = self.small_btn("+", "Add another output", self.new)
        self.del_b = self.small_btn("✕", "Delete this output", self.delete)
        row.addWidget(self.add_b)
        row.addWidget(self.del_b)
        self.add(row)

        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        g.addWidget(self.label("Send to"), 0, 0)
        self.dest = QComboBox()
        for _k, t in self.DEST:
            self.dest.addItem(t)
        g.addWidget(self.dest, 0, 1)
        self.host = QLineEdit()
        self.host.setPlaceholderText("e.g. 10.11.10.25")
        g.addWidget(self.host, 0, 2)
        g.addWidget(self.label("Port"), 0, 3)
        self.port = QLineEdit()
        self.port.setMaximumWidth(70)
        g.addWidget(self.port, 0, 4)
        g.addWidget(self.label("Format"), 1, 0)
        self.fmt = QComboBox()
        for _k, t in self.FMT:
            self.fmt.addItem(t)
        g.addWidget(self.fmt, 1, 1, 1, 2)
        self.hdr_l = self.label("Header")
        g.addWidget(self.hdr_l, 1, 3)
        self.header = QLineEdit()
        self.header.setMinimumWidth(90)
        self.header.setMaximumWidth(110)
        g.addWidget(self.header, 1, 4)
        g.addWidget(self.label("Send"), 2, 0)
        self.every = QComboBox()
        for _v, t_ in UDP_SEND_EVERY:
            self.every.addItem(t_)
        self.every.setToolTip("Every second: the program that listens always has the latest value at hand\n"
                              "(best if it records on a hot key). Minutes: on the clock (:00, :15, :30…),\n"
                              "and one line straight away when sending starts.")
        g.addWidget(self.every, 2, 1, 1, 2)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(2, 1)
        self.add(g)

        self.add(self.label("Data  ·  tick what you want, drag to change the order", "bold"))
        self.lst = QListWidget()
        self.lst.setDragDropMode(QAbstractItemView.InternalMove)
        self.lst.setMinimumHeight(190)
        self.add(self.lst, 1)
        lr = QHBoxLayout()                               # guardar en texto plano (con la hora)
        self.log = QCheckBox("Also save to a text file")
        lr.addWidget(self.log)
        self.log_every = QComboBox()
        for _v, t_ in UDP_LOG_EVERY:
            self.log_every.addItem(t_)
        self.log_every.setToolTip("How often a line is written to the text file (on the clock: :00, :05…)")
        lr.addWidget(self.log_every)
        self.log_l = QLabel("")
        self.log_l.setObjectName("hint")
        self.log_l.setTextFormat(Qt.RichText)
        self.log_l.linkActivated.connect(self.log_link)
        lr.addWidget(self.log_l, 1)
        self.add(lr)
        self.msg = self.add(self.label("", "hint", wrap=True))

        row = QHBoxLayout()                              # el único botón grande: enviar / parar
        self.go_b = QPushButton()
        self.go_b.setCursor(Qt.PointingHandCursor)
        self.go_b.setMinimumHeight(34)
        self.go_b.setMinimumWidth(150)
        self.go_b.clicked.connect(self.toggle_send)
        row.addWidget(self.go_b)
        self.state = self.label("", wrap=True)
        row.addWidget(self.state, 1)
        self.add(row)
        self.term = QPlainTextEdit()
        self.term.setReadOnly(True)
        self.term.setMaximumBlockCount(300)
        self.term.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.term.setMinimumHeight(130)
        self.term.setPlaceholderText("Lines sent will appear here.")
        self._term_css()
        self.add(self.term, 1)
        self.buttons([("Close", self.close, False)])

        self.fill_combo()
        self.load(0)
        self.combo.currentIndexChanged.connect(self.pick)
        self.dest.currentIndexChanged.connect(lambda _i: self.changed())
        self.fmt.currentIndexChanged.connect(lambda _i: self.changed())
        self.log.toggled.connect(lambda _v: self.changed())
        self.every.currentIndexChanged.connect(lambda _i: self.changed())
        self.log_every.currentIndexChanged.connect(lambda _i: self.changed())
        for w in (self.host, self.port, self.header):
            w.textEdited.connect(lambda _t: self.changed(delay=True))
        self.lst.itemChanged.connect(lambda _i: self.changed())
        self.lst.model().rowsMoved.connect(lambda *_a: self.changed())
        self._apply_t = QTimer(self, singleShot=True, interval=600, timeout=self.apply)
        app.udp_listen(self.on_sent)
        self.destroyed.connect(lambda *_a, a=app, f=self.on_sent: a.udp_listen(f, False))

    # ------------------------------------------------------------------ piezas
    def small_btn(self, text, tip, fn):
        b = QPushButton(text)
        b.setToolTip(tip)
        b.setFixedWidth(34)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(fn)
        return b

    def title_of(self, o):
        dest = {"127.0.0.1": "this PC", BROADCAST: "all PCs"}.get(str(o.get("host")), str(o.get("host")))
        return f"{o.get('name') or 'Output'}  ·  {dest} : {o.get('port')}  ·  {'sending' if o.get('on') else 'stopped'}"

    def fill_combo(self):
        self.combo.blockSignals(True)
        self.combo.clear()
        for o in self.outs:
            self.combo.addItem(self.title_of(o))
        self.combo.setCurrentIndex(self.idx)
        self.combo.blockSignals(False)
        self.del_b.setEnabled(len(self.outs) > 1)

    # ------------------------------------------------------------------ cargar / leer
    def load(self, i):
        self._loading = True
        try:
            self.idx = i
            o = self.outs[i]
            host = str(o.get("host") or "127.0.0.1")
            k = "pc" if host == "127.0.0.1" else "all" if host == BROADCAST else "one"
            self.dest.setCurrentIndex([d for d, _t in self.DEST].index(k))
            self.host.setText("" if k != "one" else host)
            self.port.setText(str(o.get("port") or UDP_PORT0))
            f = udp_fmt(o)
            self.fmt.setCurrentIndex([x for x, _t in self.FMT].index(f))
            self.header.setText(o.get("header") or "$PMETO")
            self.lst.clear()
            chosen = [x for x in (o.get("fields") or []) if x in UDP_FIELD]
            for x in chosen + [x for x, *_r in UDP_FIELDS if x not in chosen]:
                tag, name, _nd = UDP_FIELD[x]
                it = QListWidgetItem(name)
                it.setToolTip(f"Label: {tag}")
                it.setData(Qt.UserRole, x)
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled)
                it.setCheckState(Qt.Checked if x in chosen else Qt.Unchecked)
                self.lst.addItem(it)
            self.log.setChecked(bool(o.get("log")))
            self.every.setCurrentIndex([v for v, _t in UDP_SEND_EVERY].index(udp_every(o, "send")))
            self.log_every.setCurrentIndex([v for v, _t in UDP_LOG_EVERY].index(udp_every(o, "log")))
            self.term.clear()
            self.show_fields()
            self.paint_send()
        finally:
            self._loading = False

    def show_fields(self):
        self.log_every.setVisible(self.log.isChecked())
        if self.log.isChecked():
            path = self.app.udp_log_file(self.current())
            self.log_l.setText(f"<span style='color:{COL['dim']}'>{html.escape(os.path.basename(path))}</span> · "
                               f"<a href='open' style='color:{COL['wave']}'>open folder</a> · "
                               f"<a href='change' style='color:{COL['wave']}'>change</a>")
            self.log_l.setToolTip(path)
        else:
            self.log_l.setText("")
        one = self.dest.currentIndex() == 2
        self.host.setVisible(one)
        nmea = self.fmt.currentIndex() == 0
        self.hdr_l.setVisible(nmea)
        self.header.setVisible(nmea)

    def current(self):
        o = dict(self.outs[self.idx])
        k = self.DEST[self.dest.currentIndex()][0]
        o["host"] = {"pc": "127.0.0.1", "all": BROADCAST}.get(k, self.host.text().strip())
        try:
            o["port"] = int(self.port.text().strip())
        except ValueError:
            o["port"] = None
        udp_set_fmt(o, self.FMT[self.fmt.currentIndex()][0], self.header.text())
        o["fields"] = [self.lst.item(i).data(Qt.UserRole) for i in range(self.lst.count())
                       if self.lst.item(i).checkState() == Qt.Checked]
        o["log"] = self.log.isChecked()
        o["every"] = UDP_SEND_EVERY[self.every.currentIndex()][0]
        o["log_every"] = UDP_LOG_EVERY[self.log_every.currentIndex()][0]
        return o

    def log_link(self, what):
        from PySide6.QtGui import QDesktopServices
        d = self.app.udp_log_dir()
        if what == "change":
            new = QFileDialog.getExistingDirectory(self, "Folder for the text files", d)
            if new:
                self.app.st.cfg["udp_log_dir"] = new
                self.app.save()
                self.show_fields()
            return
        os.makedirs(d, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def problem(self, o):
        if o["port"] is None or not 1 <= o["port"] <= 65535:
            return "Port: a number from 1 to 65535."
        try:
            socket.inet_aton(o["host"])
            if o["host"].count(".") != 3:
                raise OSError
        except OSError:
            return "Write the IP address of the PC (e.g. 10.11.10.25)." if o["host"] else \
                "Write the IP address of the PC that will receive the data."
        if not o["fields"]:
            return "Tick at least one value."
        return None

    # ------------------------------------------------------------------ aplicar (al momento)
    def changed(self, delay=False):
        if self._loading:
            return
        self.show_fields()
        if delay:
            self._apply_t.start()
        else:
            self.apply()

    def apply(self):
        """Lo que se ve es lo que sale: se guarda en cuanto es válido."""
        import copy
        o = self.current()
        err = self.problem(o)
        if err:
            say(self.msg, err, COL["err"])
            self.paint_send(blocked=True)
            return False
        self.outs[self.idx] = o
        self.app.st.cfg["udp_outs"] = copy.deepcopy(self.outs)
        self.app.save()
        say(self.msg, "")
        self.combo.setItemText(self.idx, self.title_of(o))
        self.paint_send()
        self.app.udp_paint()
        return True

    def go(self, close=True):                            # (compatibilidad)
        ok = self.apply()
        if ok and close:
            self.close()
        return ok

    def closeEvent(self, e):
        if self._apply_t.isActive():
            self._apply_t.stop()
            self.apply()
        super().closeEvent(e)

    # ------------------------------------------------------------------ enviar / parar
    def toggle_send(self):
        o = self.outs[self.idx]
        if not o.get("on") and not self.apply():
            return
        o = self.outs[self.idx]
        o["on"] = not o.get("on")
        self.apply()
        self.term.appendHtml(f"<span style='color:{COL['cur']}'>{time.strftime('%H:%M:%S')}  "
                             + ("▶ started" if o["on"] else "■ stopped") + "</span>")

    def _term_css(self):
        self.term.setStyleSheet(f"QPlainTextEdit {{ background: {COL['term']}; color: {COL['tide']};"
                                f" border: 1px solid {COL['line']}; border-radius: 4px;"
                                " font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 12px; }")

    def retheme(self):
        """Cambio de paleta con la ventana abierta."""
        self._term_css()
        self.paint_send()

    def paint_send(self, blocked=False):
        o = self.outs[self.idx]
        on = bool(o.get("on"))
        self.go_b.setText("■  Stop sending" if on else "▶  Start sending")
        self.go_b.setStyleSheet(f"QPushButton {{ background: {theme_color('#6b2323' if on else '#1f6b3d')};"
                                f" color: {COL['hi'] if THEME['name'] == 'night' else '#ffffff'}; font-weight: bold; }}"
                                f"QPushButton:hover {{ background: {theme_color('#8a2d2d' if on else '#2a8a50')}; }}")
        self.go_b.setEnabled(on or not blocked)
        if on:
            dests = udp_targets(o)
            say(self.state, "Sending every second to " + ", ".join(dests) + f"  port {o.get('port')}", COL["ok"])
            if str(o.get("host")) != "127.0.0.1" and not blocked:
                say(self.msg, f"Nothing arrives on the other PC? Its Windows firewall must let in UDP port "
                              f"{o.get('port')} (data from this PC to itself does not need it).", COL["dim"])
        else:
            say(self.state, "Not sending.", COL["dim"])

    def on_sent(self, hhmmss, name, dest, line, err):
        if name != (self.outs[self.idx].get("name") or ""):
            return                                       # (el monitor muestra la salida elegida)
        if err:
            self.term.appendHtml(f"<span style='color:{COL['err']}'>{hhmmss}  ✕ {html.escape(dest)}  "
                                 f"{html.escape(err)}</span>")
        else:
            self.term.appendHtml(f"<span style='color:{COL['dim']}'>{hhmmss}</span>  {html.escape(line)}")

    # ------------------------------------------------------------------ varias salidas
    def pick(self, i):
        if i < 0 or i == self.idx:
            return
        self._apply_t.stop()
        self.apply()
        self.load(i)

    def new(self):
        self._apply_t.stop()
        self.apply()
        used = {o.get("port") for o in self.outs}
        port = UDP_PORT0
        while port in used:
            port += 1
        names = {o.get("name") for o in self.outs}
        n = len(self.outs) + 1
        while f"Output {n}" in names:
            n += 1
        self.outs.append(udp_new(n, port))
        self.idx = len(self.outs) - 1
        self.fill_combo()
        self.load(self.idx)
        self.apply()

    def delete(self):
        import copy
        if len(self.outs) <= 1:
            return
        self.outs.pop(self.idx)
        self.idx = min(self.idx, len(self.outs) - 1)
        self.app.st.cfg["udp_outs"] = copy.deepcopy(self.outs)
        self.app.save()
        self.fill_combo()
        self.load(self.idx)
        self.app.udp_paint()

# ====================================================================== ui_trace.py ===
import collections
import functools
import time

from PySide6.QtCore import qVersion
from PySide6.QtGui import QKeySequence

REPORT_DIR = os.path.join(os.path.expanduser("~"), "Metocean_reports")
KEEP_S = 30
HOTKEY_TEXT = "Ctrl+Shift+F12"

APP_CALLS = ("set_map", "map_show", "map_only", "map_minimize", "map_restore", "arrange_map", "map_moved_by_user",
             "set_map_docked", "map_peek_beside", "set_compact", "set_compact_peek", "toggle_quad", "set_layout",
             "dock_right", "reset_sizes", "minimize", "set_topmost", "set_alt_tab", "toggle_float", "header_button",
             "on_box_state", "set_linked", "set_alpha", "set_strip_alpha", "set_theme_mode", "enter_compact",
             "exit_compact", "place_right", "map_leave_full", "taskbar_activation")
MAP_CALLS = ("toggle_full", "leave_full", "set_round", "start_rim", "end_rim", "_side_check")
STRIP_CALLS = ("expand", "expand_map", "collapse_now")
CFG_KEYS = ("layout", "compact", "compact_layout", "compact_peek", "quad", "map_on", "map_round", "topmost", "alt_tab",
            "alt_tab_hide", "alpha", "strip_alpha", "theme", "linked")


def _short(v):
    if isinstance(v, QEvent):
        return type(v).__name__
    s = repr(v)
    return s if len(s) <= 60 else s[:57] + "…"


def _rect(r):
    return f"({r.x()},{r.y()} {r.width()}×{r.height()})"


class WinTrace(QObject):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.ev = collections.deque()
        self.t0 = time.time()
        self._last = {}
        self._wrapped = set()
        for n in APP_CALLS:
            self._wrap(app, n, "app")
        app.qapp.installEventFilter(self)
        self.timer = QTimer(self, interval=200, timeout=self.sample)
        self.timer.start()
        self._hot = None
        QTimer.singleShot(1500, self._register_hotkey)

    # ----------------------------------------------------------------------------- registro
    def add(self, kind, text):
        now = time.time()
        self.ev.append((now, kind, text))
        while self.ev and now - self.ev[0][0] > KEEP_S:
            self.ev.popleft()

    def _wrap(self, obj, name, who):
        key = (id(obj), name)
        if key in self._wrapped or not hasattr(obj, name):
            return
        orig = getattr(obj, name)

        @functools.wraps(orig)
        def w(*a, **k):
            args = ", ".join([_short(x) for x in a] + [f"{kk}={_short(vv)}" for kk, vv in k.items()])
            self.add("CALL", f"{who}.{name}({args})")
            return orig(*a, **k)
        setattr(obj, name, w)
        self._wrapped.add(key)

    def windows(self):
        app = self.app
        out = [("box", app.win)]
        if app.map_win is not None:
            out.append(("map", app.map_win))
        st = getattr(app, "strip", None)
        if st is not None:
            out.append(("strip", st))
        for k, fw in app.floats.items():
            out.append((f"float:{k}", fw))
        return out

    def state(self, name, w):
        try:
            g = w.frameGeometry()
            s = f"{_rect(g)} {'visible' if w.isVisible() else 'hidden'}" + (" MINIMIZED" if w.isMinimized() else "")
            if name == "map":
                app = self.app
                s += (" round" if w.round_on() else " square") + (" MINI" if w.is_mini() else "")
                s += " FULL" if getattr(w, "_pre_full", None) is not None else ""
                s += " free" if app.map_free_rect() is not None else f" docked:{app.st.cfg.get(app.map_key('map_side'), 'auto')}"
            if sys.platform == "win32":
                pass  # (from ui_windows import win_is_topmost: ya incluido)
                s += " TOPMOST" if win_is_topmost(w) else ""
            return s
        except Exception as ex:                          # noqa: BLE001
            return f"(error: {ex})"

    def mode(self):
        app, c = self.app, self.app.st.cfg
        return (f"compact={bool(c.get('compact'))} peek={c.get('compact_peek', 'box')} quad={bool(c.get('quad'))} "
                f"layout={c.get('layout', 'vertical')} map_only={bool(getattr(app, '_map_only', False))} "
                f"map_min={bool(getattr(app, '_map_min', False))} topmost={bool(c.get('topmost', True))} "
                f"alt_tab={bool(c.get('alt_tab', True))} active={QApplication.activeWindow().windowTitle() if QApplication.activeWindow() else '-'}")

    def sample(self):
        app = self.app
        if app.map_win is not None:
            for n in MAP_CALLS:
                self._wrap(app.map_win, n, "map")
        st = getattr(app, "strip", None)
        if st is not None:
            for n in STRIP_CALLS:
                self._wrap(st, n, "strip")
        for name, w in self.windows():
            s = self.state(name, w)
            if self._last.get(name) != s:
                self._last[name] = s
                self.add("WIN", f"{name}: {s}")
        m = self.mode()
        if self._last.get("_mode") != m:
            self._last["_mode"] = m
            self.add("MODE", m)

    def _which(self, obj):
        try:
            top = obj.window()
        except Exception:                                # noqa: BLE001
            return None
        for name, w in self.windows():
            if w is top:
                return name
        return None

    def eventFilter(self, obj, e):
        t = e.type()
        if t in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick, QEvent.Wheel) \
                and isinstance(obj, QWidget):
            try:
                gp = e.globalPosition().toPoint()
                key = (int(t), gp.x(), gp.y(), e.timestamp())
                if key != getattr(self, "_last_mouse", None):     # (el mismo clic pasa por el hijo y el padre)
                    self._last_mouse = key
                    name = self._which(obj)
                    if name is not None:
                        lp = obj.window().mapFromGlobal(gp)
                        what = {QEvent.MouseButtonPress: "press", QEvent.MouseButtonRelease: "release",
                                QEvent.MouseButtonDblClick: "DOUBLE-CLICK", QEvent.Wheel: "wheel"}[t]
                        btn = "" if t == QEvent.Wheel else {Qt.LeftButton: "L", Qt.RightButton: "R"}.get(e.button(), "?")
                        self.add("MOUSE", f"{what} {btn} on {name} at {lp.x()},{lp.y()} (screen {gp.x()},{gp.y()}) "
                                          f"[{type(obj).__name__}]")
            except Exception:                            # noqa: BLE001
                pass
        elif t == QEvent.KeyPress and isinstance(obj, QWidget) and obj is obj.window():
            name = self._which(obj)
            if name is not None and e.key() not in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta):
                self.add("KEY", f"{QKeySequence(e.keyCombination()).toString()} on {name}")
                if e.key() == Qt.Key_F12 and e.modifiers() & Qt.ControlModifier and e.modifiers() & Qt.ShiftModifier:
                    self.report()
                    return True
        return False

    # ------------------------------------------------------------------------------ informe
    def report(self):
        """Escribe el informe (texto + captura) y avisa dónde quedó."""
        self.sample()
        os.makedirs(REPORT_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        base = os.path.join(REPORT_DIR, f"window_report_{stamp}")
        c = self.app.st.cfg
        L = [f"{APP_NAME} {APP_VERSION} · window report · {time.strftime('%Y-%m-%d %H:%M:%S')}",
             f"Python {sys.version.split()[0]} · Qt {qVersion()} · {sys.platform}", "", "SCREENS"]
        for sc in QGuiApplication.screens():
            L.append(f"  {sc.name()}: {_rect(sc.geometry())} available {_rect(sc.availableGeometry())} "
                     f"dpr {sc.devicePixelRatio()}")
        L += ["", "SETTINGS"] + [f"  {k} = {c.get(k)!r}" for k in CFG_KEYS]
        L += [f"  {k} = {c[k]!r}" for k in sorted(c) if k.startswith(("map_free", "map_size", "map_side", "map_along"))]
        L += ["", "NOW", "  " + self.mode()] + [f"  {n}: {self.state(n, w)}" for n, w in self.windows()]
        L += ["", f"LAST {KEEP_S} SECONDS (oldest first)"]
        now = time.time()
        for t, kind, text in self.ev:
            L.append(f"  -{now - t:5.1f}s  {kind:5s} {text}")
        try:
            with open(LOG_FILE, encoding="utf-8", errors="replace") as f:     # del registro, solo los errores
                tail = f.read().splitlines()[-400:]
            errs = [x for x in tail if any(w in x for w in ("Traceback", "Error", "error", "Exception", "  File "))]
            L += ["", "ERRORS IN THE LOG (recent)"] + (["  " + x for x in errs[-40:]] or ["  (none)"])
        except Exception:                                # noqa: BLE001
            pass
        with open(base + ".txt", "w", encoding="utf-8") as f:
            f.write("\n".join(L) + "\n")
        try:
            for i, sc in enumerate(QGuiApplication.screens()):
                sc.grabWindow(0).save(base + (f"_screen{i + 1}.png" if i else ".png"))
        except Exception:                                # noqa: BLE001
            pass
        QToolTip.showText(QCursor.pos(), f"Window report saved:\n{base}.txt")
        return base + ".txt"

    # -------------------------------------------------------- atajo global (Windows): Ctrl+Shift+F12
    def _register_hotkey(self):
        if sys.platform != "win32":
            return
        try:
            self._hot = _HotkeySink(self.report)
        except Exception:                                # noqa: BLE001
            self._hot = None


class _HotkeySink(QWidget):
    """Ventana invisible que recibe el atajo global de Windows (RegisterHotKey)."""
    ID = 0x4D57

    def __init__(self, fn):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint)
        self.fn = fn
        import ctypes
        from ctypes import wintypes
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        self.ok = bool(u.RegisterHotKey(ctypes.c_void_p(int(self.winId())), self.ID, 0x0002 | 0x0004 | 0x4000, 0x7B))

    def nativeEvent(self, eventType, message):
        try:
            if bytes(eventType) == b"windows_generic_MSG":
                import ctypes
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == 0x0312 and msg.wParam == self.ID:      # WM_HOTKEY
                    QTimer.singleShot(0, self.fn)
                    return True, 0
        except Exception:                                # noqa: BLE001
            pass
        return False, 0

# ====================================================================== ui_app.py ===
import traceback


# ==================================================================== app ===
class App(AppWindow, AppData, AppView, AppMenu, AppObs, AppDtn, AppUdp):
    def __init__(self, qapp):
        self.qapp = qapp
        cfg = load_cfg()
        self.st = State(cfg)
        self.trace = WinTrace(self)                    # registro de ventanas (Ctrl+Shift+F12: informe)
        old_show = cfg.pop("show", None) or {}             # (versión anterior: dos interruptores → uno)
        for kind, comps in old_show.items():
            for comp, on in (comps or {}).items():
                if on is False:
                    cfg.setdefault("plot_off", {}).setdefault(kind, {})[comp] = True
        set_theme(self.theme_wanted())                 # día / crepúsculo / noche (antes de crear nada)
        set_cross(self.st.cfg)                         # umbrales de la mar cruzada (los del usuario)
        set_fonts(cfg.get("font", "classic"))          # letra (Appearance ▸ Font)
        qapp.setStyleSheet(tooltip_css())
        self.apply_colors(cfg.get("colors"))
        self.raw = None
        self.loading = False
        self.server = None
        self.bus = Bus()
        self.bus.data.connect(self._on_data)
        self.bus.cm.connect(self._on_cm)
        self.bus.server.connect(self._adopt_server)
        self.bus.error.connect(self._on_error)
        self.offline = False
        self._retry_t = QTimer(singleShot=True, timeout=lambda: self.refresh(force=True))
        self.bus.loc.connect(self._on_loc)
        self.bus.quit.connect(self.quit)
        self.bus.note.connect(self.note)
        self.bus.gps.connect(self._on_gps)
        self.bus.call.connect(self._call)
        self._cursor_fix = CursorFix(self)
        qapp.installEventFilter(self._cursor_fix)
        self.gps, self.gps_listener, self.gps_err = None, None, ""
        self.inst, self.aux, self.aux_err = Instruments(), {}, {}      # lo medido a bordo y sus entradas
        self.strip = None
        self.map_win = None                                # mapa de fuerzas (se crea al abrirlo)
        set_chart_hours(cfg.get("chart_hours", 24))
        self.floats, self._drag = {}, None
        self.secs = {kind: Section(kind, self) for kind in SECTION_ORDER}
        GLASS["a"] = glass_alpha(max(0.3, min(1.0, float(cfg.get("alpha", 1.0)))))   # transparencia del fondo
        GLASS["strip"] = glass_alpha(max(0.3, min(1.0, float(cfg.get("strip_alpha", cfg.get("alpha", 1.0))))))
        self.win = BoxWindow(self)
        det = cfg.get("qt_detached") or {}
        for kind in self.order():
            if kind not in det:
                self.secs[kind].setParent(self.win.dock)
        if self.horizontal() and not cfg.get("qt_geom"):
            self.place_default(self.win)
        else:
            self.place_right(self.win, initial=True)
        self.win.show()
        self._booting = True                       # (al arrancar la caja ya tiene su tamaño guardado)
        for kind in self.order():
            if kind in det:
                self._make_float(kind, QRect(*det[kind]))
        self._booting = False
        self.apply_sections()
        # reloj de las secciones: cada segundo JUSTO al cambiar el segundo del PC (un temporizador de 1000 ms
        # sin más va desfasado hasta casi 1 s y además deriva)
        self.clock = QTimer(singleShot=True, timeout=self._tick_sec)
        self.clock.setTimerType(Qt.PreciseTimer)
        self.clock.start(self._ms_to_next_second())
        self.pulse = QTimer(interval=50, timeout=self._pulse)
        self.pulse.start()
        self.auto = QTimer(interval=60000, timeout=self.auto_refresh)     # mira cada minuto si toca descargar
        self.auto.start()
        if cfg.get("gps_on"):
            self.start_gps()
        self.start_aux()
        self.init_obs()
        qapp.applicationStateChanged.connect(self._app_state)
        if cfg.get("compact"):
            QTimer.singleShot(0, self.enter_compact)
        if cfg.get("map_on"):
            QTimer.singleShot(600, lambda: self.set_map(True))
        QTimer.singleShot(0, lambda: self._start_server(background=True))   # (cierra otra copia abierta,
                                                         #  también la versión Tk; en otro hilo: no frena)
        if "lat" in cfg:
            self.show_cached()
            QTimer.singleShot(50, self.refresh)
        else:
            QTimer.singleShot(300, self.pick_location)

    # ---------------------------------------------------------- utilidades
    def _call(self, fn):
        try:
            fn()
        except RuntimeError:                  # la ventana que lo pidió ya se cerró
            pass

    def order(self):
        o = self.st.cfg.get("order")
        return list(o) if isinstance(o, list) and sorted(o) == sorted(SECTION_ORDER) else list(SECTION_ORDER)

    def enabled(self, kind):
        return kind not in (self.st.cfg.get("sections_off") or [])

    def shown_order(self):
        """Secciones activadas, en su orden (al menos una)."""
        return [k for k in self.order() if self.enabled(k)] or self.order()[:1]

    def apply_colors(self, colors):
        """Colores de las secciones: los de la paleta actual y, encima, los elegidos a mano (ajustados a la
        paleta: los elegidos sobre fondo oscuro se oscurecen de día y se apagan de noche)."""
        base = THEMES[THEME["name"]]
        for k in ("wind", "cur", "wave", "tide"):
            COL[k] = base[k]
        for k, c in (colors or {}).items():
            if k in ("wind", "cur", "wave", "tide") and isinstance(c, str) and len(c) == 7 and c.startswith("#"):
                COL[k] = theme_color(c)

    # ------------------------------------------------------------------ paletas
    def theme_wanted(self):
        """La paleta que toca: la elegida o, en automático, la que corresponde al sol en el punto."""
        c = self.st.cfg
        mode = c.get("theme", "dusk")
        if mode == "auto":
            try:
                return auto_theme(float(c["lat"]), float(c["lon"]))
            except (KeyError, TypeError, ValueError):
                return "dusk"
        return mode if mode in THEMES else "dusk"

    def set_theme_mode(self, mode):
        self.st.cfg["theme"] = mode
        self.save()
        self.retheme(force=True)

    def retheme(self, force=False):
        """Aplica la paleta que toca a todo lo que está a la vista (sin reconstruir ventanas)."""
        name = self.theme_wanted()
        if name == THEME["name"] and not force:
            return
        set_theme(name)
        self.apply_colors(self.st.cfg.get("colors"))
        self.qapp.setStyleSheet(tooltip_css())
        self.apply_glass()                               # (el cristal cambia la opacidad del fondo)
        for w in self.all_windows():
            set_backdrop(w)
        self.win.header.restyle()
        self.win.status.setStyleSheet(f"color: {COL['dim']}; background: transparent;")
        for s in self.sections():
            s.recolor()
        mw = getattr(self, "map_win", None)
        if mw is not None:
            mw._dirty = True
            mw._land_cache = (None, None)
        pass  # (from ui_dialogs import Dialog, dialog_css: ya incluido)
        for d in list(Dialog._open.values()):
            try:
                if d is not None:
                    d.setStyleSheet(dialog_css())
                    if hasattr(d, "retheme"):
                        d.retheme()
                    d.update()
            except RuntimeError:
                pass
        self.recolor()
        if self.st.data:
            self.update_offline_line()
            if self.win.status.text().startswith("Updated"):
                self.show_updated()
        for w in self.all_windows():
            w.update()
        cp = getattr(self, "cpanel", None)
        if cp is not None:
            cp.update()

    def interval(self):
        v = self.st.cfg.get("refresh_min", REFRESH_MIN)
        if not isinstance(v, (int, float)):
            return REFRESH_MIN
        return v if v in REFRESH_CHOICES else min(REFRESH_CHOICES, key=lambda x: abs(x - v))

    def sections(self):
        return list(self.secs.values())

    def note(self, text, color=None, keep=False):
        """Barra de abajo. Los avisos de paso («Not following the vessel…», «Shortcut created…») duran 6 s
        y después vuelve lo que importa: «Updated … ago», «Updating…» o «⚠ No connection» (keep=True)."""
        if keep:
            self._sticky = (text, color)
        self.win.status.setText(text)
        dim = mix(COL["fg"], COL["dim"], 0.45) if glass_theme() else COL["dim"]     # (sobre cristal, más legible)
        if color is None or color == COL["dim"]:
            color = dim
        self.win.status.setStyleSheet(f"color: {color}; background: transparent;")
        if not hasattr(self, "_note_t"):
            self._note_t = QTimer(singleShot=True, interval=6000, timeout=self._note_back)
        if keep:
            self._note_t.stop()
        else:
            self.win.status.setToolTip("")
            self._note_t.start()

    def _note_back(self):
        st = getattr(self, "_sticky", None)
        if self.loading:
            self.note("Updating model data…", keep=True)
        elif st and st[0].startswith("Updated"):
            self.show_updated()
        elif st:
            self.note(*st, keep=True)

    def save(self):
        save_cfg(self.st.cfg)

    def recolor(self):
        """Colores nuevos: se repintan todas las secciones (sin reconstruir)."""
        self.st.rev += 1
        for s in self.sections():
            s.recolor()
        for ph in self.win.dock.holes.values():
            ph.update()
        if getattr(self, "strip", None) is not None:
            self.strip.build()
        if self.st.data:
            self.render(self.st.data)

    def reset_all(self):
        """Vuelve a la configuración de fábrica (conserva el punto, los puertos de marea y la entrada GPS)
        y reinicia el widget para que todo arranque limpio."""
        c = self.st.cfg
        keep = {k: v for k, v in c.items()
                if k in ("lat", "lon", "name", "cal_pos", "export_dir")
                or k.startswith("tide_") or (k.startswith("gps_") and k not in ("gps_on", "gps_follow"))}
        keep["gps_on"] = c.get("gps_on", False)
        keep["gps_follow"] = c.get("gps_follow", False)
        c.clear()
        c.update(keep)
        save_cfg(c)
        self._no_remember = True
        try:
            pyw = os.path.join(os.path.dirname(sys.executable or ""), "pythonw.exe")     # (sin consola)
            exe = pyw if not FROZEN and os.name == "nt" and os.path.exists(pyw) else sys.executable
            args = [exe] + (sys.argv[1:] if FROZEN else sys.argv)
            flags = 0x08000000 if os.name == "nt" else 0                 # sin ventana de consola
            subprocess.Popen(args, creationflags=flags, close_fds=True, cwd=os.getcwd())
        except Exception as e:                                         # noqa: BLE001
            self.note(f"⚠ Restart the widget by hand ({e})", COL["err"])
            return
        self.quit()

    def stop_inputs(self):
        """Cierra todas las entradas NMEA (GPS, rumbo, anemómetro, ADCP): suelta los puertos serie y de red."""
        self.stop_gps()
        self.udp_close()
        for lst in list(getattr(self, "aux", {}).values()):
            try:
                lst.stop()
            except Exception:                            # noqa: BLE001
                pass
        if hasattr(self, "aux"):
            self.aux.clear()

    @staticmethod
    def _ms_to_next_second():
        return 1000 - int((time.time() % 1.0) * 1000) + 8          # (+8 ms: ya dentro del segundo nuevo)

    def _tick_sec(self):
        try:
            try:
                self.udp_tick()                          # salidas UDP: una línea por salida cada segundo
            except Exception as e:                       # noqa: BLE001  (un fallo no para el reloj…)
                if str(e) != getattr(self, "_udp_last_exc", None):  # (…y queda en el log, una vez)
                    self._udp_last_exc = str(e)
                    traceback.print_exc()
            self._tick()
            try:
                self._mode_guard()                       # lo que se ve, de acuerdo con el modo (compacto o no)
                self._screen_guard()                     # y dentro de las pantallas que hay ahora
            except RuntimeError:                         # (una ventana a medio cerrar)
                pass
        finally:
            self.clock.start(self._ms_to_next_second())

    def quit(self):
        self._closing = True
        self.stop_inputs()
        if not getattr(self, "_no_remember", False):
            self.remember_geometry()
            self.save()
        if self.server is not None:
            srv, self.server = self.server, None
            threading.Thread(target=srv.shutdown, daemon=True).start()
        self.qapp.quit()

# ====================================================================== marine_qt.py ===
def selfcheck_report():
    """--selfcheck <archivo>: comprueba que el .exe lleva todo dentro (lo usa la compilación antes de publicarlo).
    Escribe qué librerías cargan y, tras abrir el widget unos segundos, si la interfaz arrancó."""
    out = []
    for m in ("numpy", "openpyxl", "pypdf", "serial", "serial.tools.list_ports", "copernicusmarine",
              "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets"):
        try:
            __import__(m)
            out.append(f"OK   {m}")
        except BaseException as e:                       # noqa: BLE001
            out.append(f"FAIL {m}: {type(e).__name__}: {e}")
    try:                                                 # Copernicus abre los datos con xarray + zarr
        import xarray
        eng = sorted(xarray.backends.list_engines())
        out.append(("OK   " if "zarr" in eng else "FAIL ") + "xarray engines: " + ", ".join(eng))
    except BaseException as e:                           # noqa: BLE001
        out.append(f"FAIL xarray engines: {type(e).__name__}: {e}")
    return out


def main():
    check = None
    if "--selfcheck" in sys.argv:
        i = sys.argv.index("--selfcheck")
        check = sys.argv[i + 1] if i + 1 < len(sys.argv) else "selfcheck.txt"
        with open(check, "w", encoding="utf-8") as f:
            f.write("\n".join(selfcheck_report()) + "\n")
    detach_from_console()
    setup_log()
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    qapp = QApplication(sys.argv)
    qapp._tips_style = QuickTips(qapp.style())       # (se guarda la referencia)
    qapp.setStyle(qapp._tips_style)
    qapp.setApplicationName(APP_NAME)
    if sys.platform == "win32":                          # su propio icono en la barra de tareas (no el de Python)
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MetoceanWidget.App")
        except Exception:                                # noqa: BLE001
            pass
    qapp.setWindowIcon(app_icon())
    if sys.platform == "win32":
        try:
            rename_old_links()                           # (accesos directos con el nombre anterior)
        except Exception:                                # noqa: BLE001
            pass
    app = App(qapp)                                     # (pone la paleta y el estilo de las ayudas emergentes)
    qapp.aboutToQuit.connect(app.stop_inputs)           # (también si Windows cierra la sesión)
    if check:                                           # (comprobación: abre, espera y se cierra sola)
        def _done():
            with open(check, "a", encoding="utf-8") as f:
                f.write(f"UI   windows shown: {sum(w.isVisible() for w in qapp.topLevelWidgets())}\n")
            qapp.quit()
        QTimer.singleShot(20000, _done)
    code = qapp.exec()
    app.stop_inputs()
    for s in (sys.stdout, sys.stderr):
        try:
            s.flush()
        except Exception:                                # noqa: BLE001
            pass
    # salida inmediata: ningún hilo (lectura de un puerto, una descarga) puede dejar el proceso vivo
    # y con el puerto serie ocupado
    os._exit(code)


if __name__ == "__main__":
    main()
