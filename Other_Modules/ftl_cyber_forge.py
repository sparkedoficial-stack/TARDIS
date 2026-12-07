#!/usr/bin/env python3
"""
modulos_ftl/ftl_cyber_forge.py - Módulo FTL MasterHub para FTL CyberForge
=========================================================================
Conecta el subsistema de programación autónoma de funciones de ciberseguridad
(`core.ftl_cyber_forge`) con FTL MasterHub, FtlOmniRegistry, TardisOmniToolBridge
y el ecosistema de modelos soberanos (TARDIS-NEURAL-SPACE-KAIJU / mundo-sin-censura).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

PROJECT_ROOT = Path("/home/m11/Escritorio/GODWORKS SYSTEM")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


class FtlCyberForgeModule:
    """Módulo ejecutable en FTL MasterHub para programar y despachar funciones de ciberseguridad."""

    def __init__(self) -> None:
        self.name = "ftl_cyber_forge"
        self.version = "1.0.0"

    def _forge(self):
        from core.ftl_cyber_forge import get_ftl_cyber_forge
        return get_ftl_cyber_forge()

    def run(self, action: str = "status", **kwargs: Any) -> Dict[str, Any]:
        act = (action or "status").strip().lower()
        forge = self._forge()

        if act == "status":
            return forge.get_status()
        if act in ("list", "catalog"):
            return {"ok": True, "functions": forge.list_functions()}
        if act == "bootstrap":
            return forge.bootstrap_builtin_suite(overwrite=bool(kwargs.get("overwrite", False)))
        if act in ("program", "synthesize", "create"):
            goal = str(kwargs.get("goal") or kwargs.get("prompt") or "").strip()
            if not goal:
                return {"ok": False, "error": "Se requiere parámetro 'goal' describiendo la función defensiva a programar."}
            return forge.program_cyber_function(
                goal=goal,
                name=kwargs.get("name"),
                domain=str(kwargs.get("domain") or "custom_defense"),
                code_override=kwargs.get("code_override"),
                use_llm=bool(kwargs.get("use_llm", True)),
                overwrite=bool(kwargs.get("overwrite", True)),
                export_ftl_module=bool(kwargs.get("export_ftl_module", False)),
            )
        if act in ("execute", "call", "invoke"):
            fn_name = str(kwargs.get("name") or kwargs.get("function") or "").strip()
            if not fn_name:
                return {"ok": False, "error": "Se requiere parámetro 'name' con el nombre de la función cyber_*."}
            fn_args = kwargs.get("args") or kwargs.get("params") or {}
            if isinstance(fn_args, str):
                fn_args = json.loads(fn_args)
            return forge.execute_cyber_function(fn_name, fn_args)
        if act == "evolve":
            fn_name = str(kwargs.get("name") or "").strip()
            goal = str(kwargs.get("goal") or "").strip()
            if not fn_name or not goal:
                return {"ok": False, "error": "Se requieren 'name' y 'goal' para evolucionar una función."}
            return forge.evolve_cyber_function(fn_name, goal)
        if act in ("audit_host", "audit", "posture"):
            return forge.audit_host_posture()
        if act == "schemas":
            return {"ok": True, "schemas": forge.get_model_tool_schemas()}
        if act in ("model_context", "context"):
            return {"ok": True, "context": forge.get_model_system_context()}
        if act == "selftest":
            return forge.selftest()

        return {
            "ok": False,
            "error": f"Acción desconocida '{act}'. Acciones válidas: status, list, bootstrap, program, execute, evolve, audit_host, schemas, model_context, selftest.",
        }

    execute = run


def run(action: str = "status", **kwargs: Any) -> Dict[str, Any]:
    return FtlCyberForgeModule().run(action=action, **kwargs)


if __name__ == "__main__":
    print(json.dumps(run("status"), indent=2, ensure_ascii=False))
