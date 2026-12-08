"""
core/memory/resource_prioritizer.py
===================================
Sistema de Priorización Dinámica y Escalabilidad Inteligente de Recursos para
la Bóveda Akáshica (COEV-20261208-425E2E).

Combina:
  1. Aprendizaje Automático Online (Contextual LinUCB con regularización Ridge):
     estima el impacto predictivo esperado de cada subsistema de recuperación
     (`recent_thread`, `deep_search`, `knowledge_nodes`, `causal_patterns`,
     `emergent_hypotheses`, `epochs`, `contemplations`) dado el vector contextual
     de la consulta y telemetría real del Kernel Linux (`/proc/pressure/*`, `/proc/meminfo`).
  2. Programación Dinámica Exacta (Multiple-Choice 0/1 Knapsack — MCKP):
     selecciona globalmente el nivel operativo óptimo (`OFF`, `LITE`, `STANDARD`, `DEEP`)
     de cada módulo maximizando el impacto predictivo acumulado dentro del presupuesto
     dinámico de cómputo y memoria (`GREEN` / `YELLOW` / `ORANGE` / `RED`).
  3. Calibración EMA de costos en vivo: ajusta automáticamente costos computacionales
     por módulo a partir de la latencia y huella de caracteres empíricamente observadas.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from core.memory.temporal_embedding import normalize_causal_key

_CAUSAL_CUES = frozenset({
    "causa", "provoca", "mitiga", "reduce", "error", "fallo", "latencia", "cgroup", "oom",
    "swap", "kernel", "anisotropia", "embeddings", "colapso", "dispara", "cadena", "causal",
    "invarianza", "timeout", "throttling", "diagnostico", "por", "porque", "impacto",
})
_CHRONO_CUES = frozenset({
    "chronovision", "lorenz", "rossler", "metatron", "mandelbrot", "alcubierre", "reloj",
    "sintropia", "hipotesis", "emergente", "atractor", "fractal", "cuantico", "cuantica",
    "galaxia", "mandala", "espiral", "akashic", "akasico", "akashico",
})
_HISTORY_CUES = frozenset({
    "historial", "epoca", "epocas", "antes", "previo", "previos", "ayer", "evolucion",
    "tendencia", "precedente", "precedentes", "recuerdo", "memoria", "secuencia", "cronologico",
})

# Pesos iniciales de LinUCB por módulo sobre vector contextual 6-D:
# [bias, query_complexity, causal_intent, chrono_frontier, history_sensitivity, headroom]
_DEFAULT_MODULE_PRIORS: Dict[str, List[float]] = {
    "recent_thread":       [0.74, 0.05, 0.05, 0.05, 0.10, 0.08],
    "deep_search":         [0.78, 0.36, 0.26, 0.20, 0.26, 0.06],
    "knowledge_nodes":     [0.44, 0.18, 0.14, 0.20, 0.10, 0.05],
    "causal_patterns":     [0.40, 0.24, 0.48, 0.24, 0.12, 0.14],
    "emergent_hypotheses": [0.26, 0.14, 0.26, 0.46, 0.12, 0.10],
    "epochs":              [0.24, 0.08, 0.06, 0.10, 0.42, 0.12],
    "contemplations":      [0.18, 0.06, 0.08, 0.20, 0.18, 0.18],
}

# Definición de perfiles operativos (Multiple-Choice Knapsack items) por módulo:
# cada nivel especifica (tier_name, base_cost_units, gain_multiplier, params)
@dataclass(frozen=True)
class ModuleTierSpec:
    tier: str
    base_cost: int
    gain: float
    params: Dict[str, Any]


MODULE_TIER_CATALOG: Dict[str, Tuple[ModuleTierSpec, ...]] = {
    "recent_thread": (
        # Siempre al menos LITE para no romper continuidad conversacional inmediata
        ModuleTierSpec("LITE",     1, 0.68, {"n_recent": 4,  "snippet_chars": 600}),
        ModuleTierSpec("STANDARD", 2, 0.90, {"n_recent": 8,  "snippet_chars": 1000}),
        ModuleTierSpec("DEEP",     4, 1.00, {"n_recent": 15, "snippet_chars": 1500}),
    ),
    "deep_search": (
        ModuleTierSpec("OFF",      0, 0.00, {"k": 0,  "snippet_chars": 0}),
        ModuleTierSpec("LITE",     2, 0.68, {"k": 3,  "snippet_chars": 700,  "temporal_weight": 0.25, "causal_weight": 0.30}),
        ModuleTierSpec("STANDARD", 3, 0.90, {"k": 6,  "snippet_chars": 1000, "temporal_weight": 0.25, "causal_weight": 0.30}),
        ModuleTierSpec("DEEP",     5, 1.00, {"k": 8,  "snippet_chars": 1200, "temporal_weight": 0.25, "causal_weight": 0.30}),
    ),
    "knowledge_nodes": (
        ModuleTierSpec("OFF",      0, 0.00, {"limit": 0}),
        ModuleTierSpec("LITE",     1, 0.72, {"limit": 3}),
        ModuleTierSpec("STANDARD", 2, 0.92, {"limit": 5}),
        ModuleTierSpec("DEEP",     3, 1.00, {"limit": 8}),
    ),
    "causal_patterns": (
        ModuleTierSpec("OFF",      0, 0.00, {"limit": 0, "max_hops": 0, "scan_events": 0}),
        ModuleTierSpec("LITE",     2, 0.66, {"limit": 2, "max_hops": 2, "scan_events": 10}),
        ModuleTierSpec("STANDARD", 4, 0.88, {"limit": 3, "max_hops": 2, "scan_events": 18}),
        ModuleTierSpec("DEEP",     6, 1.00, {"limit": 4, "max_hops": 2, "scan_events": 32}),
    ),
    "emergent_hypotheses": (
        ModuleTierSpec("OFF",      0, 0.00, {"limit": 0}),
        ModuleTierSpec("LITE",     1, 0.72, {"limit": 1}),
        ModuleTierSpec("STANDARD", 2, 0.92, {"limit": 2}),
        ModuleTierSpec("DEEP",     3, 1.00, {"limit": 4}),
    ),
    "epochs": (
        ModuleTierSpec("OFF",      0, 0.00, {"limit": 0}),
        ModuleTierSpec("LITE",     1, 0.72, {"limit": 1}),
        ModuleTierSpec("STANDARD", 2, 0.92, {"limit": 2}),
        ModuleTierSpec("DEEP",     3, 1.00, {"limit": 3}),
    ),
    "contemplations": (
        ModuleTierSpec("OFF",      0, 0.00, {"limit": 0, "ans_chars": 0}),
        ModuleTierSpec("LITE",     1, 0.65, {"limit": 1, "ans_chars": 260}),
        ModuleTierSpec("STANDARD", 2, 0.88, {"limit": 2, "ans_chars": 420}),
        ModuleTierSpec("DEEP",     4, 1.00, {"limit": 3, "ans_chars": 600}),
    ),
}

# Latencia de referencia por módulo (ms) usada para normalizar costo dinámico EMA
_REF_LATENCY_MS: Dict[str, float] = {
    "recent_thread": 6.0,
    "deep_search": 40.0,
    "knowledge_nodes": 3.0,
    "causal_patterns": 45.0,
    "emergent_hypotheses": 4.0,
    "epochs": 3.0,
    "contemplations": 4.0,
}

# Presupuesto de unidades de cómputo y fracción de caracteres por nivel de presión del Kernel
_PRESSURE_BUDGETS: Dict[str, Tuple[int, float]] = {
    "GREEN":  (18, 1.00),
    "YELLOW": (13, 0.90),
    "ORANGE": (8,  0.76),
    "RED":    (5,  0.62),
}


def sample_kernel_pressure() -> Dict[str, Any]:
    """
    Lee métricas de presión en tiempo real directamente desde el Kernel Linux
    (`/proc/pressure/cpu`, `/proc/pressure/memory`, `/proc/meminfo`) en <0.2 ms.
    """
    cpu_psi60 = 0.0
    mem_psi60 = 0.0
    mem_avail_mb = 8192.0
    mem_total_mb = 32768.0

    try:
        with open("/proc/pressure/cpu", "r", encoding="utf-8") as fh:
            line = fh.readline()
            m = re.search(r"avg60=([0-9.]+)", line)
            if m:
                cpu_psi60 = float(m.group(1))
    except OSError:
        pass

    try:
        with open("/proc/pressure/memory", "r", encoding="utf-8") as fh:
            line = fh.readline()
            m = re.search(r"avg60=([0-9.]+)", line)
            if m:
                mem_psi60 = float(m.group(1))
    except OSError:
        pass

    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    mem_total_mb = float(line.split()[1]) / 1024.0
                elif line.startswith("MemAvailable:"):
                    mem_avail_mb = float(line.split()[1]) / 1024.0
    except OSError:
        pass

    mem_used_ratio = 1.0 - (mem_avail_mb / max(1.0, mem_total_mb))
    # Índice compuesto de presión en [0, 1]
    cpu_term = min(1.0, cpu_psi60 / 30.0)
    mem_term = min(1.0, max(mem_psi60 / 20.0, max(0.0, (mem_used_ratio - 0.55) / 0.40)))
    pressure_index = round(min(1.0, max(0.0, 0.60 * cpu_term + 0.40 * mem_term)), 4)

    if pressure_index >= 0.78 or mem_avail_mb < 2048.0:
        tier = "RED"
    elif pressure_index >= 0.48 or cpu_psi60 >= 15.0 or mem_avail_mb < 4096.0:
        tier = "ORANGE"
    elif pressure_index >= 0.22 or cpu_psi60 >= 6.0:
        tier = "YELLOW"
    else:
        tier = "GREEN"

    return {
        "tier": tier,
        "pressure_index": pressure_index,
        "cpu_psi60": round(cpu_psi60, 2),
        "mem_psi60": round(mem_psi60, 2),
        "mem_avail_mb": round(mem_avail_mb, 1),
        "mem_total_mb": round(mem_total_mb, 1),
    }


class AkashicResourcePrioritizer:
    """
    Planificador adaptativo de recursos basado en ML online (LinUCB) +
    Programación Dinámica exacta (Multiple-Choice 0/1 Knapsack) sobre los módulos
    internos de `DeepMemoryVault`.
    """

    def __init__(self, ucb_alpha: float = 0.22, ridge_lambda: float = 1.0):
        self.ucb_alpha = float(ucb_alpha)
        self.ridge_lambda = float(ridge_lambda)
        self._dim = 6
        self._state: Dict[str, Dict[str, Any]] = {}
        self._init_defaults()

    def _init_defaults(self) -> None:
        for mod, prior_w in _DEFAULT_MODULE_PRIORS.items():
            # Inicializamos d_i = ridge_lambda + 1.0 y b_i = d_i * prior_w[i] para prior bayesiano estable
            d_init = [self.ridge_lambda + 1.0] * self._dim
            b_init = [d_init[i] * prior_w[i] for i in range(self._dim)]
            self._state[mod] = {
                "weights": list(prior_w),
                "diag_prec": d_init,
                "reward_vec": b_init,
                "ema_latency_ms": float(_REF_LATENCY_MS.get(mod, 5.0)),
                "ema_chars": 800.0,
                "calls": 0,
                "hits": 0,
                "avg_impact": round(sum(prior_w[:2]) * 0.5, 4),
            }

    def load_from_db(self, con: Any) -> None:
        """Hidrata el estado LinUCB y EMA persistido desde `akashic_module_stats`."""
        try:
            rows = con.execute(
                """SELECT module_name, weights_json, diag_prec_json, reward_vec_json,
                          ema_latency_ms, ema_chars, calls, hits, avg_impact
                   FROM akashic_module_stats"""
            ).fetchall()
            for mod, w_j, d_j, b_j, lat, ch, calls, hits, avg_imp in rows:
                if mod not in self._state:
                    continue
                w = json.loads(w_j or "[]")
                d = json.loads(d_j or "[]")
                b = json.loads(b_j or "[]")
                if len(w) == self._dim and len(d) == self._dim and len(b) == self._dim:
                    self._state[mod].update({
                        "weights": [float(v) for v in w],
                        "diag_prec": [max(0.1, float(v)) for v in d],
                        "reward_vec": [float(v) for v in b],
                        "ema_latency_ms": max(0.1, float(lat or _REF_LATENCY_MS.get(mod, 5.0))),
                        "ema_chars": max(0.0, float(ch or 0.0)),
                        "calls": int(calls or 0),
                        "hits": int(hits or 0),
                        "avg_impact": float(avg_imp or 0.5),
                    })
        except Exception:
            pass

    def save_to_db(self, con: Any, modules: Optional[List[str]] = None) -> None:
        """Persiste estadísticas LinUCB y EMA en `akashic_module_stats`."""
        now = time.time()
        targets = modules if modules is not None else list(self._state.keys())
        params = []
        for mod in targets:
            st = self._state.get(mod)
            if not st:
                continue
            params.append((
                mod,
                json.dumps([round(v, 5) for v in st["weights"]]),
                json.dumps([round(v, 5) for v in st["diag_prec"]]),
                json.dumps([round(v, 5) for v in st["reward_vec"]]),
                round(float(st["ema_latency_ms"]), 3),
                round(float(st["ema_chars"]), 1),
                int(st["calls"]),
                int(st["hits"]),
                round(float(st["avg_impact"]), 4),
                now,
            ))
        if params:
            con.executemany(
                """INSERT OR REPLACE INTO akashic_module_stats (
                    module_name, weights_json, diag_prec_json, reward_vec_json,
                    ema_latency_ms, ema_chars, calls, hits, avg_impact, updated_ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                params,
            )

    @staticmethod
    def extract_context_features(query: str, pressure_index: float) -> List[float]:
        """Extrae el vector contextual 6-D normalizado de la consulta y el estado del sistema."""
        norm = normalize_causal_key(query or "")
        toks = [t for t in norm.split() if len(t) >= 2]
        tok_set = set(toks)
        q_complexity = min(1.0, len(toks) / 8.0)
        causal_hits = sum(1 for t in tok_set if t in _CAUSAL_CUES)
        chrono_hits = sum(1 for t in tok_set if t in _CHRONO_CUES)
        hist_hits = sum(1 for t in tok_set if t in _HISTORY_CUES)
        headroom = max(0.0, min(1.0, 1.0 - float(pressure_index)))
        return [
            1.0,
            round(q_complexity, 4),
            round(min(1.0, causal_hits / 2.0), 4),
            round(min(1.0, chrono_hits / 2.0), 4),
            round(min(1.0, hist_hits / 2.0), 4),
            round(headroom, 4),
        ]

    def predict_module_impact(self, module_name: str, features: List[float]) -> Dict[str, float]:
        """Calcula media estimada `mean_impact` y cota superior de confianza `ucb_impact` (LinUCB)."""
        st = self._state.get(module_name)
        if not st:
            return {"mean_impact": 0.4, "exploration_bonus": 0.1, "ucb_impact": 0.5}
        w = st["weights"]
        d = st["diag_prec"]
        mean = sum(w[i] * features[i] for i in range(self._dim))
        var_diag = sum((features[i] * features[i]) / max(0.1, d[i]) for i in range(self._dim))
        bonus = self.ucb_alpha * math.sqrt(max(0.0, var_diag))
        mean_c = max(0.05, min(1.4, mean))
        ucb_c = max(0.05, min(1.5, mean_c + bonus))
        return {
            "mean_impact": round(mean_c, 4),
            "exploration_bonus": round(bonus, 4),
            "ucb_impact": round(ucb_c, 4),
        }

    def _effective_tier_cost(self, module_name: str, tier_spec: ModuleTierSpec) -> int:
        """Ajusta el costo entero del nivel según la latencia EMA real observada en el hardware."""
        if tier_spec.base_cost <= 0:
            return 0
        st = self._state.get(module_name)
        ref_ms = max(1.0, float(_REF_LATENCY_MS.get(module_name, 5.0)))
        ema_ms = float(st["ema_latency_ms"]) if st else ref_ms
        # Factor acotado [0.75, 1.75] para reflejar latencia real sin desestabilizar la mochila DP
        ratio = max(0.75, min(1.75, ema_ms / ref_ms))
        return max(1, int(round(tier_spec.base_cost * ratio)))

    def plan_allocation(
        self,
        query: str = "",
        *,
        max_chars: int = 16000,
        latency_budget_ms: Optional[float] = None,
        pressure_override: Optional[str] = None,
        n_recent_hint: Optional[int] = None,
        n_relevant_hint: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Resuelve el problema exacto de Mochila de Múltiple Elección (MCKP) mediante
        Programación Dinámica para asignar el nivel óptimo (`OFF`/`LITE`/`STANDARD`/`DEEP`)
        a cada uno de los 7 módulos de la Bóveda Akáshica.
        """
        t0 = time.perf_counter()
        kernel_info = sample_kernel_pressure()
        tier = str(pressure_override or kernel_info["tier"]).upper()
        if tier not in _PRESSURE_BUDGETS:
            tier = kernel_info["tier"]
        if pressure_override:
            p_map = {"GREEN": 0.10, "YELLOW": 0.35, "ORANGE": 0.65, "RED": 0.90}
            pressure_idx = p_map.get(tier, kernel_info["pressure_index"])
        else:
            pressure_idx = float(kernel_info["pressure_index"])

        base_budget, char_frac = _PRESSURE_BUDGETS[tier]
        # Ajustar presupuesto adicional si el llamador impone un techo explícito de latencia
        if latency_budget_ms is not None:
            lb = max(5.0, float(latency_budget_ms))
            if lb <= 20.0:
                base_budget = min(base_budget, 5)
            elif lb <= 45.0:
                base_budget = min(base_budget, 9)
            elif lb <= 90.0:
                base_budget = min(base_budget, 13)

        effective_char_budget = max(1200, int(max_chars * char_frac))
        has_query = bool((query or "").strip())
        features = self.extract_context_features(query or "", pressure_idx)

        module_names = list(MODULE_TIER_CATALOG.keys())
        n_mod = len(module_names)

        # Construir tabla de opciones (cost, value, tier_spec) por módulo
        choices_per_mod: List[List[Tuple[int, float, ModuleTierSpec]]] = []
        predictions: Dict[str, Dict[str, float]] = {}

        for mod in module_names:
            pred = self.predict_module_impact(mod, features)
            predictions[mod] = pred
            ucb_val = pred["ucb_impact"]
            opts: List[Tuple[int, float, ModuleTierSpec]] = []
            for spec in MODULE_TIER_CATALOG[mod]:
                # Sin texto de consulta, los módulos dependientes de query no aportan valor
                if not has_query and mod in ("deep_search", "causal_patterns", "emergent_hypotheses"):
                    if spec.tier != "OFF":
                        continue
                cost = self._effective_tier_cost(mod, spec)
                val = round(ucb_val * spec.gain, 5)
                opts.append((cost, val, spec))
            if not opts:
                opts.append((0, 0.0, MODULE_TIER_CATALOG[mod][0]))
            choices_per_mod.append(opts)

        # Programación Dinámica exacta MCKP:
        # dp[i][b] = máximo impacto predictivo acumulado usando los primeros i módulos con presupuesto <= b
        B = max(2, int(base_budget))
        NEG_INF = -1e9
        dp: List[List[float]] = [[NEG_INF] * (B + 1) for _ in range(n_mod + 1)]
        parent: List[List[Optional[Tuple[int, int]]]] = [[None] * (B + 1) for _ in range(n_mod + 1)]
        dp[0][0] = 0.0

        for i in range(1, n_mod + 1):
            opts = choices_per_mod[i - 1]
            prev_row = dp[i - 1]
            curr_row = dp[i]
            curr_par = parent[i]
            for b_prev in range(B + 1):
                base_v = prev_row[b_prev]
                if base_v <= NEG_INF * 0.5:
                    continue
                for opt_idx, (c_opt, v_opt, _spec) in enumerate(opts):
                    b_new = b_prev + c_opt
                    if b_new > B:
                        continue
                    cand_v = base_v + v_opt
                    if cand_v > curr_row[b_new] + 1e-12:
                        curr_row[b_new] = cand_v
                        curr_par[b_new] = (b_prev, opt_idx)

        # Seleccionar estado final óptimo (máximo impacto, rompiendo empates por menor costo)
        best_b = 0
        best_val = NEG_INF
        for b in range(B + 1):
            if dp[n_mod][b] > best_val + 1e-12:
                best_val = dp[n_mod][b]
                best_b = b

        # Reconstrucción por backtracking
        allocations: Dict[str, Dict[str, Any]] = {}
        cur_b = best_b
        for i in range(n_mod, 0, -1):
            mod = module_names[i - 1]
            rec = parent[i][cur_b]
            if rec is None:
                c_opt, v_opt, spec = choices_per_mod[i - 1][0]
            else:
                prev_b, opt_idx = rec
                c_opt, v_opt, spec = choices_per_mod[i - 1][opt_idx]
                cur_b = prev_b

            params = dict(spec.params)
            # Respetar límites explícitos del llamador (n_recent_hint / n_relevant_hint) como cota superior
            if mod == "recent_thread" and n_recent_hint is not None:
                params["n_recent"] = max(1, min(int(n_recent_hint), int(params.get("n_recent", n_recent_hint))))
            if mod == "deep_search" and n_relevant_hint is not None and params.get("k", 0) > 0:
                params["k"] = max(1, min(int(n_relevant_hint), int(params.get("k", n_relevant_hint))))

            allocations[mod] = {
                "tier": spec.tier,
                "enabled": spec.tier != "OFF",
                "cost_units": c_opt,
                "predicted_impact": round(v_opt, 4),
                "ucb_impact": predictions[mod]["ucb_impact"],
                "ema_latency_ms": round(float(self._state[mod]["ema_latency_ms"]), 2),
                "params": params,
            }

        skipped_modules = [m for m, a in allocations.items() if not a["enabled"]]
        active_modules = [m for m, a in allocations.items() if a["enabled"]]

        return {
            "ok": True,
            "pressure_tier": tier,
            "pressure_index": pressure_idx,
            "kernel_telemetry": kernel_info,
            "context_features": features,
            "compute_budget": B,
            "compute_used": best_b,
            "char_budget": effective_char_budget,
            "predicted_total_impact": round(max(0.0, best_val), 4),
            "active_modules": active_modules,
            "skipped_modules": skipped_modules,
            "allocations": allocations,
            "dp_elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
        }

    def observe_outcome(
        self,
        module_name: str,
        features: List[float],
        impact_score: float,
        *,
        latency_ms: float = 0.0,
        chars_used: int = 0,
        hit: bool = True,
    ) -> Dict[str, Any]:
        """
        Actualización online LinUCB (diagonal Ridge) + EMA de latencia/caracteres.
        Refuerza módulos con alto impacto predictivo y penaliza latencia excesiva sin retorno.
        """
        st = self._state.get(module_name)
        if not st:
            return {"ok": False, "error": f"unknown_module:{module_name}"}

        # Penalización suave por sobrecosto de latencia si excede 2.5x la latencia de referencia
        ref_ms = max(1.0, float(_REF_LATENCY_MS.get(module_name, 5.0)))
        eff_lat = max(0.0, float(latency_ms))
        lat_penalty = min(0.25, max(0.0, (eff_lat - 2.5 * ref_ms) / (10.0 * ref_ms))) if eff_lat > 0 else 0.0
        reward = max(0.02, min(1.0, float(impact_score) - lat_penalty))

        d = st["diag_prec"]
        b = st["reward_vec"]
        w = st["weights"]
        # Olvido exponencial ligero (gamma=0.985) para adaptabilidad no estacionaria
        gamma = 0.985
        for i in range(self._dim):
            xi = float(features[i]) if i < len(features) else 0.0
            d[i] = max(self.ridge_lambda, d[i] * gamma + xi * xi)
            b[i] = b[i] * gamma + reward * xi
            w[i] = max(-0.5, min(1.5, b[i] / d[i]))

        alpha_ema = 0.22
        if eff_lat > 0.0:
            st["ema_latency_ms"] = (1.0 - alpha_ema) * st["ema_latency_ms"] + alpha_ema * eff_lat
        if chars_used >= 0:
            st["ema_chars"] = (1.0 - alpha_ema) * st["ema_chars"] + alpha_ema * float(chars_used)
        st["calls"] = int(st["calls"]) + 1
        if hit:
            st["hits"] = int(st["hits"]) + 1
        st["avg_impact"] = (1.0 - alpha_ema) * float(st["avg_impact"]) + alpha_ema * reward

        return {
            "ok": True,
            "module": module_name,
            "reward": round(reward, 4),
            "avg_impact": round(st["avg_impact"], 4),
            "ema_latency_ms": round(st["ema_latency_ms"], 2),
            "calls": st["calls"],
        }

    def snapshot_stats(self) -> Dict[str, Any]:
        """Retorna resumen compacto del estado aprendido por módulo para telemetría."""
        k_info = sample_kernel_pressure()
        return {
            "kernel_tier": k_info["tier"],
            "pressure_index": k_info["pressure_index"],
            "cpu_psi60": k_info["cpu_psi60"],
            "mem_avail_mb": k_info["mem_avail_mb"],
            "tracked_modules": len(self._state),
            "modules": {
                m: {
                    "avg_impact": round(float(st["avg_impact"]), 4),
                    "ema_latency_ms": round(float(st["ema_latency_ms"]), 2),
                    "calls": int(st["calls"]),
                    "hits": int(st["hits"]),
                }
                for m, st in self._state.items()
            },
        }
