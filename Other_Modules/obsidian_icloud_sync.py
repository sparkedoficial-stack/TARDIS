#!/usr/bin/env python3
"""
obsidian_icloud_sync.py — Puente Bidireccional Obsidian Vault <-> Apple iCloud Drive
====================================================================================
Gestiona autenticación oficial SRP + 2FA vía rclone v1.76+ (backend iclouddrive),
detección inteligente del contenedor de Obsidian en iCloud Drive, respaldos locales
preventivos, sincronización bidireccional segura (rclone bisync) y vigilancia
reactiva en tiempo real vía inotify (systemd user units).

Seguridad:
- Cero contraseñas en texto plano en scripts, logs o estados JSON.
- Credenciales ofuscadas y tokens persistidos exclusivamente en
  ~/.config/rclone/rclone.conf (permisos 0600).
- Circuit-breaker ante expiración de sesión (cada ~30 días) para jamás saturar
  los servidores de autenticación de Apple ni provocar bloqueos de Apple ID.
"""

from __future__ import annotations

import argparse
import configparser
import datetime as dt
import fcntl
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HOME = Path.home()
RCLONE_CONF = HOME / ".config" / "rclone" / "rclone.conf"
CFG_DIR = HOME / ".config" / "obsidian-icloud-sync"
CFG_FILE = CFG_DIR / "config.json"
FILTERS_FILE = CFG_DIR / "filters.txt"

STATE_DIR = HOME / ".local" / "state" / "obsidian-icloud-sync"
STATUS_FILE = STATE_DIR / "status.json"
AUTH_STATE_FILE = STATE_DIR / "auth_state.json"
LOCK_FILE = STATE_DIR / "sync.lock"
LOG_FILE = STATE_DIR / "sync.log"
BACKUP_DIR = STATE_DIR / "backups"
BISYNC_WORKDIR = STATE_DIR / "bisync-workdir"

DEFAULT_CONFIG: Dict[str, Any] = {
    "local_vault": "/home/m11/Documents/Obsidian Vault",
    "remote_name": "icloud",
    "remote_path": "Obsidian/Obsidian Vault",
    "preferred_app_container": "Obsidian/Obsidian Vault",
    "fallback_remote_path": "Obsidian Vault",
    "remote_path_verified": False,
    "container_mode": "unverified",
    "debounce_seconds": 5,
    "max_delete_percent": 25,
    "sync_interval_minutes": 3,
}

AUTH_ERROR_PATTERNS = (
    "401",
    "421",
    "invalid global session",
    "trust_token",
    "trust token",
    "2fa",
    "two-factor",
    "authentication failed",
    "unauthorized",
    "advanced data protection",
    "login failed",
    "srp",
    "session expired",
    "needs_2fa",
)

IGNORED_WATCH_REGEX = re.compile(
    r"(?:/\.obsidian/workspace(?:-mobile)?\.json$"
    r"|/\.obsidian/cache(?:/|$)"
    r"|/\.obsidian/plugins/[^/]+/data\.json\.bak$"
    r"|/\.DS_Store$"
    r"|/\._\.DS_Store$"
    r"|/Thumbs\.db$"
    r"|/desktop\.ini$"
    r"|/\.[Tt]rash(?:/|$)"
    r"|\.tmp$"
    r"|\.sw[po]$"
    r"|~$"
    r"|/\.tardis_icloud_probe)"
)


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def ensure_dirs() -> None:
    os.umask(0o077)
    for d in (CFG_DIR, STATE_DIR, BACKUP_DIR, BISYNC_WORKDIR):
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    if RCLONE_CONF.exists():
        try:
            os.chmod(RCLONE_CONF, 0o600)
        except OSError:
            pass


def log(msg: str, level: str = "INFO") -> None:
    ensure_dirs()
    line = f"[{now_iso()}] [{level}] {msg}"
    try:
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    print(line, flush=True)


def load_json(path: Path, default: Dict[str, Any]) -> Dict[str, Any]:
    if not path.exists():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            merged = dict(default)
            merged.update(data)
            return merged
    except Exception:
        pass
    return dict(default)


def save_json(path: Path, data: Dict[str, Any]) -> None:
    ensure_dirs()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def load_config() -> Dict[str, Any]:
    return load_json(CFG_FILE, DEFAULT_CONFIG)


def save_config(cfg: Dict[str, Any]) -> None:
    save_json(CFG_FILE, cfg)


def load_status() -> Dict[str, Any]:
    return load_json(STATUS_FILE, {})


def update_status(**kwargs: Any) -> Dict[str, Any]:
    st = load_status()
    st.update(kwargs)
    st["updated_at"] = now_iso()
    save_json(STATUS_FILE, st)
    return st


def read_rclone_section(remote_name: str) -> Dict[str, str]:
    if not RCLONE_CONF.exists():
        return {}
    parser = configparser.RawConfigParser()
    parser.optionxform = str  # preserve case
    try:
        parser.read(RCLONE_CONF, encoding="utf-8")
    except Exception:
        return {}
    if not parser.has_section(remote_name):
        return {}
    return dict(parser.items(remote_name))


def strip_rclone_auth_tokens(remote_name: str) -> bool:
    if not RCLONE_CONF.exists():
        return False
    parser = configparser.RawConfigParser()
    parser.optionxform = str
    parser.read(RCLONE_CONF, encoding="utf-8")
    if not parser.has_section(remote_name):
        return False
    for key in ("_auth_session", "cookies", "trust_token"):
        if parser.has_option(remote_name, key):
            parser.remove_option(remote_name, key)
    tmp = RCLONE_CONF.with_suffix(".conf.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        parser.write(fh)
    os.chmod(tmp, 0o600)
    tmp.replace(RCLONE_CONF)
    return True


def inspect_auth(remote_name: str) -> Dict[str, Any]:
    sec = read_rclone_section(remote_name)
    st = load_status()
    if not sec or sec.get("type") != "iclouddrive":
        return {
            "state": "unconfigured",
            "apple_id": None,
            "has_password": False,
            "has_auth_session": False,
            "has_trust_token": False,
            "has_cookies": False,
            "auth_required_flag": bool(st.get("auth_required", False)),
        }

    has_password = bool(sec.get("password", "").strip())
    has_auth_session = bool(sec.get("_auth_session", "").strip())
    has_trust_token = bool(sec.get("trust_token", "").strip())
    cookies_val = sec.get("cookies", "").strip()
    has_cookies = len(cookies_val) > 10 and cookies_val != "[]"
    auth_required_flag = bool(st.get("auth_required", False))

    if auth_required_flag:
        state = "auth_expired"
    elif has_trust_token and not has_auth_session:
        state = "authenticated"
    elif has_auth_session:
        state = "pending_2fa"
    else:
        state = "unauthenticated"

    return {
        "state": state,
        "apple_id": sec.get("apple_id"),
        "service": sec.get("service", "drive"),
        "has_password": has_password,
        "has_auth_session": has_auth_session,
        "has_trust_token": has_trust_token,
        "has_cookies": has_cookies,
        "auth_required_flag": auth_required_flag,
    }


def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def run_cmd(
    cmd: List[str],
    *,
    timeout: int = 180,
    input_text: Optional[str] = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def is_auth_error(text: str) -> bool:
    low = text.lower()
    return any(pat in low for pat in AUTH_ERROR_PATTERNS)


def vault_stats(vault_path: Path) -> Dict[str, Any]:
    if not vault_path.exists():
        return {"exists": False, "total_files": 0, "md_files": 0, "canvas_files": 0, "total_bytes": 0}
    total_files = 0
    md_files = 0
    canvas_files = 0
    total_bytes = 0
    latest_mtime = 0.0
    for p in vault_path.rglob("*"):
        if p.is_file():
            total_files += 1
            if p.suffix.lower() == ".md":
                md_files += 1
            elif p.suffix.lower() == ".canvas":
                canvas_files += 1
            try:
                st = p.stat()
                total_bytes += st.st_size
                if st.st_mtime > latest_mtime:
                    latest_mtime = st.st_mtime
            except OSError:
                pass
    return {
        "exists": True,
        "path": str(vault_path),
        "total_files": total_files,
        "md_files": md_files,
        "canvas_files": canvas_files,
        "total_bytes": total_bytes,
        "latest_mtime": dt.datetime.fromtimestamp(latest_mtime).astimezone().isoformat(timespec="seconds")
        if latest_mtime
        else None,
    }


def create_backup(vault_path: Path) -> Path:
    ensure_dirs()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    archive_path = BACKUP_DIR / f"obsidian-vault-{stamp}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tar:
        tar.add(vault_path, arcname=vault_path.name)
    os.chmod(archive_path, 0o600)
    # Keep last 10 backups
    backups = sorted(BACKUP_DIR.glob("obsidian-vault-*.tar.gz"))
    for old in backups[:-10]:
        try:
            old.unlink()
        except OSError:
            pass
    log(f"Respaldo preventivo creado: {archive_path} ({archive_path.stat().st_size} bytes)")
    return archive_path


def probe_write_target(remote_name: str, subpath: str) -> Tuple[bool, str]:
    target = f"{remote_name}:{subpath}"
    probe_name = f".tardis_icloud_probe_{int(time.time())}.txt"
    probe_remote = f"{target}/{probe_name}"

    mk = run_cmd(["rclone", "mkdir", target], timeout=60)
    if mk.returncode != 0:
        return False, f"mkdir fallo ({mk.returncode}): {(mk.stderr or mk.stdout).strip()}"

    rcat = run_cmd(
        ["rclone", "rcat", probe_remote],
        input_text=f"probe {now_iso()}\n",
        timeout=60,
    )
    if rcat.returncode != 0:
        return False, f"rcat fallo ({rcat.returncode}): {(rcat.stderr or rcat.stdout).strip()}"

    lsf = run_cmd(["rclone", "lsf", target, "--include", probe_name], timeout=60)
    if lsf.returncode != 0 or probe_name not in lsf.stdout:
        return False, f"verificacion lectura fallo: {(lsf.stderr or lsf.stdout).strip()}"

    rm = run_cmd(["rclone", "deletefile", probe_remote], timeout=60)
    if rm.returncode != 0:
        log(f"Advertencia: no se pudo borrar archivo sonda {probe_remote}: {rm.stderr.strip()}", "WARN")

    return True, "ok"


def cmd_probe(cfg: Dict[str, Any]) -> Dict[str, Any]:
    remote_name = cfg["remote_name"]
    auth = inspect_auth(remote_name)
    if auth["state"] != "authenticated":
        raise RuntimeError(f"iCloud no autenticado (estado actual: {auth['state']}). Completa 2FA primero.")

    log(f"Inspeccionando raíz de {remote_name}: ...")
    lsd = run_cmd(["rclone", "lsd", f"{remote_name}:"], timeout=60)
    if lsd.returncode != 0:
        err = (lsd.stderr or lsd.stdout).strip()
        if is_auth_error(err):
            update_status(auth_required=True, last_error=err)
        raise RuntimeError(f"No se pudo listar {remote_name}: -> {err}")

    top_dirs: List[str] = []
    for line in lsd.stdout.splitlines():
        parts = line.strip().split(None, 4)
        if len(parts) == 5:
            top_dirs.append(parts[4])

    log(f"Carpetas raíz detectadas en iCloud Drive: {top_dirs}")

    preferred = cfg.get("preferred_app_container", "Obsidian/Obsidian Vault")
    fallback = cfg.get("fallback_remote_path", "Obsidian Vault")
    chosen_path: Optional[str] = None
    container_mode = "unverified"
    probe_notes: List[str] = []

    has_obsidian_dir = any(d.lower() == "obsidian" for d in top_dirs)
    if has_obsidian_dir:
        exact_obsidian = next(d for d in top_dirs if d.lower() == "obsidian")
        vault_leaf = Path(preferred).name or "Obsidian Vault"
        candidate = f"{exact_obsidian}/{vault_leaf}"
        log(f"Contenedor '{exact_obsidian}' detectado en iCloud Drive. Probando escritura en {remote_name}:{candidate} ...")
        ok, detail = probe_write_target(remote_name, candidate)
        if ok:
            chosen_path = candidate
            container_mode = "apple_obsidian_app_container"
            probe_notes.append(f"Escritura verificada en contenedor nativo Obsidian ({candidate}).")
        else:
            probe_notes.append(f"Contenedor Obsidian ({candidate}) no escribible vía API ({detail}); usando raíz estándar.")
            log(probe_notes[-1], "WARN")
    else:
        probe_notes.append("No se encontró carpeta 'Obsidian' en raíz de iCloud Drive; usando carpeta estándar en raíz.")
        log(probe_notes[-1], "INFO")

    if chosen_path is None:
        log(f"Probando escritura en destino estándar {remote_name}:{fallback} ...")
        ok, detail = probe_write_target(remote_name, fallback)
        if not ok:
            raise RuntimeError(f"Fallo prueba de escritura en {remote_name}:{fallback}: {detail}")
        chosen_path = fallback
        container_mode = "icloud_drive_root"
        probe_notes.append(f"Escritura verificada en carpeta estándar de iCloud Drive ({fallback}).")

    cfg["remote_path"] = chosen_path
    cfg["remote_path_verified"] = True
    cfg["container_mode"] = container_mode
    save_config(cfg)

    res = {
        "top_level_dirs": top_dirs,
        "selected_remote_path": chosen_path,
        "remote_uri": f"{remote_name}:{chosen_path}",
        "container_mode": container_mode,
        "notes": probe_notes,
    }
    update_status(probe=res, remote_uri=res["remote_uri"], container_mode=container_mode)
    log(f"Destino iCloud Drive verificado: {res['remote_uri']} ({container_mode})")
    return res


def bisync_is_initialized() -> bool:
    return any(BISYNC_WORKDIR.glob("*.lst"))


def remote_file_count(remote_uri: str) -> Tuple[int, int]:
    lsj = run_cmd(["rclone", "lsjson", "-R", "--files-only", remote_uri], timeout=120)
    if lsj.returncode != 0:
        return -1, -1
    try:
        items = json.loads(lsj.stdout)
        if not isinstance(items, list):
            return -1, -1
        total_bytes = sum(int(i.get("Size", 0)) for i in items)
        return len(items), total_bytes
    except Exception:
        return -1, -1


def run_bisync_locked(
    cfg: Dict[str, Any],
    *,
    resync: bool = False,
    dry_run: bool = False,
    debounce: bool = False,
) -> Dict[str, Any]:
    ensure_dirs()
    remote_name = cfg["remote_name"]
    local_vault = Path(cfg["local_vault"])
    if not local_vault.exists():
        raise RuntimeError(f"La bóveda local no existe: {local_vault}")

    auth = inspect_auth(remote_name)
    if auth["state"] != "authenticated":
        msg = f"Sincronización omitida: estado de autenticación iCloud = {auth['state']}"
        log(msg, "WARN")
        return {"ok": False, "skipped": True, "reason": auth["state"], "message": msg}

    if debounce:
        delay = max(1, int(cfg.get("debounce_seconds", 5)))
        time.sleep(delay)

    with LOCK_FILE.open("w", encoding="utf-8") as lock_fh:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("Otra sincronización ya está en curso; omitiendo invocación concurrente.", "INFO")
            return {"ok": True, "skipped": True, "reason": "lock_busy"}

        if not cfg.get("remote_path_verified"):
            cmd_probe(cfg)
            cfg = load_config()

        remote_uri = f"{remote_name}:{cfg['remote_path']}"
        need_resync = resync or (not bisync_is_initialized())

        cmd = [
            "rclone",
            "bisync",
            str(local_vault),
            remote_uri,
            "--filters-file",
            str(FILTERS_FILE),
            "--workdir",
            str(BISYNC_WORKDIR),
            "--compare",
            "size,modtime",
            "--modify-window",
            "2s",
            "--create-empty-src-dirs",
            "--resilient",
            "--recover",
            "--max-lock",
            "5m",
            "--conflict-resolve",
            "newer",
            "--conflict-loser",
            "num",
            "--max-delete",
            str(int(cfg.get("max_delete_percent", 25))),
            "--stats",
            "0",
            "-v",
        ]

        mode_label = "bisync"
        if need_resync:
            create_backup(local_vault)
            rcount, _ = remote_file_count(remote_uri)
            resync_mode = "path1" if rcount <= 0 else "newer"
            cmd.extend(["--resync", "--resync-mode", resync_mode])
            mode_label = f"bisync-resync-{resync_mode}"
            log(f"Iniciando sincronización inicial ({mode_label}) entre {local_vault} y {remote_uri} (archivos remotos previos: {rcount})")
        else:
            log(f"Ejecutando bisync bidireccional: {local_vault} <-> {remote_uri}")

        if dry_run:
            cmd.append("--dry-run")

        t0 = time.monotonic()
        proc = run_cmd(cmd, timeout=600)
        elapsed = round(time.monotonic() - t0, 2)
        combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()

        if proc.returncode != 0:
            auth_fail = is_auth_error(combined)
            if auth_fail:
                log("ERROR DE AUTENTICACIÓN iCloud detectado. Activando circuit-breaker para proteger Apple ID.", "ERROR")
                update_status(
                    auth_required=True,
                    last_sync_ok=False,
                    last_sync_at=now_iso(),
                    last_sync_mode=mode_label,
                    last_sync_duration_s=elapsed,
                    last_error=combined[-2000:],
                )
            else:
                log(f"Bisync finalizó con error (rc={proc.returncode}): {combined[-600:]}", "ERROR")
                update_status(
                    last_sync_ok=False,
                    last_sync_at=now_iso(),
                    last_sync_mode=mode_label,
                    last_sync_duration_s=elapsed,
                    last_error=combined[-2000:],
                )
            return {
                "ok": False,
                "returncode": proc.returncode,
                "auth_required": auth_fail,
                "mode": mode_label,
                "duration_s": elapsed,
                "output": combined[-2000:],
            }

        rem_count, rem_bytes = remote_file_count(remote_uri) if not dry_run else (-1, -1)
        loc_stats = vault_stats(local_vault)
        summary = {
            "ok": True,
            "mode": mode_label,
            "dry_run": dry_run,
            "duration_s": elapsed,
            "remote_uri": remote_uri,
            "remote_files": rem_count,
            "remote_bytes": rem_bytes,
            "local_files": loc_stats["total_files"],
            "local_bytes": loc_stats["total_bytes"],
        }
        update_status(
            auth_required=False,
            last_sync_ok=True,
            last_sync_at=now_iso(),
            last_sync_mode=mode_label,
            last_sync_duration_s=elapsed,
            last_error="",
            remote_files=rem_count,
            remote_bytes=rem_bytes,
            local_files=loc_stats["total_files"],
            local_bytes=loc_stats["total_bytes"],
        )
        log(
            f"Sincronización completada ({mode_label}) en {elapsed}s — "
            f"remoto: {rem_count} archivos ({rem_bytes} bytes), local: {loc_stats['total_files']} archivos."
        )
        return summary


def enable_systemd_services() -> Dict[str, str]:
    results: Dict[str, str] = {}
    run_cmd(["systemctl", "--user", "daemon-reload"], timeout=30)
    for unit in ("obsidian-icloud-sync.timer", "obsidian-icloud-watch.service"):
        p = run_cmd(["systemctl", "--user", "enable", "--now", unit], timeout=30)
        st = run_cmd(["systemctl", "--user", "is-active", unit], timeout=15)
        results[unit] = st.stdout.strip() or f"rc={p.returncode}: {p.stderr.strip()}"
        log(f"Systemd unit {unit}: {results[unit]}")
    return results


def cmd_auth(cfg: Dict[str, Any], code: str, no_bootstrap: bool = False) -> int:
    ensure_dirs()
    remote_name = cfg["remote_name"]
    cleaned = code.strip().replace(" ", "").replace("-", "")
    if not cleaned:
        log("Código 2FA vacío.", "ERROR")
        return 2

    auth_state = load_json(AUTH_STATE_FILE, {"state": "2fa_do"})
    state_token = str(auth_state.get("state") or "2fa_do")

    log(f"Enviando verificación 2FA a Apple (estado rclone: {state_token}) ...")
    proc = run_cmd(
        [
            "rclone",
            "config",
            "update",
            remote_name,
            "--continue",
            "--state",
            state_token,
            "--result",
            cleaned,
            "--non-interactive",
        ],
        timeout=90,
    )
    if RCLONE_CONF.exists():
        os.chmod(RCLONE_CONF, 0o600)

    payload = extract_json_object(proc.stdout) or extract_json_object(proc.stderr)
    if payload is None:
        err = (proc.stderr or proc.stdout).strip()
        log(f"Respuesta inesperada de rclone (rc={proc.returncode}): {err}", "ERROR")
        return 1

    next_state = str(payload.get("State") or "")
    err_msg = str(payload.get("Error") or "")
    option = payload.get("Option") or {}

    if next_state:
        save_json(
            AUTH_STATE_FILE,
            {
                "state": next_state,
                "option": option,
                "error": err_msg,
                "updated_at": now_iso(),
            },
        )
        log(
            f"Apple requiere paso adicional -> State={next_state} | Error={err_msg or 'ninguno'} | "
            f"Prompt={option.get('Help', '')}",
            "WARN" if err_msg else "INFO",
        )
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 3 if err_msg else 0

    if err_msg or proc.returncode != 0:
        log(f"Autenticación fallida: {err_msg or proc.stderr.strip()}", "ERROR")
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 1

    if AUTH_STATE_FILE.exists():
        AUTH_STATE_FILE.unlink()

    auth_after = inspect_auth(remote_name)
    if not auth_after["has_trust_token"]:
        log("rclone terminó sin error pero no se encontró trust_token en rclone.conf.", "ERROR")
        return 1

    update_status(
        auth_required=False,
        authenticated_at=now_iso(),
        last_error="",
    )
    log("Autenticación 2FA con Apple iCloud completada exitosamente (trust_token persistido en 0600).")

    if no_bootstrap:
        return 0

    probe_res = cmd_probe(cfg)
    cfg = load_config()
    sync_res = run_bisync_locked(cfg, resync=True)
    if not sync_res.get("ok"):
        log(f"Fallo sincronización inicial tras autenticar: {sync_res}", "ERROR")
        return 1

    svc_res = enable_systemd_services()
    final_report = {
        "authenticated": True,
        "apple_id": auth_after["apple_id"],
        "probe": probe_res,
        "initial_sync": sync_res,
        "systemd": svc_res,
    }
    print(json.dumps(final_report, indent=2, ensure_ascii=False))
    return 0


def cmd_reauth(cfg: Dict[str, Any], password_stdin: bool = False) -> int:
    ensure_dirs()
    remote_name = cfg["remote_name"]
    sec = read_rclone_section(remote_name)
    if not sec:
        log(f"No existe el remoto [{remote_name}] en {RCLONE_CONF}.", "ERROR")
        return 1

    strip_rclone_auth_tokens(remote_name)
    update_status(auth_required=False, last_error="")

    cmd = ["rclone", "config", "update", remote_name, "service=drive"]
    if password_stdin:
        pw = sys.stdin.read().strip()
        if not pw:
            log("No se recibió contraseña por stdin.", "ERROR")
            return 2
        cmd.extend([f"password={pw}", "--obscure"])
    cmd.append("--non-interactive")

    log(f"Reiniciando negociación SRP + 2FA con Apple para {sec.get('apple_id')} ...")
    proc = run_cmd(cmd, timeout=90)
    if RCLONE_CONF.exists():
        os.chmod(RCLONE_CONF, 0o600)

    payload = extract_json_object(proc.stdout) or extract_json_object(proc.stderr)
    if payload is None:
        log(f"Error reiniciando 2FA (rc={proc.returncode}): {(proc.stderr or proc.stdout).strip()}", "ERROR")
        return 1

    next_state = str(payload.get("State") or "")
    if next_state:
        save_json(
            AUTH_STATE_FILE,
            {
                "state": next_state,
                "option": payload.get("Option") or {},
                "error": payload.get("Error") or "",
                "updated_at": now_iso(),
            },
        )
        log(f"Nueva solicitud 2FA disparada -> State={next_state}. Introduce el código con: obsidian-icloud-sync auth <CODIGO>")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if proc.returncode == 0 else 1


def cmd_watch(cfg: Dict[str, Any]) -> int:
    ensure_dirs()
    vault_path = Path(cfg["local_vault"])
    debounce = max(2, int(cfg.get("debounce_seconds", 5)))
    inotify_bin = shutil.which("inotifywait")
    if not inotify_bin:
        log("inotifywait no encontrado en PATH.", "ERROR")
        return 1

    stop_requested = False

    def handle_sig(signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, handle_sig)
    signal.signal(signal.SIGINT, handle_sig)

    log(f"Iniciando vigilancia reactiva inotify sobre {vault_path} (debounce={debounce}s) ...")
    proc = subprocess.Popen(
        [
            inotify_bin,
            "-m",
            "-r",
            "-q",
            "-e",
            "close_write,moved_to,moved_from,create,delete",
            "--format",
            "%w%f",
            str(vault_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )

    dirty_since: Optional[float] = None
    last_event_at: float = 0.0
    pending_paths: List[str] = []

    try:
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        while not stop_requested:
            timeout = 1.0 if dirty_since is not None else 5.0
            rlist, _, _ = select.select([fd], [], [], timeout)
            if rlist:
                line = proc.stdout.readline()
                if not line:
                    if proc.poll() is not None:
                        break
                    continue
                changed = line.strip()
                if not changed or IGNORED_WATCH_REGEX.search(changed):
                    continue
                now = time.monotonic()
                if dirty_since is None:
                    dirty_since = now
                last_event_at = now
                if len(pending_paths) < 20:
                    pending_paths.append(changed)

            if dirty_since is not None and (time.monotonic() - last_event_at) >= debounce:
                sample = pending_paths[:3]
                dirty_since = None
                pending_paths.clear()
                current_cfg = load_config()
                auth = inspect_auth(current_cfg["remote_name"])
                if auth["state"] == "authenticated":
                    log(f"Cambio local detectado ({sample}); disparando bisync ...")
                    run_bisync_locked(current_cfg, resync=False, debounce=False)
                    # Drain any inotify events generated by bisync itself during pull
                    drain_deadline = time.monotonic() + 1.5
                    while time.monotonic() < drain_deadline:
                        rl, _, _ = select.select([fd], [], [], 0.2)
                        if not rl:
                            break
                        if not proc.stdout.readline():
                            break
                else:
                    log(f"Cambio local detectado pero sesión iCloud está en estado '{auth['state']}'; omitiendo.", "WARN")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        log("Vigilancia reactiva detenida limpiamente.")
    return 0


def systemd_unit_state(unit: str) -> str:
    p = run_cmd(["systemctl", "--user", "is-active", unit], timeout=10)
    en = run_cmd(["systemctl", "--user", "is-enabled", unit], timeout=10)
    return f"active={p.stdout.strip() or 'inactive'}, enabled={en.stdout.strip() or 'disabled'}"


def cmd_status(cfg: Dict[str, Any], as_json: bool = False) -> int:
    remote_name = cfg["remote_name"]
    auth = inspect_auth(remote_name)
    vstats = vault_stats(Path(cfg["local_vault"]))
    st = load_status()
    rclone_ver = run_cmd(["rclone", "version"], timeout=10).stdout.splitlines()
    report = {
        "timestamp": now_iso(),
        "rclone_version": rclone_ver[0] if rclone_ver else "unknown",
        "rclone_conf": str(RCLONE_CONF),
        "rclone_conf_mode": oct(RCLONE_CONF.stat().st_mode & 0o777) if RCLONE_CONF.exists() else None,
        "auth": auth,
        "pending_auth_prompt": load_json(AUTH_STATE_FILE, {}) if AUTH_STATE_FILE.exists() else None,
        "config": cfg,
        "local_vault": vstats,
        "bisync_initialized": bisync_is_initialized(),
        "last_status": st,
        "systemd": {
            "obsidian-icloud-sync.timer": systemd_unit_state("obsidian-icloud-sync.timer"),
            "obsidian-icloud-sync.service": systemd_unit_state("obsidian-icloud-sync.service"),
            "obsidian-icloud-watch.service": systemd_unit_state("obsidian-icloud-watch.service"),
            "obsidian-knowledge-graph.service": systemd_unit_state("obsidian-knowledge-graph.service"),
        },
    }
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def cmd_set_remote(cfg: Dict[str, Any], subpath: str) -> int:
    clean = subpath.strip().strip("/")
    if not clean:
        log("Ruta remota vacía.", "ERROR")
        return 2
    cfg["remote_path"] = clean
    cfg["remote_path_verified"] = False
    cfg["container_mode"] = "manual_override"
    save_config(cfg)
    # Clear old bisync listings so next sync does a safe resync against new target
    for f in BISYNC_WORKDIR.glob("*"):
        if f.is_file():
            f.unlink()
    log(f"Ruta remota actualizada a {cfg['remote_name']}:{clean}. Ejecuta 'obsidian-icloud-sync bootstrap' para inicializar.")
    return 0


def main() -> int:
    ensure_dirs()
    parser = argparse.ArgumentParser(
        prog="obsidian-icloud-sync",
        description="Sincronización bidireccional soberana de Obsidian Vault con Apple iCloud Drive.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Mostrar diagnóstico completo de conexión y sincronización")
    p_status.add_argument("--json", action="store_true", help="Salida JSON")

    p_auth = sub.add_parser("auth", help="Completar código 2FA de 6 dígitos (o 'sms') y activar sincronización")
    p_auth.add_argument("code", help="Código 2FA de 6 dígitos enviado por Apple, o 'sms'")
    p_auth.add_argument("--no-bootstrap", action="store_true", help="Solo autenticar sin ejecutar bootstrap inicial")

    p_reauth = sub.add_parser("reauth", help="Reiniciar sesión SRP y solicitar nuevo código 2FA de Apple")
    p_reauth.add_argument("--password-stdin", action="store_true", help="Leer nueva contraseña por stdin")

    sub.add_parser("probe", help="Detectar contenedor Obsidian vs raíz estándar de iCloud Drive")

    p_boot = sub.add_parser("bootstrap", help="Ejecutar respaldo preventivo + sincronización inicial (bisync --resync)")
    p_boot.add_argument("--dry-run", action="store_true", help="Simular sin transferir")

    p_sync = sub.add_parser("sync", help="Ejecutar sincronización bidireccional incremental")
    p_sync.add_argument("--debounce", action="store_true", help="Esperar ventana de estabilización antes de sincronizar")
    p_sync.add_argument("--dry-run", action="store_true", help="Simular sin transferir")

    sub.add_parser("watch", help="Vigilancia reactiva en tiempo real (inotify) para cambios locales")
    sub.add_parser("backup", help="Crear respaldo local .tar.gz de la bóveda")

    p_set = sub.add_parser("set-remote", help="Definir manualmente subruta destino en iCloud Drive")
    p_set.add_argument("subpath", help="Subruta dentro de iCloud Drive (ej. 'Obsidian/Obsidian Vault')")

    args = parser.parse_args()
    cfg = load_config()

    if args.command == "status":
        return cmd_status(cfg, as_json=args.json)
    if args.command == "auth":
        return cmd_auth(cfg, args.code, no_bootstrap=args.no_bootstrap)
    if args.command == "reauth":
        return cmd_reauth(cfg, password_stdin=args.password_stdin)
    if args.command == "probe":
        res = cmd_probe(cfg)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if args.command == "bootstrap":
        res = run_bisync_locked(cfg, resync=True, dry_run=args.dry_run)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.command == "sync":
        res = run_bisync_locked(cfg, resync=False, dry_run=args.dry_run, debounce=args.debounce)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") or res.get("skipped") else 1
    if args.command == "watch":
        return cmd_watch(cfg)
    if args.command == "backup":
        archive = create_backup(Path(cfg["local_vault"]))
        print(str(archive))
        return 0
    if args.command == "set-remote":
        return cmd_set_remote(cfg, args.subpath)
    return 1


if __name__ == "__main__":
    sys.exit(main())
