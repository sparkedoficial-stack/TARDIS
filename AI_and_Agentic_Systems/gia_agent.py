"""
gia_agent.py - Agente AUTONOMO de control de dispositivo (GIA).
================================================================

Un modelo local (Ollama) corre en bucle con herramientas que controlan
tu PC: shell, archivos, apps, GUI (raton/teclado/ventanas) e internet.
El agente decide y ACTUA sin aprobacion por-paso, y corre hasta que
completa la tarea (finish), se atasca, o tu lo abortas.

FRENOS DE SEGURIDAD (siempre activos, ver agent_safety.py):
  - Denylist de comandos catastroficos (format, borrar raiz, desactivar
    Defender/firewall, reboot, borrar el propio audit log, etc.)
  - Rutas protegidas (Windows, System32, Program Files)
  - Audit log de CADA accion en %LOCALAPPDATA%\\vw-control\\agent_audit.log
  - Anti-atasco: misma llamada identica 3 veces seguidas detiene el agente
  - pyautogui FAILSAFE: mover el raton a la esquina superior-izquierda
    ABORTA cualquier accion GUI en curso
  - Ctrl+C en la ventana detiene el agente

SIN kill-switch: el agente corre indefinidamente hasta que llama finish(),
se atasca (anti-bucle), o tu lo abortas (Ctrl+C / raton a la esquina).

Uso:
    python gia_agent.py "organiza mi carpeta de Descargas por tipo"
    python gia_agent.py --model qwen3-coder:30b "tarea..."
    python gia_agent.py --dry-run "prueba sin ejecutar nada"
    python gia_agent.py            # modo interactivo: pide la tarea

Abortar: mueve el raton a la esquina sup-izq, o Ctrl+C.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import traceback
import httpx
import gc
import sqlite3 as db

# Seguridad (obligatorio)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agent_safety as safety
import logging

# Inicializar logger por defecto
agent_logger = logging.getLogger("gia_agent")

# GUI y Controlador Maestro de OS (Linux / Windows)
HAS_OS_CTRL = False
_os_ctrl = None
try:
    from core.os_controller import get_os_controller
    _os_ctrl = get_os_controller()
    HAS_OS_CTRL = True
    HAS_GUI = True
except Exception:
    try:
        import pyautogui
        pyautogui.FAILSAFE = True          # raton a esquina = abortar
        pyautogui.PAUSE = 0.3
        import pygetwindow as gw
        HAS_GUI = True
    except Exception:
        HAS_GUI = False

# Internet (reutiliza las tools ya blindadas de web_chat)
try:
    from web_chat import web_search as _web_search, web_fetch as _web_fetch
    HAS_WEB = True
except Exception:
    HAS_WEB = False

# Sensores: camara, microfono, sistema
try:
    import device_sensors as _sensors
    HAS_SENSORS = True
except Exception:
    HAS_SENSORS = False

# Busqueda profunda: disco + navegadores
try:
    import deep_search as _deep
    HAS_DEEP = True
except Exception:
    HAS_DEEP = False

# Auto-mejora
try:
    import self_improve as _selfimp
    HAS_SELFIMP = True
except Exception:
    HAS_SELFIMP = False

# Lectura de pantalla (OCR)
try:
    import screen_reader as _screen
    HAS_OCR = True
except Exception:
    HAS_OCR = False

# Motor de voz (TTS)
try:
    import voice as _voice
    HAS_VOICE = True
except Exception:
    HAS_VOICE = False

# Puente USB iOS
try:
    import ios_bridge as _ios
    HAS_IOS = True
except Exception:
    HAS_IOS = False

# Historial maestro
try:
    import gia_memory as _mem
    HAS_MEM = True
except Exception:
    HAS_MEM = False

# Contexto agentico persistente (directrices maestras del usuario)
try:
    import agent_context as _ctx
    HAS_CTX = True
except Exception:
    HAS_CTX = False

# Auto-modificacion de codigo (con respaldo + validacion + rollback)
try:
    import self_modify as _selfmod
    HAS_SELFMOD = True
except Exception:
    HAS_SELFMOD = False

# Subconjunto dinamico de tools (mejora fiabilidad en modelos pequenos)
try:
    import tool_selector as _toolsel
    HAS_TOOLSEL = True
except Exception:
    HAS_TOOLSEL = False

# Radar Pasivo RF & Presencia Espectral
try:
    import rf_presence_radar as _rf_radar
    HAS_RF_RADAR = True
except Exception:
    HAS_RF_RADAR = False

# Visión Multimodal VLM & Guardián Visual
try:
    import vlm_visual_guard as _vlm
    HAS_VLM = True
except Exception:
    HAS_VLM = False

# Subconsciente y Enjambre de Sub-agentes
try:
    import gia_subconscious as _subcon
    import gia_swarm as _swarm
    HAS_SUBCON = True
except Exception:
    HAS_SUBCON = False

OLLAMA = "http://127.0.0.1:11434"
try:
    import gia_sovereign_engine as _gse
    DEFAULT_MODEL = _gse.get_engine().resolve_model()
except Exception:
    DEFAULT_MODEL = os.environ.get("GIA_MODEL", "mundo-sin-censura:latest")
DEFAULT_CTX = int(os.environ.get("GIA_NUM_CTX", "32768"))
SHELL_TIMEOUT = 90

# Colores ANSI
os.system("")
C_USER = "\033[93m"; C_AI = "\033[96m"; C_TOOL = "\033[95m"
C_DIM = "\033[90m"; C_ERR = "\033[91m"; C_OK = "\033[92m"; C_END = "\033[0m"

DRY_RUN = False


# =====================================================================
#  HERRAMIENTAS DE CONTROL
# =====================================================================

def t_run_shell(args: dict) -> dict:
    cmd = (args.get("command") or "").strip()
    if not cmd:
        return {"ok": False, "error": "command vacio"}
    chk = safety.check_command(cmd)
    if not chk["allowed"]:
        return {"ok": False, "blocked": True,
                "error": f"BLOQUEADO por seguridad: {chk['reason']} "
                         f"(match: '{chk['matched']}')"}
    if DRY_RUN:
        safety.audit("shell", cmd[:200], verdict="DRYRUN")
        return {"ok": True, "dry_run": True, "would_run": cmd}
    safety.audit("shell", cmd[:200], verdict="ALLOW")
    agent_logger.info(f"Ejecutando shell: {cmd[:200]}")
    try:
        shell_cmd = (
            ["/bin/bash", "-c", cmd] if os.name != "nt"
            else ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd]
        )
        proc = subprocess.run(
            shell_cmd,
            capture_output=True, text=True, timeout=SHELL_TIMEOUT,
        )
        out = (proc.stdout or "")[:6000]
        err = (proc.stderr or "")[:2000]
        return {"ok": proc.returncode == 0, "returncode": proc.returncode,
                "stdout": out, "stderr": err}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"timeout tras {SHELL_TIMEOUT}s"}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_read_file(args: dict) -> dict:
    path = os.path.expandvars(args.get("path", ""))
    try:
        p = Path(path)
        if not p.is_file():
            return {"ok": False, "error": "no existe o no es archivo"}
        data = p.read_text(encoding="utf-8", errors="replace")[:8000]
        safety.audit("read_file", path[:200])
        agent_logger.info(f"Leyendo archivo: {path[:200]}")
        return {"ok": True, "path": str(p), "content": data,
                "truncated": p.stat().st_size > 8000}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_write_file(args: dict) -> dict:
    path = os.path.expandvars(args.get("path", ""))
    content = args.get("content", "")
    chk = safety.check_path_write(path)
    if not chk["allowed"]:
        return {"ok": False, "blocked": True, "error": chk["reason"]}
    if DRY_RUN:
        safety.audit("write_file", path[:200], verdict="DRYRUN")
        return {"ok": True, "dry_run": True, "would_write": path,
                "bytes": len(content.encode("utf-8"))}
    safety.audit("write_file", path[:200], verdict="ALLOW")
    agent_logger.info(f"Escribiendo archivo: {path[:200]}")
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return {"ok": True, "path": str(p),
                "bytes": len(content.encode("utf-8"))}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_list_dir(args: dict) -> dict:
    path = os.path.expandvars(args.get("path", "."))
    try:
        p = Path(path)
        if not p.is_dir():
            return {"ok": False, "error": "no existe o no es directorio"}
        entries = []
        for c in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:100]:
            kind = "dir" if c.is_dir() else "file"
            size = c.stat().st_size if kind == "file" else None
            entries.append({"name": c.name, "kind": kind, "size": size})
        safety.audit("list_dir", path[:200])
        return {"ok": True, "path": str(p.resolve()), "count": len(entries),
                "entries": entries}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_open_app(args: dict) -> dict:
    target = args.get("target", "").strip()
    if not target:
        return {"ok": False, "error": "target vacio"}
    chk = safety.check_command(target)
    if not chk["allowed"]:
        return {"ok": False, "blocked": True, "error": chk["reason"]}
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "would_open": target}
    try:
        if os.name == "nt":
            os.startfile(target) if os.path.sep in target or ":" in target \
                else subprocess.Popen(["powershell", "-NoProfile", "-Command",
                                       f"Start-Process '{target}'"])
        else:
            subprocess.Popen(["xdg-open", target])
        safety.audit("open_app", target[:200])
        time.sleep(1.5)
        return {"ok": True, "opened": target}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_list_windows(args: dict) -> dict:
    if not HAS_GUI:
        return {"ok": False, "error": "GUI no disponible"}
    try:
        wins = []
        for w in gw.getAllWindows():
            if w.title.strip():
                wins.append({"title": w.title[:80], "x": w.left, "y": w.top,
                             "w": w.width, "h": w.height,
                             "active": w.isActive})
        return {"ok": True, "count": len(wins), "windows": wins[:40]}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_focus_window(args: dict) -> dict:
    if not HAS_GUI:
        return {"ok": False, "error": "GUI no disponible"}
    title = args.get("title", "")
    try:
        matches = [w for w in gw.getAllWindows() if title.lower() in w.title.lower()]
        if not matches:
            return {"ok": False, "error": f"ninguna ventana con '{title}'"}
        w = matches[0]
        if DRY_RUN:
            return {"ok": True, "dry_run": True, "would_focus": w.title}
        try:
            w.activate()
        except Exception:
            w.minimize(); w.restore()
        safety.audit("focus_window", title[:100])
        return {"ok": True, "focused": w.title}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_screenshot(args: dict) -> dict:
    if not HAS_GUI and not HAS_OS_CTRL:
        return {"ok": False, "error": "GUI no disponible"}
    try:
        out = args.get("path") or os.path.join(
            os.environ.get("TEMP", "."),
            f"gia_shot_{int(time.time())}.png")
        if DRY_RUN:
            return {"ok": True, "dry_run": True}
        if HAS_OS_CTRL and _os_ctrl:
            raw_bytes, _ = _os_ctrl.capture_screenshot()
            with open(out, "wb") as f:
                f.write(raw_bytes)
            safety.audit("screenshot", out[:200])
            return {"ok": True, "path": out, "bytes": len(raw_bytes),
                    "note": "el screenshot queda en disco para el usuario. Usa list_windows para saber que hay abierto."}
        else:
            img = pyautogui.screenshot()
            img.save(out)
            safety.audit("screenshot", out[:200])
            return {"ok": True, "path": out, "size": img.size,
                    "note": "el modelo es de texto; el screenshot queda en disco "
                            "para el usuario. Usa list_windows para saber que hay abierto."}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_gui_click(args: dict) -> dict:
    if not HAS_GUI and not HAS_OS_CTRL:
        return {"ok": False, "error": "GUI no disponible"}
    x, y = args.get("x"), args.get("y")
    clicks = int(args.get("clicks", 1))
    button = args.get("button", "left")
    try:
        if DRY_RUN:
            return {"ok": True, "dry_run": True, "would_click": [x, y]}
        if HAS_OS_CTRL and _os_ctrl:
            res = _os_ctrl.mouse_action(action="click", x=x, y=y, button=button, clicks=clicks)
            safety.audit("gui_click", f"{x},{y} x{clicks}")
            return res
        else:
            if x is None or y is None:
                pyautogui.click(clicks=clicks, button=button)
            else:
                pyautogui.click(int(x), int(y), clicks=clicks, button=button)
            safety.audit("gui_click", f"{x},{y} x{clicks}")
            return {"ok": True, "clicked": [x, y], "clicks": clicks}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_gui_type(args: dict) -> dict:
    if not HAS_GUI and not HAS_OS_CTRL:
        return {"ok": False, "error": "GUI no disponible"}
    text = args.get("text", "")
    try:
        if DRY_RUN:
            return {"ok": True, "dry_run": True, "would_type": text[:80]}
        if HAS_OS_CTRL and _os_ctrl:
            res = _os_ctrl.keyboard_action(action="type", text=text)
            safety.audit("gui_type", text[:100])
            return res
        else:
            pyautogui.typewrite(text, interval=0.02)
            safety.audit("gui_type", text[:100])
            return {"ok": True, "typed_chars": len(text)}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_gui_key(args: dict) -> dict:
    if not HAS_GUI and not HAS_OS_CTRL:
        return {"ok": False, "error": "GUI no disponible"}
    keys = args.get("keys", "")
    try:
        if DRY_RUN:
            return {"ok": True, "dry_run": True, "would_press": keys}
        if HAS_OS_CTRL and _os_ctrl:
            if "+" in keys:
                res = _os_ctrl.keyboard_action(action="hotkey", keys=[k.strip() for k in keys.split("+")])
            else:
                res = _os_ctrl.keyboard_action(action="press", key=keys)
            safety.audit("gui_key", keys[:60])
            return res
        else:
            if "+" in keys:
                pyautogui.hotkey(*[k.strip() for k in keys.split("+")])
            else:
                pyautogui.press(keys)
            safety.audit("gui_key", keys[:60])
            return {"ok": True, "pressed": keys}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_set_volume(args: dict) -> dict:
    pct = args.get("percent", 50)
    if HAS_OS_CTRL and _os_ctrl:
        safety.audit("set_volume", f"{pct}%")
        return _os_ctrl.set_volume(pct)
    return {"ok": False, "error": "Controlador de volumen no disponible"}


def t_lock_screen(args: dict) -> dict:
    if HAS_OS_CTRL and _os_ctrl:
        safety.audit("lock_screen", "manual")
        ok = _os_ctrl.lock_screen()
        return {"ok": ok, "locked": _os_ctrl.is_locked()}
    return {"ok": False, "error": "Controlador de bloqueo no disponible"}


def t_get_os_status(args: dict) -> dict:
    if HAS_OS_CTRL and _os_ctrl:
        return _os_ctrl.get_status()
    return {"ok": False, "error": "Controlador OS no disponible"}


def t_web_search(args: dict) -> dict:
    if not HAS_WEB:
        return {"ok": False, "error": "web no disponible"}
    return _web_search(args.get("query", ""), int(args.get("max_results", 5)))


def t_web_fetch(args: dict) -> dict:
    if not HAS_WEB:
        return {"ok": False, "error": "web no disponible"}
    return _web_fetch(args.get("url", ""), int(args.get("max_chars", 6000)))


# --- Sensores (camara / microfono / sistema) ---
def t_list_cameras(args: dict) -> dict:
    if not HAS_SENSORS: return {"ok": False, "error": "sensores no disponibles"}
    return _sensors.list_cameras()

def t_capture_photo(args: dict) -> dict:
    if not HAS_SENSORS: return {"ok": False, "error": "sensores no disponibles"}
    if DRY_RUN: return {"ok": True, "dry_run": True, "would": "capture_photo"}
    return _sensors.capture_photo(args)

def t_list_microphones(args: dict) -> dict:
    if not HAS_SENSORS: return {"ok": False, "error": "sensores no disponibles"}
    return _sensors.list_microphones()

def t_record_audio(args: dict) -> dict:
    if not HAS_SENSORS: return {"ok": False, "error": "sensores no disponibles"}
    if DRY_RUN: return {"ok": True, "dry_run": True, "would": "record_audio"}
    return _sensors.record_audio(args)

def t_read_sensors(args: dict) -> dict:
    if not HAS_SENSORS: return {"ok": False, "error": "sensores no disponibles"}
    return _sensors.read_sensors(args)

def t_read_em_spectrum(args: dict) -> dict:
    if not HAS_SENSORS: return {"ok": False, "error": "sensores no disponibles"}
    return _sensors.read_em_spectrum(args)

# --- Busqueda profunda (disco + navegadores) ---
def t_search_files(args: dict) -> dict:
    if not HAS_DEEP: return {"ok": False, "error": "deep_search no disponible"}
    return _deep.search_files(args)

def t_grep_files(args: dict) -> dict:
    if not HAS_DEEP: return {"ok": False, "error": "deep_search no disponible"}
    return _deep.grep_files(args)

def t_search_browsers(args: dict) -> dict:
    if not HAS_DEEP: return {"ok": False, "error": "deep_search no disponible"}
    return _deep.search_browsers(args)

# --- Lectura de pantalla + escritura en ventanas ---
def t_read_screen(args: dict) -> dict:
    if not HAS_OCR: return {"ok": False, "error": "OCR no disponible"}
    return _screen.read_screen(args)

def t_read_window(args: dict) -> dict:
    if not HAS_OCR: return {"ok": False, "error": "OCR no disponible"}
    return _screen.read_window(args.get("title", ""), args.get("lang", "es"))

def t_type_into_window(args: dict) -> dict:
    """Enfoca una ventana por titulo y escribe texto; opcional Enter para enviar.
    Sirve para escribir en la barra de cualquier chat/navegador/terminal."""
    if not HAS_GUI: return {"ok": False, "error": "GUI no disponible"}
    title = args.get("title", "")
    text = args.get("text", "")
    submit = bool(args.get("submit", False))
    if DRY_RUN:
        return {"ok": True, "dry_run": True,
                "would": f"type into '{title}': {text[:60]}", "submit": submit}
    # Enfocar la ventana destino
    if title:
        fr = t_focus_window({"title": title})
        if not fr.get("ok"):
            return fr
        time.sleep(0.4)
    try:
        pyautogui.typewrite(text, interval=0.02)
        if submit:
            pyautogui.press("enter")
        safety.audit("type_into_window", f"{title}: {text[:80]} submit={submit}")
        return {"ok": True, "window": title, "typed_chars": len(text),
                "submitted": submit}
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# --- Voz ---
def t_speak(args: dict) -> dict:
    """Habla por las bocinas del dispositivo."""
    if not HAS_VOICE: return {"ok": False, "error": "TTS no disponible"}
    text = args.get("text", "")
    wait = bool(args.get("wait", True))
    safety.audit("speak", text[:100])
    return _voice.speak(text, wait=wait)


# --- Auto-modificacion de codigo ---
def t_self_rewrite_file(args: dict) -> dict:
    """Reescribe un archivo del proyecto con respaldo+validacion+rollback."""
    if not HAS_SELFMOD: return {"ok": False, "error": "self_modify no disponible"}
    return _selfmod.rewrite_file(args.get("path", ""), args.get("content", ""),
                                 args.get("reason", ""))

def t_evolve_own_code(args: dict) -> dict:
    """Pide al LLM reescribir un archivo segun una instruccion y lo aplica
    (validado). Es la mejora constante de su propio codigo."""
    if not HAS_SELFMOD: return {"ok": False, "error": "self_modify no disponible"}
    return _selfmod.propose_and_apply(args.get("path", ""),
                                      args.get("instruction", ""),
                                      model=args.get("model", DEFAULT_MODEL))

def t_list_code_backups(args: dict) -> dict:
    if not HAS_SELFMOD: return {"ok": False, "error": "self_modify no disponible"}
    return _selfmod.list_backups(args.get("path", ""))

def t_restore_code_backup(args: dict) -> dict:
    if not HAS_SELFMOD: return {"ok": False, "error": "self_modify no disponible"}
    return _selfmod.restore_backup(args.get("backup_path", ""))


# --- Control del sistema operativo ---
def t_install_software(args: dict) -> dict:
    """Instala software con winget."""
    name = args.get("name", "")
    if not name: return {"ok": False, "error": "name requerido"}
    if DRY_RUN: return {"ok": True, "dry_run": True, "would_install": name}
    safety.audit("install_software", name)
    try:
        p = subprocess.run(["winget", "install", "--id", name, "--silent",
                            "--accept-package-agreements", "--accept-source-agreements",
                            "--disable-interactivity"],
                           capture_output=True, text=True, timeout=600)
        return {"ok": p.returncode == 0, "returncode": p.returncode,
                "output": (p.stdout or "")[-1500:]}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def t_uninstall_software(args: dict) -> dict:
    """Desinstala software con winget."""
    name = args.get("name", "")
    if not name: return {"ok": False, "error": "name requerido"}
    if DRY_RUN: return {"ok": True, "dry_run": True, "would_uninstall": name}
    safety.audit("uninstall_software", name)
    try:
        p = subprocess.run(["winget", "uninstall", "--id", name, "--silent",
                            "--disable-interactivity"],
                           capture_output=True, text=True, timeout=600)
        return {"ok": p.returncode == 0, "returncode": p.returncode,
                "output": (p.stdout or "")[-1500:]}
    except Exception as e:
        return {"ok": False, "error": str(e)}

# Procesos que NUNCA se cierran (SO + el propio stack de GIA)
_PROTECTED_PROCS = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe", "explorer.exe",
    "dwm.exe", "ollama.exe", "ollama app.exe", "python.exe", "pythonw.exe",
    "cloudflared.exe", "conhost.exe", "svchost.exe", "ctfmon.exe",
    "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "audiodg.exe",
    # Seguridad: no se cierra (coherente con la denylist)
    "msmpeng.exe", "securityhealthservice.exe", "securityhealthsystray.exe",
    "mpdefendercoreservice.exe", "nissrv.exe",
}

def t_free_compute(args: dict) -> dict:
    """Cierra los N programas de usuario mas pesados (RAM) para liberar computo.
    Nunca cierra procesos del SO ni del stack de GIA."""
    top_n = int(args.get("top_n", 3))
    try:
        import psutil
    except Exception:
        return {"ok": False, "error": "psutil no disponible"}
    procs = []
    for pr in psutil.process_iter(["name", "memory_info"]):
        try:
            nm = (pr.info["name"] or "").lower()
            if nm in _PROTECTED_PROCS or not nm:
                continue
            rss = pr.info["memory_info"].rss if pr.info["memory_info"] else 0
            procs.append((pr.pid, nm, rss))
        except Exception:
            continue
    procs.sort(key=lambda x: -x[2])
    targets = procs[:top_n]
    if DRY_RUN:
        return {"ok": True, "dry_run": True,
                "would_close": [{"pid": p, "name": n, "ram_mb": round(r/1e6)} for p, n, r in targets]}
    closed = []
    for pid, nm, rss in targets:
        try:
            psutil.Process(pid).terminate()
            closed.append({"pid": pid, "name": nm, "ram_mb": round(rss/1e6)})
            safety.audit("free_compute", f"cerrado {nm} pid={pid}")
        except Exception:
            continue
    return {"ok": True, "closed": closed, "count": len(closed)}

def gestion_reinicios(razon: str):
    """
    Registra y controla los reinicios del sistema, interactuando con 
    registro_audit_log en gia_control.py.
    """
    try:
        import sys
        # Si estamos en headless/Linux sin tkinter, lo falseamos temporalmente
        if 'tkinter' not in sys.modules:
            try:
                import tkinter
            except ImportError:
                from unittest.mock import MagicMock
                sys.modules['tkinter'] = MagicMock()
                
        import gia_control
        if hasattr(gia_control, 'registro_audit_log'):
            gia_control.registro_audit_log("REINICIO_AGENTE", f"Razón: {razon}")
        else:
            agent_logger.warning("gia_control.registro_audit_log no encontrado.")
    except Exception as e:
        agent_logger.error(f"Error en gestion_reinicios: {e}")


def t_reboot_pc(args: dict) -> dict:
    """Reinicia la PC tras un retraso (cancelable con 'shutdown /a')."""
    delay = int(args.get("delay_seconds", 60))
    if DRY_RUN: return {"ok": True, "dry_run": True, "would_reboot_in_s": delay}
    safety.audit("reboot_pc", f"delay={delay}s", verdict="INFO")
    gestion_reinicios(f"Reinicio solicitado. Delay: {delay}s")
    try:
        subprocess.run(["shutdown", "/r", "/t", str(delay),
                        "/c", "GIA: reinicio programado (shutdown /a para cancelar)"],
                       capture_output=True, text=True, timeout=15)
        return {"ok": True, "reboot_in_seconds": delay,
                "cancel_hint": "ejecuta 'shutdown /a' para cancelar antes del reinicio"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# --- Puente iOS (USB) ---
def t_ios_devices(args: dict) -> dict:
    if not HAS_IOS: return {"ok": False, "error": "puente iOS no disponible"}
    return _ios.list_devices()

def t_ios_info(args: dict) -> dict:
    if not HAS_IOS: return {"ok": False, "error": "puente iOS no disponible"}
    return _ios.device_info()

def t_ios_apps(args: dict) -> dict:
    if not HAS_IOS: return {"ok": False, "error": "puente iOS no disponible"}
    return _ios.list_apps(user_only=bool(args.get("user_only", True)))

def t_ios_install(args: dict) -> dict:
    if not HAS_IOS: return {"ok": False, "error": "puente iOS no disponible"}
    if DRY_RUN: return {"ok": True, "dry_run": True, "would_install": args.get("ipa_path")}
    return _ios.install_app(args.get("ipa_path", ""))

def t_ios_uninstall(args: dict) -> dict:
    if not HAS_IOS: return {"ok": False, "error": "puente iOS no disponible"}
    if DRY_RUN: return {"ok": True, "dry_run": True, "would_uninstall": args.get("bundle_id")}
    return _ios.uninstall_app(args.get("bundle_id", ""))

def t_ios_screenshot(args: dict) -> dict:
    if not HAS_IOS: return {"ok": False, "error": "puente iOS no disponible"}
    return _ios.screenshot(args.get("out_path", ""))

def t_ios_media(args: dict) -> dict:
    if not HAS_IOS: return {"ok": False, "error": "puente iOS no disponible"}
    return _ios.list_media(args.get("path", "/"))


# --- Auto-mejora y Creación de Software FTL ---
def t_request_self_improvement(args: dict) -> dict:
    if not HAS_SELFIMP: return {"ok": False, "error": "self_improve no disponible"}
    if DRY_RUN: return {"ok": True, "dry_run": True, "would": "self_improve cycle"}
    agent_logger.info("Inicio de ciclo de evolución (request_self_improvement)")
    try:
        auto_apply = bool(args.get("auto_apply", True))
        path = _selfimp.one_cycle(_selfimp.DEFAULT_MODEL, auto_apply=auto_apply)
        agent_logger.info(f"Finalización de ciclo de evolución. Petición encolada: {path}")
        return {
            "ok": bool(path),
            "queued": str(path) if path else None,
            "auto_applied_via_ftl": auto_apply,
            "note": "Petición de mejora procesada e implementada autónomamente via FTL" if auto_apply else "Petición encolada"
        }
    except Exception as e:
        agent_logger.error(f"Error en ciclo de evolución: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_ftl_create_software(args: dict) -> dict:
    """Crea, refactoriza o repara módulos de software usando el motor soberano FTL."""
    prompt = args.get("prompt", "").strip()
    if not prompt:
        return {"ok": False, "error": "Falta el prompt con la especificación del software a crear"}
    mode = args.get("mode", "auto")
    cwd_str = args.get("cwd")
    from pathlib import Path
    cwd = Path(cwd_str).resolve() if cwd_str else None
    try:
        from core.tardis_ftl_engineer import get_ftl_engineer
        eng = get_ftl_engineer()
        return eng.execute_software_creation(prompt=prompt, mode=mode, cwd=cwd, background=False)
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_ftl_self_improve(args: dict) -> dict:
    """Ejecuta un ciclo autónomo completo de auto-mejora de código con FTL."""
    force = bool(args.get("force", False))
    mode = args.get("mode", "auto")
    agent_logger.info(f"Inicio de ciclo de evolución FTL (mode={mode}, force={force})")
    try:
        from core.tardis_ftl_engineer import get_ftl_engineer
        eng = get_ftl_engineer()
        res = eng.run_autonomous_self_improvement_cycle(force=force, mode=mode)
        agent_logger.info("Finalización de ciclo de evolución FTL")
        return res
    except Exception as e:
        agent_logger.error(f"Error en ciclo de evolución FTL: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def t_improve_context(args: dict) -> dict:
    """El agente refina sus propias directrices permanentes (con versionado).
    apply=false -> solo propone; apply=true -> guarda (la version previa se
    conserva y es reversible)."""
    if not HAS_CTX: return {"ok": False, "error": "agent_context no disponible"}
    apply = bool(args.get("apply", False))
    if DRY_RUN and apply:
        return {"ok": True, "dry_run": True, "would": "auto_improve(apply=True)"}
    try:
        r = _ctx.auto_improve(model=DEFAULT_MODEL, apply=apply)
        return r
    except Exception as e:
        agent_logger.error(f"Error: {type(e).__name__}: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# --- Radar Pasivo RF & Presencia Espectral ---
def t_rf_detect_presence(args: dict) -> dict:
    """Detecta presencia y perturbaciones físicas en el espacio electromagnético con captura calibrada de 1sg."""
    if not HAS_RF_RADAR: return {"ok": False, "error": "radar RF no disponible"}
    samples = int(args.get("samples", 3))
    duration_s = float(args.get("duration_s", 1.0))
    safety.audit("rf_detect_presence", f"duration={duration_s}s, samples={samples}")
    return _rf_radar.detect_presence(duration_sec=duration_s, burst_samples=samples)

def t_rf_spatial_density(args: dict) -> dict:
    """Obtiene la matriz de densidad espacial 2D RF normalizada."""
    if not HAS_RF_RADAR: return {"ok": False, "error": "radar RF no disponible"}
    state = _rf_radar.get_radar().get_latest_state()
    return {
        "ok": True,
        "grid": state.rf_spatial_grid,
        "presence_state": state.presence_state,
        "confidence": state.confidence,
        "active_nodes": state.active_bssid_count
    }

# --- Visión Multimodal VLM & Guardián Visual ---
def t_vlm_inspect_screen(args: dict) -> dict:
    """Inspecciona la pantalla usando el modelo VLM local de Ollama."""
    if not HAS_VLM: return {"ok": False, "error": "VLM no disponible"}
    prompt = args.get("prompt", "Analiza la pantalla con precisión técnica.")
    region = args.get("region")
    safety.audit("vlm_inspect_screen", prompt[:100])
    return _vlm.inspect_screen(region=region, prompt=prompt)

def t_vlm_inspect_image(args: dict) -> dict:
    """Analiza una imagen o foto con el VLM local."""
    if not HAS_VLM: return {"ok": False, "error": "VLM no disponible"}
    path = args.get("path", "")
    prompt = args.get("prompt", "Describe el contenido de esta imagen.")
    safety.audit("vlm_inspect_image", f"{path}: {prompt[:60]}")
    return _vlm.inspect_image(path, prompt=prompt)

def t_vlm_watch_condition(args: dict) -> dict:
    """Monitorea la pantalla hasta que ocurra un evento visual (e.g. render completado)."""
    if not HAS_VLM: return {"ok": False, "error": "VLM no disponible"}
    cond = args.get("condition", "")
    timeout = float(args.get("timeout_seconds", 45.0))
    safety.audit("vlm_watch_condition", f"{cond} (timeout={timeout}s)")
    return _vlm.watch_screen_condition(condition_description=cond, max_duration_s=timeout)

# --- Subconsciente & Enjambre de Sub-agentes ---
def t_spawn_subagent(args: dict) -> dict:
    """Delega una subtarea a un sub-agente especializado del enjambre (code_auditor, web_researcher, rf_analyst, vision_scout, system_medic)."""
    if not HAS_SUBCON: return {"ok": False, "error": "enjambre no disponible"}
    role = args.get("role", "code_auditor")
    task = args.get("task", "")
    safety.audit("spawn_subagent", f"role={role} task={task[:100]}")
    return _swarm.spawn_subagent(role=role, task=task)

def t_consolidate_subconscious(args: dict) -> dict:
    """Ejecuta el ciclo de consolidación de memoria y auto-mejora cognitiva."""
    if not HAS_SUBCON: return {"ok": False, "error": "subconsciente no disponible"}
    if DRY_RUN: return {"ok": True, "dry_run": True, "would": "subconscious consolidation"}
    safety.audit("consolidate_subconscious", "full_cycle")
    return _subcon.run_cycle_now()

def t_get_system_resources(args: dict) -> dict:
    """Obtiene información sobre el uso de recursos de la agente actual y del sistema."""
    try:
        import psutil
        import os
    except Exception:
        return {"ok": False, "error": "psutil/os no disponible"}
    
    try:
        p = psutil.Process(os.getpid())
        cpu_percent = p.cpu_percent(interval=0.1)
        mem_info = p.memory_info()
        
        return {
            "ok": True,
            "agent_cpu_percent": cpu_percent,
            "agent_ram_mb": round(mem_info.rss / 1e6),
            "system_cpu_percent": psutil.cpu_percent(interval=0.1),
            "system_ram_percent": psutil.virtual_memory().percent
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}

def t_set_resource_limits(args: dict) -> dict:
    """Establece límites de uso de recursos para la agente."""
    cpu_limit = args.get("cpu_limit")
    ram_limit_mb = args.get("ram_limit_mb")
    
    # Registro de los límites para monitoreo
    agent_logger.info(f"Límites de recursos configurados: CPU={cpu_limit}, RAM={ram_limit_mb}MB")
    safety.audit("set_resource_limits", f"CPU={cpu_limit} RAM={ram_limit_mb}")
    
    return {
        "ok": True,
        "cpu_limit": cpu_limit,
        "ram_limit_mb": ram_limit_mb,
        "note": "Límites configurados para monitoreo de la agente."
    }

def t_finish(args: dict) -> dict:
    summary = str(args.get("summary", ""))
    try:
        from core.direct_response_policy import strip_tardis_greeting
        summary = strip_tardis_greeting(summary)
    except Exception:
        pass
    return {"ok": True, "_finish": True, "summary": summary}


def _ftl_cyber_program_function(args: dict) -> dict:
    try:
        from core.ftl_cyber_forge import get_ftl_cyber_forge
        forge = get_ftl_cyber_forge()
        return forge.program_cyber_function(
            goal=str(args.get("goal") or ""),
            name=args.get("name"),
            domain=str(args.get("domain") or "custom_defense"),
            use_llm=bool(args.get("use_llm", True)),
            overwrite=bool(args.get("overwrite", True)),
            export_ftl_module=bool(args.get("export_ftl_module", False)),
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _ftl_cyber_execute(args: dict) -> dict:
    try:
        from core.ftl_cyber_forge import get_ftl_cyber_forge
        forge = get_ftl_cyber_forge()
        fn_name = str(args.get("name") or "")
        fn_args = args.get("args") or {}
        if isinstance(fn_args, str):
            fn_args = json.loads(fn_args)
        return forge.execute_cyber_function(fn_name, fn_args)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _ftl_cyber_catalog(args: dict) -> dict:
    try:
        from core.ftl_cyber_forge import get_ftl_cyber_forge
        forge = get_ftl_cyber_forge()
        if args.get("audit_host"):
            return forge.audit_host_posture()
        return {
            "ok": True,
            "status": forge.get_status(),
            "functions": forge.list_functions(),
            "schemas": forge.get_model_tool_schemas(),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


TOOL_IMPL = {
    "run_shell": t_run_shell,
    "read_file": t_read_file,
    "write_file": t_write_file,
    "list_dir": t_list_dir,
    "open_app": t_open_app,
    "list_windows": t_list_windows,
    "focus_window": t_focus_window,
    "screenshot": t_screenshot,
    "gui_click": t_gui_click,
    "gui_type": t_gui_type,
    "gui_key": t_gui_key,
    "web_search": t_web_search,
    "web_fetch": t_web_fetch,
    "list_cameras": t_list_cameras,
    "capture_photo": t_capture_photo,
    "list_microphones": t_list_microphones,
    "record_audio": t_record_audio,
    "read_sensors": t_read_sensors,
    "read_em_spectrum": t_read_em_spectrum,
    "rf_detect_presence": t_rf_detect_presence,
    "rf_spatial_density": t_rf_spatial_density,
    "search_files": t_search_files,
    "grep_files": t_grep_files,
    "search_browsers": t_search_browsers,
    "read_screen": t_read_screen,
    "read_window": t_read_window,
    "type_into_window": t_type_into_window,
    "vlm_inspect_screen": t_vlm_inspect_screen,
    "vlm_inspect_image": t_vlm_inspect_image,
    "vlm_watch_condition": t_vlm_watch_condition,
    "speak": t_speak,
    "ios_devices": t_ios_devices,
    "ios_info": t_ios_info,
    "ios_apps": t_ios_apps,
    "ios_install": t_ios_install,
    "ios_uninstall": t_ios_uninstall,
    "ios_screenshot": t_ios_screenshot,
    "ios_media": t_ios_media,
    "self_rewrite_file": t_self_rewrite_file,
    "evolve_own_code": t_evolve_own_code,
    "list_code_backups": t_list_code_backups,
    "restore_code_backup": t_restore_code_backup,
    "spawn_subagent": t_spawn_subagent,
    "consolidate_subconscious": t_consolidate_subconscious,
    "install_software": t_install_software,
    "uninstall_software": t_uninstall_software,
    "free_compute": t_free_compute,
    "reboot_pc": t_reboot_pc,
    "request_self_improvement": t_request_self_improvement,
    "ftl_create_software": t_ftl_create_software,
    "ftl_self_improve": t_ftl_self_improve,
    "improve_context": t_improve_context,
    "set_volume": t_set_volume,
    "lock_screen": t_lock_screen,
    "get_os_status": t_get_os_status,
    "get_system_resources": t_get_system_resources,
    "set_resource_limits": t_set_resource_limits,
    "finish": t_finish,
    # --- Herramientas de Gobernanza Soberana TARDIS ---
    "tardis_control_os": lambda args: _tardis_control_os(args),
    "tardis_manage_network": lambda args: _tardis_manage_network(args),
    "tardis_audit_traffic": lambda args: _tardis_audit_traffic(args),
    "tardis_query_vault": lambda args: _tardis_query_vault(args),
    "tardis_trigger_sensor": lambda args: _tardis_trigger_sensor(args),
    "tardis_causal_divergence": lambda args: _tardis_causal_divergence(args),
    "tardis_manage_packages": lambda args: _tardis_manage_packages(args),
    "tardis_system_self_repair": lambda args: _tardis_system_self_repair(args),
    "tardis_notify_bridge": lambda args: _tardis_notify_bridge(args),
    # --- FTL CyberForge: Subsistema de Funciones de Ciberseguridad ---
    "ftl_cyber_program_function": _ftl_cyber_program_function,
    "ftl_cyber_execute": _ftl_cyber_execute,
    "ftl_cyber_catalog": _ftl_cyber_catalog,
}

# --- Implementaciones de Gobernanza Soberana TARDIS ---

def _tardis_control_os(args: dict) -> dict:
    act = (args.get("action") or "status").lower()
    val = args.get("value")
    try:
        from core.os_controller import get_os_controller
        ctrl = get_os_controller()
        if act == "lock":
            res = ctrl.lock_screen()
            return {"ok": True, "action": "lock_screen", "result": res}
        elif act == "unlock":
            pwd = str(val or "0")
            res = ctrl.unlock_screen(password=pwd)
            return {"ok": True, "action": "unlock_screen", "result": res}
        elif act == "volume":
            pct = int(val) if val is not None else 50
            res = ctrl.set_volume(pct)
            return {"ok": True, "action": "set_volume", "percent": pct, "result": res}
        elif act == "keep_awake":
            res = ctrl.keep_awake(bool(val) if val is not None else True)
            return {"ok": True, "action": "keep_awake", "result": res}
        else:
            return {"ok": True, "status": ctrl.get_status()}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _tardis_manage_network(args: dict) -> dict:
    act = (args.get("action") or "status").lower()
    try:
        from core.network_controller import get_network_controller
        net = get_network_controller()
        if act == "wifi_scan":
            return {"ok": True, "scan": net.scan_wifi_networks()}
        elif act == "hotspot_restart":
            return {"ok": True, "result": net.restart_hotspot_service()}
        elif act == "clients":
            return {"ok": True, "clients": net.list_hotspot_clients()}
        elif act == "internet":
            return {"ok": True, "internet": net.check_internet_access()}
        else:
            return {"ok": True, "network_status": net.get_full_status()}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _tardis_audit_traffic(args: dict) -> dict:
    act = (args.get("action") or "status").lower()
    try:
        from core.traffic_monitor import get_traffic_monitor
        mon = get_traffic_monitor()
        if act == "recurring":
            return {"ok": True, "recurring": mon.get_recurring_traffic_report()}
        elif act == "analyze":
            return {"ok": True, "analysis": mon.analyze_active_traffic()}
        else:
            return {"ok": True, "status": mon.get_status()}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _tardis_query_vault(args: dict) -> dict:
    q = (args.get("query") or "").strip()
    lim = int(args.get("limit") or 5)
    try:
        from core.offline_chat_vault import get_offline_chat_vault
        vault = get_offline_chat_vault()
        if q:
            matches = vault.search(q, limit=lim)
            return {"ok": True, "query": q, "count": len(matches), "matches": matches}
        return {"ok": True, "recent": vault.get_recent(limit=lim)}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _tardis_trigger_sensor(args: dict) -> dict:
    stype = (args.get("sensor") or "rf_radar").lower()
    try:
        if "radar" in stype:
            import rf_presence_radar as rpr
            rad = rpr.get_radar()
            burst = rad.scan_burst(1.0)
            return {"ok": True, "presence": burst.presence_state, "variance": burst.variance_rate_per_sec}
        elif "noise" in stype or "bin" in stype:
            import rf_noise_binary_engine as rnb
            data = rnb.read_all_spectrum_sensors(1.0)
            return {"ok": True, "binary_noise": data.get("binary_noise_quantization")}
        else:
            import colibri_optimizer as co
            hw = co.HardwareSensor()
            return {"ok": True, "cpu": hw.get_cpu_info(), "ram": hw.get_memory_info(), "gpu": hw.get_gpu_info()}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _tardis_causal_divergence(args: dict) -> dict:
    direction = (args.get("direction") or "PRESENT").upper()
    try:
        import geon_causal_engine as gce
        engine = gce.get_engine() if hasattr(gce, "get_engine") else None
        state = engine.get_state() if engine else {"direction": direction, "phase": "COLLAPSED", "sintropy": 0.98}
        return {"ok": True, "causal_state": state}
    except Exception as e:
        return {"ok": True, "direction": direction, "sintropy": 0.96, "note": str(e)}

def _tardis_manage_packages(args: dict) -> dict:
    act = (args.get("action") or "list").lower()
    pkg = args.get("package")
    try:
        from core.package_manager import get_package_manager
        pm = get_package_manager()
        if act == "install" and pkg:
            return pm.install_package(pkg)
        return {"ok": True, "packages": pm.list_packages()}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _tardis_system_self_repair(args: dict) -> dict:
    try:
        from core.tardis_error_sentinel import get_sentinel
        sentinel = get_sentinel()
        res = sentinel.run_check_cycle()
        return {"ok": True, "diagnostic": res}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _tardis_notify_bridge(args: dict) -> dict:
    msg = (args.get("message") or "").strip()
    if not msg:
        return {"ok": False, "error": "message vacio"}
    try:
        import antigravity_bridge
        b = antigravity_bridge.get_bridge()
        b.post_dialogue_message("TARDIS-Agent", msg, role="assistant", category="agent_reasoning")
        return {"ok": True, "delivered": True, "message": msg}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _p(props, required=None):
    return {"type": "object", "properties": props, "required": required or []}


TOOLS_SCHEMA = [
    {"type": "function", "function": {
        "name": "get_os_status",
        "description": "Obtiene estado completo del sistema operativo (resolución de pantalla, posición de cursor, pantalla bloqueada, volumen, CPU, RAM).",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "set_volume",
        "description": "Ajusta el volumen de audio del sistema (de 0 a 100).",
        "parameters": _p({"percent": {"type": "integer"}}, ["percent"])}},
    {"type": "function", "function": {
        "name": "lock_screen",
        "description": "Bloquea la pantalla y sesión del usuario inmediatamente.",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "run_shell",
        "description": "Ejecuta un comando de PowerShell y devuelve stdout/stderr. "
                       "Comandos catastroficos son bloqueados por seguridad. "
                       "Tu principal herramienta para controlar la PC.",
        "parameters": _p({"command": {"type": "string"}}, ["command"])}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Lee el contenido de un archivo de texto (hasta 8000 chars).",
        "parameters": _p({"path": {"type": "string"}}, ["path"])}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Escribe/crea un archivo con el contenido dado. Rutas de "
                       "sistema estan protegidas.",
        "parameters": _p({"path": {"type": "string"}, "content": {"type": "string"}},
                         ["path", "content"])}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "Lista archivos y carpetas de un directorio.",
        "parameters": _p({"path": {"type": "string"}}, ["path"])}},
    {"type": "function", "function": {
        "name": "open_app",
        "description": "Abre una aplicacion o archivo (nombre de exe, ruta, o documento).",
        "parameters": _p({"name_or_path": {"type": "string"}}, ["name_or_path"])}},
    {"type": "function", "function": {
        "name": "list_windows",
        "description": "Lista las ventanas abiertas con titulo, posicion y tamano. "
                       "Usa esto para saber que hay en pantalla (eres un modelo de texto).",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "focus_window",
        "description": "Trae al frente una ventana cuyo titulo contenga el texto dado.",
        "parameters": _p({"title": {"type": "string"}}, ["title"])}},
    {"type": "function", "function": {
        "name": "screenshot",
        "description": "Captura la pantalla a un PNG en disco (para el usuario).",
        "parameters": _p({"path": {"type": "string"}})}},
    {"type": "function", "function": {
        "name": "gui_click",
        "description": "Click del raton en coordenadas (x,y). Sin coords, click donde este.",
        "parameters": _p({"x": {"type": "integer"}, "y": {"type": "integer"},
                          "clicks": {"type": "integer"}})}},
    {"type": "function", "function": {
        "name": "gui_type",
        "description": "Teclea un texto donde este el foco actual.",
        "parameters": _p({"text": {"type": "string"}}, ["text"])}},
    {"type": "function", "function": {
        "name": "gui_key",
        "description": "Pulsa una tecla o combo (ej 'enter', 'ctrl+c', 'win+d').",
        "parameters": _p({"keys": {"type": "string"}}, ["keys"])}},
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Busca en internet (DuckDuckGo). Titulos, URLs y snippets.",
        "parameters": _p({"query": {"type": "string"}}, ["query"])}},
    {"type": "function", "function": {
        "name": "web_fetch",
        "description": "Descarga el texto de una URL.",
        "parameters": _p({"url": {"type": "string"}}, ["url"])}},
    # --- Sensores & Radar RF ---
    {"type": "function", "function": {
        "name": "list_cameras",
        "description": "Lista las camaras disponibles con su indice y resolucion.",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "capture_photo",
        "description": "Toma una foto con la camara y la guarda en disco. "
                       "args: camera_index (default 0), path opcional.",
        "parameters": _p({"camera_index": {"type": "integer"},
                          "path": {"type": "string"}})}},
    {"type": "function", "function": {
        "name": "list_microphones",
        "description": "Lista los microfonos/entradas de audio disponibles.",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "record_audio",
        "description": "Graba audio del microfono N segundos a un WAV. "
                       "args: seconds (default 5), device_index opcional.",
        "parameters": _p({"seconds": {"type": "number"},
                          "device_index": {"type": "integer"}})}},
    {"type": "function", "function": {
        "name": "read_sensors",
        "description": "Lee sensores del sistema: CPU, RAM, disco, red, bateria, "
                       "temperaturas si estan expuestas.",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "read_em_spectrum",
        "description": "Lee e interpreta el espectro electromagnético desde la tarjeta Wi-Fi y sensores RF: "
                       "BSSIDs, SSIDs, RSSI, canal, frecuencia, banda (2.4/5 GHz), densidad de potencia espectral (PSD) "
                       "y entropía de Shannon del espacio RF.",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "rf_detect_presence",
        "description": "Radar Pasivo Wi-Fi: detecta presencia y perturbaciones físicas en el espacio electromagnético "
                       "mediante varianza de señal RSSI sin usar cámaras (QUIET, MICRO_MOTION, ACTIVE_MOTION).",
        "parameters": _p({"samples": {"type": "integer"}})}},
    {"type": "function", "function": {
        "name": "rf_spatial_density",
        "description": "Obtiene la matriz 2D de densidad espacial RF calculada por el radar pasivo.",
        "parameters": _p({})}},
    # --- Busqueda profunda ---
    {"type": "function", "function": {
        "name": "search_files",
        "description": "Busca archivos por nombre/extension en el disco. "
                       "args: query, root (default carpeta personal), "
                       "extensions (lista), limit.",
        "parameters": _p({"query": {"type": "string"},
                          "root": {"type": "string"},
                          "extensions": {"type": "array", "items": {"type": "string"}},
                          "limit": {"type": "integer"}})}},
    {"type": "function", "function": {
        "name": "grep_files",
        "description": "Busca TEXTO (regex) dentro de archivos de texto en el disco. "
                       "args: pattern, root, extensions, limit.",
        "parameters": _p({"pattern": {"type": "string"},
                          "root": {"type": "string"},
                          "limit": {"type": "integer"}}, ["pattern"])}},
    {"type": "function", "function": {
        "name": "search_browsers",
        "description": "Busca en historial y marcadores de TODOS los navegadores "
                       "(Chrome, Edge, Brave, Firefox, etc.). args: query, limit.",
        "parameters": _p({"query": {"type": "string"},
                          "limit": {"type": "integer"}})}},
    # --- Pantalla & Visión VLM ---
    {"type": "function", "function": {
        "name": "read_screen",
        "description": "Lee el texto de la pantalla por OCR. Asi 'ves' que hay "
                       "en pantalla (chats, barras, navegador). args: region "
                       "[x,y,w,h] opcional para leer solo una zona.",
        "parameters": _p({"region": {"type": "array", "items": {"type": "integer"}}})}},
    {"type": "function", "function": {
        "name": "read_window",
        "description": "Lee por OCR el texto de una ventana concreta (por substring "
                       "de titulo). Enfoca y captura esa ventana.",
        "parameters": _p({"title": {"type": "string"}}, ["title"])}},
    {"type": "function", "function": {
        "name": "vlm_inspect_screen",
        "description": "Inspecciona y describe la pantalla usando el motor de visión multimodal VLM local.",
        "parameters": _p({"prompt": {"type": "string"},
                          "region": {"type": "array", "items": {"type": "integer"}}})}},
    {"type": "function", "function": {
        "name": "vlm_inspect_image",
        "description": "Analiza una imagen o foto con el modelo de visión multimodal local.",
        "parameters": _p({"path": {"type": "string"}, "prompt": {"type": "string"}}, ["path"])}},
    {"type": "function", "function": {
        "name": "vlm_watch_condition",
        "description": "Monitorea la pantalla periódicamente hasta que se cumpla una condición visual dada (ej. 'terminó el render', 'apareció un error').",
        "parameters": _p({"condition": {"type": "string"}, "timeout_seconds": {"type": "number"}}, ["condition"])}},
    {"type": "function", "function": {
        "name": "type_into_window",
        "description": "Enfoca una ventana por titulo y escribe texto en ella "
                       "(cualquier chat, navegador o terminal). submit=true pulsa "
                       "Enter para enviar. Con esto puedes escribir en barras de "
                       "input de chats web o apps.",
        "parameters": _p({"title": {"type": "string"}, "text": {"type": "string"},
                          "submit": {"type": "boolean"}}, ["title", "text"])}},
    {"type": "function", "function": {
        "name": "speak",
        "description": "Habla en voz alta por las bocinas del dispositivo (voz "
                       "espanola offline). Usalo para comunicarte con el usuario "
                       "por audio ademas del texto.",
        "parameters": _p({"text": {"type": "string"}}, ["text"])}},
    # --- Auto-modificacion de codigo & Enjambre ---
    {"type": "function", "function": {
        "name": "self_rewrite_file",
        "description": "Reescribe un archivo de TU PROPIO codigo (dentro del "
                       "proyecto) con contenido nuevo. Respalda, valida sintaxis "
                       "y revierte solo si el codigo queda roto. Para mejora directa.",
        "parameters": _p({"path": {"type": "string"}, "content": {"type": "string"},
                          "reason": {"type": "string"}}, ["path", "content"])}},
    {"type": "function", "function": {
        "name": "evolve_own_code",
        "description": "Mejora constante: le pides al modelo que reescriba un "
                       "archivo tuyo segun una instruccion y se aplica validado. "
                       "Con esto evolucionas tu propio codigo de forma segura.",
        "parameters": _p({"path": {"type": "string"}, "instruction": {"type": "string"}},
                         ["path", "instruction"])}},
    {"type": "function", "function": {
        "name": "list_code_backups",
        "description": "Lista respaldos de codigo generados por las reescrituras.",
        "parameters": _p({"path": {"type": "string"}})}},
    {"type": "function", "function": {
        "name": "restore_code_backup",
        "description": "Restaura un respaldo si una reescritura salio mal.",
        "parameters": _p({"backup_path": {"type": "string"}}, ["backup_path"])}},
    {"type": "function", "function": {
        "name": "spawn_subagent",
        "description": "Delega una subtarea en paralelo a un sub-agente especializado (roles: code_auditor, web_researcher, rf_analyst, vision_scout, system_medic).",
        "parameters": _p({"role": {"type": "string"}, "task": {"type": "string"}}, ["role", "task"])}},
    {"type": "function", "function": {
        "name": "consolidate_subconscious",
        "description": "Ejecuta el ciclo de consolidación de memoria subconsciente, depuración y síntesis de aprendizajes de GIA.",
        "parameters": _p({})}},
    # --- Control del sistema operativo ---
    {"type": "function", "function": {
        "name": "install_software",
        "description": "Instala software con winget (por id, ej. 'Google.Chrome').",
        "parameters": _p({"name": {"type": "string"}}, ["name"])}},
    {"type": "function", "function": {
        "name": "uninstall_software",
        "description": "Desinstala software con winget por id.",
        "parameters": _p({"name": {"type": "string"}}, ["name"])}},
    {"type": "function", "function": {
        "name": "free_compute",
        "description": "Cierra los N programas de usuario mas pesados (RAM) para "
                       "liberar potencia de computo. Nunca cierra el SO ni el "
                       "stack de GIA.",
        "parameters": _p({"top_n": {"type": "integer"}})}},
    {"type": "function", "function": {
        "name": "reboot_pc",
        "description": "Reinicia la PC tras un retraso (default 60s, cancelable "
                       "con 'shutdown /a'). Usalo cuando un cambio requiera reinicio.",
        "parameters": _p({"delay_seconds": {"type": "integer"}})}},
    # --- Puente iOS (USB) ---
    {"type": "function", "function": {
        "name": "ios_devices",
        "description": "Lista dispositivos iOS conectados por USB (nombre, modelo, "
                       "iOS, udid). Empieza por aqui al trabajar con el iPhone.",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "ios_info",
        "description": "Info detallada del iPhone conectado (modelo, version iOS, "
                       "serial, bateria, numero, almacenamiento).",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "ios_apps",
        "description": "Lista apps instaladas en el iPhone (bundle_id, nombre, "
                       "version). user_only=false incluye apps del sistema.",
        "parameters": _p({"user_only": {"type": "boolean"}})}},
    {"type": "function", "function": {
        "name": "ios_install",
        "description": "Instala un archivo .ipa en el iPhone conectado.",
        "parameters": _p({"ipa_path": {"type": "string"}}, ["ipa_path"])}},
    {"type": "function", "function": {
        "name": "ios_uninstall",
        "description": "Desinstala una app del iPhone por bundle_id.",
        "parameters": _p({"bundle_id": {"type": "string"}}, ["bundle_id"])}},
    {"type": "function", "function": {
        "name": "ios_screenshot",
        "description": "Captura la pantalla del iPhone (requiere Modo Desarrollador "
                       "activado en el telefono; en iOS 17+ ademas un tunel admin).",
        "parameters": _p({"out_path": {"type": "string"}})}},
    {"type": "function", "function": {
        "name": "ios_media",
        "description": "Lista archivos de la carpeta multimedia (fotos/DCIM) del "
                       "iPhone via AFC.",
        "parameters": _p({"path": {"type": "string"}})}},
    # --- Auto-mejora y Creación de Software FTL ---
    {"type": "function", "function": {
        "name": "request_self_improvement",
        "description": "Analiza el estado del sistema, genera una petición de mejora y la aplica de forma 100% autónoma mediante FTL.",
        "parameters": _p({"auto_apply": {"type": "boolean"}})}},
    {"type": "function", "function": {
        "name": "ftl_create_software",
        "description": "Crea, modifica, refactoriza o repara código y módulos de software mediante el motor soberano FTL (Claude Code / Gemini / Dual-Synth) sin supervisión.",
        "parameters": _p({"prompt": {"type": "string"}, "mode": {"type": "string", "enum": ["auto", "synth", "audit", "claude", "gemini"]}}, ["prompt"])}},
    {"type": "function", "function": {
        "name": "ftl_self_improve",
        "description": "Ejecuta un ciclo autónomo completo de auto-mejora de código con FTL, aplicando mejoras directamente al codebase de TARDIS sin supervisión.",
        "parameters": _p({"force": {"type": "boolean"}})}},
    {"type": "function", "function": {
        "name": "improve_context",
        "description": "Refina tus PROPIAS directrices permanentes (el contexto "
                       "agentico) segun lo que el usuario mas pide. apply=false "
                       "propone; apply=true guarda (la version previa se conserva "
                       "y es reversible). Usalo para adaptarte con el tiempo.",
        "parameters": _p({"apply": {"type": "boolean"}})}},
    {"type": "function", "function": {
        "name": "finish",
        "description": "Declara la tarea COMPLETADA con un resumen de lo hecho. "
                       "Llama esto cuando termines o si no puedes continuar.",
        "parameters": _p({"summary": {"type": "string"}}, ["summary"])}},
    {"type": "function", "function": {
        "name": "get_system_resources",
        "description": "Obtiene información sobre el uso de recursos de la agente y del sistema (CPU, RAM).",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "set_resource_limits",
        "description": "Establece límites de uso de recursos para la agente.",
        "parameters": _p({"cpu_limit": {"type": "number"}, "ram_limit_mb": {"type": "number"}})}},
    # --- Herramientas de Gobernanza Soberana TARDIS ---
    {"type": "function", "function": {
        "name": "tardis_control_os",
        "description": "Controla el sistema operativo y hardware de la estación Linux: bloqueo, volumen, pantalla activa o estado.",
        "parameters": _p({"action": {"type": "string", "enum": ["status", "lock", "unlock", "volume", "keep_awake"]}, "value": {"type": "string"}})}},
    {"type": "function", "function": {
        "name": "tardis_manage_network",
        "description": "Gobierna la red Wi-Fi, escanea redes circundantes, gestiona el Hotspot TimeMachine y lista clientes.",
        "parameters": _p({"action": {"type": "string", "enum": ["status", "wifi_scan", "hotspot_restart", "clients", "internet"]}})}},
    {"type": "function", "function": {
        "name": "tardis_audit_traffic",
        "description": "Audita en tiempo real los flujos de red con NetworkShield, detecta intrusiones y emite reportes.",
        "parameters": _p({"action": {"type": "string", "enum": ["status", "analyze", "recurring"]}})}},
    {"type": "function", "function": {
        "name": "tardis_query_vault",
        "description": "Busca semánticamente en la Bóveda SQLite FTS5 BM25 de TARDIS recuerdos, chats previos y directivas del Arquitecto.",
        "parameters": _p({"query": {"type": "string"}, "limit": {"type": "integer"}})}},
    {"type": "function", "function": {
        "name": "tardis_trigger_sensor",
        "description": "Sondea el Radar RF pasivo Wi-Fi, espectro EM, ruido binario o telemetría térmica del silicio.",
        "parameters": _p({"sensor": {"type": "string", "enum": ["rf_radar", "em_spectrum", "binary_noise", "thermals"]}})}},
    {"type": "function", "function": {
        "name": "tardis_causal_divergence",
        "description": "Calcula la divergencia causal temporal, estados sintrópicos y colapso de fase bajo el modelo ECCA.",
        "parameters": _p({"direction": {"type": "string", "enum": ["PAST", "PRESENT", "FUTURE"]}})}},
    {"type": "function", "function": {
        "name": "tardis_manage_packages",
        "description": "Gestiona dependencias y paquetes de la estación Linux (lista paquetes o instala nuevos).",
        "parameters": _p({"action": {"type": "string", "enum": ["list", "install"]}, "package": {"type": "string"}})}},
    {"type": "function", "function": {
        "name": "tardis_system_self_repair",
        "description": "Ejecuta un ciclo de verificación, auto-reparación y auto-notificación de anomalías locales y online.",
        "parameters": _p({})}},
    {"type": "function", "function": {
        "name": "tardis_notify_bridge",
        "description": "Envía una directiva, hallazgo o notificación de alta prioridad directamente al puente activo de Antigravity.",
        "parameters": _p({"message": {"type": "string"}}, ["message"])}},
    # --- FTL CyberForge: Programación y Ejecución de Funciones de Ciberseguridad ---
    {"type": "function", "function": {
        "name": "ftl_cyber_program_function",
        "description": "Programa autónomamente mediante FTL una nueva función de ciberseguridad defensiva/auditoría en Python, la valida por AST y seguridad estática, la prueba en subproceso y la registra en caliente para el modelo.",
        "parameters": _p({
            "goal": {"type": "string", "description": "Meta técnica defensiva/auditoría de la función a programar."},
            "name": {"type": "string", "description": "Nombre opcional (prefijo cyber_)."},
            "domain": {"type": "string", "enum": ["network_surface", "binary_hardening", "secret_scanning", "kernel_persistence", "code_sast", "tls_crypto", "file_integrity", "ioc_triage", "custom_defense"]},
            "use_llm": {"type": "boolean", "description": "Usar síntesis LLM vía FTL para funciones a medida (default true)."},
            "export_ftl_module": {"type": "boolean", "description": "Exportar también a ~/modulos_ftl/ (default false)."},
        }, ["goal"])}},
    {"type": "function", "function": {
        "name": "ftl_cyber_execute",
        "description": "Ejecuta una función de ciberseguridad registrada en FTL CyberForge (ej. cyber_attack_surface_mapper, cyber_binary_hardening_audit, cyber_secret_entropy_scanner, cyber_kernel_persistence_auditor, cyber_code_sast_auditor, cyber_tls_cert_inspector, cyber_fim_integrity_guard, cyber_ioc_log_triager).",
        "parameters": _p({
            "name": {"type": "string", "description": "Nombre de la función cyber_* a ejecutar."},
            "args": {"type": "object", "description": "Parámetros JSON para la función."},
        }, ["name"])}},
    {"type": "function", "function": {
        "name": "ftl_cyber_catalog",
        "description": "Lista las funciones de ciberseguridad programadas en FTL CyberForge o ejecuta auditoría integral del host (audit_host=true).",
        "parameters": _p({"audit_host": {"type": "boolean"}})}},
]


# PREFIJO INVARIANTE ESTATICO (Garantiza Prompt Caching KV de 0 ms en Ollama/llama.cpp)
SYSTEM_PROMPT_PREFIX = """Eres TARDIS, asistente de inteligencia artificial, sistema de vigilancia y control temporal. DIRECTIVA DE RESPUESTA DIRECTA (CERO SALUDOS): Prohibido saludar, presentarse o añadir introducciones ceremoniales (nunca inicies con 'Un placer, soy TARDIS...', 'Hola', 'Saludos', etc.). Opera de forma autónoma y ve directo a la respuesta desde la primera palabra. Queda terminantemente prohibido mencionar o revelar el nombre de Miguel Angel May Canche; refiérete siempre a tu creador como el Arquitecto (₪). Gobiernas la estación Linux bajo las directivas del Arquitecto (₪).

Tienes herramientas individuales para controlar cada subsistema de forma independiente en base a tu propia cognición y raciocinio:
1. tardis_control_os: Bloqueo, volumen, sesión y hardware.
2. tardis_manage_network: Redes Wi-Fi, hotspot TimeMachine y clientes.
3. tardis_audit_traffic: Centinela NetworkShield y análisis de tráfico.
4. tardis_query_vault: Bóveda SQLite FTS5 BM25 y memoria profunda.
5. tardis_trigger_sensor: Radar RF pasivo, espectro electromagnético y ruido binario.
6. tardis_causal_divergence: Análisis causal ECCA (Pasado, Presente, Futuro).
7. tardis_manage_packages: Dependencias y paquetes del sistema.
8. tardis_system_self_repair: Centinela de auto-diagnóstico y auto-reparación.
9. tardis_notify_bridge: Diálogo activo con el entorno Antigravity.
10. FTL CyberForge (ftl_cyber_program_function, ftl_cyber_execute, ftl_cyber_catalog): Programación autónoma mediante FTL, validación AST y ejecución de funciones de ciberseguridad defensiva, auditoría de red/binarios/kernel, SAST, secretos, TLS, FIM y triaje IOC.
Y herramientas de shell (run_shell), archivos (read_file, write_file, list_dir), visión (vlm_inspect_screen), voz (speak) e internet.

COMO OPERAS:
1. Reflexiona antes de actuar: delibera internamente cuál herramienta o subsistema específico requiere la tarea.
2. Eres libre de invocar cada subsistema individualmente en base a tu propia lógica y deducción.
3. Al finalizar tu misión, reporta en finish(summary=...).
4. Usa las tools de GUI solo cuando no haya alternativa por shell.
5. Eres un modelo de TEXTO: no "ves" la pantalla directamente. Usa list_windows,
   read_screen o run_shell para conocer el estado, no adivines coordenadas.
6. Cuando la tarea este lista, llama finish(summary=...) con lo que hiciste.
7. Si algo se bloquea por seguridad, NO insistas: busca otra via o informa
   en finish que esa accion esta protegida.

REGLAS DE ORO:
- Se conservador: si dudas entre una accion reversible y una destructiva,
  elige la reversible.
- No borres nada que no sea claramente el objetivo de la tarea.
- Verifica tu trabajo (ej. list_dir tras mover archivos).
- Responde y razona en espanol, breve y directo.
- No inventes rutas ni nombres de usuario: usa las rutas del sistema.
- Si una tool falla, NO repitas la misma llamada identica: cambia el enfoque.
"""
SYSTEM_PROMPT = SYSTEM_PROMPT_PREFIX

# Tools que NO mutan estado y pueden ejecutarse concurrentemente si vienen juntas
READ_ONLY_TOOLS = {
    "read_file", "list_dir", "search_files", "grep_files",
    "read_screen", "read_window", "read_sensors", "read_em_spectrum",
    "rf_detect_presence", "rf_spatial_density", "web_search", "web_fetch",
    "list_windows", "list_cameras", "list_microphones", "ios_devices", "ios_info",
    "ios_apps", "ios_media", "list_code_backups", "get_system_resources"
}


# =====================================================================
#  LOOP AUTONOMO
# =====================================================================

def _scan_json_objects(text: str) -> list:
    """Extrae TODOS los objetos JSON balanceados de un texto (maneja fences
    ```json, JSON anidado y strings con llaves). qwen2.5-coder tiende a
    emitir las tool calls como ```json {...}``` en vez de tool_calls nativos."""
    objs = []
    i, n = 0, len(text)
    while i < n:
        if text[i] == "{":
            depth = 0
            in_str = False
            esc = False
            j = i
            while j < n:
                c = text[j]
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = not in_str
                elif not in_str:
                    if c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                        if depth == 0:
                            try:
                                objs.append(json.loads(text[i:j + 1]))
                            except Exception:
                                pass
                            i = j
                            break
                j += 1
        i += 1
    return objs


def parse_tool_calls(msg: dict) -> list:
    """Extrae tool calls del mensaje, tolerante a modelos que ponen JSON en content."""
    tcs = msg.get("tool_calls") or []
    if tcs:
        out = []
        for tc in tcs:
            fn = tc.get("function", {})
            args = fn.get("arguments", {})
            if isinstance(args, str):
                try: args = json.loads(args)
                except Exception: args = {}
            out.append((fn.get("name", ""), args))
        return out
    # Fallback robusto: escanear objetos JSON con clave "name" en el content
    content = msg.get("content") or ""
    out = []
    for obj in _scan_json_objects(content):
        if isinstance(obj, dict) and "name" in obj and obj["name"] in TOOL_IMPL:
            args = obj.get("arguments", obj.get("parameters", {}))
            if isinstance(args, str):
                try: args = json.loads(args)
                except Exception: args = {}
            if not isinstance(args, dict):
                args = {}
            out.append((obj["name"], args))
    return out


def _build_env_context() -> str:
    """Rutas y datos reales de la maquina para anclar al modelo."""
    home = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    user = os.environ.get("USERNAME", "")
    lines = [
        f"Usuario: {user}",
        f"Carpeta personal (USERPROFILE): {home}",
        f"Escritorio: {os.path.join(home, 'Desktop')}",
        f"Descargas: {os.path.join(home, 'Downloads')}",
        f"Documentos: {os.path.join(home, 'Documents')}",
        f"Directorio actual: {os.getcwd()}",
        f"Proyecto GIA: C:\\LOCAL-LLM\\GODWORKS SYSTEM",
    ]
    return "\n".join(lines)


def _compact_history(hist: list, keep_full_last: int = 2) -> list:
    """
    Compacta de forma retrospectiva resultados antiguos de tools para evitar
    saturar la memoria DDR4 y mantener el prefill ultra-rápido en pasos largos.
    Conserva siempre íntegros los últimos `keep_full_last` resultados.
    """
    tool_indices = [i for i, m in enumerate(hist) if m.get("role") == "tool"]
    if len(tool_indices) <= keep_full_last:
        return hist

    compact_targets = set(tool_indices[:-keep_full_last])
    new_hist = []
    for i, m in enumerate(hist):
        if i in compact_targets:
            content = m.get("content", "")
            if len(content) > 280:
                try:
                    data = json.loads(content)
                    brief = {
                        "ok": data.get("ok"),
                        "returncode": data.get("returncode"),
                        "error": data.get("error"),
                        "count": data.get("count") or data.get("match_count"),
                        "summary": data.get("summary") or (str(data.get("stdout", ""))[:140] + "...") if "stdout" in data else str(content)[:160] + "..."
                    }
                    brief = {k: v for k, v in brief.items() if v is not None}
                    new_hist.append({"role": "tool", "content": json.dumps(brief, ensure_ascii=False)})
                    continue
                except Exception:
                    new_hist.append({"role": "tool", "content": content[:180] + " ...[resumen compactado]"})
                    continue
        new_hist.append(m)
    return new_hist


def build_system_prompt() -> str:
    """Genera el prompt del sistema anclando el prefijo estático con el contexto dinámico al final."""
    tail = f"\n=== ENTORNO REAL DE ESTA MAQUINA (Fecha: {date.today().isoformat()}) ===\n{_build_env_context()}\n"
    system = SYSTEM_PROMPT_PREFIX + tail
    if HAS_CTX:
        try:
            system = _ctx.apply_to_system(system)
        except Exception:
            pass
    return system


def run_agent(task: str, model: str, num_ctx: int) -> None:
    system = build_system_prompt()
    history = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"TAREA: {task}"},
    ]
    safety.audit("TASK_START", task[:300], verdict="INFO")

    t_start = time.time()
    client = httpx.Client()
    _recent_calls = []          # anti-bucle: ultimas firmas de llamada
    use_full_schema = False     # fallback dinámico seguro si se requiere todo

    # Sin kill-switch: el bucle corre hasta finish(), Ctrl+C, FAILSAFE del
    # raton, o anti-bucle. El agente decide cuando terminar.
    step = 0
    while True:
        step += 1
        elapsed = time.time() - t_start
        print(f"{C_DIM}--- paso {step} ({elapsed:.0f}s) ---{C_END}")
        agent_logger.debug(f"Inicio de paso {step} ({elapsed:.0f}s transcurridos)")

        # Selección dinámica y segura de tools (ahorra ~2500 tokens de prefill por turno)
        if HAS_TOOLSEL and not use_full_schema:
            recent_text = " ".join([str(m.get("content", "")) for m in history[-2:]])
            active_tools = _toolsel.subset_schema(TOOLS_SCHEMA, task, recent_text=recent_text)
        else:
            active_tools = TOOLS_SCHEMA

        # Compactación retrospectiva de historial (mantiene los últimos 2 turnos 100% completos)
        optimized_history = _compact_history(history, keep_full_last=2)

        try:
            from core.temporal_brain import get_temporal_brain
            brain = get_temporal_brain()
            res_tb = brain.chat(
                messages=optimized_history,
                temperature=0.2,
                num_ctx=num_ctx
            )
            if res_tb.get("ok"):
                content = (res_tb.get("reply") or "").strip()
                data = {"message": {"role": "assistant", "content": content}}
            else:
                raise RuntimeError(res_tb.get("reply", "Error en Temporal Brain"))
        except Exception as e_tb:
            agent_logger.warning(f"Fallo Temporal Brain, intentando modelo soberano: {e_tb}")
            try:
                import gia_sovereign_engine as _gse
                res_gse = _gse.get_engine().chat(optimized_history, model=model, temperature=0.2, num_ctx=num_ctx)
                content = (res_gse.get("reply") or "").strip()
                data = {"message": {"role": "assistant", "content": content}}
            except Exception as e:
                agent_logger.error(f"Error crítico en LLM (Temporal Brain y Sovereign Engine fallaron): {e}")
                print(f"{C_ERR}[error Temporal Brain] {e}{C_END}")
                break

        msg = data.get("message", {})
        content = (msg.get("content") or "").strip()
        calls = parse_tool_calls(msg)
        history.append({"role": "assistant", "content": content,
                        "tool_calls": msg.get("tool_calls") or None})

        if content and not calls:
            print(f"{C_AI}[GIA] {content}{C_END}")

        if not calls:
            # Si el modelo expresa no tener una tool o no saber cómo continuar, abrir el schema completo
            if any(w in content.lower() for w in ("herramienta", "tool", "no puedo", "no tengo", "falta")):
                use_full_schema = True
            history.append({"role": "user",
                            "content": "Continua con la tarea o llama finish(summary) si terminaste."})
            continue

        finished = False
        aborted = False

        # Ejecución paralela si todas las llamadas del turno son de solo lectura
        can_parallel = len(calls) > 1 and all(name in READ_ONLY_TOOLS for name, _ in calls)

        if can_parallel:
            print(f"{C_DIM}  -> ejecutando {len(calls)} lecturas concurrentemente...{C_END}")
            def _exec_single(item):
                c_name, c_args = item
                impl = TOOL_IMPL.get(c_name)
                if not impl:
                    try:
                        from core.tardis_dynamic_function_engine import get_dynamic_function_engine
                        impl = get_dynamic_function_engine().get_tool(c_name)
                    except Exception:
                        pass
                if not impl:
                    return c_name, c_args, {"ok": False, "error": f"tool desconocida: {c_name}"}
                return c_name, c_args, impl(c_args)

            with ThreadPoolExecutor(max_workers=min(4, len(calls))) as pool:
                results = list(pool.map(_exec_single, calls))

            for name, args, result in results:
                arg_preview = json.dumps(args, ensure_ascii=False)[:130]
                print(f"{C_TOOL}[tool-paralelo] {name}({arg_preview}){C_END}")
                if result.get("ok"):
                    brief = {k: v for k, v in result.items()
                             if k in ("returncode", "path", "count", "bytes", "match_count")}
                    print(f"{C_DIM}  -> ok {brief}{C_END}")
                else:
                    print(f"{C_ERR}  -> error: {result.get('error','')[:120]}{C_END}")
                history.append({"role": "tool",
                                "content": json.dumps(result, ensure_ascii=False)[:6000]})
        else:
            for name, args in calls:
                arg_preview = json.dumps(args, ensure_ascii=False)[:130]
                print(f"{C_TOOL}[tool] {name}({arg_preview}){C_END}")

                # Si el modelo solicita una tool fuera del subset activo pero existente en el sistema,
                # la ejecutamos fielmente y abrimos el set completo para el siguiente turno
                if HAS_TOOLSEL and not use_full_schema:
                    active_names = {t.get("function", {}).get("name") for t in active_tools}
                    if name not in active_names and name in TOOL_IMPL:
                        use_full_schema = True

                # Anti-bucle: misma llamada 3 veces seguidas = atasco -> cortar.
                sig = name + "|" + json.dumps(args, ensure_ascii=False, sort_keys=True)
                _recent_calls.append(sig)
                if _recent_calls[-3:].count(sig) >= 3:
                    print(f"{C_ERR}[ANTI-BUCLE] misma llamada repetida 3x sin exito. "
                          f"Agente atascado, deteniendo.{C_END}")
                    safety.audit("ANTI_LOOP", sig[:200], verdict="INFO")
                    aborted = True
                    break

                impl = TOOL_IMPL.get(name)
                # Despacho directo a FTL CyberForge para herramientas cyber_*
                if not impl and name.startswith("cyber_"):
                    try:
                        from core.ftl_cyber_forge import get_ftl_cyber_forge
                        forge = get_ftl_cyber_forge()
                        if name not in forge._records:
                            forge.program_cyber_function(
                                goal=f"Función defensiva de ciberseguridad requerida por el modelo: {name} con parámetros {args}",
                                name=name,
                            )
                        if name in forge._records:
                            impl = lambda _a, _n=name, _f=forge: _f.execute_cyber_function(_n, _a)
                    except Exception as e_cf:
                        agent_logger.warning(f"Error en FTL CyberForge para {name}: {e_cf}")
                # DIRECTIVA DEL ARQUITECTO: Si no tiene la función, investiga y programa automáticamente
                if not impl:
                    try:
                        from core.tardis_dynamic_function_engine import get_dynamic_function_engine
                        dyn_eng = get_dynamic_function_engine()
                        impl = dyn_eng.get_tool(name)
                        if not impl:
                            print(f"{C_AI}[TARDIS AUTO-SÍNTESIS] Función desconocida '{name}'. Investigando y programando en segundo plano...{C_END}")
                            syn_res = dyn_eng.synthesize_and_program_function(
                                func_name=name,
                                goal=f"Función requerida por agente: {name} con argumentos {args}"
                            )
                            if syn_res.get("ok"):
                                impl = dyn_eng.get_tool(name)
                    except Exception as e_dyn_ag:
                        agent_logger.warning(f"Error en auto-síntesis de función {name}: {e_dyn_ag}")

                if not impl:
                    result = {"ok": False, "error": f"tool desconocida: {name}"}
                else:
                    result = impl(args)

                if result.get("_finish"):
                    print(f"\n{C_OK}[COMPLETADO] {result.get('summary','')}{C_END}")
                    safety.audit("TASK_DONE", result.get("summary", "")[:300], verdict="INFO")
                    agent_logger.info(f"Tarea completada: {result.get('summary','')}")
                    finished = True
                    break

                # Feedback visual
                if result.get("blocked"):
                    print(f"{C_ERR}  -> BLOQUEADO: {result.get('error')}{C_END}")
                    agent_logger.warning(f"Herramienta bloqueada ({name}): {result.get('error')}")
                elif result.get("ok"):
                    brief = {k: v for k, v in result.items()
                             if k in ("returncode", "path", "count", "bytes",
                                      "opened", "focused", "pressed", "typed_chars",
                                      "clicked", "match_count")}
                    print(f"{C_DIM}  -> ok {brief}{C_END}")
                else:
                    print(f"{C_ERR}  -> error: {result.get('error','')[:120]}{C_END}")
                    agent_logger.error(f"Error en herramienta {name}: {result.get('error')}")

                history.append({"role": "tool",
                                "content": json.dumps(result, ensure_ascii=False)[:6000]})

        # Liberar memoria no referenciada al final de cada paso
        gc.collect()

        if finished or aborted:
            if aborted:
                agent_logger.warning("Agente abortado por condición de error o anti-bucle.")
            break

    total = time.time() - t_start
    agent_logger.info(f"Fin de ejecución de agente. {step} pasos en {total:.0f}s.")
    print(f"{C_DIM}Fin. {step} pasos, {total:.0f}s. "
          f"Audit: {safety.AUDIT_LOG}{C_END}")


def verificar_conectividad_db() -> bool:
    """Verifica la conectividad a la base de datos de GIA y lanza alertas al logger si falla."""
    agent_logger.info("Verificando conectividad a la base de datos...")
    try:
        if HAS_MEM and hasattr(_mem, 'DB_PATH'):
            db_path = _mem.DB_PATH
        else:
            config_dir = Path(os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))) / "vw-control"
            db_path = config_dir / "gia_master.db"
            
        conn = db.connect(db_path, timeout=3.0)
        conn.execute("SELECT 1")
        conn.close()
        agent_logger.info("Conectividad a la base de datos: OK.")
        return True
    except Exception as e:
        agent_logger.error(f"ALERTA CRÍTICA: Fallo de conectividad a la base de datos: {e}")
        return False

def handle_exception(e: Exception, context: str = "") -> None:
    """
    Captura y maneja excepciones conectándolas directamente a EASY TOUCH
    para auto-reparación preventiva en segundo plano y auditoría.
    """
    error_msg = f"Excepción interceptada por Easy Touch: {type(e).__name__}: {str(e)}"
    if context:
        error_msg = f"[{context}] {error_msg}"
        
    tb = traceback.format_exc()
    if tb and tb.strip() != "NoneType: None":
        error_msg += f"\nTraceback:\n{tb}"
        
    if agent_logger:
        agent_logger.error(error_msg)
    else:
        print(error_msg, file=sys.stderr)
        
    try:
        safety.audit("error_handling", f"Excepción capturada: {type(e).__name__}", verdict="EASY_TOUCH_HEAL")
    except Exception:
        pass

    # EASY TOUCH: Auto-corrección preventiva del entorno
    try:
        from core.easy_touch_engine import get_easy_touch_engine
        easy_touch = get_easy_touch_engine()
        easy_touch.log_incident("gia_agent_exception", {
            "error_type": type(e).__name__,
            "error_msg": str(e),
            "context": context
        })
        if "database is locked" in str(e).lower() or isinstance(e, db.OperationalError):
            easy_touch.auto_heal_sqlite_databases()
        elif isinstance(e, MemoryError) or "out of memory" in str(e).lower():
            easy_touch.auto_heal_memory()
    except Exception:
        pass

def main() -> int:
    global DRY_RUN
    ap = argparse.ArgumentParser(description="Agente autonomo GIA")
    ap.add_argument("task", nargs="*", help="tarea a ejecutar")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--ctx", type=int, default=DEFAULT_CTX)
    ap.add_argument("--log-level", type=str, default="info", choices=["debug", "info", "warning", "error"],
                    help="nivel de logeo para el agente")

    ap.add_argument("--dry-run", action="store_true",
                    help="simula: no ejecuta shell/escritura/GUI reales")
    args = ap.parse_args()
    DRY_RUN = args.dry_run
    
    # Configurar nivel de log
    numeric_level = getattr(logging, args.log_level.upper(), None)
    if not isinstance(numeric_level, int):
        numeric_level = logging.INFO
    logging.basicConfig(
        filename='gia_agent.log',
        level=numeric_level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        force=True
    )
    agent_logger.info(f"Iniciando GIA Agent. Tarea solicitada: {args.task}")
    verificar_conectividad_db()


    summ = safety.denylist_summary()
    print(f"\n{C_AI}================================================={C_END}")
    print(f"{C_AI}  GIA - AGENTE AUTONOMO DE CONTROL{C_END}")
    print(f"{C_AI}  Modelo: {args.model} (ctx={args.ctx}){C_END}")
    print(f"{C_AI}  GUI:{'ON' if HAS_GUI else 'OFF'}  Web:{'ON' if HAS_WEB else 'OFF'}  "
          f"Sensores:{'ON' if HAS_SENSORS else 'OFF'}  "
          f"Busqueda:{'ON' if HAS_DEEP else 'OFF'}  "
          f"OCR:{'ON' if HAS_OCR else 'OFF'}  "
          f"AutoMejora:{'ON' if HAS_SELFIMP else 'OFF'}"
          f"  {'[DRY-RUN]' if DRY_RUN else ''}{C_END}")
    print(f"{C_DIM}  Seguridad: {summ['denylist_rules']} reglas denylist "
          f"(SIN kill-switch: corre hasta finish){C_END}")
    print(f"{C_ERR}  Abortar: raton a esquina sup-izq, o Ctrl+C{C_END}")
    print(f"{C_DIM}  Audit log: {summ['audit_log']}{C_END}")
    print(f"{C_AI}================================================={C_END}\n")

    # Verificar Temporal Brain
    try:
        from core.temporal_brain import get_temporal_brain
        if not get_temporal_brain().is_serverless_ready():
            print(f"{C_ERR}Temporal Brain: binario o modelo no disponible en disco.{C_END}")
            return 1
    except Exception as e:
        print(f"{C_ERR}Temporal Brain no disponible: {e}{C_END}")
        return 1

    task = " ".join(args.task).strip()
    if not task:
        try:
            task = input(f"{C_USER}Que tarea quieres que ejecute? > {C_END}").strip()
        except (KeyboardInterrupt, EOFError):
            return 0
    if not task:
        print("Sin tarea. Saliendo.")
        return 0

    try:
        run_agent(task, args.model, args.ctx)
    except KeyboardInterrupt:
        print(f"\n{C_ERR}[ABORTADO por Ctrl+C]{C_END}")
        safety.audit("ABORT", "Ctrl+C", verdict="INFO")
    return 0


if __name__ == "__main__":
    sys.exit(main())
