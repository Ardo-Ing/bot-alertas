# Bot de alertas: oro y WTI → Telegram

Revisa el mercado cada 15 minutos en velas de **1h y 15m** y le avisa por Telegram cuando detecta:

| Alerta | Regla (ajustable en `config.yaml`) |
|---|---|
| 📈📉 Tendencia nueva | Precio > EMA20 > EMA50 (o al revés) y ADX ≥ 25 |
| ⏸️ Fin de tendencia | El ADX cae bajo 25 o se pierde la alineación de EMAs |
| 🟢🔴 Vela fuerte | Rango de la vela ≥ 2 × ATR |
| 🚀⚠️ Movimiento fuerte | Cambio en 4 velas ≥ 3 × ATR |
| ⬆️⬇️ Ruptura | Primer cierre sobre el máximo / bajo el mínimo de 20 velas |
| ⏳ Vela de 1h en curso | La vela de 1h que aún no cierra ya tiene un rango ≥ 1.5 × ATR (aviso temprano, una vez por hora) |

## Señales de entrada (SL / TP)

- 🎯 **Regla G**: el cierre **diario** rompe el máximo (o mínimo) de 20 días a favor de la tendencia (EMA20 vs EMA50). SL a 2 ATR diarios, TP a 2R.
- Activa para **ORO y WTI** (las únicas que pasaron el backtest de 10 años en ambas mitades, con spread). PLATA no pasó.
- Pocas señales: ~6–7 al año por instrumento; cada operación puede durar días o semanas.
- Cada señal se **sigue automáticamente**: al tocar SL o TP llega un mensaje con el resultado y se suma al historial en vivo (`estado_senales.json`).
- Precios de Yahoo (futuros): en XTB aplique las **distancias** de SL y TP.
- Workflow «Backtest» (sábados) y «Variantes» (manual) para revisar reglas. Es una señal mecánica, no una recomendación.

## Noticias y calendario

- 🗓️ **Agenda del día** (desde las 6:00 CR): eventos de alto impacto de EE. UU. + inventarios de crudo.
- ⏰ **Aviso 30 min antes** de cada evento.
- 📰 **Titulares filtrados** por palabras clave (oro, plata, petróleo, Fed, OPEP, inflación, aranceles…) desde varias fuentes RSS.
- Fuentes, palabras clave y horarios: sección `noticias:` de `config.yaml`.
- Llegan con hasta ~15 min de demora (el bot corre cada 15 min). No es un servicio de noticias en tiempo real.

- Solo analiza velas **cerradas** (no avisa por una vela a medio formar).
- No repite la misma alerta en 4 horas.
- **Solo avisa. No opera ni se conecta a XTB** (XTB no tiene API).
- Datos: futuros de Yahoo Finance (GC=F, CL=F), gratis. Pueden diferir unos dólares del CFD de XTB; las alertas miden movimientos, no niveles exactos.

## Instalación (Windows, una sola vez)

1. **Python:** instálelo desde python.org y marque *"Add Python to PATH"*.
2. **Librerías:** abra una terminal en esta carpeta y ejecute
   `pip install -r requirements.txt`
3. **Crear el bot de Telegram:**
   - En Telegram, busque **@BotFather** → `/newbot` → póngale nombre. Le da un **token**.
   - Escríbale cualquier mensaje a su bot nuevo.
   - Abra en el navegador `https://api.telegram.org/bot<TOKEN>/getUpdates` y copie el número de `"chat":{"id": ...}`. Ese es su **chat_id**.
4. **Configurar:** abra `iniciar_bot.bat` con el Bloc de notas y pegue el token y el chat_id.
5. **Probar:** en la terminal
   `set TELEGRAM_TOKEN=...` y `set TELEGRAM_CHAT_ID=...`, luego `python bot.py --test`
   Debe llegarle "✅ Bot de alertas conectado correctamente."
6. **Usar:** doble clic en `iniciar_bot.bat`. Funciona mientras la ventana esté abierta y la PC encendida.

> No comparta el `.bat` con su token: quien lo tenga puede escribir con su bot.

## Gratis 24/7 con GitHub Actions (recomendado)

GitHub ejecuta `bot.py --once` cada 15 minutos en sus servidores. No necesita PC encendida ni servidor propio.

1. Cree una cuenta en github.com y un repositorio nuevo **público** (en público los minutos son ilimitados).
2. Suba **todos** los archivos de esta carpeta, incluida la carpeta `.github/workflows/`, **excepto `iniciar_bot.bat`**.
   - Si al arrastrar no se sube la carpeta oculta `.github`, cree el archivo a mano con *Add file → Create new file*, nombre `.github/workflows/alertas.yml`, y pegue el contenido.
3. En el repositorio: *Settings → Secrets and variables → Actions → New repository secret*. Cree dos:
   - `TELEGRAM_TOKEN`
   - `TELEGRAM_CHAT_ID`
   Los secretos no son visibles para nadie aunque el repositorio sea público.
4. Pestaña *Actions* → habilite los workflows → *Bot de alertas* → *Run workflow* para probarlo ya.
5. Revise el registro de la ejecución: debe decir "sin novedades" o "alerta(s) enviada(s)" para ORO y WTI.

Notas:
- El horario de GitHub no es exacto: una revisión puede llegar con algunos minutos de retraso.
- **Repositorio privado:** solo tiene 2,000 minutos al mes. Cambie el cron a `"*/30 * * * *"` en `alertas.yml` para no pasarse.
- El bot guarda `estado_alertas.json` en el repositorio después de cada revisión. Así recuerda qué alertas ya envió y el repositorio se mantiene activo (GitHub desactiva tareas programadas en repositorios sin actividad).
- Si Yahoo bloquea las descargas desde GitHub (verá errores "Sin datos" en el registro), use la opción del servidor de abajo.

## Servidor propio (alternativa)

Oracle Cloud tiene máquinas virtuales gratis permanentes (pide tarjeta para registrarse). En cualquier servidor Linux:

```
pip install -r requirements.txt
export TELEGRAM_TOKEN=... TELEGRAM_CHAT_ID=...
nohup python3 bot.py > salida.log 2>&1 &
```

## Ajustes útiles (`config.yaml`)

- **Demasiadas alertas:** suba `vela_fuerte_mult_atr` (2.5), `movimiento_mult_atr` (4) o `enfriamiento_horas`.
- **Muy pocas:** bájelos.
- **Otra temporalidad:** `temporalidad: "4h"` no existe en Yahoo; use `"1h"` (por defecto) o `"1d"`.
- **Más instrumentos:** agregue líneas en `instrumentos`, por ejemplo `PLATA: "SI=F"`, `BRENT: "BZ=F"`, `GAS: "NG=F"`.

## Archivos

- `bot.py`: el programa.
- `config.yaml`: todas las reglas, en texto.
- `alertas.log`: historial de cada revisión.
- `estado_alertas.json`: memoria del enfriamiento (se crea solo).
