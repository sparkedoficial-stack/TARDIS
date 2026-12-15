#!/usr/bin/env python3
import os as _os
GIA_TOKEN = _os.environ.get("GIA_AUTH_TOKEN", "")
"""
TARDIS Sovereign CLI · Consola de Terminal Universal
Permite consultar telemetría, chatear con el núcleo soberano (mundo-sin-censura:latest / Ollama), reactivar botones
y controlar el sistema operativo directamente desde cualquier shell.
"""

import sys
import os
import re
import time
import json
import argparse
import urllib.request
import urllib.error
import shutil
import subprocess

PORT = 8757
TOKEN = f'{GIA_TOKEN}'
API_BASE = f"http://127.0.0.1:{PORT}"
DEFAULT_MODEL = os.environ.get("GIA_MODEL", "mundo-sin-censura:latest")

MODE_ALIASES = {
    "fast": "fast",
    "turbo": "fast",
    "precision": "precision",
    "deep": "singularity_deep",
    "singularity_deep": "singularity_deep",
    "critique": "multi_agent_critique",
    "multi_agent_critique": "multi_agent_critique",
}

C_RESET = "\033[0m"
C_CYAN = "\033[96m"
C_BLUE = "\033[94m"
C_GREEN = "\033[92m"
C_YELLOW = "\033[93m"
C_RED = "\033[91m"
C_GOLD = "\033[38;5;220m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"

def api_request(endpoint: str, method: str = "GET", payload: dict = None, timeout: int = 15):
    url = f"{API_BASE}{endpoint}"
    if TOKEN:
        sep = "&" if "?" in endpoint else "?"
        url += f"{sep}key={TOKEN}"

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Content-Type": "application/json",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
        headers["X-GIA-Token"] = TOKEN
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as e:
        return {"ok": False, "error": f"No se pudo conectar con TARDIS en {API_BASE}: {e}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def print_banner():
    print(f"{C_CYAN}{C_BOLD}")
    print("      ▲")
    print("    ▲ ▲ ▲   T A R D I S   C L I   v 2 6 . 4")
    print("   ▲ ▲ ▲ ▲  Consola Soberana de Sistema")
    print(f"{C_RESET}")

def cmd_status():
    print(f"{C_BOLD}--- TELEMETRÍA Y ESTADO DE TARDIS ---{C_RESET}")
    res = api_request("/api/health")
    if res.get("status") == "ok" or res.get("ok"):
        print(f"  {C_GREEN}● Servidor Central:{C_RESET} ACTIVO ({API_BASE})")
        print(f"  {C_CYAN}  Modelo Activo:{C_RESET}    {res.get('active_model', res.get('model', DEFAULT_MODEL))}")
        print(f"  {C_CYAN}  Versión API:{C_RESET}      {res.get('version', '26.4')}")
        print(f"  {C_CYAN}  Nodos Activos:{C_RESET}    {res.get('nodes_online', 1)}")
    else:
        print(f"  {C_RED}○ Servidor Central:{C_RESET} INACTIVO ({res.get('error')})")

    # Unified Frontier Telemetry summary
    uni = api_request("/api/telemetry/unified", timeout=5)
    if uni.get("ok"):
        gov = uni.get("governor") or {}
        inf = uni.get("inference") or {}
        sc = uni.get("semantic_cache") or {}
        cas = uni.get("cas") or {}
        lab = uni.get("frontier_lab") or {}
        ev = uni.get("eval_harness") or {}

        print(f"\n{C_BOLD}--- TELEMETRÍA UNIFICADA (GOVERNOR · VRAM · CACHE · CaS · LAB) ---{C_RESET}")
        lvl = str(gov.get("level", "NORMAL")).upper()
        lvl_col = C_GREEN if lvl in ("NORMAL", "CALM", "OK") else (C_RED if "CRIT" in lvl or "SHED" in lvl else C_YELLOW)
        ram_u = gov.get("ram_used_gb")
        ram_t = gov.get("ram_total_gb")
        ram_s = f"{ram_u:.1f}/{ram_t:.0f} GB" if (ram_u is not None and ram_t) else "--"
        print(
            f"  {lvl_col}● Governor:{C_RESET}       {lvl} · CPU {gov.get('cpu_temp_c', '--')}°C · "
            f"PSI {gov.get('cpu_psi_10', '--')}% · Load {gov.get('load1', '--')} · RAM {ram_s}"
        )
        print(
            f"  {C_CYAN}● GPU / VRAM:{C_RESET}     {gov.get('vram_used_mb', '--')}/{gov.get('vram_total_mb', 4096)} MiB "
            f"(libre {gov.get('vram_free_mb', '--')} MiB) · {gov.get('gpu_temp_c', '--')}°C · "
            f"Util {gov.get('gpu_util_pct', '--')}% · Fan {gov.get('fan_cpu_rpm', '--')} RPM"
        )
        print(
            f"  {C_GREEN if inf.get('online', True) else C_RED}● Inferencia:{C_RESET}     "
            f"{inf.get('model', uni.get('default_model', DEFAULT_MODEL))} · lane={inf.get('lane', '--')} · "
            f"slots={inf.get('busy_slots', 0)}/{inf.get('total_slots', 1)} · "
            f"TTFT={inf.get('last_ttft_ms', '--')}ms · {inf.get('last_tok_s', '--')} tok/s"
        )
        hr = sc.get("hit_rate")
        hr_pct = f"{(hr * 100 if isinstance(hr, (int, float)) and hr <= 1 else hr):.1f}%" if hr is not None else "--"
        print(
            f"  {C_CYAN}● Semantic Cache:{C_RESET} Hit={hr_pct} · Entradas={sc.get('active_entries', 0)} · "
            f"Lookups={sc.get('total_lookups', 0)} · Tokens ahorrados={sc.get('tokens_saved', 0)}"
        )
        cas_state = f"{C_GREEN}ONLINE{C_RESET}" if cas.get("online") else f"{C_YELLOW}OFFLINE{C_RESET}"
        print(
            f"  {C_CYAN}● CaS Engine:{C_RESET}     {cas_state} · Builds={cas.get('builds', 0)} · "
            f"Compresión={cas.get('avg_compression_ratio', '--')} · Lat={cas.get('last_latency_ms', '--')}ms"
        )
        ev_gate = "PASS" if ev.get("passed") else ("FAIL" if ev.get("passed") is False else "--")
        print(
            f"  {C_GOLD}● Frontier Lab:{C_RESET}   SFI={lab.get('sfi', '--')} · Ciclos={lab.get('cycles', 0)} · "
            f"Exps={lab.get('experiments_count', 0)} · Propuestas={lab.get('pending_proposals', 0)} · "
            f"Eval={ev.get('overall_score', '--')} ({ev_gate}, p95={ev.get('p95_ms', '--')}ms)"
        )

    # Ollama check
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2) as r:
            tags = json.loads(r.read().decode("utf-8"))
            models = [m.get("name") for m in tags.get("models", [])]
            print(f"  {C_GREEN}● Motor Ollama:{C_RESET}    ACTIVO (Modelos: {', '.join(models[:4])})")
    except Exception:
        print(f"  {C_YELLOW}○ Motor Ollama:{C_RESET}    INACTIVO o no accesible en 11434")

    # Companion check
    res_comp = subprocess.run(["pgrep", "-f", "tardis_desktop_companion.py"], stdout=subprocess.PIPE)
    if res_comp.returncode == 0:
        print(f"  {C_GREEN}● Asistente Flotante:{C_RESET} ACTIVO sobre el Escritorio OS")
    else:
        print(f"  {C_DIM}○ Asistente Flotante: Inactivo (ejecuta 'tardis companion'){C_RESET}")

def _format_cli_reply(raw_text: str, show_think: bool = False) -> str:
    text = raw_text or ""
    think_matches = list(re.finditer(r"<think>([\s\S]*?)</think>", text, flags=re.IGNORECASE))
    if think_matches:
        if show_think:
            def _style_think(m):
                inner = m.group(1).strip()
                return f"{C_DIM}[🧠 Singularity Trace]\n{inner}\n[/🧠]{C_RESET}\n\n"
            text = re.sub(r"<think>([\s\S]*?)</think>", _style_think, text, flags=re.IGNORECASE)
        else:
            words = sum(len(m.group(1).split()) for m in think_matches)
            text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()
            text = f"{C_DIM}[🧠 Razonamiento profundo oculto ({words} pal.) · usa --show-think para verlo]{C_RESET}\n{text}"
    text = re.sub(
        r"<verify([^>]*)>([\s\S]*?)</verify>",
        lambda m: f"\n{C_CYAN}[✅ Verificación Sandbox{m.group(1)}]{C_RESET}\n{C_DIM}{m.group(2).strip()}{C_RESET}\n",
        text,
        flags=re.IGNORECASE,
    )
    return text.strip()

def _stream_chat_sse(message: str, active_m: str, canonical_mode: str, show_think: bool = False):
    use_mundo = active_m.lower().startswith("mundo-sin-censura")
    endpoint = "/api/mundo_sin_censura/chat/stream" if use_mundo else "/api/chat"
    url = f"{API_BASE}{endpoint}"
    if TOKEN:
        url += f"?key={TOKEN}"

    payload = {
        "message": message,
        "model": "mundo-sin-censura" if use_mundo else active_m,
        "inference_mode": canonical_mode,
        "stream": True,
        "num_predict": 1024,
        "max_tokens": 1024,
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream, application/json",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
        headers["X-GIA-Token"] = TOKEN

    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    t0 = time.perf_counter()
    first_tok_t = None
    chunks = 0
    full_buf = []
    in_think = False

    print(f"\n{C_GOLD}{C_BOLD}▲ TARDIS ({active_m} · {canonical_mode}):{C_RESET}")
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "application/json" in ctype:
                data = json.loads(resp.read().decode("utf-8"))
                reply = data.get("reply") or data.get("response") or ""
                print(_format_cli_reply(reply, show_think=show_think))
                print()
                return

            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if not body or body == "[DONE]":
                    continue
                try:
                    ev = json.loads(body)
                except Exception:
                    continue
                ev_type = (ev.get("type") or "").lower()
                if ev_type == "stage":
                    st = ev.get("stage") or ev.get("label") or ""
                    if st:
                        sys.stdout.write(f"{C_DIM}[etapa: {st}]{C_RESET} ")
                        sys.stdout.flush()
                elif ev_type in ("token", "delta") or "delta" in ev:
                    delta = str(ev.get("delta") or "")
                    if not delta:
                        continue
                    if first_tok_t is None:
                        first_tok_t = time.perf_counter()
                    chunks += 1
                    full_buf.append(delta)
                    if not show_think:
                        if "<think>" in delta.lower():
                            in_think = True
                            sys.stdout.write(f"{C_DIM}[🧠 pensando...]{C_RESET}")
                            sys.stdout.flush()
                            continue
                        if in_think:
                            if "</think>" in delta.lower():
                                in_think = False
                                after = re.split(r"</think>", delta, maxsplit=1, flags=re.IGNORECASE)[-1]
                                if after:
                                    sys.stdout.write(after)
                                    sys.stdout.flush()
                            continue
                    sys.stdout.write(delta)
                    sys.stdout.flush()
                elif ev_type == "error":
                    sys.stdout.write(f"\n{C_RED}Error SSE:{C_RESET} {ev.get('error')}\n")
                    sys.stdout.flush()

        elapsed = max(0.001, time.perf_counter() - t0)
        full_text = "".join(full_buf)
        ttft_ms = int((first_tok_t - t0) * 1000) if first_tok_t else int(elapsed * 1000)
        gen_s = max(0.05, (time.perf_counter() - first_tok_t) if first_tok_t else elapsed)
        approx_toks = max(chunks, len(full_text) // 4)
        tok_s = approx_toks / gen_s if approx_toks else 0.0
        print(f"\n{C_DIM}── TTFT: {ttft_ms}ms · {tok_s:.1f} tok/s · {elapsed:.2f}s ──{C_RESET}\n")
    except Exception as e:
        print(f"\n{C_RED}Error de streaming:{C_RESET} {e}")

def cmd_chat(message: str, mode: str = "fast", stream: bool = False, show_think: bool = False, model: str = None):
    active_m = model or os.environ.get("GIA_MODEL", DEFAULT_MODEL)
    canonical_mode = MODE_ALIASES.get((mode or "fast").lower(), "fast")
    m_label = active_m

    if stream:
        _stream_chat_sse(message, active_m, canonical_mode, show_think=show_think)
        return

    # Ejecutar petición con Barra de Avance Soberana TARDIS
    bar = None
    try:
        from tardis_progress import TemporalProgressBar, time_estimator
        est_sec = time_estimator.estimate(message, complexity=2, mode="gemini", model="mundo-sin-censura:latest")
        bar = TemporalProgressBar(
            prompt=message,
            estimated_duration=est_sec,
            engine_label="TARDIS SOBERANO",
            model_name=f"{m_label} [{canonical_mode}]",
            complexity_label="Inferencia Causal Línea Cero"
        )
        bar.start()
    except Exception:
        print(f"{C_DIM}Consultando a {m_label} ({canonical_mode}) en TARDIS...{C_RESET}")

    t0 = time.perf_counter()
    res = api_request("/api/chat", method="POST", payload={
        "message": message,
        "model": active_m,
        "inference_mode": canonical_mode,
        "stream": False,
        "num_predict": 600
    }, timeout=120)
    elapsed = time.perf_counter() - t0

    if bar:
        bar.finish(returncode=0 if ("reply" in res or "response" in res) else 1)

    reply = res.get("reply") or res.get("response")
    if reply is not None:
        formatted = _format_cli_reply(reply, show_think=show_think)
        print(f"\n{C_GOLD}{C_BOLD}▲ TARDIS ({m_label} · {canonical_mode}):{C_RESET}\n{formatted}\n{C_DIM}── {elapsed:.2f}s ──{C_RESET}\n")
    else:
        print(f"{C_RED}Error:{C_RESET} {res.get('error', 'Sin respuesta')}")

def cmd_reactivate():
    print(f"{C_CYAN}⚡ Reactivando todos los botones y subsistemas de hardware y software...{C_RESET}")
    res = api_request("/api/system/buttons/auto_activate_all", method="POST")
    if res.get("ok"):
        count = res.get("activated_count", 63)
        print(f"{C_GREEN}✓ Éxito: {count} subsistemas y botones activados.{C_RESET}")
    else:
        print(f"{C_YELLOW}Respuesta:{C_RESET} {res}")

def cmd_analyze():
    print(f"{C_CYAN}🧠 Analizando estructura conversacional y causal con TARDIS...{C_RESET}")
    subprocess.run([sys.executable, "/home/m11/Escritorio/GODWORKS SYSTEM/tardis_conversation_analyzer.py"])

def cmd_animate():
    print(f"{C_CYAN}🎬 Sintetizando videos animados de todas las fórmulas con TARDIS ChronoVision...{C_RESET}")
    subprocess.run([sys.executable, "/home/m11/Escritorio/GODWORKS SYSTEM/tardis_formula_animator.py"])

def cmd_vp(prompt: str, duration: float = 5.0):
    print(f"{C_CYAN}{C_BOLD}🎨 [CHRONOVISION PIXEL ART 1080P60 · COMANDO /vp]{C_RESET}")
    print(f"  • Concepto:       {prompt}")
    print(f"  • Arquitectura:   Procedural Nano Banana Blueprint [Sujeto + Acción + Contexto + Estilo]")
    print(f"  • Resolución:     1080P Full HD (1920x1080) | Tasa: 60 FPS Nativos")
    print(f"  • Duración:       {duration}s | Aceleración: NVIDIA NVENC Hardware\n")
    try:
        from core.tardis_vp_engine import generate_vp_pixelart_video
        res = generate_vp_pixelart_video(prompt, duration_sec=duration)
        print(f"\n{C_GREEN}{C_BOLD}✓ Síntesis Procedural Pixel Art 1080P60 Completada:{C_RESET}")
        print(f"  ● Concepto:       {res.get('concept', prompt)}")
        print(f"  ● Sujeto:         {res.get('subject', 'Entidad procedural central')}")
        print(f"  ● Acción:         {res.get('action', 'Evolución dinámica continua')}")
        print(f"  ● Contexto:       {res.get('context', 'Atmósfera y entorno cinemático')}")
        print(f"  ● Estilo:         {res.get('art_style', 'Pixel Art 1080P60')}")
        if res.get('formula_latex'):
            print(f"  ● Ecuación:       {res['formula_latex']}")
        if res.get('spectral_research'):
            print(f"  ● Rigor Espectral:{res['spectral_research']}")
        print(f"  ● Resolución:     {res['resolution']}")
        print(f"  ● Tasa / Cuadros: {res['framerate']} FPS Nativos ({int(res['framerate'] * res['duration_sec'])} cuadros)")
        print(f"  ● Boceto 1080P:   {res['sketch_image_1080p']}")
        print(f"  ● Video MP4 60p:  {res['video_path']} ({res['file_size_mb']} MB)")
        print(f"  ● Sonificación:   Multiplexada en MP4 con frecuencias cuánticas")
        print(f"  ● Tiempo Total:   {res['elapsed_seconds']}s")
    except Exception as e:
        print(f"{C_RED}❌ Error generando video Pixel Art:{C_RESET} {e}")

def cmd_v(prompt: str, frames: int = 60, fast: bool = True):
    mode_lbl = "Procedural GPU Core (Nano Banana Blueprint · NVENC 60 FPS)" if fast else "Blender 5.0.1 (Cycles / EEVEE Next PBR)"
    print(f"{C_CYAN}{C_BOLD}🌌 [CHRONOVISION 3D HYPER-PHYSICS · COMANDO /v]{C_RESET}")
    print(f"  • Cuestionamiento / Teoría: {prompt}")
    print(f"  • Motor:          {mode_lbl}")
    print(f"  • Cuadros:        {frames} frames @ 60 FPS Nativos\n")
    try:
        from core.tardis_hyper_physics_animator import TardisHyperPhysicsAnimator
        animator = TardisHyperPhysicsAnimator.get_instance()
        q = f"{prompt} --fast" if fast and "--fast" not in prompt and "--procedural" not in prompt else prompt
        mp4_path, gif_path, meta = animator.generate_physics_video(
            query=q,
            frames=frames,
            fps=60,
            ported_fps=60,
            width=1920,
            height=1080,
            hdr=False
        )
        print(f"\n{C_GREEN}{C_BOLD}✓ Síntesis de Física 3D Procedural Completada:{C_RESET}")
        print(f"  ● Título:         {meta['title']}")
        print(f"  ● Dominio:        {meta.get('domain', 'Física Teórica')} · {meta.get('category', 'General')}")
        print(f"  ● Ecuación:       {meta['formula_latex']}")
        print(f"  ● Abstracción:    {meta.get('abstraction_level', 'Simulación Geométrica 3D')}")
        print(f"  ● Topología 3D:   {meta.get('topology_type', 'procedural')}")
        print(f"  ● Motor:          {meta.get('render_engine')}")
        print(f"  ● Resolución:     {meta['resolution']} @ {meta['fps']} FPS Nativos ({meta['frames']} frames)")
        print(f"  ● Video MP4 60p:  {meta['mp4_path']} ({meta['size_mb']} MB)")
        print(f"  ● Preview GIF:    {meta['gif_path']}")
        print(f"  ● Sonificación:   Multiplexada en MP4 con frecuencias cuánticas")
        print(f"  ● Tiempo Total:   {meta['elapsed_seconds']}s")
    except Exception as e:
        print(f"{C_RED}❌ Error generando video de física /v:{C_RESET} {e}")

def cmd_explain_screen():
    print(f"{C_CYAN}📸 Capturando pantalla de escritorio y analizando con IA...{C_RESET}")
    res = api_request("/api/system/companion/explain_os_screen", method="POST", payload={}, timeout=35)
    if "explanation" in res:
        print(f"\n{C_GREEN}{C_BOLD}▲ Análisis de Pantalla OS:{C_RESET}\n{res['explanation']}\n")
    else:
        print(f"{C_RED}Error analizando pantalla:{C_RESET} {res.get('error', 'Sin datos')}")

def interactive_repl():
    print_banner()
    print(f"{C_DIM}Escribe tu consulta para chatear con el núcleo soberano, o comandos especiales:")
    print("  /status      - Ver salud de servidores")
    print("  /reactivate  - Reactivar todos los botones y módulos")
    print("  /analyze     - Analizar estructura causal de la conversación")
    print("  /animate     - Sintetizar videos animados de todas las fórmulas")
    print("  /v <teoría>  - Sintetizar simulación de física 3D procedural @ 60 FPS (Nano Banana)")
    print("  /vp <texto>  - Generar video Pixel Art hiper-realista a 1080P @ 60 FPS (Nano Banana)")
    print("  /screen      - Explicar lo que hay en tu pantalla")
    print("  /companion   - Abrir el asistente flotante en tu escritorio")
    print(f"  /exit        - Salir de la consola{C_RESET}\n")

    while True:
        try:
            line = input(f"{C_CYAN}{C_BOLD}TARDIS > {C_RESET}").strip()
            if not line:
                continue
            if line in ("/exit", "exit", "quit", ":q"):
                print(f"{C_GREEN}Hasta luego.{C_RESET}")
                break
            elif line in ("/status", "status"):
                cmd_status()
            elif line in ("/reactivate", "reactivate"):
                cmd_reactivate()
            elif line in ("/analyze", "analyze"):
                cmd_analyze()
            elif line in ("/animate", "animate"):
                cmd_animate()
            elif line.startswith("/v ") or line.startswith("v "):
                arg_v = line.split(" ", 1)[1].strip()
                cmd_v(arg_v)
            elif line in ("/v", "v"):
                cmd_v("kerr_black_hole")
            elif line.startswith("/vp ") or line.startswith("vp "):
                arg_vp = line.split(" ", 1)[1].strip()
                cmd_vp(arg_vp)
            elif line in ("/vp", "vp"):
                cmd_vp("Agujero Negro de Kerr con Disco de Acrecion")
            elif line in ("/screen", "screen"):
                cmd_explain_screen()
            elif line in ("/companion", "companion"):
                subprocess.Popen(
                    ["/home/m11/Escritorio/GODWORKS SYSTEM/launch_tardis_companion.sh"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                print(f"{C_GREEN}✓ Asistente flotante lanzado.{C_RESET}")
            else:
                cmd_chat(line)
        except (KeyboardInterrupt, EOFError):
            print(f"\n{C_GREEN}Sesión finalizada.{C_RESET}")
            break

def cmd_voice(subcmd: str = "status", arg: str = None):
    print(f"{C_BOLD}--- GESTIÓN DE MENSAJES DE VOZ RECURRENTES ---{C_RESET}")
    if subcmd in ("status", "estado"):
        res = api_request("/api/telegram/voice_recurring")
        st_lbl = f"{C_GREEN}ACTIVO 24/7{C_RESET}" if (res.get("running") and res.get("enabled")) else f"{C_YELLOW}PAUSADO{C_RESET}"
        print(f"  ● Estado:       {st_lbl}")
        print(f"  ● Intervalo:    Cada {res.get('interval_minutes')} minutos ({res.get('interval_seconds')}s)")
        print(f"  ● Modo:         {str(res.get('mode', '')).upper()}")
        print(f"  ● Voz:          {res.get('voice_id')}")
        print(f"  ● Próximo Envío: en {res.get('next_dispatch_in_seconds')}s")
        print(f"  ● Despachos:    {res.get('total_dispatches')}")
    elif subcmd in ("on", "start", "activar"):
        mins = float(arg) if arg and arg.replace(".", "", 1).isdigit() else None
        payload = {"action": "start", "enabled": True}
        if mins:
            payload["interval_minutes"] = mins
        res = api_request("/api/telegram/voice_recurring", method="POST", payload=payload)
        print(f"  {C_GREEN}✓ Mensajes de voz recurrentes activados.{C_RESET}")
    elif subcmd in ("off", "stop", "desactivar"):
        res = api_request("/api/telegram/voice_recurring", method="POST", payload={"action": "stop", "enabled": False})
        print(f"  {C_YELLOW}✓ Mensajes de voz recurrentes pausados.{C_RESET}")
    elif subcmd in ("now", "ahora", "send", "despachar"):
        print(f"{C_CYAN}🎙️ Despachando nota de voz al instante...{C_RESET}")
        res = api_request("/api/telegram/voice_recurring", method="POST", payload={"action": "now", "mode": arg})
        if res.get("voice_sent"):
            print(f"  {C_GREEN}✓ Nota de voz enviada con éxito ({res.get('mode')}).{C_RESET}")
        else:
            print(f"  {C_YELLOW}Resultado:{C_RESET} {res}")

def cmd_infinite(task_str: str):
    print(f"{C_CYAN}{C_BOLD}🛸 [TARDIS INFINITE CODE] Fusión Cuádruple de Frontera:{C_RESET}")
    print(f"  • Gemini Flash High (Scout) + Gemini Pro XHigh (Arquitectura) + Claude Sonnet (Síntesis) + Claude Opus (Apex)")
    print(f"  • Acelerador Externo: Chinese Cloud API (300+ tok/s) | Respaldo: Núcleo Soberano Kaiju\n")
    print(f"{C_GOLD}Tarea:{C_RESET} {task_str}")
    # DIRECTIVA DEL ARQUITECTO: sin límite por defecto; FTL_INFINITE_TIMEOUT
    # sólo aplica si se define explícitamente > 0.
    _inf_raw = (_os.environ.get("FTL_INFINITE_TIMEOUT") or "").strip()
    try:
        _inf_to = float(_inf_raw) if _inf_raw not in ("", "0", "0.0") else None
    except ValueError:
        _inf_to = None
    res = api_request("/api/tardis/infinite_code/execute", method="POST", payload={"task": task_str, "background": False}, timeout=_inf_to)
    if res.get("ok"):
        print(f"\n{C_GREEN}✔ Síntesis completada con éxito en {res.get('elapsed_seconds', 0)}s:{C_RESET}")
        print(res.get("summary", ""))
    else:
        print(f"\n{C_RED}❌ Error en Infinite Code:{C_RESET} {res.get('error')}")

def cmd_phone(subcmd: str, extra_args: list = None):
    extra = extra_args or []
    sub = (subcmd or "status").lower()

    if sub in ("status", "estado", "info"):
        print(f"{C_CYAN}{C_BOLD}📱 [TARDIS POCKET :: TELEMETRÍA Y CONTROL MÓVIL]{C_RESET}")
        res = api_request("/api/pocket/telephony")
        if res.get("ok"):
            conn = res.get("connection", {})
            tel = res.get("telephony", {})
            pkt = res.get("pocket", {})
            bat = pkt.get("battery", {})
            sim_ok = tel.get("sim_present", False)
            sim_str = f"{C_GREEN}PRESENTE{C_RESET}" if sim_ok else f"{C_YELLOW}SIN SIM ({tel.get('sim_state')}){C_RESET}"
            adb_str = f"{C_GREEN}CONECTADO ({conn.get('transport')}){C_RESET}" if conn.get("adb_connected") else f"{C_RED}DESCONECTADO{C_RESET}"
            fwd_str = f"{C_GREEN}8080 OK{C_RESET}" if conn.get("forward_8080") else f"{C_RED}8080 FAIL{C_RESET}"
            rev_str = f"{C_GREEN}8757 OK{C_RESET}" if conn.get("reverse_8757") else f"{C_RED}8757 FAIL{C_RESET}"

            print(f"  ● Dispositivo:    {C_BOLD}{res.get('device')}{C_RESET} ({res.get('serial')})")
            print(f"  ● Enlace ADB:     {adb_str}")
            print(f"  ● Túneles:        {fwd_str} | {rev_str}")
            print(f"  ● Tarjeta SIM:    {sim_str}")
            print(f"  ● Operador:       {tel.get('operator') or 'Sin operador'} (Red: {tel.get('network_type')})")
            print(f"  ● Batería Móvil:  {bat.get('level', '?')}% ({'Cargando ⚡' if bat.get('charging') else 'Batería 🔋'})")
            print(f"  ● Ruta Activa:    {pkt.get('route_mode')} ({pkt.get('client_ip')})")
            print(f"  ● Modo RIL:       {C_GREEN}{tel.get('telephony_subsystem')}{C_RESET}")
        else:
            print(f"  {C_RED}❌ Error consultando estado móvil:{C_RESET} {res.get('error')}")

    elif sub in ("call", "llamar", "marcar"):
        if not extra:
            print(f"{C_YELLOW}Uso:{C_RESET} tardis phone call <número>")
            return
        num = extra[0]
        print(f"{C_CYAN}📞 Marcando a {num} a través de la red celular de TARDIS POCKET...{C_RESET}")
        res = api_request("/api/pocket/call", method="POST", payload={"number": num})
        if res.get("ok"):
            print(f"  {C_GREEN}✓ Llamada iniciada exitosamente hacia {num}.{C_RESET}")
        else:
            print(f"  {C_RED}❌ Error al llamar:{C_RESET} {res.get('result', {}).get('error', res.get('error'))}")

    elif sub in ("hangup", "colgar", "end"):
        print(f"{C_CYAN}📴 Cortando llamada activa...{C_RESET}")
        res = api_request("/api/pocket/hangup", method="POST", payload={})
        if res.get("ok"):
            print(f"  {C_GREEN}✓ Llamada finalizada.{C_RESET}")
        else:
            print(f"  {C_YELLOW}Resultado:{C_RESET} {res}")

    elif sub in ("answer", "contestar"):
        res = api_request("/api/pocket/answer", method="POST", payload={})
        print(f"  {C_GREEN}✓ Llamada contestada.{C_RESET}" if res.get("ok") else f"  {C_RED}❌ Error:{C_RESET} {res}")

    elif sub in ("sms", "texto"):
        if len(extra) < 2:
            print(f"{C_YELLOW}Uso:{C_RESET} tardis phone sms <número> <mensaje>")
            return
        num = extra[0]
        msg = " ".join(extra[1:])
        print(f"{C_CYAN}📱 Enviando SMS a {num} vía tarjeta SIM TARDIS POCKET...{C_RESET}")
        res = api_request("/api/sms/send", method="POST", payload={"to": num, "message": msg, "provider": "tardis_pocket"})
        if res.get("ok") or res.get("success"):
            print(f"  {C_GREEN}✓ SMS enviado satisfactoriamente.{C_RESET}")
        else:
            print(f"  {C_RED}❌ Error al enviar SMS:{C_RESET} {res.get('error')}")

    elif sub in ("data", "datos"):
        mode = extra[0].lower() if extra else "on"
        enable = mode in ("on", "enable", "activar", "1", "true")
        print(f"{C_CYAN}📶 Configurando datos móviles ({'ACTIVAR' if enable else 'DESACTIVAR'})...{C_RESET}")
        res = api_request("/api/pocket/data", method="POST", payload={"enable": enable})
        print(f"  {C_GREEN}✓ Datos móviles actualizados.{C_RESET}" if res.get("ok") else f"  {C_RED}❌ Error:{C_RESET} {res}")

    elif sub in ("tether", "anclaje"):
        mode = extra[0].lower() if extra else "on"
        enable = mode in ("on", "enable", "activar", "1", "true")
        print(f"{C_CYAN}🔄 Configurando USB Tethering ({'ACTIVAR' if enable else 'DESACTIVAR'})...{C_RESET}")
        res = api_request("/api/pocket/tether", method="POST", payload={"enable": enable})
        print(f"  {C_GREEN}✓ Anclaje USB actualizado.{C_RESET}" if res.get("ok") else f"  {C_RED}❌ Error:{C_RESET} {res}")

    elif sub in ("connect", "conectar"):
        print(f"{C_CYAN}🛰️ Comprobando y asegurando túnel con TARDIS POCKET...{C_RESET}")
        res = api_request("/api/pocket/connect", method="POST", payload={})
        print(f"  {C_GREEN}✓ Vínculo asegurado:{C_RESET} {res}")

def cmd_visual(sub: str, extra: list):
    try:
        from core.visual_intelligence_engine import get_visual_intelligence_engine
        vie = get_visual_intelligence_engine()
    except Exception as e:
        print(f"{C_RED}❌ Error importando Inteligencia Visual:{C_RESET} {e}")
        return

    sub = (sub or "status").lower()
    if sub in ("status", "estado"):
        st = vie.get_status()
        print(f"\n{C_CYAN}{C_BOLD}👁️ --- TARDIS :: INTELIGENCIA VISUAL ---{C_RESET}")
        print(f"  {C_GREEN}● Estado:{C_RESET}             {st.get('status').upper()}")
        print(f"  {C_CYAN}  Motor:{C_RESET}              {st.get('engine')}")
        print(f"  {C_CYAN}  Orquestador:{C_RESET}        {st.get('orchestrator')}")
        print(f"  {C_CYAN}  Whisper LPU:{C_RESET}        {st.get('whisper_accel')}")
        print(f"  {C_CYAN}  Visión VLM:{C_RESET}         {('Listo · ' + str(st.get('vlm_model'))) if st.get('vlm_ready') else 'No disponible'}")
        print(f"  {C_CYAN}  OCR Pytesseract:{C_RESET}    {'Listo' if st.get('ocr_ready') else 'No disponible'}")
        print(f"  {C_CYAN}  Veredictos:{C_RESET}         {st.get('stored_verdicts_count', 0)}")
        print(f"  {C_CYAN}  Videos en Bóveda:{C_RESET}   {st.get('stored_videos_count')}")
        print(f"  {C_CYAN}  Imágenes en Bóveda:{C_RESET} {st.get('stored_images_count')}")
        print(f"  {C_CYAN}  Bóveda Videos:{C_RESET}      {st.get('vault_dir')}")

    elif sub in ("list", "videos", "listar"):
        vids = vie.list_stored_videos(limit=15)
        print(f"\n{C_CYAN}{C_BOLD}📂 --- BÓVEDA DE VIDEOS ALMACENADOS ({len(vids)}) ---{C_RESET}")
        for v in vids:
            print(f"  {C_GREEN}🎬 [{v.get('id')}]{C_RESET} {v.get('duration')}s ({v.get('width')}x{v.get('height')})")
            print(f"     {C_DIM}Remitente: {v.get('user_name')} | {v.get('created_at')[:16]}{C_RESET}")
            print(f"     {C_YELLOW}Resumen:{C_RESET} {v.get('summary', '')[:120]}...\n")

    elif sub in ("veredicto", "verdict", "alrededor", "entorno", "dictamen"):
        camera = "auto"
        question = " ".join(extra).strip() if extra else ""
        if extra and extra[0].lower() in ("c310", "godeye", "local", "webcam", "auto"):
            camera = extra[0].lower()
            question = " ".join(extra[1:]).strip()
        print(f"{C_CYAN}👁️ Capturando entorno ({camera}) y emitiendo veredicto soberano...{C_RESET}")
        try:
            res_v = vie.analyze_surroundings(camera=camera, question=question, source="cli", user_name="CLI User")
            print(f"\n{res_v.full_report}\n")
            print(f"{C_DIM}Imagen: {res_v.file_path}{C_RESET}")
        except Exception as e_v:
            print(f"{C_RED}❌ No se pudo emitir el veredicto: {e_v}{C_RESET}")

    elif sub in ("analyze", "analizar", "ver"):
        if not extra:
            print(f"{C_YELLOW}Uso: tardis visual analyze <ruta_del_video_o_imagen> [caption]{C_RESET}")
            return
        from pathlib import Path
        target = Path(extra[0])
        caption = " ".join(extra[1:]) if len(extra) > 1 else ""
        if not target.exists():
            print(f"{C_RED}❌ Archivo no encontrado: {target}{C_RESET}")
            return
        ext = target.suffix.lower()
        print(f"{C_CYAN}👁️ Procesando percepción visual y cognitiva sobre {target.name}...{C_RESET}")
        if ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
            res = vie.process_image(target, source="cli", user_name="CLI User", caption=caption)
        elif ext in (".mp3", ".wav", ".ogg", ".m4a"):
            res = vie.process_sound(target, source="cli", user_name="CLI User", caption=caption)
        else:
            res = vie.process_video(target, source="cli", user_name="CLI User", caption=caption)
        print(f"\n{res.full_report}\n")

def cmd_distribute(task: str):
    print(f"\n{C_CYAN}{C_BOLD}⚡ [TARDIS CLUSTER :: DIVISIÓN Y DISTRIBUCIÓN DE PROCESAMIENTO]{C_RESET}")
    print(f"  {C_GOLD}Tarea:{C_RESET} {task}")
    print(f"  {C_CYAN}Despachando a 20 núcleos de cómputo (20 locales Intel Core i9-13900H + 4 Apple iMac 14,1)...{C_RESET}\n")

    bar = None
    try:
        from tardis_progress import TemporalProgressBar, time_estimator
        est_sec = time_estimator.estimate(task, complexity=3, mode="gemini", model="cluster-20cores")
        bar = TemporalProgressBar(
            prompt=task,
            estimated_duration=est_sec,
            engine_label="TARDIS CLUSTER",
            model_name="Alfa (ASUS VivoBook 16X) + Beta (iMac 14,1)",
            complexity_label="Cómputo Heterogéneo Distribuido"
        )
        bar.start()
    except Exception:
        pass

    try:
        from core.tardis_distributed_mesh import get_mesh
        res = get_mesh().split_and_distribute_task(task)
        if bar:
            bar.finish(returncode=0 if res.get("ok") else 1)

        if res.get("ok"):
            print(f"\n{C_GREEN}{C_BOLD}✓ Procesamiento distribuido completado en {res.get('elapsed_seconds')}s:{C_RESET}\n")
            print(res.get("unified_reach_response", ""))
        else:
            print(f"{C_RED}❌ Error en procesamiento distribuido:{C_RESET} {res.get('error')}")
    except Exception as e:
        if bar:
            bar.finish(returncode=1)
        print(f"{C_RED}❌ Error en procesamiento distribuido:{C_RESET} {e}")
def cmd_synergy(prompt: str = ""):
    try:
        from core.tardis_hybrid_synergy import get_tardis_hybrid_synergy
        syn = get_tardis_hybrid_synergy()
        if prompt:
            print(f"\n{C_CYAN}{C_BOLD}=== EVALUACIÓN DE SINERGIA HÍBRIDA (TARDIS APEX) ==={C_RESET}")
            res = syn.evaluate_optimal_combination(prompt, target_environment="cli")
            print(f"{C_BOLD}Prompt:{C_RESET} {prompt}")
            print(f"{C_BOLD}Estrategia:{C_RESET} {res['strategy_summary']}")
            print(f"{C_BOLD}Latencia Esperada:{C_RESET} {res['expected_latency']}")
            print(f"{C_BOLD}Puntuación de Sinergia:{C_RESET} {C_GREEN}{res['synergy_score']}%{C_RESET}\n")
            print(f"{C_YELLOW}Modelos Comprometidos:{C_RESET}")
            for m in res['models_engaged']:
                print(f"  • {m['name']} [{m['category']}] ({m['provider']})")
            print(f"\n{C_BLUE}Capas de Ingeniería Comprometidas:{C_RESET}")
            for l in res['engineering_layers_engaged']:
                print(f"  • {l['name']} [{l['paradigm']}]")
        else:
            matrix = syn.get_full_matrix()
            print(f"\n{C_CYAN}{C_BOLD}=== MATRIZ DE SINERGIA HÍBRIDA DE MODELOS E INGENIERÍAS ==={C_RESET}")
            print(f"Versión: {matrix['version']} | Modelos Activos: {matrix['models_count']} | Capas: {matrix['engineering_layers_count']}\n")
            print(f"{C_YELLOW}{C_BOLD}--- MODELOS HÍBRIDOS DISPONIBLES ---{C_RESET}")
            for k, m in matrix['models'].items():
                status_icon = "🟢" if m.get("active") else "⚪"
                print(f"  {status_icon} [{k}] {m['name']} ({m['context_tokens']} tokens) -> {m['latency_tier']}")
            print(f"\n{C_BLUE}{C_BOLD}--- CAPAS DE INGENIERÍA SOBERANAS ---{C_RESET}")
            for k, l in matrix['engineering_layers'].items():
                status_icon = "⚡" if l.get("active") else "⚪"
                print(f"  {status_icon} [{k}] {l['name']}")
                print(f"     └ Paradigma: {l['paradigm']}")
        print()
    except Exception as e:
        print(f"{C_RED}❌ Error al consultar Matriz de Sinergia:{C_RESET} {e}")

def main():
    parser = argparse.ArgumentParser(description="TARDIS Sovereign CLI Interface", add_help=True)
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("status", help="Muestra el estado del sistema y servicios")
    subparsers.add_parser("reactivate", help="Reactiva los 63 botones y subsistemas")
    subparsers.add_parser("analyze", help="Analiza la estructura conversacional y causal")
    subparsers.add_parser("animate", help="Sintetiza videos animados de todas las fórmulas")
    v_p = subparsers.add_parser("v", help="Sintetiza simulación de física 3D procedural @ 60 FPS Nativos (Nano Banana)")
    v_p.add_argument("prompt", nargs="+", help="Teorema o cuestionamiento físico, químico o social")
    v_p.add_argument("--frames", type=int, default=60, help="Número de cuadros (def: 60 = 1s a 60 FPS)")
    v_p.add_argument("--blender", action="store_true", default=False, help="Usar Blender 5.0.1 PBR en lugar del motor procedural directo GPU")
    vp_p = subparsers.add_parser("vp", help="Sintetiza video Pixel Art hiper-realista a 1080P @ 60 FPS (Nano Banana)")
    vp_p.add_argument("prompt", nargs="+", help="Texto o tema para el video Pixel Art")
    vp_p.add_argument("--duration", type=float, default=5.0, help="Duración en segundos (por defecto 5.0 s)")
    subparsers.add_parser("explain-screen", help="Captura y explica la pantalla del SO")
    subparsers.add_parser("companion", help="Lanza el asistente flotante de escritorio")

    dist_p = subparsers.add_parser("distribute", aliases=["distribuir", "repartir"], help="Divide y distribuye el procesamiento entre Alfa y Mac 14,1")
    dist_p.add_argument("task", nargs="+", help="Tarea a procesar en el clúster heterogéneo")

    vis_p = subparsers.add_parser("visual", aliases=["vision", "inteligencia-visual"], help="Inteligencia Visual (ver, comprender y almacenar videos/imágenes)")
    vis_p.add_argument("subcommand", nargs="?", default="status", choices=["status", "list", "videos", "analyze", "ver", "veredicto", "verdict", "dictamen", "alrededor", "entorno"], help="Subcomando de visión")
    vis_p.add_argument("extra_args", nargs="*", default=[], help="Ruta de archivo o argumentos")

    phone_p = subparsers.add_parser("phone", help="Control móvil celular TARDIS POCKET (llamadas, SMS, datos, tethering)")
    phone_p.add_argument("subcommand", nargs="?", default="status", choices=["status", "call", "hangup", "answer", "sms", "data", "tether", "connect"], help="Subcomando de telefonía")
    phone_p.add_argument("extra_args", nargs="*", default=[], help="Argumentos adicionales (número, mensaje, etc.)")

    voice_p = subparsers.add_parser("voice", help="Control de mensajes de voz recurrentes")
    voice_p.add_argument("subcommand", nargs="?", default="status", choices=["status", "on", "off", "now"], help="Subcomando de voz")
    voice_p.add_argument("arg", nargs="?", default=None, help="Parámetro (minutos o modo)")

    chat_p = subparsers.add_parser("chat", help="Preguntar al núcleo soberano")
    chat_p.add_argument("message", nargs="+", help="Mensaje para el modelo")
    chat_p.add_argument("--mode", default="fast", choices=["fast", "precision", "deep", "singularity_deep", "critique", "multi_agent_critique"], help="Modo de inferencia (fast|precision|deep|critique)")
    chat_p.add_argument("--model", default=None, help="Modelo explícito (por defecto mundo-sin-censura:latest)")
    chat_p.add_argument("--stream", action="store_true", default=False, help="Streaming SSE en vivo con TTFT y tok/s")
    chat_p.add_argument("--show-think", action="store_true", default=False, help="Mostrar traza de razonamiento <think>...")

    infinite_p = subparsers.add_parser("infinite", help="Ejecutar TARDIS Infinite Code (Fusión Cuádruple de Frontera)")
    infinite_p.add_argument("task", nargs="+", help="Meta o tarea de código para síntesis cuádruple")

    subparsers.add_parser("mesh", help="Supervisa el clúster de cómputo distribuido (Local + iMac 14,1)")
    subparsers.add_parser("cluster", help="Supervisa el clúster de cómputo distribuido (Local + iMac 14,1)")
    vsnap_p = subparsers.add_parser("voice-snap", help="Inicia el asistente de voz interactivo activado por chasquido de dedos")
    vsnap_p.add_argument("extra_args", nargs="*", default=[], help="Argumentos para tardis-voice")
    snap_p = subparsers.add_parser("snap", help="Asistente de voz activado por chasquido de dedos")
    snap_p.add_argument("extra_args", nargs="*", default=[], help="Argumentos para tardis-voice")

    syn_p = subparsers.add_parser("synergy", aliases=["sinergia", "hibrido"], help="Matriz de Sinergia Híbrida de Modelos e Ingenierías")
    syn_p.add_argument("prompt", nargs="*", default=[], help="Prompt o tarea para evaluar combinación óptima")

    args, unknown = parser.parse_known_args()

    if not args.command:
        interactive_repl()
    elif args.command in ("synergy", "sinergia", "hibrido"):
        cmd_synergy(" ".join(args.prompt))
    elif args.command in ("voice-snap", "snap", "asistente-voz"):
        subprocess.run(["/home/m11/.local/bin/tardis-voice"] + sys.argv[2:])
    elif args.command in ("mesh", "cluster"):
        subprocess.run(["/home/m11/.local/bin/tardis-mesh"])
    elif args.command in ("distribute", "distribuir", "repartir"):
        cmd_distribute(" ".join(args.task))
    elif args.command == "infinite":
        cmd_infinite(" ".join(args.task))
    elif args.command == "status":
        cmd_status()
    elif args.command in ("visual", "vision", "inteligencia-visual"):
        cmd_visual(args.subcommand, args.extra_args)
    elif args.command == "reactivate":
        cmd_reactivate()
    elif args.command == "analyze":
        cmd_analyze()
    elif args.command == "animate":
        cmd_animate()
    elif args.command == "v":
        q = " ".join(args.prompt)
        fast_mode = not args.blender
        cmd_v(q, frames=args.frames, fast=fast_mode)
    elif args.command == "vp":
        cmd_vp(" ".join(args.prompt), duration=args.duration)
    elif args.command == "explain-screen":
        cmd_explain_screen()
    elif args.command == "companion":
        subprocess.Popen(
            ["/home/m11/Escritorio/GODWORKS SYSTEM/launch_tardis_companion.sh"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        print(f"{C_GREEN}✓ Asistente flotante lanzado.{C_RESET}")
    elif args.command == "phone":
        cmd_phone(args.subcommand, args.extra_args)
    elif args.command == "voice":
        cmd_voice(args.subcommand, args.arg)
    elif args.command == "chat":
        cmd_chat(
            " ".join(args.message),
            mode=args.mode,
            stream=args.stream,
            show_think=args.show_think,
            model=args.model,
        )

if __name__ == "__main__":
    main()
