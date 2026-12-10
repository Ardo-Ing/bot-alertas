"""
Señales mecánicas de entrada con SL y TP: "pullback en tendencia".

COMPRA (venta es el espejo):
  1. Tendencia: EMA20 > EMA50, cierre > EMA50 y ADX >= adx_min.
  2. Retroceso: en las últimas 4 velas el precio tocó la zona de la EMA20.
  3. Reanudación: la vela cierra alcista, por encima de la EMA20 y del máximo de la vela anterior.
  4. No sobreextendida: cierre a menos de 1.5 ATR de la EMA20.
  SL: debajo del mínimo de las últimas 4 velas (−0.25 ATR), con distancia entre
      sl_min_atr y sl_max_atr veces el ATR (si supera el máximo, no hay señal).
  TP: entrada + rr × distancia del SL.

La misma función se usa para las señales en vivo y para el backtest (backtest.py),
así lo que se prueba es exactamente lo que se envía.
"""

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
RESULTADOS_PATH = BASE / "resultados_backtest.json"


# ------------------------------------------------------------------ indicadores
def preparar(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    c, h, l = df["Close"], df["High"], df["Low"]
    df["EMA20"] = c.ewm(span=20, adjust=False).mean()
    df["EMA50"] = c.ewm(span=50, adjust=False).mean()
    prev = c.shift(1)
    tr = pd.concat([h - l, (h - prev).abs(), (l - prev).abs()], axis=1).max(axis=1)
    df["ATR"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    up, down = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    mdm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    pdi = 100 * pdm.ewm(alpha=1 / 14, adjust=False).mean() / df["ATR"]
    mdi = 100 * mdm.ewm(alpha=1 / 14, adjust=False).mean() / df["ATR"]
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    df["ADX"] = dx.ewm(alpha=1 / 14, adjust=False).mean()
    return df


# ------------------------------------------------------------------ regla
def senal_en(df: pd.DataFrame, i: int, cfg_s: dict):
    """Evalúa la vela CERRADA i. Devuelve dict con la señal o None."""
    if i < 60:
        return None
    r = df.iloc[i]
    ant = df.iloc[i - 1]
    ventana = df.iloc[i - 3:i + 1]
    atr = df["ATR"].iloc[i]
    if not atr or math.isnan(atr) or math.isnan(r["ADX"]) or r["ADX"] < cfg_s.get("adx_min", 20):
        return None
    rr = cfg_s.get("rr", 2.0)
    sl_min, sl_max = cfg_s.get("sl_min_atr", 1.0), cfg_s.get("sl_max_atr", 3.0)
    entrada = r["Close"]

    # COMPRA
    if (r["EMA20"] > r["EMA50"] and entrada > r["EMA50"]
            and ventana["Low"].min() <= r["EMA20"] + 0.25 * atr
            and entrada > r["Open"] and entrada > ant["High"] and entrada > r["EMA20"]
            and entrada - r["EMA20"] < 1.5 * atr):
        sl = ventana["Low"].min() - 0.25 * atr
        dist = entrada - sl
        if dist < sl_min * atr:
            dist, sl = sl_min * atr, entrada - sl_min * atr
        if dist > sl_max * atr:
            return None
        return {"lado": "COMPRA", "entrada": entrada, "sl": sl, "tp": entrada + rr * dist,
                "dist": dist, "atr": atr, "adx": r["ADX"], "rr": rr}

    # VENTA
    if (r["EMA20"] < r["EMA50"] and entrada < r["EMA50"]
            and ventana["High"].max() >= r["EMA20"] - 0.25 * atr
            and entrada < r["Open"] and entrada < ant["Low"] and entrada < r["EMA20"]
            and r["EMA20"] - entrada < 1.5 * atr):
        sl = ventana["High"].max() + 0.25 * atr
        dist = sl - entrada
        if dist < sl_min * atr:
            dist, sl = sl_min * atr, entrada + sl_min * atr
        if dist > sl_max * atr:
            return None
        return {"lado": "VENTA", "entrada": entrada, "sl": sl, "tp": entrada - rr * dist,
                "dist": dist, "atr": atr, "adx": r["ADX"], "rr": rr}
    return None


# ------------------------------------------------------------------ tamaño de posición
def tamano(nombre: str, dist: float, cfg_s: dict) -> str:
    cuenta = cfg_s.get("cuenta_usd")
    riesgo_pct = cfg_s.get("riesgo_pct", 2)
    unidades = (cfg_s.get("contrato") or {}).get(nombre)
    if not cuenta or not unidades:
        return "Tamaño: configure cuenta_usd y contrato en config.yaml"
    riesgo_usd = cuenta * riesgo_pct / 100
    usd_por_001 = dist * unidades * 0.01          # pérdida si toca el SL con 0.01 lote
    pasos = math.floor(riesgo_usd / usd_por_001) if usd_por_001 > 0 else 0   # múltiplos de 0.01 lote
    if pasos >= 1:
        return (f"Tamaño: <b>{pasos * 0.01:.2f} lotes</b> → riesgo ≈ ${pasos * usd_por_001:.2f} "
                f"(máx. {riesgo_pct}% de ${cuenta:,.0f} = ${riesgo_usd:.2f})")
    pct = usd_por_001 / cuenta * 100
    return (f"⚠️ Tamaño: con {riesgo_pct}% de ${cuenta:,.0f} (=${riesgo_usd:.2f}) no alcanza ni 0.01 lote. "
            f"0.01 lote arriesgaría ${usd_por_001:.2f} (<b>{pct:.0f}% de la cuenta</b>).")


def linea_historial(nombre: str) -> str:
    try:
        res = json.loads(RESULTADOS_PATH.read_text(encoding="utf-8"))
        r = res["instrumentos"][nombre]
        return (f"Historial de esta regla ({res['periodo']}): {r['operaciones']} ops, "
                f"{r['acierto_pct']:.0f}% acierto, resultado {r['total_R']:+.1f}R, "
                f"peor racha −{r['max_dd_R']:.1f}R")
    except Exception:
        return "Historial: aún sin backtest (correr el workflow «Backtest»)"


def formatear(nombre: str, simbolo: str, tf: str, s: dict, hora, cfg_s: dict) -> str:
    from zoneinfo import ZoneInfo
    cr = (hora + timedelta(minutes=60 if tf == "1h" else 15)).tz_convert(ZoneInfo("America/Costa_Rica"))
    signo = 1 if s["lado"] == "COMPRA" else -1
    dec = 2
    icono = "🟢" if s["lado"] == "COMPRA" else "🔴"
    return "\n".join([
        f"🎯 {icono} <b>SEÑAL {s['lado']} · {nombre}</b> ({simbolo}) · {tf} · cierre {cr:%d/%m %H:%M} CR",
        "Regla: retroceso a la EMA20 dentro de una tendencia",
        "",
        f"Entrada ref.: <b>{s['entrada']:.{dec}f}</b>",
        f"SL: <b>{s['sl']:.{dec}f}</b>  ({-signo * s['dist']:+.{dec}f} · {s['dist'] / s['atr']:.1f} ATR)",
        f"TP: <b>{s['tp']:.{dec}f}</b>  ({signo * s['rr'] * s['dist']:+.{dec}f} · {s['rr']:.1f}R)",
        f"Al llegar a {s['entrada'] + signo * s['dist']:.{dec}f} (+1R): mover SL a la entrada.",
        "",
        "En XTB el precio puede diferir unos dólares: aplique las <b>distancias</b> "
        "(SL y TP) sobre el precio que vea en XTB.",
        tamano(nombre, s["dist"], cfg_s) if cfg_s.get("mostrar_tamano", False) else "",
        linea_historial(nombre),
        f"ADX {s['adx']:.0f} · ATR {s['atr']:.{dec}f}",
        "<i>Señal mecánica, no es recomendación. Usted decide si opera.</i>",
    ])


# ------------------------------------------------------------------ en vivo
def revisar_senales(cfg: dict, descargar, estado: dict, enviar, log) -> None:
    cfg_s = cfg.get("senales") or {}
    if not cfg_s.get("activo", False):
        return
    tf = cfg_s.get("temporalidad", "1h")
    ahora = datetime.now(timezone.utc)
    enfriamiento = timedelta(hours=cfg_s.get("enfriamiento_horas", 6))
    for nombre, simbolo in cfg["instrumentos"].items():
        try:
            df, _ = descargar(simbolo, tf)
            df = preparar(df)
            s = senal_en(df, len(df) - 1, cfg_s)
        except Exception as e:
            log(f"Señal {nombre}: error -> {e}")
            continue
        if not s:
            continue
        clave = f"SENAL|{nombre}|{s['lado']}"
        ultima = estado.get(clave)
        if ultima and ahora - datetime.fromisoformat(ultima) < enfriamiento:
            continue
        hora = df.index[-1]
        if hora.tzinfo is None:
            hora = hora.tz_localize("UTC")
        enviar(formatear(nombre, simbolo, tf, s, hora, cfg_s))
        estado[clave] = ahora.isoformat()
        log(f"Señal {nombre}: {s['lado']} enviada")
