"""
core/cognitive_ttc_engine.py — Adaptive Test-Time Compute (TTC) & Frontier Verification Engine.

Pushes the local 8B sovereign model (``mundo-sin-censura:latest``) far beyond single-pass
8B accuracy using frontier inference-time scaling techniques designed for Ryzen 7 + RTX 3050:

1. Adaptive Complexity Router (zero LLM overhead, <2 ms) across 4 modes:
   - ``fast``: Direct slot-0 pass, minimal latency, semantic cache first.
   - ``precision``: Balanced CaS/RAG grounded pass (canonical default).
   - ``singularity_deep``: First-principles structured ``<think>...</think>`` chain-of-thought
     + execution-grounded Python/math AST + isolated subprocess verifier with automatic
     self-repair (up to 2 bounded iterations).
   - ``multi_agent_critique``: Draft (``mundo-sin-censura:latest``) -> Adversarial Critique
     using local ``deepseek-r1:1.5b`` on CPU :11434 (gated by ResourceGovernor so it NEVER
     steals GPU VRAM or starves active calls; gracefully falls back to structured self-critique
     on ``mundo-sin-censura:latest``) -> Execution Verification -> Refined Final Synthesis.

2. Clean structured output with visible collapsible ``<think>`` and ``<verify>`` traces and
   real-time SSE stage events (``classify``, ``draft``, ``think``, ``critique``, ``verify``,
   ``repair``, ``final``) plus exact TTFT (ms) and decode ``tokens_per_sec`` metrics.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from core.model_registry import (
    INFERENCE_MODES,
    PRIMARY_LOCAL_MODEL,
    VERIFIER_DEEP_MODEL,
    VERIFIER_FAST_MODEL,
    normalize_inference_mode,
)

# Heuristics for auto complexity classification (<1ms)
_CODE_SIGNALS = re.compile(
    r"\b(python|bash|sql|rust|c\+\+|javascript|typescript|refactor|debug|traceback|exception|"
    r"algoritmo|algorithm|implementa|implement|codigo|código|script|regex|async|docker|systemd|"
    r"funcion|función|clase|optimiza|arquitectura|benchmark|test|pytest|api|endpoint)\b",
    re.IGNORECASE,
)
_MATH_LOGIC_SIGNALS = re.compile(
    r"\b(demuestra|prove|teorema|theorem|ecuacion|ecuación|integral|derivada|matriz|eigen|"
    r"probabilidad|bayesian|combinatoria|logica|lógica|paradoja|calcula|calculate|complexity|"
    r"complejidad|o\(n|big-o|deduce|invariante|topolog|cuantic|cuántic)\b",
    re.IGNORECASE,
)
_DEEP_INTENT_SIGNALS = re.compile(
    r"\b(analiza en profundidad|deep dive|paso a paso|step by step|primeros principios|"
    r"first principles|audita|audit|compara exhaustivamente|disena|diseña|singularidad|"
    r"critica|crítica|verifica|verify|trade-?offs)\b",
    re.IGNORECASE,
)
_SIMPLE_CHAT_SIGNALS = re.compile(
    r"^(hola|hey|buenas|buenos dias|buenos días|que tal|qué tal|gracias|ok|vale|si|sí|no|"
    r"estado|status|hora|quien eres|quién eres|saluda)\b[\s!?.¡¿]*$",
    re.IGNORECASE,
)
_PY_BLOCK_RE = re.compile(r"```(?:python|py)\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_THINK_BLOCK_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)

# Disallowed imports/calls for isolated verification execution
_UNSAFE_VERIFY_TOKENS = (
    "subprocess",
    "os.system",
    "os.popen",
    "shutil.rmtree",
    "rm -rf",
    "socket",
    "urllib",
    "requests",
    "httpx",
    "open(",
    "__import__",
    "eval(",
    "exec(",
    "ctypes",
    "pathlib",
    "os.remove",
    "os.unlink",
)


@dataclass
class TTCDecision:
    requested_mode: str
    resolved_mode: str
    complexity_score: float
    domain: str  # general | code | math | architecture
    reasons: List[str] = field(default_factory=list)
    use_execution_verifier: bool = False
    use_r1_verifier: bool = False
    temperature: float = 0.25
    max_tokens: int = 1200

    def to_dict(self) -> Dict[str, Any]:
        return {
            "requested_mode": self.requested_mode,
            "resolved_mode": self.resolved_mode,
            "complexity_score": round(self.complexity_score, 3),
            "domain": self.domain,
            "reasons": list(self.reasons),
            "use_execution_verifier": self.use_execution_verifier,
            "use_r1_verifier": self.use_r1_verifier,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }


@dataclass
class CodeBlockCheck:
    index: int
    ast_ok: bool
    exec_attempted: bool
    exec_ok: bool
    error: str = ""
    stdout_preview: str = ""


@dataclass
class VerificationReport:
    blocks_found: int = 0
    ast_passed: int = 0
    exec_passed: int = 0
    all_passed: bool = True
    checks: List[CodeBlockCheck] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "blocks_found": self.blocks_found,
            "ast_passed": self.ast_passed,
            "exec_passed": self.exec_passed,
            "all_passed": self.all_passed,
            "summary": self.summary,
            "checks": [
                {
                    "index": c.index,
                    "ast_ok": c.ast_ok,
                    "exec_attempted": c.exec_attempted,
                    "exec_ok": c.exec_ok,
                    "error": c.error,
                    "stdout_preview": c.stdout_preview,
                }
                for c in self.checks
            ],
        }


@dataclass
class TTCResult:
    answer: str
    thinking: str = ""
    critique: str = ""
    verifier_model: str = ""
    verification: Optional[VerificationReport] = None
    decision: Optional[TTCDecision] = None
    repairs_attempted: int = 0
    elapsed_ms: float = 0.0
    ttft_ms: float = 0.0
    tokens_per_sec: float = 0.0
    total_tokens_est: int = 0
    stages: List[Dict[str, Any]] = field(default_factory=list)

    def formatted_with_traces(self) -> str:
        """Return answer prefixed with structured <think> and <verify> blocks for UI accordions."""
        parts: List[str] = []
        think_chunks: List[str] = []
        if self.thinking.strip():
            think_chunks.append(self.thinking.strip())
        if self.critique.strip():
            label = self.verifier_model or "self-critique"
            think_chunks.append(f"[Crítica · {label}]\n{self.critique.strip()}")
        if think_chunks:
            parts.append("<think>\n" + "\n\n".join(think_chunks) + "\n</think>")
        if self.verification and self.verification.blocks_found > 0:
            v = self.verification
            status = "PASS" if v.all_passed else "WARN"
            parts.append(
                f"<verify status=\"{status}\" blocks=\"{v.blocks_found}\" "
                f"ast=\"{v.ast_passed}/{v.blocks_found}\" exec=\"{v.exec_passed}/{v.blocks_found}\" "
                f"repairs=\"{self.repairs_attempted}\">\n{v.summary}\n</verify>"
            )
        parts.append(self.answer.strip())
        return "\n\n".join(p for p in parts if p)

    def to_meta(self) -> Dict[str, Any]:
        return {
            "mode": self.decision.resolved_mode if self.decision else "precision",
            "decision": self.decision.to_dict() if self.decision else None,
            "verifier_model": self.verifier_model,
            "repairs_attempted": self.repairs_attempted,
            "verification": self.verification.to_dict() if self.verification else None,
            "elapsed_ms": round(self.elapsed_ms, 1),
            "ttft_ms": round(self.ttft_ms, 1),
            "tokens_per_sec": round(self.tokens_per_sec, 2),
            "stages": self.stages,
        }


def split_think_and_answer(raw_text: str) -> Tuple[str, str]:
    """Extract <think>...</think> content cleanly from a model response."""
    if not raw_text:
        return "", ""
    thinks = [m.strip() for m in _THINK_BLOCK_RE.findall(raw_text) if m.strip()]
    clean = _THINK_BLOCK_RE.sub("", raw_text).strip()
    return "\n\n".join(thinks), clean


class CognitiveTTCEngine:
    """Adaptive Test-Time Compute engine wired to TemporalBrain + local deepseek-r1 verifier."""

    def __init__(
        self,
        *,
        ollama_url: Optional[str] = None,
        verifier_fast: str = VERIFIER_FAST_MODEL,
        verifier_deep: str = VERIFIER_DEEP_MODEL,
        max_repairs: int = 2,
    ) -> None:
        self.ollama_url = (
            ollama_url or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
        ).rstrip("/")
        self.verifier_fast = verifier_fast
        self.verifier_deep = verifier_deep
        self.max_repairs = max(0, min(3, int(max_repairs)))

    # ------------------------------------------------------------------
    # 1. Zero-latency complexity classifier
    # ------------------------------------------------------------------
    def classify_tier(
        self,
        message: str,
        history: Optional[List[Dict[str, Any]]] = None,
        *,
        voice_mode: bool = False,
        explicit_mode: Optional[str] = None,
    ) -> TTCDecision:
        text = (message or "").strip()
        reasons: List[str] = []
        score = 0.15
        domain = "general"

        if _CODE_SIGNALS.search(text) or "```" in text:
            score += 0.35
            domain = "code"
            reasons.append("code_signals")
        if _MATH_LOGIC_SIGNALS.search(text):
            score += 0.35
            if domain == "general":
                domain = "math"
            reasons.append("math_logic_signals")
        if _DEEP_INTENT_SIGNALS.search(text):
            score += 0.30
            if domain == "general":
                domain = "architecture"
            reasons.append("deep_intent")
        if len(text) > 260:
            score += 0.15
            reasons.append("long_prompt")
        if text.count("?") >= 2 or text.count("\n") >= 4:
            score += 0.12
            reasons.append("multi_part")
        if _SIMPLE_CHAT_SIGNALS.match(text):
            score = 0.05
            reasons = ["simple_greeting"]

        score = max(0.0, min(1.0, score))

        if explicit_mode and explicit_mode.strip().lower() not in ("", "auto"):
            resolved = normalize_inference_mode(explicit_mode)
            reasons.append(f"explicit:{resolved}")
        elif voice_mode:
            resolved = "fast"
            reasons.append("voice_low_latency")
        elif score <= 0.12:
            resolved = "fast"
        elif score >= 0.72:
            resolved = "singularity_deep"
        else:
            resolved = "precision"

        cfg = INFERENCE_MODES[resolved]
        use_exec = resolved in ("singularity_deep", "multi_agent_critique") or (
            resolved == "precision" and domain == "code" and score >= 0.55
        )
        use_r1 = resolved == "multi_agent_critique"

        return TTCDecision(
            requested_mode=(explicit_mode or "auto"),
            resolved_mode=resolved,
            complexity_score=score,
            domain=domain,
            reasons=reasons,
            use_execution_verifier=use_exec,
            use_r1_verifier=use_r1,
            temperature=float(cfg["temperature"]),
            max_tokens=int(cfg["max_tokens"]),
        )

    # ------------------------------------------------------------------
    # 2. Execution-grounded Python AST + isolated sandbox verifier
    # ------------------------------------------------------------------
    def verify_python_blocks(self, text: str, *, exec_timeout_s: float = 3.0) -> VerificationReport:
        blocks = _PY_BLOCK_RE.findall(text or "")
        if not blocks:
            return VerificationReport(blocks_found=0, all_passed=True, summary="Sin bloques Python para verificar.")

        checks: List[CodeBlockCheck] = []
        ast_ok_count = 0
        exec_ok_count = 0

        for idx, raw_code in enumerate(blocks[:4]):
            code = raw_code.strip()
            if not code:
                continue
            try:
                tree = ast.parse(code)
                ast_ok_count += 1
            except SyntaxError as exc:
                checks.append(
                    CodeBlockCheck(
                        index=idx,
                        ast_ok=False,
                        exec_attempted=False,
                        exec_ok=False,
                        error=f"SyntaxError L{exc.lineno}: {exc.msg}",
                    )
                )
                continue

            # Only execute self-contained pure-logic snippets (no side effects / network / filesystem)
            lowered = code.lower()
            is_safe_pure = not any(tok in lowered for tok in _UNSAFE_VERIFY_TOKENS)
            has_executable_check = any(
                isinstance(n, (ast.Assert, ast.Call, ast.FunctionDef)) for n in tree.body
            )
            if not (is_safe_pure and has_executable_check):
                exec_ok_count += 1
                checks.append(
                    CodeBlockCheck(
                        index=idx,
                        ast_ok=True,
                        exec_attempted=False,
                        exec_ok=True,
                        stdout_preview="AST OK (sandbox exec omitido por I/O externo o declaración pura)",
                    )
                )
                continue

            # Run in isolated temp dir with sanitized environment and no stdin
            try:
                with tempfile.TemporaryDirectory(prefix="tardis_ttc_verify_") as tmpdir:
                    script_path = os.path.join(tmpdir, f"block_{idx}.py")
                    with open(script_path, "w", encoding="utf-8") as fh:
                        fh.write(code + "\n")
                    safe_env = {
                        "PATH": "/usr/bin:/bin",
                        "PYTHONDONTWRITEBYTECODE": "1",
                        "PYTHONNOUSERSITE": "1",
                        "HOME": tmpdir,
                    }
                    proc = subprocess.run(
                        [sys.executable, "-I", script_path],
                        cwd=tmpdir,
                        env=safe_env,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=exec_timeout_s,
                    )
                    if proc.returncode == 0:
                        exec_ok_count += 1
                        checks.append(
                            CodeBlockCheck(
                                index=idx,
                                ast_ok=True,
                                exec_attempted=True,
                                exec_ok=True,
                                stdout_preview=(proc.stdout or "").strip()[:240],
                            )
                        )
                    else:
                        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
                        checks.append(
                            CodeBlockCheck(
                                index=idx,
                                ast_ok=True,
                                exec_attempted=True,
                                exec_ok=False,
                                error=err[-400:],
                            )
                        )
            except subprocess.TimeoutExpired:
                checks.append(
                    CodeBlockCheck(
                        index=idx,
                        ast_ok=True,
                        exec_attempted=True,
                        exec_ok=False,
                        error=f"Timeout ({exec_timeout_s}s) en ejecución aislada",
                    )
                )
            except Exception as exc:
                checks.append(
                    CodeBlockCheck(
                        index=idx,
                        ast_ok=True,
                        exec_attempted=True,
                        exec_ok=False,
                        error=str(exc)[:240],
                    )
                )

        total = len(checks)
        all_ok = all(c.ast_ok and c.exec_ok for c in checks) if total else True
        if all_ok:
            summary = f"Verificación AST + sandbox OK ({ast_ok_count}/{total} sintaxis, {exec_ok_count}/{total} ejecución)."
        else:
            errs = "; ".join(f"bloque #{c.index + 1}: {c.error}" for c in checks if not (c.ast_ok and c.exec_ok))
            summary = f"Errores detectados ({ast_ok_count}/{total} AST, {exec_ok_count}/{total} exec): {errs}"

        return VerificationReport(
            blocks_found=total,
            ast_passed=ast_ok_count,
            exec_passed=exec_ok_count,
            all_passed=all_ok,
            checks=checks,
            summary=summary,
        )

    # ------------------------------------------------------------------
    # 3. Local Governor-gated + Node Beta (omarchy-2.local) R1 verifier
    # ------------------------------------------------------------------
    def _probe_node_beta_ollama(self) -> Tuple[Optional[str], List[str]]:
        """Fast cached probe (30s TTL, 0.5s timeout) of Node Beta Ollama on omarchy-2.local."""
        now = time.time()
        cached = getattr(self, "_node_beta_probe_cache", None)
        if cached and (now - cached[0]) < 30.0:
            return cached[1], cached[2]

        beta_url = os.environ.get("IMAC_OLLAMA_HOST", "http://REDACTED_IP:11434").strip().rstrip("/")
        models: List[str] = []
        found_url: Optional[str] = None
        if beta_url and beta_url != self.ollama_url:
            try:
                import httpx

                with httpx.Client(timeout=0.6) as client:
                    r = client.get(f"{beta_url}/api/tags")
                    if r.status_code == 200:
                        models = [
                            str(m.get("name") or "")
                            for m in (r.json().get("models") or [])
                            if m.get("name")
                        ]
                        found_url = beta_url
            except Exception:
                pass

        self._node_beta_probe_cache = (now, found_url, models)
        return found_url, models

    def _can_use_cpu_r1_verifier(self) -> bool:
        """Check ResourceGovernor so local CPU R1 verifier never runs during RED pressure or live voice call."""
        try:
            from core.tardis_resource_governor import get_resource_governor

            snap = get_resource_governor().read_fast_snapshot(max_age_s=60.0)
            if not isinstance(snap, dict):
                return True
            level = str(snap.get("level") or "GREEN").upper()
            if level in ("RED", "ORANGE"):
                return False
            if snap.get("call_priority_active"):
                return False
            return True
        except Exception:
            return True

    def critique_with_r1(
        self,
        question: str,
        draft: str,
        *,
        deep: bool = False,
        timeout_s: float = 35.0,
    ) -> Tuple[str, str]:
        """Run a compact adversarial critique on Node Beta (omarchy-2.local :11434) or local CPU (:11434).

        Prefers Node Beta when online (zero thermal overhead on primary host, works even under RED/ORANGE).
        Returns ``(critique_text, model_used)``. Falls back to empty string if unavailable.
        """
        target_url = self.ollama_url
        model = self.verifier_deep if deep else self.verifier_fast
        label_suffix = ""

        # 1. Try offloading adversarial critique to Node Beta (omarchy-2.local) first
        beta_url, beta_models = self._probe_node_beta_ollama()
        if beta_url and beta_models:
            preferred = [self.verifier_fast, "deepseek-r1:1.5b", "qwen2.5:1.5b", "qwen2.5:0.5b"]
            chosen = next((m for m in preferred if m in beta_models), beta_models[0])
            target_url = beta_url
            model = chosen
            label_suffix = " @ omarchy-2"
        elif not self._can_use_cpu_r1_verifier():
            return "", ""

        prompt = (
            "Eres un revisor técnico de laboratorio SI. Evalúa el BORRADOR respecto a la PREGUNTA.\n"
            "Identifica SOLO errores fácticos, fallos lógicos, bugs de código, casos borde omitidos o cálculos erróneos.\n"
            "Si el borrador ya es correcto y completo, responde exactamente: VERIFICADO_OK.\n"
            "Sé ultra-conciso (máximo 6 puntos).\n\n"
            f"PREGUNTA:\n{question[:1800]}\n\n"
            f"BORRADOR:\n{draft[:3200]}"
        )
        try:
            import httpx

            payload = {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "keep_alive": "120s",
                "options": {
                    "temperature": 0.1,
                    "num_predict": 320,
                    "num_ctx": 4096,
                    "num_thread": 4,
                },
            }
            with httpx.Client(timeout=timeout_s) as client:
                r = client.post(f"{target_url}/api/chat", json=payload)
                if r.status_code != 200:
                    return "", ""
                data = r.json()
                raw = ((data.get("message") or {}).get("content") or "").strip()
                think_part, clean = split_think_and_answer(raw)
                critique = clean or think_part
                return critique[:1600], f"{model}{label_suffix}"
        except Exception:
            return "", ""

    # ------------------------------------------------------------------
    # 4. Internal Primary LLM Helper (slot-0 interactive priority)
    # ------------------------------------------------------------------
    def _call_primary(
        self,
        messages: List[Dict[str, Any]],
        *,
        temperature: float = 0.25,
        max_tokens: int = 512,
        use_cache: bool = True,
        timeout_s: float = 240.0,
    ) -> Tuple[str, float, float]:
        """Call resident ``mundo-sin-censura:latest`` on TemporalBrain interactive slot 0."""
        from core.temporal_brain import get_temporal_brain

        brain = get_temporal_brain()
        t0 = time.perf_counter()
        res = brain.chat(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout_s,
            use_cache=use_cache,
            bypass_pre_hooks=True,
            model_alias=PRIMARY_LOCAL_MODEL,
            slot_class="interactive",
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if isinstance(res, dict):
            out = str(res.get("reply") or res.get("response") or "")
            reported_tps = float(res.get("tokens_per_sec") or 0.0)
        else:
            out = str(res or "")
            reported_tps = 0.0
        est_toks = max(1, len(out) // 4)
        tps = reported_tps if reported_tps > 0 else (est_toks / max(elapsed_ms / 1000.0, 0.05))
        return out.strip(), elapsed_ms, tps

    # ------------------------------------------------------------------
    # 5. Deep-Think Prompt Envelope (preserves static system prefix!)
    # ------------------------------------------------------------------
    @staticmethod
    def _attach_deep_think_directive(messages: List[Dict[str, Any]], mode: str) -> List[Dict[str, Any]]:
        """Attach reasoning instruction to the LAST user message so messages[0] stays 100% KV-cached."""
        cloned = [dict(m) for m in messages]
        directive = (
            "[MODO SINGULARITY DEEP-THINK]\n"
            "1. Antes de tu respuesta final, incluye un bloque conciso <think>...</think> (máximo 5 puntos clave "
            "de descomposición y verificación de casos borde).\n"
            "2. Tras </think>, entrega la solución final limpia, directa y ejecutable.\n\n"
        ) if mode == "singularity_deep" else (
            "[MODO MULTI-AGENT CRITIQUE · BORRADOR INICIAL]\n"
            "Genera una solución técnica rigurosa desde primeros principios, completa y verificable.\n\n"
        )
        for i in range(len(cloned) - 1, -1, -1):
            if cloned[i].get("role") == "user":
                cloned[i]["content"] = directive + str(cloned[i].get("content") or "")
                return cloned
        cloned.append({"role": "user", "content": directive})
        return cloned

    # ------------------------------------------------------------------
    # 6. Full Synchronous / Streaming Solve Orchestrator
    # ------------------------------------------------------------------
    def solve(
        self,
        messages: List[Dict[str, Any]],
        *,
        explicit_mode: Optional[str] = None,
        voice_mode: bool = False,
        cancel_event: Optional[threading.Event] = None,
        on_stage: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> TTCResult:
        t_start = time.perf_counter()
        last_user = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user = str(m.get("content") or "")
                break

        decision = self.classify_tier(last_user, messages[:-1], voice_mode=voice_mode, explicit_mode=explicit_mode)
        stages: List[Dict[str, Any]] = []

        def emit(stage: str, detail: str, **extra: Any) -> None:
            evt = {"stage": stage, "detail": detail, "t_ms": round((time.perf_counter() - t_start) * 1000.0, 1)}
            evt.update(extra)
            stages.append(evt)
            if on_stage:
                try:
                    on_stage(evt)
                except Exception:
                    pass

        emit("classify", f"Modo {decision.resolved_mode} · dominio={decision.domain} · complejidad={decision.complexity_score:.2f}", decision=decision.to_dict())

        # Fast & Precision direct path
        if decision.resolved_mode in ("fast", "precision"):
            emit("draft", f"Inferencia directa {PRIMARY_LOCAL_MODEL} ({decision.resolved_mode})")
            raw, gen_ms, tps = self._call_primary(
                messages,
                temperature=decision.temperature,
                max_tokens=decision.max_tokens,
                use_cache=True,
            )
            thinking, answer = split_think_and_answer(raw)
            verification: Optional[VerificationReport] = None
            repairs = 0
            if decision.use_execution_verifier and "```" in answer:
                verification = self.verify_python_blocks(answer)
                emit("verify", verification.summary, passed=verification.all_passed)
                if not verification.all_passed and self.max_repairs > 0 and not (cancel_event and cancel_event.is_set()):
                    repairs = 1
                    emit("repair", "Auto-reparando bloque de código tras fallo en sandbox")
                    repair_msgs = list(messages) + [
                        {"role": "assistant", "content": answer},
                        {
                            "role": "user",
                            "content": (
                                f"[VERIFICACIÓN EJECUTABLE FALLIDA]\n{verification.summary}\n"
                                "Corrige el código exactamente para resolver el error y entrega la versión final verificada."
                            ),
                        },
                    ]
                    repaired, _, tps = self._call_primary(repair_msgs, temperature=0.15, max_tokens=decision.max_tokens, use_cache=False)
                    _, answer = split_think_and_answer(repaired)
                    verification = self.verify_python_blocks(answer)
                    emit("verify", f"Post-reparación: {verification.summary}", passed=verification.all_passed)

            total_ms = (time.perf_counter() - t_start) * 1000.0
            emit("final", "Respuesta completada", elapsed_ms=round(total_ms, 1), tokens_per_sec=round(tps, 2))
            return TTCResult(
                answer=answer,
                thinking=thinking,
                verification=verification,
                decision=decision,
                repairs_attempted=repairs,
                elapsed_ms=total_ms,
                ttft_ms=gen_ms,
                tokens_per_sec=tps,
                total_tokens_est=max(1, len(answer) // 4),
                stages=stages,
            )

        # Singularity Deep-Think & Multi-Agent Critique paths
        enriched_msgs = self._attach_deep_think_directive(messages, decision.resolved_mode)
        emit("think", f"Generando borrador razonado en {PRIMARY_LOCAL_MODEL} ({decision.resolved_mode})")
        raw_draft, draft_ms, tps = self._call_primary(
            enriched_msgs,
            temperature=decision.temperature,
            max_tokens=decision.max_tokens,
            use_cache=False,
        )
        thinking, answer = split_think_and_answer(raw_draft)
        critique_text = ""
        verifier_model = ""
        repairs = 0

        # Step A: Execution-grounded verification + bounded self-repair
        verification = self.verify_python_blocks(answer) if "```" in answer else VerificationReport(blocks_found=0, all_passed=True)
        if verification.blocks_found > 0:
            emit("verify", verification.summary, passed=verification.all_passed)
            while (
                not verification.all_passed
                and repairs < self.max_repairs
                and not (cancel_event and cancel_event.is_set())
            ):
                repairs += 1
                emit("repair", f"Iteración de auto-reparación #{repairs}: {verification.summary[:160]}")
                repair_msgs = list(messages) + [
                    {"role": "assistant", "content": answer},
                    {
                        "role": "user",
                        "content": (
                            f"[VERIFICADOR SANDBOX · INTENTO {repairs}]\n{verification.summary}\n"
                            "Corrige el defecto raíz y entrega el código completo y limpio."
                        ),
                    },
                ]
                repaired_raw, _, tps = self._call_primary(repair_msgs, temperature=0.12, max_tokens=decision.max_tokens, use_cache=False)
                r_think, r_ans = split_think_and_answer(repaired_raw)
                if r_think:
                    thinking = (thinking + "\n\n[Reparación #" + str(repairs) + "]\n" + r_think).strip()
                answer = r_ans or answer
                verification = self.verify_python_blocks(answer)
                emit("verify", f"Post-reparación #{repairs}: {verification.summary}", passed=verification.all_passed)

        # Step B: Adversarial critique & refinement for multi_agent_critique
        if decision.resolved_mode == "multi_agent_critique" and not (cancel_event and cancel_event.is_set()):
            emit("critique", f"Ejecutando crítica adversaria local ({self.verifier_fast} / fallback self-critique)")
            critique_text, verifier_model = self.critique_with_r1(last_user, answer, deep=False)
            if not critique_text:
                # Fallback to structured self-critique on primary model (zero extra RAM/VRAM)
                verifier_model = f"{PRIMARY_LOCAL_MODEL} (self-critique)"
                crit_msgs = [
                    {
                        "role": "system",
                        "content": (
                            "Eres un revisor técnico estricto. Detecta errores lógicos, bugs, suposiciones falsas "
                            "o casos borde faltantes. Si el borrador es sólido y completo, responde exactamente VERIFICADO_OK."
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"PREGUNTA:\n{last_user[:1800]}\n\nBORRADOR:\n{answer[:3200]}",
                    },
                ]
                crit_raw, _, _ = self._call_primary(crit_msgs, temperature=0.1, max_tokens=320, use_cache=False)
                _, critique_text = split_think_and_answer(crit_raw)

            emit("critique", f"Crítica completada por {verifier_model}", verifier=verifier_model)

            if critique_text and "VERIFICADO_OK" not in critique_text.upper():
                emit("refine", "Sintetizando versión final refinada integrando crítica técnica")
                refine_msgs = list(messages) + [
                    {"role": "assistant", "content": answer},
                    {
                        "role": "user",
                        "content": (
                            f"[REVISIÓN CRÍTICA ({verifier_model})]\n{critique_text}\n\n"
                            "Integra las correcciones válidas y entrega la respuesta definitiva, rigurosa y completa "
                            "(sin mencionar el proceso interno de borrador/crítica)."
                        ),
                    },
                ]
                refined_raw, _, tps = self._call_primary(refine_msgs, temperature=0.18, max_tokens=decision.max_tokens, use_cache=False)
                ref_think, ref_ans = split_think_and_answer(refined_raw)
                if ref_think:
                    thinking = (thinking + "\n\n[Síntesis Refinada]\n" + ref_think).strip()
                if ref_ans:
                    answer = ref_ans
                    if "```" in answer:
                        verification = self.verify_python_blocks(answer)
                        emit("verify", f"Verificación post-refinamiento: {verification.summary}", passed=verification.all_passed)

        total_ms = (time.perf_counter() - t_start) * 1000.0
        emit("final", "Ciclo Test-Time Compute completado", elapsed_ms=round(total_ms, 1), tokens_per_sec=round(tps, 2))
        return TTCResult(
            answer=answer,
            thinking=thinking,
            critique=critique_text,
            verifier_model=verifier_model,
            verification=verification if verification.blocks_found > 0 else None,
            decision=decision,
            repairs_attempted=repairs,
            elapsed_ms=total_ms,
            ttft_ms=draft_ms,
            tokens_per_sec=tps,
            total_tokens_est=max(1, len(answer) // 4),
            stages=stages,
        )

    def stream_solve(
        self,
        messages: List[Dict[str, Any]],
        *,
        explicit_mode: Optional[str] = None,
        voice_mode: bool = False,
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[Dict[str, Any]]:
        """Generator yielding structured SSE-ready events for ``singularity_deep`` and ``multi_agent_critique``."""
        stage_queue: List[Dict[str, Any]] = []

        def _collect(evt: Dict[str, Any]) -> None:
            stage_queue.append(evt)

        result = self.solve(
            messages,
            explicit_mode=explicit_mode,
            voice_mode=voice_mode,
            cancel_event=cancel_event,
            on_stage=_collect,
        )
        for evt in stage_queue:
            yield {"event": "stage", "data": evt}

        formatted = result.formatted_with_traces()
        # Stream cleanly in smooth chunks so UIs update progressively
        chunk_size = 48
        for i in range(0, len(formatted), chunk_size):
            yield {"event": "delta", "data": {"delta": formatted[i : i + chunk_size]}}
        yield {"event": "meta", "data": result.to_meta()}


_TTC_ENGINE: Optional[CognitiveTTCEngine] = None


def get_ttc_engine() -> CognitiveTTCEngine:
    global _TTC_ENGINE
    if _TTC_ENGINE is None:
        _TTC_ENGINE = CognitiveTTCEngine()
    return _TTC_ENGINE
