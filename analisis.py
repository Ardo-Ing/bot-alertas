"""Resumen semanal: cambios y rangos de las últimas semanas, ATR y niveles de la regla G."""
import pandas as pd
import yaml

from senales import preparar
from variantes import bajar

cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))
for nombre, simbolo in cfg["instrumentos"].items():
    d = preparar(bajar(simbolo, "1d", "2y"))
    w = d.resample("W-FRI").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last"}).dropna()
    w["cambio_pct"] = w["Close"].pct_change() * 100
    w["rango"] = w["High"] - w["Low"]
    w["rango_pct"] = w["rango"] / w["Open"] * 100
    u = d.iloc[-1]
    print(f"\n===== {nombre} ({simbolo}) último cierre {d.index[-1]:%Y-%m-%d}: {u['Close']:.2f}")
    print(f"ATR diario {u['ATR']:.2f} ({u['ATR'] / u['Close'] * 100:.2f}%) | EMA20 {u['EMA20']:.2f} EMA50 {u['EMA50']:.2f} "
          f"-> {'ALCISTA' if u['EMA20'] > u['EMA50'] else 'BAJISTA'} | ADX {u['ADX']:.0f}")
    prev = d.iloc[-20:]
    print(f"Regla G: compra si cierra > {prev['High'].max():.2f} (con EMA20>EMA50) | venta si cierra < {prev['Low'].min():.2f} (con EMA20<EMA50)")
    print(f"Rango semanal promedio: 8 sem {w['rango_pct'].iloc[-8:].mean():.1f}% | 52 sem {w['rango_pct'].iloc[-52:].mean():.1f}% | "
          f"cambio semanal abs. prom. 52 sem {w['cambio_pct'].iloc[-52:].abs().mean():.1f}%")
    print(f"Mes: {d['Close'].iloc[-1] / d['Close'].iloc[-22] * 100 - 100:+.1f}% | 3 meses: {d['Close'].iloc[-1] / d['Close'].iloc[-64] * 100 - 100:+.1f}% | "
          f"máx 52 sem {d['High'].iloc[-252:].max():.2f} | mín 52 sem {d['Low'].iloc[-252:].min():.2f}")
    for t, r in w.iloc[-8:].iterrows():
        print(f"  sem {t:%d/%m}: cierre {r['Close']:.2f} ({r['cambio_pct']:+.1f}%) rango {r['Low']:.2f}-{r['High']:.2f} ({r['rango_pct']:.1f}%)")
