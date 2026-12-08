# Llamadas globales con video continuo (sin pausas)

Análisis del sistema de llamadas de TARDIS y de las garantías que permiten
usarlo desde cualquier red del planeta con video constante.

## 1. Resumen ejecutivo

El sistema ya separa correctamente tres planos:

| Plano | Camino | Transporte |
| --- | --- | --- |
| Control / voz | Mini App ↔ `/tg-call/ws` | WebSocket JSON + binario (MP3) |
| Video saliente (C310) | C310 → ffmpeg → HLS → cliente | HTTP HLS (H.264 720p/360p) + respaldo JPEG por WS |
| Video entrante (usuario) | cámara → canvas JPEG → WS binario | `[0x02]['C'|'S'][flags] + JPEG` |

El ingreso público es el túnel Cloudflare Quick (`ftl-public-tunnel`) hacia el
servidor de llamadas en `0.0.0.0:8796`; la autenticación es doble: HMAC-SHA256
oficial de `WebApp.initData` de Telegram y tokens firmados (`ct`) con TTL, de
modo que abrir el puerto al mundo no expone la sesión.

Las causas de pausa no estaban en la captura ni en el códec, sino en la
**disponibilidad de segmentos frente al jitter de una red global**, en la
**reacción del cliente ante un buffer atascado** y en los **huecos entre
fragmentos de voz**. Esta iteración ataca esas tres capas.

## 2. Topología real

```
Internet (cualquier país)
   │  HTTPS/WSS  (túnel Cloudflare Quick, HTTP/2, edge IPv4)
   ▼
cloudflared  ──►  aiohttp :8796  (0.0.0.0, CORS *, token ct + initData)
                    ├─ /tg-call/ws        llamada: audio, texto, visión, control
                    ├─ /tg-call/hls/*     HLS: master, variantes y segmentos
                    ├─ /tg-call/stream-health   telemetría ABR
                    ├─ /tg-call/media-stats     HLS + broker + túnel
                    ├─ /tg-cam/*          cámara: página, WS, MJPEG, snapshot
                    ▼
                 Centinela C310 :8797 (127.0.0.1)
                    └─ RTSP Tapo C310 → UN ffmpeg → MJPEG (YOLO/HUD) + HLS 1 s
                                              ├─ index.m3u8     720p 1.2 Mbps
                                              └─ index_low.m3u8 360p 420 kbps
                 Broker C310 compartido (fan-out, cola de 1, ABR, hold frame)
                 TemporalBrain (/tmp/temporal_brain.sock) + faster-whisper + edge-tts
                 Qwen3-VL (:11435) para percepción de la cámara del usuario
```

Un solo proceso ffmpeg decodifica la C310 una única vez (la cámara solo admite
una sesión de media) y escribe dos sumideros: MJPEG para YOLO/telemetría y HLS
H.264 para todos los espectadores. El coste de CPU no crece con el número de
clientes de HLS.

## 3. Camino del video saliente (el que más se pausaba)

1. La C310 entrega RTSP al Centinela.
2. ffmpeg remuxea/transcodifica a segmentos HLS de 1 s con GOP fijo de 1 s,
   `cfr` (duplica el último fotograma si la cámara se retrasa) y escritura
   atómica (`temp_file`), para que un cliente nunca lea un `.ts` a medias.
3. El servidor de llamadas sirve las playlists reescribiendo cada URI con el
   token `ct`, y los segmentos autenticados con CORS global.
4. El cliente usa HLS nativo (iOS/Telegram iOS) o hls.js (Android/escritorio):
   `liveSyncDurationCount: 3`, colchón de 12 s, reintentos con backoff,
   `capLevelToPlayerSize` y cambio de variante sin reabrir el master.
5. Si HLS no es viable (WebView antiguo, MSE ausente), el broker C310 envía
   JPEG por WebSocket con perfiles 720p/360p/240p, cola de un fotograma y
   repetición del último frame: el cliente nunca queda en negro.

Puntos de pausa identificados y su estado:

| Causa | Efecto | Mitigación actual |
| --- | --- | --- |
| ffmpeg borra un segmento que el cliente aún pide (jitter global) | 404 → reintentos → stall fatal | ventana de playlist 12 s **+ 8 segmentos extra retenidos** (`-hls_delete_threshold`) y **caché de segmentos en memoria** del servidor |
| Playlist ausente al rotar/reiniciar ffmpeg | playlist de espera vacía | **última playlist válida cacheada** (45 s) antes de la de espera |
| Hueco entre `.ts` y GOP | congelación | `fps_mode cfr` + `independent_segments` + GOP 1 s |
| Cliente atrasado por un hipo de red | buffer congelado | **watchdog de stall** en el navegador: empuja al borde en vivo, baja de perfil y cae a JPEG/WS |
| Variante inexistente | error fatal de hls.js | master sintetizado y playlist EVENT de espera |
| Túnel cambiado a mitad de llamada | origen viejo | el cliente normaliza siempre a la origen de la página |

## 4. Camino del audio (huecos entre frases)

```
mic → AnalyserNode/VAD (silencio 820 ms) → MediaRecorder (Opus/WebM)
    → WS binario → faster-whisper int8 → TemporalBrain (stream)
    → oraciones → edge-tts (tareas en paralelo) → MP3 por WS
    → AudioContext: decodificación anticipada + agenda temporal
```

El cliente antes esperaba el evento `onended` de cada MP3 para pedir el
siguiente: entre decodificar y arrancar había decenas o cientos de ms de
silencio. Ahora cada fragmento se decodifica por adelantado y se agenda en la
línea de tiempo del `AudioContext` con un margen de 60 ms; si se acumula cola,
la reproducción acelera suavemente (hasta 1.4×) en lugar de crecer en latencia.
La cola está acotada a 12 fragmentos y una generación invalida las tareas
pendientes al interrumpir o colgar.

## 5. Cambios implementados en esta iteración

- `core/tapo_c310_sentinel.py`
  - `-hls_delete_threshold` (8 por defecto, configurable con
    `hls_stream_delete_threshold`): retiene ~20 s de segmentos en disco aunque
    la playlist visible siga siendo de 12 s.
  - Bandera `omit_endlist` (semántica live correcta).
- `core/telegram_live_call_server.py`
  - Caché LRU en memoria de segmentos (32 MB / 180 s por defecto) con
    `X-TARDIS-Segment: origin|cache`: un segmento rotado se sirve igual.
  - Caché de la última playlist válida (45 s) con
    `X-TARDIS-Playlist: live|cached|hold`.
  - Contrapresión adaptativa en el feed JPEG por WS: si el enlace del cliente
    es lento, se saltan fotogramas de video en vez de retrasar el audio.
  - `capLevelToPlayerSize` en hls.js.
  - `segment_cache` expuesto en `/tg-call/media-stats`.
- `core/videocall_webapp_ui.py`
  - Reproducción de voz agendada y sin huecos entre fragmentos.
  - Watchdog anti-congelamiento del HLS con recuperación en cascada.
  - Manejo de `BUFFER_STALLED_ERROR` no fatal en hls.js.
  - Normalización del origen del stream al de la página.
- Cámara (`/tg-cam`):
  - Watchdog del video HLS y reintento automático con backoff del MJPEG.

## 6. Configuración

| Variable | Defecto | Uso |
| --- | --- | --- |
| `TARDIS_TG_CALL_HOST` / `PORT` | `0.0.0.0` / `8796` | ingreso |
| `TARDIS_C310_HLS_DIR` | `/dev/shm/tardis_c310_hls` | segmentos en RAM |
| `hls_stream_list_size` | `12` | ventana visible |
| `hls_stream_delete_threshold` | `8` | segmentos extra retenidos |
| `TARDIS_HLS_SEGMENT_CACHE_MB` | `32` | caché de segmentos |
| `TARDIS_HLS_SEGMENT_CACHE_SEC` | `180` | TTL de segmentos |
| `TARDIS_HLS_PLAYLIST_CACHE_SEC` | `45` | TTL de playlist |
| `TARDIS_CAM_WS_DEFAULT_PROFILE` | `720p` | perfil del broker |
| `TARDIS_CAM_HOLD_SECONDS` | `30` | hold frame |

Telemetría: `/tg-call/health`, `/tg-call/media-stats`, `/tg-call/stream-health`.
Pruebas: `tests/test_live_stream_hls.py`, `tests/test_tardis_videocall.py`,
`tests/test_terminal_camera_hub.py`.

## 7. Verificación empírica

- Playlist en vivo con 12 entradas y 40 segmentos en disco (20 por variante),
  confirmando la retención extra.
- Un segmento ya rotado del disco se sirvió con `X-TARDIS-Segment: cache`
  (200 OK, 156 KB) y `segment_cache` lo reportó en la telemetría.
- Las dos webs embebidas (llamada y cámara) pasan `node --check` como
  JavaScript válido.
- 39 pruebas del subsistema de llamadas en verde.

## 8. Límites físicos restantes

1. **Subida residencial**: cada espectador 720p consume ~1.2 Mbps del enlace
   del origen. Cloudflare puede cachear segmentos (15 s), pero las playlists
   son por cliente. Para muchas audiencias simultáneas: 360p por defecto,
   `capLevelToPlayerSize` y reparto por el broker.
2. **Túnel Quick**: la URL cambia si cloudflared reinicia. El botón de Telegram
   se re-sincroniza, pero una página ya abierta no puede descubrir la nueva
   origen. Para una URL fija hace falta un named tunnel de Cloudflare o un
   dominio propio.
3. **Punto único**: ISP/energía del origen. Un relay multirregión requeriría
   infraestructura externa.
4. **Latencia**: HLS prioriza cero pausas (~2-4 s de latencia). Para
   subsegundo real habría que ir a WebRTC con TURN, no disponible en este host.
