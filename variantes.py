"""
Prueba un conjunto FIJO de variantes de reglas (definido antes de ver resultados).

Criterio para aprobar una variante en un instrumento:
  - al menos 30 operaciones,
  - resultado positivo (en R, con spread) en la 1ª Y en la 2ª mitad del periodo.

Uso: python variantes.py
"""

import math

import numpy as np
import pandas as pd
import yaml

from senales import preparar, senal_en

MIN_OPS = 30


# ------------------------------------------------------------------ datos
def bajar(simbolo: str, intervalo: str, periodo: str) -> pd.DataFrame:
    import yfinance as yf
    df = yf.download(simbolo, period=periodo, interval=intervalo, progress=False, auto_adjust=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close"]].dropna()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df


def a_4h(df1h: pd.DataFrame) -> pd.DataFrame:
    return df1h.resample("4h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last"}).dropna()


def filtro_diario(df: pd.DataFrame, diario: pd.DataFrame) -> pd.Series:
    """+1 si el cierre diario de AYER está sobre su EMA50, -1 si está debajo (sin mirar el futuro)."""
    d = diario.copy()
    d["EMA50"] = d["Close"].ewm(span=50, adjust=False).mean()
    sesgo = np.sign(d["Close"] - d["EMA50"]).shift(1)          # valor conocido al empezar el día
    sesgo.index = sesgo.index.tz_convert("UTC").normalize()
    dias = df.index.tz_convert("UTC").normalize()
    return pd.Series(sesgo.reindex(dias, method="ffill").values, index=df.index)


# ------------------------------------------------------------------ reglas
def senal_ruptura(df: pd.DataFrame, i: int, p: dict):
    if i < 60:
        return None
    r = df.iloc[i]
    atr = df["ATR"].iloc[i]
    if not atr or math.isnan(atr):
        return None
    previo = df.iloc[i - 20:i]
    dist = p.get("sl_atr", 2.0) * atr
    rr = p["rr"]
    if r["Close"] > previo["High"].max() and r["EMA20"] > r["EMA50"]:
        return {"lado": "COMPRA", "dist": dist, "rr": rr}
    if r["Close"] < previo["Low"].min() and r["EMA20"] < r["EMA50"]:
        return {"lado": "VENTA", "dist": dist, "rr": rr}
    return None


def senal_pullback(df, i, p):
    return senal_en(df, i, {"adx_min": 20, "rr": p["rr"], "sl_min_atr": 1.0, "sl_max_atr": 3.0})


# ------------------------------------------------------------------ simulación
def simular(df, regla, p, spread, sesgo=None):
    df = preparar(df)
    rs, i, n = [], 60, len(df)
    while i < n - 2:
        s = regla(df, i, p)
        if s and sesgo is not None:
            b = sesgo.iloc[i]
            if (s["lado"] == "COMPRA" and b != 1) or (s["lado"] == "VENTA" and b != -1):
                s = None
        if not s:
            i += 1
            continue
        largo = s["lado"] == "COMPRA"
        e = df["Open"].iloc[i + 1]
        d = s["dist"]
        sl = e - d if largo else e + d
        tp = e + s["rr"] * d if largo else e - s["rr"] * d
        j, r = i + 1, None
        while j < n:
            h, l = df["High"].iloc[j], df["Low"].iloc[j]
            if (l <= sl) if largo else (h >= sl):
                r = -1.0
                break
            if (h >= tp) if largo else (l <= tp):
                r = s["rr"]
                break
            j += 1
        if r is None:
            u = df["Close"].iloc[-1]
            r = ((u - e) if largo else (e - u)) / d
        rs.append(r - spread / d)
        i = j + 1
    return rs


VARIANTES = [
    # código, descripción, temporalidad, regla, parámetros, filtro diario
    ("A", "1h retroceso, TP 2R (la actual)",        "1h", senal_pullback, {"rr": 2.0}, False),
    ("B", "1h retroceso, TP 1.5R",                  "1h", senal_pullback, {"rr": 1.5}, False),
    ("C", "1h retroceso, TP 2R + filtro diario",    "1h", senal_pullback, {"rr": 2.0}, True),
    ("D", "4h retroceso, TP 2R",                    "4h", senal_pullback, {"rr": 2.0}, False),
    ("E", "4h retroceso, TP 2R + filtro diario",    "4h", senal_pullback, {"rr": 2.0}, True),
    ("F", "4h ruptura 20 velas, TP 2R + filtro d.", "4h", senal_ruptura, {"rr": 2.0, "sl_atr": 2.0}, True),
    ("G", "Diario ruptura 20 velas, TP 2R (10 años)", "1d", senal_ruptura, {"rr": 2.0, "sl_atr": 2.0}, False),
    ("H", "Diario retroceso, TP 2R (10 años)",      "1d", senal_pullback, {"rr": 2.0}, False),
]


def main():
    cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
    spreads = (cfg.get("senales") or {}).get("spread") or {}
    aprobadas = []
    for nombre, simbolo in cfg["instrumentos"].items():
        h1 = bajar(simbolo, "1h", "729d")
        d1 = bajar(simbolo, "1d", "10y")
        datos = {"1h": h1, "4h": a_4h(h1), "1d": d1}
        print(f"\n===== {nombre} ({simbolo}) · 1h/4h {h1.index[0]:%m/%Y}–{h1.index[-1]:%m/%Y} · "
              f"diario {d1.index[0]:%m/%Y}–{d1.index[-1]:%m/%Y} · spread {spreads.get(nombre, 0)}")
        for cod, desc, tf, regla, p, usa_filtro in VARIANTES:
            df = datos[tf]
            sesgo = filtro_diario(df, d1) if usa_filtro else None
            rs = simular(df, regla, p, spreads.get(nombre, 0), sesgo)
            m = len(rs) // 2
            m1, m2 = sum(rs[:m]), sum(rs[m:])
            ok = len(rs) >= MIN_OPS and m1 > 0 and m2 > 0
            acierto = 100 * sum(r > 0 for r in rs) / len(rs) if rs else 0
            print(f"{'✅' if ok else '❌'} {cod} {desc:<42} ops {len(rs):>4} | acierto {acierto:>3.0f}% | "
                  f"total {sum(rs):+7.1f}R | mitades {m1:+6.1f}R / {m2:+6.1f}R")
            if ok:
                aprobadas.append((nombre, cod, desc, len(rs), sum(rs)))
    print("\n===== APROBADAS (positivas en ambas mitades, ≥30 ops)")
    for a in aprobadas or [("ninguna", "", "", 0, 0)]:
        print(a)


if __name__ == "__main__":
    main()
