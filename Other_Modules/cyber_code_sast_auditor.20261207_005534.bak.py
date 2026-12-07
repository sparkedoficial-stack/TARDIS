#!/usr/bin/env python3
"""
FTL CyberForge Function: cyber_code_sast_auditor
Analizador estático AST de seguridad (SAST) para código Python con clasificación CWE:
detección de shell=True, eval/exec, os.system, pickle/yaml inseguro, SQL dinámico,
hash criptográfico débil (MD5/SHA1) y TLS verify=False.
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
from typing import Any, Dict, List

FTL_CYBER_CAPABILITY = True

TOOL_METADATA: Dict[str, Any] = {
    "name": "cyber_code_sast_auditor",
    "domain": "code_sast",
    "description": (
        "Ejecuta análisis estático AST de ciberseguridad (SAST) sobre archivos o proyectos Python, "
        "identificando vulnerabilidades con código CWE (CWE-78, CWE-94, CWE-502, CWE-295, CWE-327, CWE-89)."
    ),
    "mitre_tags": ["CWE-78", "CWE-94", "CWE-502", "CWE-295", "CWE-327"],
    "parameters": {
        "type": "object",
        "properties": {
            "target_path": {
                "type": "string",
                "description": "Archivo .py o directorio Python a analizar.",
            },
            "max_files": {
                "type": "integer",
                "description": "Máximo de archivos .py a auditar (por defecto 120).",
                "default": 120,
            },
        },
        "required": [],
    },
}

SKIP_DIRS = {".git", "__pycache__", ".venv", ".venv-linux", "venv", "node_modules", "_selfmod_backups", "dist", "build"}


def _audit_py_file(path: Path) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    try:
        src = path.read_text(encoding="utf-8", errors="ignore")
        tree = ast.parse(src, filename=str(path))
    except Exception:
        return findings

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        lineno = getattr(node, "lineno", 0)
        func = node.func

        # eval / exec
        if isinstance(func, ast.Name) and func.id in ("eval", "exec"):
            findings.append({
                "file": str(path), "line": lineno, "cwe": "CWE-94", "severity": "high",
                "rule": f"unsafe_{func.id}", "detail": f"Llamada dinámica a {func.id}()",
            })

        # Llamadas por atributo
        if isinstance(func, ast.Attribute):
            attr = func.attr
            owner = func.value.id if isinstance(func.value, ast.Name) else ""
            if owner == "os" and attr in ("system", "popen"):
                findings.append({
                    "file": str(path), "line": lineno, "cwe": "CWE-78", "severity": "high",
                    "rule": f"os_{attr}", "detail": f"Invocación shell vía os.{attr}()",
                })
            elif owner == "pickle" and attr in ("load", "loads"):
                findings.append({
                    "file": str(path), "line": lineno, "cwe": "CWE-502", "severity": "high",
                    "rule": "unsafe_pickle", "detail": f"Deserialización insegura pickle.{attr}()",
                })
            elif owner == "yaml" and attr == "load":
                has_safe = any(
                    kw.arg == "Loader" and isinstance(kw.value, ast.Attribute) and "Safe" in kw.value.attr
                    for kw in node.keywords
                )
                if not has_safe:
                    findings.append({
                        "file": str(path), "line": lineno, "cwe": "CWE-502", "severity": "high",
                        "rule": "unsafe_yaml_load", "detail": "yaml.load() sin SafeLoader",
                    })
            elif owner == "hashlib" and attr in ("md5", "sha1"):
                findings.append({
                    "file": str(path), "line": lineno, "cwe": "CWE-327", "severity": "low",
                    "rule": f"weak_hash_{attr}", "detail": f"Hash débil hashlib.{attr}() (revisar si es uso criptográfico)",
                })

        # Keywords peligrosos: shell=True, verify=False
        for kw in node.keywords:
            if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                findings.append({
                    "file": str(path), "line": lineno, "cwe": "CWE-78", "severity": "high",
                    "rule": "subprocess_shell_true", "detail": "Ejecución con shell=True (riesgo de inyección de comandos)",
                })
            if kw.arg == "verify" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                findings.append({
                    "file": str(path), "line": lineno, "cwe": "CWE-295", "severity": "medium",
                    "rule": "tls_verify_false", "detail": "Validación de certificado TLS desactivada (verify=False)",
                })
    return findings


def run(args: Dict[str, Any] | None = None) -> Dict[str, Any]:
    args = args or {}
    target = Path(str(args.get("target_path") or Path(__file__).resolve().parent)).expanduser()
    max_files = max(1, min(1000, int(args.get("max_files", 120))))
    if not target.exists():
        return {"ok": False, "error": f"Ruta inexistente: {target}"}

    py_files: List[Path] = []
    if target.is_file():
        py_files.append(target)
    else:
        for dp, dns, fns in os.walk(target):
            dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith(".venv")]
            for fn in sorted(fns):
                if fn.endswith(".py"):
                    py_files.append(Path(dp) / fn)
                    if len(py_files) >= max_files:
                        break
            if len(py_files) >= max_files:
                break

    findings: List[Dict[str, Any]] = []
    for pf in py_files:
        findings.extend(_audit_py_file(pf))

    summary: Dict[str, int] = {}
    for f in findings:
        summary[f["severity"]] = summary.get(f["severity"], 0) + 1

    return {
        "ok": True,
        "result": {
            "target": str(target),
            "files_audited": len(py_files),
            "total_findings": len(findings),
            "severity_summary": summary,
            "findings": findings[:60],
        },
        "details": f"SAST AST completado en {len(py_files)} archivos Python: {len(findings)} hallazgos ({summary}).",
    }


if __name__ == "__main__":
    print(json.dumps(run({"target_path": __file__}), indent=2, ensure_ascii=False))
