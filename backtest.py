"""
Backtest de la regla activa (G, ruptura diaria) con 10 años de velas diarias (Yahoo).
simular() de abajo es el de la regla antigua de 1h (se conserva como referencia).

- Señal al cierre de la vela i; entrada en la APERTURA de la vela i+1 (sin mirar el futuro).
- SL y TP se mantienen a la misma distancia de la entrada real.
- Si en una misma vela se tocan SL y TP, se asume SL (caso pesimista).
- Se descuenta el spread de cada operación.
- No se abre otra operación del mismo instrumento mientras haya una abierta.
- Resultados en R (1R = lo que se arriesga hasta el SL).

Uso:  python backtest.py            # imprime y guarda resultados_backtest.json
      python backtest.py --telegram # además envía el resumen a Telegram
"""

import json
import sys
from datetime import datetime, timezone

import pandas as pd
import yaml

from senales import RESULTADOS_PATH, preparar, senal_en


def descargar_historia(simbolo: str) -> pd.DataFrame:
    import yfinance as yf
    df = yf.download(simbolo, period="729d", interval="1h", progress=False, auto_adjust=False)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df[["Open", "High", "Low", "Close"]].dropna()


def simular(df: pd.DataFrame, cfg_s: dict, spread: float) -> list[float]:
    df = preparar(df)
    resultados, i, n = [], 60, len(df)
    while i < n - 2:
        s = senal_en(df, i, cfg_s)
        if not s:
            i += 1
            continue
        largo = s["lado"] == "COMPRA"
        entrada = df["Open"].iloc[i + 1]
        dist = s["dist"]
        sl = entrada - dist if largo else entrada + dist
        tp = entrada + s["rr"] * dist if largo else entrada - s["rr"] * dist
        costo_R = spread / dist
        j, r = i + 1, None
        while j < n:
            h, l = df["High"].iloc[j], df["Low"].iloc[j]
            toca_sl = l <= sl if largo else h >= sl
            toca_tp = h >= tp if largo else l <= tp
            if toca_sl:
                r = -1.0
                break
            if toca_tp:
                r = s["rr"]
                break
            j += 1
        if r is None:  # sigue abierta al final de los datos: se valúa al último cierre
            ult = df["Close"].iloc[-1]
            r = ((ult - entrada) if largo else (entrada - ult)) / dist
        resultados.append(r - costo_R)
        i = j + 1
    return resultados


def resumen(rs: list[float]) -> dict:
    if not rs:
        return {"operaciones": 0, "acierto_pct": 0, "total_R": 0, "prom_R": 0, "max_dd_R": 0}
    eq, pico, dd = 0.0, 0.0, 0.0
    for r in rs:
        eq += r
        pico = max(pico, eq)
        dd = max(dd, pico - eq)
    return {
        "operaciones": len(rs),
        "acierto_pct": float(100 * sum(r > 0 for r in rs) / len(rs)),
        "total_R": float(sum(rs)),
        "prom_R": float(sum(rs) / len(rs)),
        "max_dd_R": float(dd),
    }


def main():
    """Backtest de la regla ACTIVA (G: ruptura diaria) con 10 años de velas diarias."""
    from variantes import bajar, senal_ruptura as regla_g, simular as simular_v
    cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
    cfg_s = cfg.get("senales") or {}
    spreads = {} if "--sin-spread" in sys.argv else (cfg_s.get("spread") or {})
    p = {"rr": cfg_s.get("rr", 2.0), "sl_atr": cfg_s.get("sl_atr", 2.0)}
    salida = {"generado": datetime.now(timezone.utc).isoformat(), "regla": "G ruptura diaria", "instrumentos": {}}
    inicio_fin = []
    for nombre in cfg_s.get("instrumentos", cfg["instrumentos"].keys()):
        simbolo = cfg["instrumentos"][nombre]
        df = bajar(simbolo, "1d", "10y")
        inicio_fin.append((df.index[0], df.index[-1]))
        rs = simular_v(df, regla_g, p, spreads.get(nombre, 0))
        m = len(rs) // 2
        res = resumen(rs)
        res["mitad1_R"] = float(sum(rs[:m]))
        res["mitad2_R"] = float(sum(rs[m:]))
        salida["instrumentos"][nombre] = res
        print(f"{nombre}: {res['operaciones']} ops | acierto {res['acierto_pct']:.0f}% | "
              f"total {res['total_R']:+.1f}R | prom {res['prom_R']:+.2f}R | peor racha -{res['max_dd_R']:.1f}R | "
              f"1a mitad {res['mitad1_R']:+.1f}R / 2a mitad {res['mitad2_R']:+.1f}R")
    ini = min(a for a, _ in inicio_fin)
    fin = max(b for _, b in inicio_fin)
    salida["periodo"] = f"{ini:%m/%Y}–{fin:%m/%Y}"
    if "--sin-spread" in sys.argv:
        print("(prueba sin spread: no se guardan resultados)")
        return
    RESULTADOS_PATH.write_text(json.dumps(salida, indent=1), encoding="utf-8")

    if "--telegram" in sys.argv:
        from bot import enviar_telegram
        lineas = [f"📊 <b>Backtest regla G (ruptura diaria)</b> ({salida['periodo']}, con spread)"]
        for n, r in salida["instrumentos"].items():
            lineas.append(
                f"• <b>{n}</b>: {r['operaciones']} ops, {r['acierto_pct']:.0f}% acierto, "
                f"<b>{r['total_R']:+.1f}R</b> (prom {r['prom_R']:+.2f}R), peor racha −{r['max_dd_R']:.1f}R; "
                f"1ª mitad {r['mitad1_R']:+.1f}R / 2ª {r['mitad2_R']:+.1f}R"
            )
        lineas.append("\n1R = lo que arriesga hasta el SL. Resultados pasados no garantizan los futuros.")
        enviar_telegram("\n".join(lineas))


if __name__ == "__main__":
    main()
