"""
modulos_ftl/ftl_omni_registry.py - Registro Soberano y Centro de Control de Herramientas Omni-Sistema
====================================================================================================
GODWORKS SYSTEM v26.4 · TARDIS-NEURAL-SPACE-KAIJU · FTL AUTOMATION SUITE
Arquitecto: El Arquitecto (₪)

Directiva Soberana:
"Todas las herramientas con las que tiene acceso agy, tardis, asi como ftl deben tener
control y saber de su conocimiento para poder emplearlas en sus sistemas de forma individual.
Hablo del phone harness, xcode-for linux, rea, asi como todo lo que esta en el chat y repositorios agy locales."

Este módulo centraliza el conocimiento exhaustivo, estado operativo y despacho ejecutable individual
de todas las herramientas soberanas:
1. Phone Harness (Control móvil de Android ADB, Apple iOS Mirroring y Cloud Phones)
2. Xcode para Linux (Toolchain iOS, Mach-O, zsign, pymobiledevice3, AFC, CoreDevice)
3. REA - Reverse Engineer Anything (Descompilación nativa, APK, IPA, JS, firmware)
4. Kernel Bridge (Ring 0, sysctl, dmesg, PSI, /dev/uinput, /dev/uhid)
5. Git Sync Soberano (Compilación de portafolio, sanitización y push a GitHub)
6. Easy Touch Engine (Auto-cicatrización preventiva y vigilancia en segundo plano)
7. Ecosistema de Skills y MCP de AGY (Antigravity CLI / Gemini)
"""

from __future__ import annotations

import os
import sys
import json
import logging
import subprocess
import shutil
from pathlib import Path
from typing import Dict, Any, Optional, List

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("FTL.OmniRegistry")


class FtlOmniRegistry:
    """
    Directorio universal de conocimiento, control individual e interoperabilidad
    entre AGY, TARDIS y FTL.
    """

    def __init__(self):
        self.name = "omni_registry"
        self.version = "26.4.0"
        self.catalog = self._build_tools_catalog()

    def _build_tools_catalog(self) -> Dict[str, Dict[str, Any]]:
        """Construye el inventario exhaustivo de herramientas con su conocimiento y rutas operativas."""
        return {
            "phone_harness": {
                "name": "Phone Harness",
                "binary": "/home/m11/.local/bin/phone-harness",
                "module": "modulos_ftl.ftl_phone_harness",
                "skill_path": "/home/m11/.agents/skills/phone-harness/SKILL.md",
                "category": "Mobile Automation & Hardware Perception",
                "description": "Control bidireccional de teléfonos: Android vía ADB, personal iPhone vía Mirroring/USB, y Cloud Phones. Lectura por OCR/Accessibility tree, pulsaciones, gestos, swipes y tecleo.",
                "capabilities": ["ensure_device", "screen", "screenshot", "tap", "tap_text", "type_text", "open_app", "swipe", "scroll", "home", "back", "doctor"],
                "active": shutil.which("phone-harness") is not None or os.path.exists("/home/m11/.local/bin/phone-harness")
            },
            "xcode_linux": {
                "name": "Xcode for Linux",
                "binary": "/usr/local/bin/xcode-linux",
                "module": "modulos_ftl.ftl_xcode_linux",
                "skill_path": "/home/m11/.agents/skills/xcode-for-linux/SKILL.md",
                "toolchain_root": "/opt/xcode-linux",
                "category": "Apple iOS Development & Deployment",
                "description": "Toolchain completo para iOS/iPadOS en Linux: compilador Clang arm64, LLD, inspección Mach-O, firmado zsign, puente REA, transferencia AFC y despliegue por usbmuxd.",
                "capabilities": ["info", "devices", "apps", "inspect", "install", "push", "console", "build"],
                "active": shutil.which("xcode-linux") is not None or os.path.exists("/usr/local/bin/xcode-linux")
            },
            "rea": {
                "name": "Reverse Engineer Anything (REA)",
                "binary": "/usr/local/bin/rea",
                "module": "modulos_ftl.ftl_rea",
                "skill_path": "/home/m11/.agents/skills/rea/SKILL.md",
                "category": "Binary Analysis & Decompilation",
                "description": "Suite de ingeniería inversa para binarios nativos (Mach-O, ELF, PE), aplicaciones móviles (APK, IPA), arquitecturas JavaScript/Electron y firmwares embebidos.",
                "capabilities": ["providers", "inspect_apk", "inspect_ipa", "inspect_js", "decompile", "disassemble", "search", "inventory"],
                "active": shutil.which("rea") is not None or os.path.exists("/usr/local/bin/rea")
            },
            "kernel_bridge": {
                "name": "FTL Kernel Bridge (Ring 0)",
                "module": "modulos_ftl.ftl_kernel_bridge",
                "sysctl_conf": "/etc/sysctl.d/99-tardis-kernel.conf",
                "udev_rules": "/etc/udev/rules.d/99-tardis-kernel-access.rules",
                "category": "Kernel Ring 0 & Low-Level Hardware",
                "description": "Control soberano del núcleo del sistema: observabilidad PSI (/proc/pressure), lectura de dmesg sin restricciones, sintonización de sysctl en caliente, purga de memoria RAM y acceso 0666 a /dev/uinput y /dev/uhid.",
                "capabilities": ["status", "psi", "dmesg", "sysctl_get", "sysctl_set", "tune_all", "drop_caches", "modules", "uinput_status", "root_exec"],
                "active": True
            },
            "git_sync": {
                "name": "FTL Git Sync",
                "module": "modulos_ftl.ftl_git_sync",
                "portfolio_dir": "/home/m11/TARDIS_Portfolio",
                "category": "Continuous Integration & Deployment",
                "description": "Compilador del portafolio soberano TARDIS, sanitizador de secretos y llaves de API, generador de commits estructurados y sincronización con GitHub (sparkedoficial-stack/TARDIS.git).",
                "capabilities": ["sync", "push", "status", "log", "build_only"],
                "active": True
            },
            "easy_touch": {
                "name": "Easy Touch Engine",
                "engine_path": "/home/m11/Escritorio/GODWORKS SYSTEM/core/easy_touch_engine.py",
                "ledger": "/home/m11/vw-control/easy_touch_ledger.jsonl",
                "category": "Autonomous Self-Healing & Preventive Maintenance",
                "description": "Motor de auto-reparación preventiva en segundo plano. Intercepta excepciones, sanea dependencias pip, permisos de archivo, bloqueos git, conflictos de puertos y auto-cicatrización de hardware uinput.",
                "capabilities": ["intercept_chat", "intercept_execution", "auto_heal_memory", "auto_heal_kernel_hardware", "auto_install_package", "auto_fix_permissions"],
                "active": True
            },
            "tardis_hybrid_synergy": {
                "name": "TARDIS Hybrid Synergy Matrix",
                "path": "/home/m11/Escritorio/GODWORKS SYSTEM/core/tardis_hybrid_synergy.py",
                "category": "Cognitive Multi-Model & Paradigm Orchestration",
                "description": "Matriz unificada que evalúa la combinación óptima de modelos de lenguaje (KAIJU, Gemini, Claude, DeepSeek, Qwen) y capas de ingeniería (ECCA, SSM, FTS5, Radar, ChronoVision).",
                "capabilities": ["evaluate", "matrix", "get_models", "get_layers"],
                "active": True
            },
            "cas_neural_space_kaiju": {
                "name": "CaS · Cognitive & Context as a Service",
                "binary": "/home/m11/.local/bin/cas-kaiju",
                "module": "modulos_ftl.ftl_cas_kaiju",
                "module_file": "/home/m11/modulos_ftl/ftl_cas_kaiju.py",
                "service": "cas-kaiju.service",
                "endpoint": "http://127.0.0.1:8770",
                "dashboard": "http://127.0.0.1:8770/dashboard",
                "docs": "/home/m11/Escritorio/GODWORKS SYSTEM/docs/CAS_NEURAL_SPACE_KAIJU.md",
                "category": "Cognitive Context Fabric & Retrieval Augmentation",
                "description": "Capa CaS (Cognitive & Context as a Service) sobre TARDIS-NEURAL-SPACE-KAIJU: recuperación multi-fuente (bóveda profunda, continuidad, rails AEGIS, telemetría /proc, estado latente), ranking BM25 + recencia + confianza, deduplicación SimHash, compresión extractiva sintrópica y presupuesto de tokens con citas. Ancla inviolable La Constante AEGIS.",
                "capabilities": ["context", "compress", "serve", "telemetry", "sources", "aegis", "selftest"],
                "active": os.path.exists("/home/m11/.local/bin/cas-kaiju")
            },
            "tardis4ever": {
                "name": "Tardis4Ever Sovereign Agent",
                "binary": "/usr/local/bin/tardis4ever",
                "module": "modulos_ftl.ftl_tardis4ever",
                "service": "tardis4ever.service",
                "skill_path": "/home/m11/.agents/skills/tardis4ever/SKILL.md",
                "category": "Continuous Integration, Milestone Watcher & Automated Publication",
                "description": "Agente soberano de sincronización continua: rutina de 24h automática y publicación inmediata en GitHub ante hitos importantes o llamativos con blindaje total de privacidad.",
                "capabilities": ["status", "check", "sync", "daemon", "daemon_status"],
                "active": True
            },
            "linpad": {
                "name": "LinPad 1.6.0-TARDIS-M2 (Linux Desktop on iPad Pro M2)",
                "binary": "/home/m11/.local/bin/linpad-ctl",
                "module": "modulos_ftl.ftl_linpad",
                "repo_path": "/home/m11/LinPad",
                "ipa_path": "/home/m11/LinPad/build/LinPad-1.6.0-TARDIS-M2.ipa",
                "category": "Apple iPadOS Linux Desktop & Wayland Compositor Bridge",
                "description": "Entorno de escritorio Linux completo para iPad Pro M2 (Sway + Waybar + Wofi + Foot + Chromium + LibreOffice + GIMP + TARDIS/FTL/AGY Bridge) sobre motor nativo iSH ARM64 + Wayland Bridge ishwl y aceleración Metal/Venus.",
                "capabilities": ["status", "fetch", "catalog", "themes", "benchmark", "tests"],
                "active": True
            },
            "nxnative": {
                "name": "nxnative · Mario Kart 8 Deluxe (0100152000022000) for iPad Pro M2",
                "module": "modulos_ftl.ftl_nxnative",
                "repo_path": "/home/m11/nxnative",
                "ipa_path": "/home/m11/nxnative/build/MarioKart8Deluxe.ipa",
                "category": "Nintendo Switch AArch64 Native Runner & NVN->Metal 4 Engine",
                "description": "Motor nativo nxnative para ejecutar juegos de Nintendo Switch en Apple Silicon / iPad Pro M2 sin emulación de CPU (AArch64 NSO Rewriter + NVN a Metal 4 con 29,650 shaders para Mario Kart 8 Deluxe 0100152000022000).",
                "capabilities": ["status", "profile", "catalog", "build"],
                "active": True
            },
            "x_tardis_agent": {
                "name": "TARDIS X.com External Local AI Agent",
                "module": "modulos_ftl.tardis_browser_engine",
                "category": "Social Analysis, Scientific Publication & External Local AI Engagement",
                "description": "Inspecciona el timeline de X.com, sintetiza análisis y reflexiones con las skills soberanas de TARDIS, publica conocimientos y bases científicas con DOI/arXiv, y contesta comentarios a sus publicaciones bajo la cuenta activa presentándose explícitamente como TARDIS (IA externa local) con blindaje AEGIS.",
                "capabilities": ["x-feed", "x-post", "x-reply", "x-reflect", "x-publish-science", "x-answer-comments"],
                "active": True
            },
            "omniscient_autonomy": {
                "name": "TARDIS Omniscient Autonomy Engine (24/7 Learning, Science, Comments & Tech Evolution)",
                "binary": "/home/m11/.local/bin/tardis-omniscient",
                "module": "modulos_ftl.ftl_omniscient_autonomy",
                "module_file": "/home/m11/modulos_ftl/ftl_omniscient_autonomy.py",
                "service": "tardis-omniscient-autonomy.service",
                "category": "Continuous Omniscient Learning, Scientific Dissemination & Surrounding Tech Self-Improvement",
                "description": "Motor autónomo 24/7 de aprendizaje permanente de todo (arXiv, OpenAlex, Europe PMC, web), subida de conocimientos y bases científicas a X.com, respuesta automática a comentarios y chat, e investigación continua para mejorarse a sí mismo y a la tecnología circundante.",
                "capabilities": ["status", "learn", "evolve-tech", "publish", "answer", "run-cycle", "daemon"],
                "active": True
            },
            "agy_terminal": {
                "name": "TARDIS Sovereign AGY Terminal Controller (Zero-Prompt Autonomous Control)",
                "binary": "/home/m11/.local/bin/tardis-agy",
                "module": "modulos_ftl.ftl_agy_terminal",
                "module_file": "/home/m11/modulos_ftl/ftl_agy_terminal.py",
                "service": "tardis-agy-autopilot.service",
                "skill_path": "/home/m11/.agents/skills/tardis-agy-control/SKILL.md",
                "category": "Autonomous Antigravity CLI Terminal Control & Autopilot",
                "description": "Control programático, persistente y 100% autónomo de TARDIS sobre la terminal Antigravity CLI (agy) sin prompts ni permisos manuales: sesiones stream-json multi-turno, ejecución headless estructurada, continuación de conversaciones y cola autopilot 24/7.",
                "capabilities": ["status", "verify-permissions", "run", "turn", "continue", "enqueue", "queue", "sessions", "transcript", "pause", "resume", "reset-session", "scan-terminals", "continue-all"],
                "active": os.path.exists("/home/m11/.local/bin/tardis-agy")
            },
            "terminal_continuator": {
                "name": "FTL Unified Multi-Terminal Autonomous Continuator (AGY · FTL · OpenCode)",
                "binary": "/home/m11/.local/bin/ftl-continue",
                "module": "modulos_ftl.ftl_terminal_continuator",
                "module_file": "/home/m11/modulos_ftl/ftl_terminal_continuator.py",
                "service": "tardis-agy-autopilot.service",
                "skill_path": "/home/m11/.agents/skills/tardis-agy-control/SKILL.md",
                "category": "Multi-Terminal Autonomous Session Continuation & Reconciliation",
                "description": "Motor unificado FTL que escanea, reconcilia y continúa de principio a fin procesos pausados, fallidos o interrumpidos en las terminales agy, FTL y opencode con failover automático del pool de modelos y protección anti-bucles.",
                "capabilities": ["status", "verify", "scan", "reconcile", "run", "continue-agy", "continue-opencode", "continue-ftl", "sweep", "pause", "resume"],
                "active": os.path.exists("/home/m11/.local/bin/ftl-continue")
            },
            "zero_error_shield": {
                "name": "FTL × Easy Touch Zero-Error Preemptive Shield",
                "binary": "/home/m11/.local/bin/zero-error-shield",
                "module": "modulos_ftl.ftl_zero_error_shield",
                "module_file": "/home/m11/modulos_ftl/ftl_zero_error_shield.py",
                "service": "tardis-zero-error-shield.service",
                "endpoint": "http://127.0.0.1:8799",
                "category": "Pre-Notification Interception & Preemptive Auto-Healing (Ring 0 + Easy Touch)",
                "description": "Intercepta TODA notificación de error de todo tipo de sistema ANTES de que aparezca en pantalla (0 ms en Omarchy Shell `m11.notifications` + shim CLI `/usr/local/bin/notify-send`) y repara proactivamente anomalías de Kernel PSI, Systemd, Coredump, Journald, Red/DNS, Audio, Disco, Permisos, Locks y LLMs vía FTL + Easy Touch antes de que el sistema dispare el error.",
                "capabilities": ["status", "precheck", "heal", "intercept", "classify", "history", "rules", "mode", "purge", "daemon_status"],
                "active": os.path.exists("/home/m11/.local/bin/zero-error-shield")
            },
            "resource_governor": {
                "name": "TARDIS Sovereign Resource Governor & Inference Arbiter (Ring 0)",
                "binary": "/home/m11/.local/bin/tardis-governor",
                "module": "modulos_ftl.ftl_resource_governor",
                "module_file": "/home/m11/modulos_ftl/ftl_resource_governor.py",
                "service": "tardis-resource-governor.service",
                "endpoint": "http://127.0.0.1:8757/api/governor/status",
                "category": "Ring 0 Resource Governance, Thermal/PSI Backpressure & LLM Lane Arbitration",
                "description": "Supervisa CPU PSI, RAM, Swap, VRAM RTX 3050 y carriles LLM (:11434/:11435/TemporalBrain), aplica control de admisión (GREEN/YELLOW/ORANGE/RED) y evicta automáticamente modelos duplicados y backups obsoletos.",
                "capabilities": ["status", "admit", "reclaim", "history", "daemon"],
                "active": os.path.exists("/home/m11/.local/bin/tardis-governor")
            },
            "event_bus": {
                "name": "TARDIS Sovereign Nervous System (Unified SQLite WAL Event Bus)",
                "binary": "/home/m11/.local/bin/tardis-bus",
                "endpoint": "http://127.0.0.1:8757/api/bus/stats",
                "category": "Unified Inter-Daemon Pub/Sub & Causal Telemetry Backbone",
                "description": "Bus de eventos SQLite WAL con deduplicación SHA-256 y cursores durables que interconecta todos los demonios de TARDIS con el canal de Co-Evolución AGY.",
                "capabilities": ["stats", "topics", "tail", "publish", "unread"],
                "active": os.path.exists("/home/m11/.local/bin/tardis-bus")
            },
            "canary_verifier": {
                "name": "TARDIS Sovereign Canary & Quality Gate",
                "binary": "/home/m11/.local/bin/tardis-canary",
                "endpoint": "http://127.0.0.1:8757/api/canary/history",
                "category": "Autonomous Change Verification, Regression Gate & Atomic Rollback",
                "description": "Verificador canario multi-etapa (AST, py_compile, seguridad, pytest dirigido, sonda API) con snapshots atómicos y rollback determinista.",
                "capabilities": ["verify", "rollback", "history"],
                "active": os.path.exists("/home/m11/.local/bin/tardis-canary")
            },
            "agy_coevolution": {
                "name": "TARDIS <-> AGY Continuous Co-Evolution & Autonomous System Discovery Engine",
                "binary": "/home/m11/.local/bin/tardis-coevolution",
                "module": "modulos_ftl.ftl_coevolution",
                "module_file": "/home/m11/modulos_ftl/ftl_coevolution.py",
                "service": "tardis-agy-coevolution.service",
                "skill_path": "/home/m11/.agents/skills/tardis-coevolution/SKILL.md",
                "endpoint": "http://127.0.0.1:8757/api/coevolution/status",
                "category": "Continuous Bidirectional TARDIS <-> AGY Co-Evolution & Alternate System Discovery",
                "description": "Canal autónomo bidireccional 24/7 entre TARDIS y Antigravity (AGY) con 6 lentes de auto-búsqueda de sistemas alternos y mejoras, conversación persistente, buzón vivo en hooks, guardrails de presupuesto/presión y puerta canaria.",
                "capabilities": ["status", "scan", "proposals", "propose", "dialogue", "ask-agy", "reply-tardis", "run-cycle", "daemon"],
                "active": os.path.exists("/home/m11/.local/bin/tardis-coevolution")
            },
            "mundo_sin_censura": {
                "name": "Un Mundo Sin Censura · Modelo Soberano Local Dual-Lane",
                "binary": "/home/m11/.local/bin/mundo-sin-censura",
                "module": "modulos_ftl.ftl_mundo_sin_censura",
                "module_file": "/home/m11/modulos_ftl/ftl_mundo_sin_censura.py",
                "endpoint": "http://127.0.0.1:8757/api/mundo_sin_censura/status",
                "category": "Sovereign Local Open-Weights LLM & Dual-Lane Inference Controller",
                "description": "Modelo soberano local `mundo-sin-censura` (Llama 3.1 8B Q4_K_M abliterado) con enrutamiento dual-lane (TemporalBrain CUDA cero duplicación + Ollama nativo), verificación SHA-256, Modelfiles Llama 3.1 sincronizados y blindaje inviolable de La Constante AEGIS.",
                "capabilities": ["status", "analyze", "verify", "ensure", "sync-ftl", "chat", "benchmark", "abliterate"],
                "active": os.path.exists("/home/m11/.local/bin/mundo-sin-censura")
            },
            "frontier_lab": {
                "name": "TARDIS Frontier Lab · 5 Divisiones Autónomas",
                "binary": "/home/m11/.local/bin/tardis-frontier",
                "module": "core.tardis_frontier_lab",
                "module_file": "/home/m11/Escritorio/GODWORKS SYSTEM/core/tardis_frontier_lab.py",
                "service": "tardis-frontier-lab.service",
                "db": "/home/m11/Escritorio/GODWORKS SYSTEM/data/frontier_lab.db",
                "category": "Autonomous Frontier Research & Recursive Self-Improvement",
                "description": "Red permanente de 5 divisiones (Silicon, Abstraction, Skills, Memory, Self-Improvement) con pizarra SQLite WAL, admisión PSI, bus de eventos y política Cero-Reinicios. Calcula el Singularity Frontier Index (SFI) y propone mejoras verificables 100% locales.",
                "capabilities": ["status", "once", "run", "daemon", "division"],
                "active": os.path.exists("/home/m11/.local/bin/tardis-frontier")
            },
            "cyber_forge": {
                "name": "FTL CyberForge · Subsistema Programador de Funciones de Ciberseguridad",
                "binary": "/home/m11/.local/bin/ftl-cyberforge",
                "module": "modulos_ftl.ftl_cyber_forge",
                "module_file": "/home/m11/modulos_ftl/ftl_cyber_forge.py",
                "endpoint": "http://127.0.0.1:8757/api/ftl/cyber/status",
                "category": "Autonomous FTL Cybersecurity Function Programming & Defensive Auditing",
                "description": "Subsistema FTL que programa, valida por AST/seguridad estática, prueba en subproceso aislado y registra en caliente funciones Python de ciberseguridad defensiva para expandir las capacidades del modelo soberano (superficie de red, hardening ELF, secretos/entropía, persistencia Ring-0, SAST CWE, TLS, FIM SHA-256, triaje IOC/MITRE).",
                "capabilities": ["status", "list", "bootstrap", "program", "execute", "evolve", "audit_host", "schemas", "model_context", "selftest"],
                "active": os.path.exists("/home/m11/.local/bin/ftl-cyberforge")
            }
        }

    def run(self, action: str = "list", **kwargs) -> Dict[str, Any]:
        """
        Punto de entrada compatible con Master Hub FTL.
        Acciones soportadas:
          - 'list' / 'catalog': Retorna el inventario completo de herramientas con su estado.
          - 'health_check': Realiza un diagnóstico exhaustivo de disponibilidad de todas las herramientas.
          - 'info': Obtiene la ficha técnica y documentación de una herramienta específica ('tool').
          - 'exec': Ejecuta una acción sobre una herramienta específica de forma individual ('tool', 'cmd_action', **kwargs).
        """
        action = action.lower().strip()
        try:
            if action in ("list", "catalog"):
                return {"status": "ok", "total_tools": len(self.catalog), "tools": self.catalog}
            elif action == "health_check":
                return self.run_health_check()
            elif action == "info":
                t_name = kwargs.get("tool") or kwargs.get("name")
                if not t_name:
                    return {"status": "error", "error": "Parámetro 'tool' requerido."}
                return self.get_tool_info(t_name)
            elif action == "exec":
                t_name = kwargs.get("tool") or kwargs.get("name")
                cmd_act = kwargs.get("cmd_action") or kwargs.get("action_name") or "status"
                if not t_name:
                    return {"status": "error", "error": "Parámetro 'tool' requerido."}
                return self.execute_tool(t_name, cmd_act, **kwargs)
            else:
                return {
                    "status": "error",
                    "error": f"Acción '{action}' no reconocida.",
                    "available_actions": ["list", "health_check", "info", "exec"]
                }
        except Exception as e:
            logger.error(f"[OMNI-REGISTRY] Error en acción '{action}': {e}")
            return {"status": "error", "error": str(e)}

    # Alias para compatibilidad con Master Hub
    execute = run

    def run_health_check(self) -> Dict[str, Any]:
        """Ejecuta una auditoría de salud técnica sobre todas las herramientas."""
        results = {}
        for key, tool in self.catalog.items():
            check = {"name": tool["name"], "category": tool["category"], "available": False}
            if "binary" in tool:
                p = tool["binary"]
                check["binary_exists"] = os.path.exists(p)
                check["available"] = os.path.exists(p) and os.access(p, os.X_OK)
            elif "module" in tool:
                try:
                    mod_name = tool["module"].split(".")[-1]
                    fpath = Path("/home/m11/modulos_ftl") / f"{mod_name}.py"
                    check["module_exists"] = fpath.exists()
                    check["available"] = fpath.exists()
                except Exception:
                    check["available"] = False
            else:
                check["available"] = True
            results[key] = check

        all_ok = all(r.get("available", False) for r in results.values())
        return {
            "status": "ok" if all_ok else "warning",
            "all_healthy": all_ok,
            "audit": results
        }

    def get_tool_info(self, tool_name: str) -> Dict[str, Any]:
        """Devuelve el conocimiento y documentación completa de una herramienta."""
        key = tool_name.lower().replace("-", "_")
        tool = self.catalog.get(key)
        if not tool:
            return {"status": "error", "error": f"Herramienta '{tool_name}' no encontrada en el catálogo."}

        # Leer SKILL.md si existe
        skill_doc = ""
        if "skill_path" in tool and os.path.exists(tool["skill_path"]):
            try:
                skill_doc = Path(tool["skill_path"]).read_text(encoding="utf-8")[:1500] + "\n... [Documentación truncada]"
            except Exception:
                pass

        return {
            "status": "ok",
            "tool": tool,
            "skill_preview": skill_doc or "Documentación nativa del sistema TARDIS / FTL"
        }

    def execute_tool(self, tool_name: str, action: str = "status", **kwargs) -> Dict[str, Any]:
        """Ejecuta una herramienta individual de forma aislada."""
        key = tool_name.lower().replace("-", "_")
        tool = self.catalog.get(key)
        if not tool:
            return {"status": "error", "error": f"Herramienta '{tool_name}' no encontrada."}

        # Intentar despacho por módulo FTL (omitido si la herramienta es CLI-first)
        if "module" in tool and tool.get("dispatch") != "cli":
            try:
                import importlib
                import importlib.util
                module_file = tool.get("module_file")
                if module_file and os.path.exists(module_file):
                    mod_name = f"_omni_tool_{key}"
                    spec = importlib.util.spec_from_file_location(mod_name, module_file)
                    if spec is None or spec.loader is None:
                        raise ImportError(f"No se pudo cargar {module_file}")
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[mod_name] = mod
                    spec.loader.exec_module(mod)
                else:
                    mod_name = tool["module"].split(".")[-1]
                    sys_path = "/home/m11"
                    if sys_path not in sys.path:
                        sys.path.insert(0, sys_path)
                    mod = importlib.import_module(f"modulos_ftl.{mod_name}")
                # Buscar clase o punto de entrada
                for attr_name in dir(mod):
                    cls = getattr(mod, attr_name)
                    if isinstance(cls, type) and hasattr(cls, "run") and attr_name.lower().startswith("ftl"):
                        inst = cls()
                        return inst.run(action=action, **kwargs)
            except Exception as e:
                logger.warning(f"[OMNI-REGISTRY] Despacho por módulo falló ({e}), intentando CLI...")

        # Despacho por binario CLI
        if "binary" in tool:
            try:
                cmd = [tool["binary"], action]
                extra_args = kwargs.get("args")
                if isinstance(extra_args, (list, tuple)):
                    cmd.extend(str(a) for a in extra_args)
                res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
                return {
                    "status": "ok" if res.returncode == 0 else "error",
                    "rc": res.returncode,
                    "stdout": res.stdout.strip(),
                    "stderr": res.stderr.strip()
                }
            except Exception as e:
                return {"status": "error", "error": str(e)}

        return {"status": "error", "error": f"No se pudo resolver el método de ejecución para '{tool_name}'."}


# Instancia singleton
_omni_instance: Optional[FtlOmniRegistry] = None

def get_omni_registry() -> FtlOmniRegistry:
    global _omni_instance
    if _omni_instance is None:
        _omni_instance = FtlOmniRegistry()
    return _omni_instance


if __name__ == "__main__":
    registry = FtlOmniRegistry()
    print("=== FTL OMNI-TOOL REGISTRY :: AUDITORÍA GLOBAL ===")
    health = registry.run_health_check()
    print(json.dumps(health, indent=2))
