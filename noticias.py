"""
Noticias y calendario económico -> Telegram.

1) Calendario: resumen diario de eventos importantes y aviso X minutos antes de cada uno.
2) Titulares: lee fuentes RSS y envía solo los que contienen palabras clave.

Todo se configura en la sección `noticias:` de config.yaml.
Si una fuente falla, se registra en el log y el resto sigue funcionando.
"""

import hashlib
import html
import json
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

BASE = Path(__file__).resolve().parent
ESTADO_PATH = BASE / "estado_noticias.json"
CR = ZoneInfo("America/Costa_Rica")
UA = {"User-Agent": "Mozilla/5.0 (bot-alertas; +https://github.com/Ardo-Ing/bot-alertas)"}


# ------------------------------------------------------------------ estado
def cargar_estado() -> dict:
    if ESTADO_PATH.exists():
        try:
            return json.loads(ESTADO_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def guardar_estado(estado: dict) -> None:
    ESTADO_PATH.write_text(json.dumps(estado, indent=1, ensure_ascii=False), encoding="utf-8")


def esc(t: str) -> str:
    return html.escape(t or "", quote=False)


# ------------------------------------------------------------------ calendario
def obtener_calendario(cfg_n: dict, estado: dict, log) -> list:
    """Descarga el calendario semanal como máximo una vez por hora (caché en estado)."""
    cache = estado.get("cal_cache", {})
    ahora = datetime.now(timezone.utc)
    if cache.get("ts") and ahora - datetime.fromisoformat(cache["ts"]) < timedelta(minutes=55):
        return cache.get("eventos", [])
    try:
        r = requests.get(cfg_n["calendario_url"], headers=UA, timeout=20)
        r.raise_for_status()
        eventos = r.json()
        estado["cal_cache"] = {"ts": ahora.isoformat(), "eventos": eventos}
        return eventos
    except Exception as e:
        log(f"Calendario: no se pudo descargar -> {e}")
        return cache.get("eventos", [])


def evento_relevante(ev: dict, cfg_n: dict) -> bool:
    titulo = ev.get("title", "")
    if ev.get("country") not in cfg_n.get("calendario_monedas", ["USD"]):
        return any(k.lower() in titulo.lower() for k in cfg_n.get("calendario_titulos_siempre", []))
    if ev.get("impact") in cfg_n.get("calendario_impactos", ["High"]):
        return True
    return any(k.lower() in titulo.lower() for k in cfg_n.get("calendario_titulos_siempre", []))


def fecha_evento(ev: dict):
    try:
        return datetime.fromisoformat(ev["date"])
    except Exception:
        return None


def revisar_calendario(cfg_n: dict, estado: dict, enviar, log) -> None:
    eventos = [e for e in obtener_calendario(cfg_n, estado, log) if evento_relevante(e, cfg_n)]
    ahora = datetime.now(timezone.utc)
    hoy_cr = ahora.astimezone(CR).date()

    # 1) Resumen del día (una vez, a partir de la hora configurada)
    hora_resumen = cfg_n.get("resumen_hora_cr", 6)
    if ahora.astimezone(CR).hour >= hora_resumen and estado.get("resumen_dia") != str(hoy_cr):
        del_dia = sorted(
            [e for e in eventos if fecha_evento(e) and fecha_evento(e).astimezone(CR).date() == hoy_cr],
            key=fecha_evento,
        )
        if del_dia:
            lineas = [f"🗓️ <b>Agenda económica de hoy</b> ({hoy_cr:%d/%m}, hora CR)"]
            for e in del_dia:
                t = fecha_evento(e).astimezone(CR)
                extra = []
                if e.get("forecast"):
                    extra.append(f"pronóstico {e['forecast']}")
                if e.get("previous"):
                    extra.append(f"anterior {e['previous']}")
                det = f" ({', '.join(extra)})" if extra else ""
                icono = "🔴" if e.get("impact") == "High" else "🟠"
                lineas.append(f"{icono} {t:%H:%M} · {e.get('country')} · {esc(e.get('title'))}{esc(det)}")
            lineas.append("\n<i>En estos horarios el oro, la plata y el WTI suelen moverse fuerte y el spread se abre.</i>")
        else:
            lineas = [f"🗓️ <b>Agenda económica de hoy</b> ({hoy_cr:%d/%m}): sin eventos de alto impacto."]
        enviar("\n".join(lineas))
        estado["resumen_dia"] = str(hoy_cr)
        log(f"Calendario: resumen del día enviado ({len(del_dia)} eventos)")

    # 2) Aviso previo a cada evento
    antes = timedelta(minutes=cfg_n.get("aviso_minutos_antes", 30))
    avisados = estado.setdefault("cal_avisados", {})
    for e in eventos:
        t = fecha_evento(e)
        if not t:
            continue
        clave = hashlib.md5(f"{e.get('title')}|{e.get('date')}".encode()).hexdigest()[:12]
        if clave in avisados:
            continue
        if ahora <= t <= ahora + antes:
            minutos = int((t - ahora).total_seconds() // 60)
            enviar(
                f"⏰ <b>En {minutos} min</b> ({t.astimezone(CR):%H:%M} CR): "
                f"{e.get('country')} · <b>{esc(e.get('title'))}</b>\n"
                f"Pronóstico: {esc(e.get('forecast') or '—')} | Anterior: {esc(e.get('previous') or '—')}\n"
                f"<i>Revisa tus stops: puede haber saltos de precio y spread amplio.</i>"
            )
            avisados[clave] = t.isoformat()
            log(f"Calendario: aviso previo -> {e.get('title')}")
    # limpiar avisos viejos
    limite = ahora - timedelta(days=8)
    estado["cal_avisados"] = {k: v for k, v in avisados.items() if datetime.fromisoformat(v) > limite}


# ------------------------------------------------------------------ titulares RSS
def leer_rss(url: str) -> list[dict]:
    import feedparser

    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    feed = feedparser.parse(r.content)
    items = []
    for it in feed.entries:
        fecha = None
        for campo in ("published", "updated"):
            if it.get(campo):
                try:
                    fecha = parsedate_to_datetime(it[campo])
                except Exception:
                    try:
                        fecha = datetime.fromisoformat(it[campo].replace("Z", "+00:00"))
                    except Exception:
                        pass
                break
        if fecha and fecha.tzinfo is None:
            fecha = fecha.replace(tzinfo=timezone.utc)
        items.append({
            "titulo": re.sub(r"\s+", " ", it.get("title", "")).strip(),
            "link": it.get("link", ""),
            "id": it.get("id") or it.get("link") or it.get("title", ""),
            "fecha": fecha,
        })
    return items


def coincide(titulo: str, palabras: list[str]) -> list[str]:
    t = titulo.lower()
    return [p for p in palabras if re.search(r"(?<![a-záéíóúñ])" + re.escape(p.lower()) + r"(?![a-záéíóúñ])", t)]


def revisar_titulares(cfg_n: dict, estado: dict, enviar, log) -> None:
    vistos = estado.setdefault("vistos", {})
    primera_vez = not estado.get("titulares_iniciado")
    ahora = datetime.now(timezone.utc)
    max_edad = timedelta(hours=cfg_n.get("titulares_max_horas", 2))
    palabras = cfg_n.get("palabras_clave", [])
    excluir = cfg_n.get("palabras_excluir", [])
    nuevos = []

    for fuente in cfg_n.get("fuentes_rss", []):
        nombre, url = fuente["nombre"], fuente["url"]
        try:
            items = leer_rss(url)
        except Exception as e:
            log(f"RSS {nombre}: error -> {e}")
            continue
        n_ok = 0
        for it in items:
            uid = hashlib.md5(it["id"].encode()).hexdigest()[:16]
            if uid in vistos:
                continue
            vistos[uid] = ahora.isoformat()
            if primera_vez:
                continue  # la primera vez solo se memorizan, para no inundar el chat
            if it["fecha"] and ahora - it["fecha"] > max_edad:
                continue
            claves = coincide(it["titulo"], palabras)
            if not claves or coincide(it["titulo"], excluir):
                continue
            nuevos.append((nombre, it, claves))
            n_ok += 1
        log(f"RSS {nombre}: {len(items)} leídos, {n_ok} relevantes nuevos")

    # quitar duplicados entre fuentes (mismo titular)
    unicos, vistos_t = [], set()
    for n, it, c in nuevos:
        k = re.sub(r"[^a-z0-9]", "", it["titulo"].lower())[:60]
        if k not in vistos_t:
            vistos_t.add(k)
            unicos.append((n, it, c))

    maximo = cfg_n.get("titulares_max_por_mensaje", 8)
    for i in range(0, len(unicos), maximo):
        bloque = unicos[i:i + maximo]
        lineas = ["📰 <b>Noticias relevantes</b>"]
        for n, it, c in bloque:
            hora = f"{it['fecha'].astimezone(CR):%H:%M} · " if it["fecha"] else ""
            lineas.append(f"• {hora}<b>{esc(n)}</b>: <a href=\"{esc(it['link'])}\">{esc(it['titulo'])}</a>")
        enviar("\n".join(lineas), vista_previa=False)
    if unicos:
        log(f"Titulares: {len(unicos)} enviados")

    estado["titulares_iniciado"] = True
    limite = ahora - timedelta(days=3)
    estado["vistos"] = {k: v for k, v in vistos.items() if datetime.fromisoformat(v) > limite}


# ------------------------------------------------------------------ entrada
def revisar_noticias(cfg: dict, enviar, log) -> None:
    cfg_n = cfg.get("noticias") or {}
    if not cfg_n.get("activo", True):
        return
    estado = cargar_estado()
    try:
        if cfg_n.get("calendario", True):
            revisar_calendario(cfg_n, estado, enviar, log)
    except Exception as e:
        log(f"Calendario: error general -> {e}")
    try:
        if cfg_n.get("titulares", True):
            revisar_titulares(cfg_n, estado, enviar, log)
    except Exception as e:
        log(f"Titulares: error general -> {e}")
    guardar_estado(estado)
