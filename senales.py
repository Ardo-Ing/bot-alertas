"""
Señales mecánicas de entrada con SL y TP.

REGLA ACTIVA (G): ruptura diaria de 20 velas con tendencia.
  COMPRA: el cierre diario supera el máximo de las 20 velas anteriores y EMA20 > EMA50.
  VENTA:  el cierre diario cae bajo el mínimo de las 20 velas anteriores y EMA20 < EMA50.
  SL a 2 ATR diarios de la entrada; TP a 2R (4 ATR).
  Una sola señal abierta por instrumento; cada señal se sigue hasta SL o TP.

Regla antigua (pullback en tendencia, abajo) se conserva para comparaciones en variantes.py.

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


SEGUIMIENTO_PATH = BASE / "estado_senales.json"


# ------------------------------------------------------------------ regla G
def senal_ruptura(df: pd.DataFrame, i: int, p: dict):
    """Ruptura de N velas a favor de la tendencia. df ya preparado. Vela i CERRADA."""
    n = p.get("ruptura_velas", 20)
    if i < max(60, n):
        return None
    r = df.iloc[i]
    atr = df["ATR"].iloc[i]
    if not atr or math.isnan(atr):
        return None
    previo = df.iloc[i - n:i]
    dist = p.get("sl_atr", 2.0) * atr
    rr = p.get("rr", 2.0)
    e = r["Close"]
    if e > previo["High"].max() and r["EMA20"] > r["EMA50"]:
        return {"lado": "COMPRA", "entrada": e, "sl": e - dist, "tp": e + rr * dist,
                "dist": dist, "rr": rr, "atr": atr, "nivel": previo["High"].max()}
    if e < previo["Low"].min() and r["EMA20"] < r["EMA50"]:
        return {"lado": "VENTA", "entrada": e, "sl": e + dist, "tp": e - rr * dist,
                "dist": dist, "rr": rr, "atr": atr, "nivel": previo["Low"].min()}
    return None


# ------------------------------------------------------------------ seguimiento
def cargar_seg() -> dict:
    try:
        return json.loads(SEGUIMIENTO_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"abiertas": [], "cerradas": []}


def guardar_seg(seg: dict) -> None:
    SEGUIMIENTO_PATH.write_text(json.dumps(seg, indent=1, ensure_ascii=False), encoding="utf-8")


def linea_historial(nombre: str) -> str:
    try:
        res = json.loads(RESULTADOS_PATH.read_text(encoding="utf-8"))
        r = res["instrumentos"][nombre]
        return (f"Backtest ({res['periodo']}): {r['operaciones']} ops, {r['acierto_pct']:.0f}% acierto, "
                f"{r['total_R']:+.1f}R, peor racha −{r['max_dd_R']:.1f}R")
    except Exception:
        return "Backtest: sin datos todavía"


def linea_en_vivo(seg: dict) -> str:
    c = seg.get("cerradas", [])
    if not c:
        return "En vivo: aún no hay señales cerradas"
    total = sum(x["R"] for x in c)
    gan = sum(1 for x in c if x["R"] > 0)
    return f"En vivo: {len(c)} cerradas ({gan} ganadas), total {total:+.1f}R"


def formatear_g(nombre, simbolo, s, fecha, cfg_s, seg) -> str:
    signo = 1 if s["lado"] == "COMPRA" else -1
    icono = "🟢" if s["lado"] == "COMPRA" else "🔴"
    que = "máximo" if s["lado"] == "COMPRA" else "mínimo"
    lineas = [
        f"🎯 {icono} <b>SEÑAL {s['lado']} · {nombre}</b> ({simbolo}) · diario · cierre del {fecha}",
        f"Regla G: cierre en {que} de {cfg_s.get('ruptura_velas', 20)} días ({s['nivel']:.2f}) a favor de la tendencia",
        "",
        f"Entrada ref. (cierre): <b>{s['entrada']:.2f}</b>",
        f"SL: <b>{s['sl']:.2f}</b>  ({-signo * s['dist']:+.2f})",
        f"TP: <b>{s['tp']:.2f}</b>  ({signo * s['rr'] * s['dist']:+.2f} · {s['rr']:.0f}R)",
        "",
        "En XTB aplique las <b>distancias</b> de SL y TP sobre el precio que vea al entrar.",
        "Operación de días o semanas: el swap nocturno corre en contra o a favor.",
    ]
    if cfg_s.get("mostrar_tamano", False):
        lineas.append(tamano(nombre, s["dist"], cfg_s))
    lineas += [
        linea_historial(nombre),
        linea_en_vivo(seg),
        "<i>Señal mecánica, no es recomendación. Úsela primero en la cuenta demo.</i>",
    ]
    return "\n".join(lineas)


def seguir_abiertas(seg: dict, descargar, enviar, log) -> None:
    """Revisa con velas de 1h si las señales abiertas tocaron SL o TP (si tocan ambos en una vela: SL)."""
    from zoneinfo import ZoneInfo
    sigue = []
    for op in seg.get("abiertas", []):
        try:
            df, _ = descargar(op["simbolo"], "1h")
        except Exception as e:
            log(f"Seguimiento {op['nombre']}: error -> {e}")
            sigue.append(op)
            continue
        desde = pd.Timestamp(op["desde_utc"])
        idx = df.index if df.index.tz is not None else df.index.tz_localize("UTC")
        df = df[idx >= desde]
        largo = op["lado"] == "COMPRA"
        res = None
        for t, v in df.iterrows():
            toca_sl = v["Low"] <= op["sl"] if largo else v["High"] >= op["sl"]
            toca_tp = v["High"] >= op["tp"] if largo else v["Low"] <= op["tp"]
            if toca_sl or toca_tp:
                res = ("SL", -1.0, op["sl"], t) if toca_sl else ("TP", op["rr"], op["tp"], t)
                break
        if not res:
            sigue.append(op)
            continue
        tipo, R, precio, t = res
        cerrada = dict(op, resultado=tipo, R=R, precio_cierre=precio, cierre_utc=pd.Timestamp(t).isoformat())
        seg.setdefault("cerradas", []).append(cerrada)
        cr = pd.Timestamp(t).tz_convert(ZoneInfo("America/Costa_Rica"))
        icono = "✅" if R > 0 else "❌"
        enviar(
            f"{icono} <b>Señal {op['lado']} {op['nombre']} cerrada en {tipo}</b> ({R:+.0f}R)\n"
            f"Entrada {op['entrada']:.2f} → {tipo} {precio:.2f} · {cr:%d/%m %H:%M} CR\n"
            f"{linea_en_vivo(seg)}"
        )
        log(f"Seguimiento {op['nombre']}: cerrada en {tipo}")
    seg["abiertas"] = sigue


def revisar_senales(cfg: dict, descargar, estado: dict, enviar, log) -> None:
    cfg_s = cfg.get("senales") or {}
    if not cfg_s.get("activo", False):
        return
    seg = cargar_seg()
    seguir_abiertas(seg, descargar, enviar, log)

    abiertas_por = {op["nombre"] for op in seg["abiertas"]}
    ya_vistas = {(op["nombre"], op["fecha_vela"]) for op in seg["abiertas"] + seg.get("cerradas", [])}
    ya_vistas |= {tuple(x) for x in seg.get("descartadas", [])}
    for nombre in cfg_s.get("instrumentos", []):
        simbolo = cfg["instrumentos"].get(nombre)
        if not simbolo:
            continue
        try:
            df, _ = descargar(simbolo, "1d")
            df = preparar(df)
            s = senal_ruptura(df, len(df) - 1, cfg_s)
        except Exception as e:
            log(f"Señal {nombre}: error -> {e}")
            continue
        fecha_vela = f"{df.index[-1]:%Y-%m-%d}"
        if not s or (nombre, fecha_vela) in ya_vistas:
            continue
        if nombre in abiertas_por:
            seg.setdefault("descartadas", []).append([nombre, fecha_vela])
            log(f"Señal {nombre}: {s['lado']} ignorada (ya hay una abierta)")
            continue
        enviar(formatear_g(nombre, simbolo, s, f"{df.index[-1]:%d/%m/%Y}", cfg_s, seg))
        t = df.index[-1]
        t = t.tz_localize("UTC") if t.tzinfo is None else t
        seg["abiertas"].append({
            "nombre": nombre, "simbolo": simbolo, "lado": s["lado"], "fecha_vela": fecha_vela,
            "entrada": float(s["entrada"]), "sl": float(s["sl"]), "tp": float(s["tp"]),
            "rr": float(s["rr"]), "desde_utc": (t + timedelta(days=1)).isoformat(),
        })
        abiertas_por.add(nombre)
        log(f"Señal {nombre}: {s['lado']} enviada")
    seg["descartadas"] = seg.get("descartadas", [])[-50:]
    guardar_seg(seg)
