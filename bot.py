"""
Bot de alertas de mercado (oro, WTI u otros) -> Telegram.

Solo AVISA. No coloca órdenes ni se conecta a ningún broker.

Uso:
    python bot.py            # corre en bucle, revisa cada N minutos
    python bot.py --once     # una sola revisión (para tareas programadas)
    python bot.py --test     # envía un mensaje de prueba a Telegram
"""

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import yaml

from noticias import revisar_noticias
from senales import revisar_senales

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.yaml"
STATE_PATH = BASE / "estado_alertas.json"
LOG_PATH = BASE / "alertas.log"

INTERVALO_MIN = {"15m": 15, "30m": 30, "1h": 60, "1d": 1440}


# ------------------------------------------------------------------ utilidades
def log(msg: str) -> None:
    linea = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(linea, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(linea + "\n")


def cargar_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def cargar_estado() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def guardar_estado(estado: dict) -> None:
    STATE_PATH.write_text(json.dumps(estado, indent=2), encoding="utf-8")


# ------------------------------------------------------------------ Telegram
def enviar_telegram(texto: str, vista_previa: bool = True) -> None:
    token = os.environ.get("TELEGRAM_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        log("Telegram no configurado; alerta solo en pantalla:\n" + texto)
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for intento in range(3):
        try:
            r = requests.post(
                url,
                data={"chat_id": chat_id, "text": texto, "parse_mode": "HTML",
                      "disable_web_page_preview": "false" if vista_previa else "true"},
                timeout=15,
            )
            if r.ok:
                return
            log(f"Telegram respondió {r.status_code}: {r.text[:200]}")
        except Exception as e:
            log(f"Error enviando a Telegram (intento {intento + 1}): {e}")
        time.sleep(3)


# ------------------------------------------------------------------ datos
DIAS_POR_TF = {"15m": 30, "30m": 30, "1h": 60, "1d": 365}


def temporalidades(cfg: dict) -> list[str]:
    return cfg.get("temporalidades") or [cfg.get("temporalidad", "1h")]


def descargar(simbolo: str, tf: str):
    """Devuelve (velas_cerradas, vela_abierta_o_None)."""
    import yfinance as yf

    df = yf.download(
        simbolo,
        period=f"{DIAS_POR_TF.get(tf, 60)}d",
        interval=tf,
        progress=False,
        auto_adjust=False,
    )
    if df is None or df.empty:
        raise RuntimeError(f"Sin datos para {simbolo} ({tf})")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close"]].dropna()
    cerradas = quitar_vela_abierta(df, tf)
    abierta = df.iloc[-1] if len(cerradas) < len(df) else None
    return cerradas, abierta


def quitar_vela_abierta(df: pd.DataFrame, temporalidad: str) -> pd.DataFrame:
    """Analiza solo velas CERRADAS: descarta la última si aún está en curso."""
    if df.empty:
        return df
    ultimo = df.index[-1]
    if ultimo.tzinfo is None:
        ultimo = ultimo.tz_localize("UTC")
    cierre = ultimo + timedelta(minutes=INTERVALO_MIN.get(temporalidad, 60))
    if cierre > datetime.now(timezone.utc):
        df = df.iloc[:-1]
    return df


# ------------------------------------------------------------------ indicadores
def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def atr(df: pd.DataFrame, n: int) -> pd.Series:
    prev = df["Close"].shift(1)
    tr = pd.concat(
        [df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def adx(df: pd.DataFrame, n: int) -> pd.Series:
    up = df["High"].diff()
    down = -df["Low"].diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    a = atr(df, n)
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / a
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def tendencia(df: pd.DataFrame, i: int, cfg: dict) -> str:
    """'ALCISTA', 'BAJISTA' o 'SIN TENDENCIA' en la vela i."""
    if df["ADX"].iloc[i] < cfg["adx_umbral_tendencia"]:
        return "SIN TENDENCIA"
    c, f, l = df["Close"].iloc[i], df["EMA_R"].iloc[i], df["EMA_L"].iloc[i]
    if c > f > l:
        return "ALCISTA"
    if c < f < l:
        return "BAJISTA"
    return "SIN TENDENCIA"


# ------------------------------------------------------------------ detección
def detectar(df: pd.DataFrame, cfg: dict) -> list[tuple[str, str]]:
    """Devuelve lista de (clave_unica, descripción) para la última vela cerrada."""
    df = df.copy()
    df["EMA_R"] = ema(df["Close"], cfg["ema_rapida"])
    df["EMA_L"] = ema(df["Close"], cfg["ema_lenta"])
    df["ATR"] = atr(df, cfg["atr_periodo"])
    df["ADX"] = adx(df, cfg["adx_periodo"])

    minimo_velas = max(cfg["ema_lenta"], cfg["ruptura_velas"], cfg["adx_periodo"] * 2) + 2
    if len(df) < minimo_velas:
        return []

    alertas = []
    u = len(df) - 1
    cierre = df["Close"].iloc[u]
    atr_prev = df["ATR"].iloc[u - 1]  # ATR antes de la vela, para no contaminarlo

    # 1) Tendencia nueva o cambio de tendencia
    t_ahora, t_antes = tendencia(df, u, cfg), tendencia(df, u - 1, cfg)
    if t_ahora != t_antes and t_ahora != "SIN TENDENCIA":
        flecha = "📈" if t_ahora == "ALCISTA" else "📉"
        alertas.append((
            f"tendencia_{t_ahora}",
            f"{flecha} Tendencia {t_ahora} confirmada (ADX {df['ADX'].iloc[u]:.0f}, "
            f"precio {'sobre' if t_ahora == 'ALCISTA' else 'bajo'} EMA{cfg['ema_rapida']} y EMA{cfg['ema_lenta']})",
        ))
    elif t_antes != "SIN TENDENCIA" and t_ahora == "SIN TENDENCIA":
        alertas.append((
            f"fin_tendencia_{t_antes}",
            f"⏸️ La tendencia {t_antes} perdió fuerza (ADX {df['ADX'].iloc[u]:.0f})",
        ))

    # 2) Vela fuerte
    rango = df["High"].iloc[u] - df["Low"].iloc[u]
    if atr_prev > 0 and rango >= cfg["vela_fuerte_mult_atr"] * atr_prev:
        sube = cierre >= df["Open"].iloc[u]
        alertas.append((
            f"vela_{'alcista' if sube else 'bajista'}",
            f"{'🟢' if sube else '🔴'} Vela {'alcista' if sube else 'bajista'} fuerte: "
            f"rango {rango:.2f} = {rango / atr_prev:.1f}× ATR",
        ))

    # 3) Movimiento fuerte en las últimas X velas
    n = cfg["movimiento_velas"]
    cambio = cierre - df["Close"].iloc[u - n]
    if atr_prev > 0 and abs(cambio) >= cfg["movimiento_mult_atr"] * atr_prev:
        sube = cambio > 0
        alertas.append((
            f"movimiento_{'alcista' if sube else 'bajista'}",
            f"{'🚀' if sube else '⚠️'} Movimiento {'alcista' if sube else 'bajista'} fuerte: "
            f"{cambio:+.2f} ({cambio / df['Close'].iloc[u - n] * 100:+.2f}%) en {n} velas "
            f"= {abs(cambio) / atr_prev:.1f}× ATR",
        ))

    # 4) Ruptura del máximo / mínimo de N velas
    k = cfg["ruptura_velas"]
    previo = df.iloc[u - k:u]
    maximo, minimo = previo["High"].max(), previo["Low"].min()
    # Solo la PRIMERA vela que rompe (evita avisos en cada vela de una tendencia)
    previo_ant = df.iloc[u - 1 - k:u - 1]
    cierre_ant = df["Close"].iloc[u - 1]
    ya_arriba = cierre_ant > previo_ant["High"].max()
    ya_abajo = cierre_ant < previo_ant["Low"].min()
    if cierre > maximo and not ya_arriba:
        alertas.append(("ruptura_alcista",
                        f"⬆️ Ruptura alcista: cierre sobre el máximo de {k} velas ({maximo:.2f})"))
    elif cierre < minimo and not ya_abajo:
        alertas.append(("ruptura_bajista",
                        f"⬇️ Ruptura bajista: cierre bajo el mínimo de {k} velas ({minimo:.2f})"))

    # Contexto para el mensaje
    contexto = {
        "cierre": cierre,
        "hora": df.index[u],
        "atr": df["ATR"].iloc[u],
        "adx": df["ADX"].iloc[u],
        "tendencia": t_ahora,
        "max": maximo,
        "min": minimo,
    }
    return [(clave, texto, contexto) for clave, texto in alertas]


def vela_en_curso(df: pd.DataFrame, abierta, tf: str, cfg: dict) -> list:
    """Alerta temprana: la vela aún abierta ya se mueve fuerte respecto al ATR."""
    if abierta is None or len(df) < cfg["atr_periodo"] + 2:
        return []
    atr_ref = atr(df, cfg["atr_periodo"]).iloc[-1]
    rango = abierta["High"] - abierta["Low"]
    cambio = abierta["Close"] - abierta["Open"]
    mult = cfg.get("vela_en_curso_mult_atr", 1.5)
    if atr_ref <= 0 or rango < mult * atr_ref:
        return []
    apertura = abierta.name
    if apertura.tzinfo is None:
        apertura = apertura.tz_localize("UTC")
    ap_cr = apertura.tz_convert("America/Costa_Rica")
    sube = cambio >= 0
    texto = (f"⏳ Vela de {tf} EN CURSO (abrió {ap_cr:%H:%M} CR) ya se mueve fuerte: "
             f"rango {rango:.2f} = {rango / atr_ref:.1f}× ATR, va {cambio:+.2f} "
             f"({'alcista' if sube else 'bajista'}). Aún no cierra.")
    ctx = {"cierre": abierta["Close"], "hora": apertura, "atr": atr_ref,
           "adx": adx(df, cfg["adx_periodo"]).iloc[-1], "tendencia": "—",
           "max": df["High"].iloc[-cfg["ruptura_velas"]:].max(),
           "min": df["Low"].iloc[-cfg["ruptura_velas"]:].min(), "en_curso": True}
    # clave única por vela: avisa una vez por hora y por dirección
    return [(f"en_curso_{apertura:%Y%m%d%H%M}_{'up' if sube else 'down'}", texto, ctx)]


def formatear(nombre: str, simbolo: str, tf: str, alertas: list, cfg: dict) -> str:
    ctx = alertas[0][2]
    hora = ctx["hora"]
    if hora.tzinfo is None:
        hora = hora.tz_localize("UTC")
    if ctx.get("en_curso"):
        encabezado = f"<b>{nombre}</b> ({simbolo}) · {tf} · vela en curso"
    else:
        # Yahoo marca cada vela con su hora de APERTURA; se suma la duración para mostrar el cierre
        hora = hora + timedelta(minutes=INTERVALO_MIN.get(tf, 60))
        hora_cr = hora.tz_convert("America/Costa_Rica")
        encabezado = f"<b>{nombre}</b> ({simbolo}) · {tf} · cierre {hora_cr:%d/%m %H:%M} CR"
    lineas = [encabezado]
    lineas += [f"• {a[1]}" for a in alertas]
    lineas.append(
        f"\nPrecio: {ctx['cierre']:.2f} | ATR {tf}: {ctx['atr']:.2f} | ADX: {ctx['adx']:.0f} | "
        f"Tendencia: {ctx['tendencia']}"
    )
    lineas.append(f"Rango {cfg['ruptura_velas']} velas: {ctx['min']:.2f} – {ctx['max']:.2f}")
    lineas.append("<i>Alerta informativa, no es una orden.</i>")
    return "\n".join(lineas)


# ------------------------------------------------------------------ ciclo
def revisar(cfg: dict) -> None:
    estado = cargar_estado()
    ahora = datetime.now(timezone.utc)
    enfriamiento = timedelta(hours=cfg["enfriamiento_horas"])
    tfs = temporalidades(cfg)
    tf_en_curso = cfg.get("vela_en_curso_tf", "1h")

    for nombre, simbolo in cfg["instrumentos"].items():
        for tf in tfs:
            try:
                df, abierta = descargar(simbolo, tf)
                alertas = detectar(df, cfg)
                if cfg.get("alerta_vela_en_curso", True) and tf == tf_en_curso:
                    alertas += vela_en_curso(df, abierta, tf, cfg)
            except Exception as e:
                log(f"{nombre} {tf}: error al revisar -> {e}")
                continue

            nuevas = []
            for clave, texto, ctx in alertas:
                id_alerta = f"{nombre}|{tf}|{clave}"
                ultima = estado.get(id_alerta)
                if ultima and ahora - datetime.fromisoformat(ultima) < enfriamiento:
                    continue
                nuevas.append((clave, texto, ctx))
                estado[id_alerta] = ahora.isoformat()

            # mensajes separados: velas cerradas por un lado, vela en curso por otro
            cerradas = [a for a in nuevas if not a[2].get("en_curso")]
            en_curso = [a for a in nuevas if a[2].get("en_curso")]
            for grupo in (cerradas, en_curso):
                if grupo:
                    enviar_telegram(formatear(nombre, simbolo, tf, grupo, cfg))
            if nuevas:
                log(f"{nombre} {tf}: {len(nuevas)} alerta(s) enviada(s)")
            else:
                log(f"{nombre} {tf}: sin novedades (cierre {df['Close'].iloc[-1]:.2f})")

    try:
        revisar_senales(cfg, descargar, estado, enviar_telegram, log)
    except Exception as e:
        log(f"Señales: error general -> {e}")

    # limpiar registros de más de 2 días para que el archivo no crezca
    limite = ahora - timedelta(days=2)
    estado = {k: v for k, v in estado.items() if datetime.fromisoformat(v) > limite}
    guardar_estado(estado)


def main() -> None:
    cfg = cargar_config()
    if "--test" in sys.argv:
        enviar_telegram("✅ Bot de alertas conectado correctamente.")
        log("Mensaje de prueba enviado.")
        return
    if "--once" in sys.argv:
        revisar(cfg)
        revisar_noticias(cfg, enviar_telegram, log)
        return

    log(f"Bot iniciado: {list(cfg['instrumentos'])} en {temporalidades(cfg)}, "
        f"revisando cada {cfg['revisar_cada_min']} min.")
    while True:
        try:
            revisar(cfg)
        except Exception as e:
            log(f"Error general: {e}")
        try:
            revisar_noticias(cfg, enviar_telegram, log)
        except Exception as e:
            log(f"Noticias: error general: {e}")
        time.sleep(cfg["revisar_cada_min"] * 60)


if __name__ == "__main__":
    main()
