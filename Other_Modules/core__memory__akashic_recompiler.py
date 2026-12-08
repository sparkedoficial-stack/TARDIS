"""
core/memory/akashic_recompiler.py
=================================
Motor de Recompilación Estructural Auto-Organizadora de la Bóveda Akáshica
(COEV-20261208-68199E — Conjetura de la Inteligencia Causal Evolutiva).

Fundamento científico:
  - Complementary Learning Systems (McClelland et al., 1995): consolidación de episodios
    en estructura semántica neocortical.
  - HippoRAG (Gutiérrez et al., 2024) y A-MEM (Xu et al., 2025): auto-organización
    dinámica de grafos de conocimiento y síntesis de enlaces emergentes.
  - Descubrimiento de huecos estructurales ABC (Swanson / triángulos causales abiertos):
    generación de hipótesis novedosas sin entrenamiento previo a partir de cadenas
    transitivas A -> B -> C ancladas por patrones emergentes de ChronoVisionEngine.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from core.memory.causal_index import CHRONOVISION_CAUSAL_ONTOLOGY
from core.memory.temporal_embedding import normalize_causal_key

# Nodos base históricos protegidos frente a cualquier poda sináptica
_PROTECTED_CORE_NODES = frozenset({
    "Arquitecto", "GODWORKS", "GIA", "Sintropía", "Hardware", "WiFi",
    "Cortana", "Cloudflare", "Presencia Emocional", "Memoria Profunda",
    "Hardware 32GB RAM", "FTL", "TARDIS", "Claude Code", "Antigravity",
})


def _shannon_entropy(counts: List[int]) -> float:
    """Entropía de Shannon normalizada en bits sobre una distribución de frecuencias."""
    total = sum(c for c in counts if c > 0)
    if total <= 0:
        return 0.0
    ent = 0.0
    for c in counts:
        if c > 0:
            p = c / total
            ent -= p * math.log2(p)
    return round(ent, 4)


def _pretty_domain_label(domain_slug: str) -> str:
    clean = str(domain_slug or "").replace("domain:", "").strip()
    return f"Dominio:{clean}"


def _pretty_cv_label(topic_slug: str) -> str:
    clean = str(topic_slug or "").replace("cv:", "").strip()
    return f"ChronoVision:{clean}"


def _pretty_mech_label(mech_slug: str) -> str:
    clean = str(mech_slug or "").replace("mech:", "").replace("effect:", "").strip()
    return f"Mecanismo:{clean}"


class AkashicRecompiler:
    """
    Recompila automáticamente la estructura del grafo akáshico (`knowledge_nodes`,
    `knowledge_relations`) y sintetiza hipótesis emergentes (`akashic_hypotheses`)
    en función de los patrones temporales detectados desde ChronoVisionEngine y el
    índice causal (`event_causal_tags`).
    """

    def _measure_graph_metrics(self, con: Any) -> Dict[str, Any]:
        rel_counts = con.execute(
            "SELECT relation, COUNT(*) FROM knowledge_relations GROUP BY relation"
        ).fetchall()
        total_rels = sum(int(r[1]) for r in rel_counts)
        typed_rels = sum(int(r[1]) for r in rel_counts if str(r[0]) != "asociado_con")
        node_count = int(con.execute("SELECT COUNT(*) FROM knowledge_nodes").fetchone()[0])

        # Entropía de distribución de grados de salida (mide organización topológica del grafo)
        deg_rows = con.execute(
            "SELECT source_node, COUNT(*) FROM knowledge_relations GROUP BY source_node"
        ).fetchall()
        rel_entropy = _shannon_entropy([int(r[1]) for r in rel_counts])
        deg_entropy = _shannon_entropy([int(r[1]) for r in deg_rows])
        directed_ratio = round(typed_rels / total_rels, 4) if total_rels > 0 else 0.0
        return {
            "nodes": node_count,
            "relations": total_rels,
            "typed_relations": typed_rels,
            "directed_ratio": directed_ratio,
            "relation_entropy": rel_entropy,
            "degree_entropy": deg_entropy,
        }

    def _detect_chronovision_emergent_patterns(
        self,
        con: Any,
        *,
        window_s: float = 14400.0,
        min_support: int = 2,
    ) -> Dict[str, Any]:
        """
        Analiza la secuencia temporal de artefactos/eventos ChronoVision y su co-activación
        con dominios operacionales de la Bóveda Akáshica.
        """
        # 1. Eventos ChronoVision ordenados cronológicamente con sus tags `cv:*`
        cv_rows = con.execute(
            """SELECT e.event_id, COALESCE(e.chronovision_ts, e.ts) AS eff_ts, ect.tag, ect.confidence
               FROM event_temporal_embeddings e
               JOIN event_causal_tags ect ON ect.event_id = e.event_id
               WHERE ect.tag LIKE 'cv:%'
               ORDER BY eff_ts ASC, e.event_id ASC"""
        ).fetchall()

        topic_counts: Counter = Counter()
        topic_last_ts: Dict[str, float] = {}
        timeline: List[Tuple[int, float, str]] = []
        seen_ev_topic: Set[Tuple[int, str]] = set()
        for eid, eff_ts, tag, _conf in cv_rows:
            topic = str(tag)[3:]
            if not topic:
                continue
            key_et = (int(eid), topic)
            if key_et in seen_ev_topic:
                continue
            seen_ev_topic.add(key_et)
            ts_f = float(eff_ts or 0.0)
            topic_counts[topic] += 1
            topic_last_ts[topic] = max(topic_last_ts.get(topic, 0.0), ts_f)
            timeline.append((int(eid), ts_f, topic))

        # 2. Transiciones temporales dirigidas C_i -> C_j dentro de `window_s`
        transitions: Counter = Counter()
        transition_deltas: Dict[Tuple[str, str], List[float]] = defaultdict(list)
        for i in range(len(timeline) - 1):
            _e1, t1, top1 = timeline[i]
            _e2, t2, top2 = timeline[i + 1]
            dt = t2 - t1
            if top1 != top2 and 0.0 <= dt <= float(window_s):
                transitions[(top1, top2)] += 1
                transition_deltas[(top1, top2)].append(dt)

        significant_transitions: List[Dict[str, Any]] = []
        total_trans = max(1, sum(transitions.values()))
        total_topics = max(1, sum(topic_counts.values()))
        for (src_t, tgt_t), cnt in transitions.most_common(24):
            if cnt < max(1, int(min_support)):
                continue
            p_xy = cnt / total_trans
            p_x = topic_counts[src_t] / total_topics
            p_y = topic_counts[tgt_t] / total_topics
            pmi = math.log2(max(1e-6, p_xy / max(1e-9, p_x * p_y)))
            avg_dt = sum(transition_deltas[(src_t, tgt_t)]) / max(1, len(transition_deltas[(src_t, tgt_t)]))
            significant_transitions.append({
                "source_topic": src_t,
                "target_topic": tgt_t,
                "count": int(cnt),
                "pmi": round(pmi, 3),
                "avg_delta_s": round(avg_dt, 1),
            })

        # 3. Co-activación temporal ChronoVision <-> dominios operacionales de la bóveda
        #    Calculamos qué dominios ocurren en eventos no-chronovision cercanos en tiempo (+- window_s/2)
        half_win = max(600.0, float(window_s) * 0.5)
        domain_events = con.execute(
            """SELECT e.event_id, e.ts, ect.tag
               FROM event_temporal_embeddings e
               JOIN event_causal_tags ect ON ect.event_id = e.event_id
               WHERE ect.tag LIKE 'domain:%' AND COALESCE(e.sync_source, 'vault') != 'chronovision'
               ORDER BY e.ts ASC"""
        ).fetchall()

        resonance_counts: Counter = Counter()
        if timeline and domain_events:
            # Barrido two-pointer O(|timeline| + |domain_events|) — sub-milisegundo sin O(N^2)
            j_start = 0
            n_dom = len(domain_events)
            for _eid, cv_ts, cv_topic in timeline:
                low_t = cv_ts - half_win
                high_t = cv_ts + half_win
                while j_start < n_dom and float(domain_events[j_start][1]) < low_t:
                    j_start += 1
                j = j_start
                doms_in_window: Set[str] = set()
                while j < n_dom and float(domain_events[j][1]) <= high_t:
                    doms_in_window.add(str(domain_events[j][2]))
                    j += 1
                for d_tag in doms_in_window:
                    resonance_counts[(cv_topic, d_tag)] += 1

        temporal_resonances: List[Dict[str, Any]] = []
        for (cv_topic, dom_tag), cnt in resonance_counts.most_common(24):
            if cnt >= max(1, int(min_support)):
                temporal_resonances.append({
                    "topic": cv_topic,
                    "domain_tag": dom_tag,
                    "coactivations": int(cnt),
                })

        # 4. Co-ocurrencia estructural entre dominios/mecanismos dentro del índice causal
        dom_total_rows = con.execute(
            """SELECT tag, COUNT(DISTINCT event_id)
               FROM event_causal_tags
               WHERE tag LIKE 'domain:%'
               GROUP BY tag"""
        ).fetchall()
        dom_counts = {str(r[0]): int(r[1]) for r in dom_total_rows}
        total_tagged_ev = max(
            1,
            int(con.execute("SELECT COUNT(DISTINCT event_id) FROM event_causal_tags").fetchone()[0]),
        )

        cooc_rows = con.execute(
            """SELECT a.tag, b.tag, COUNT(*) AS cooc
               FROM event_causal_tags a
               JOIN event_causal_tags b ON a.event_id = b.event_id AND a.tag < b.tag
               WHERE a.tag LIKE 'domain:%' AND b.tag LIKE 'domain:%'
               GROUP BY a.tag, b.tag
               HAVING cooc >= ?
               ORDER BY cooc DESC
               LIMIT 30""",
            (max(2, int(min_support)),),
        ).fetchall()

        domain_couplings: List[Dict[str, Any]] = []
        for tag_a, tag_b, cooc in cooc_rows:
            ca = max(1, dom_counts.get(str(tag_a), 1))
            cb = max(1, dom_counts.get(str(tag_b), 1))
            p_ab = int(cooc) / total_tagged_ev
            pmi = math.log2(max(1e-6, p_ab / max(1e-9, (ca / total_tagged_ev) * (cb / total_tagged_ev))))
            if pmi >= 0.05 or int(cooc) >= 15:
                domain_couplings.append({
                    "domain_a": str(tag_a),
                    "domain_b": str(tag_b),
                    "cooccurrences": int(cooc),
                    "pmi": round(pmi, 3),
                })

        return {
            "chronovision_topics": [
                {
                    "topic": topic,
                    "count": int(cnt),
                    "last_ts": float(topic_last_ts.get(topic, 0.0)),
                }
                for topic, cnt in topic_counts.most_common(24)
            ],
            "transitions": significant_transitions,
            "temporal_resonances": temporal_resonances,
            "domain_couplings": domain_couplings,
            "timeline_length": len(timeline),
        }

    def _synthesize_emergent_hypotheses(
        self,
        con: Any,
        *,
        recompile_id: str,
        now: float,
        max_hypotheses: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        Descubrimiento zero-shot de hipótesis emergentes mediante cierre de triángulos
        causales abiertos (A --[r1]--> B --[r2]--> C donde aún no existe arista directa A -> C).
        """
        rows = con.execute(
            """SELECT source_node, relation, target_node, COALESCE(weight, 1.0)
               FROM knowledge_relations
               WHERE relation != 'asociado_con'
               ORDER BY weight DESC
               LIMIT 300"""
        ).fetchall()

        adj: Dict[str, List[Tuple[str, str, float]]] = defaultdict(list)
        direct_pairs: Set[Tuple[str, str]] = set()
        for s_n, rel_n, t_n, w_f in rows:
            sn = str(s_n)
            tn = str(t_n)
            rn = str(rel_n)
            wf = float(w_f or 1.0)
            adj[sn].append((rn, tn, wf))
            direct_pairs.add((normalize_causal_key(sn), normalize_causal_key(tn)))

        candidates: List[Dict[str, Any]] = []
        seen_ac: Set[Tuple[str, str]] = set()

        for node_a, edges_ab in adj.items():
            ak = normalize_causal_key(node_a)
            if not ak:
                continue
            for rel1, node_b, w_ab in edges_ab[:10]:
                bk = normalize_causal_key(node_b)
                if not bk or bk == ak:
                    continue
                for rel2, node_c, w_bc in adj.get(node_b, ())[:10]:
                    ck = normalize_causal_key(node_c)
                    if not ck or ck == ak or ck == bk:
                        continue
                    # Exigir hueco estructural real (sin enlace directo previo A -> C)
                    if (ak, ck) in direct_pairs or (ak, ck) in seen_ac:
                        continue
                    seen_ac.add((ak, ck))

                    cv_anchor = ""
                    for cand_lbl in (node_a, node_b, node_c):
                        if cand_lbl.startswith("ChronoVision:"):
                            cv_anchor = cand_lbl
                            break
                    is_cross_type = (node_a.split(":")[0] != node_c.split(":")[0])
                    min_w = max(0.1, min(w_ab, w_bc))
                    novelty = 0.46 + 0.14 * math.log1p(min_w)
                    if is_cross_type:
                        novelty += 0.14
                    if cv_anchor:
                        novelty += 0.12
                    if rel1 != rel2:
                        novelty += 0.05
                    novelty = round(min(0.98, novelty), 4)

                    rel_path = f"{rel1} -> {rel2}"
                    statement = (
                        f"Hipótesis emergente (puente via {node_b}): "
                        f"{node_a} podría modular o anticipar {node_c} "
                        f"mediante la cadena causal [{node_a} --({rel1})--> {node_b} --({rel2})--> {node_c}]."
                    )
                    h_sig = hashlib.blake2b(
                        f"{ak}|{bk}|{ck}|{rel1}|{rel2}".encode("utf-8"),
                        digest_size=8,
                    ).hexdigest()
                    candidates.append({
                        "hypothesis_id": f"hyp_{h_sig}",
                        "recompile_id": recompile_id,
                        "ts": now,
                        "source_concept": node_a,
                        "bridge_concept": node_b,
                        "target_concept": node_c,
                        "relation_path": rel_path,
                        "statement": statement,
                        "novelty_score": novelty,
                        "support_count": max(1, int(round(min_w))),
                        "chronovision_anchor": cv_anchor,
                        "status": "PROPOSED",
                        "meta": {
                            "w_ab": round(w_ab, 3),
                            "w_bc": round(w_bc, 3),
                            "cross_type": is_cross_type,
                        },
                    })

        candidates.sort(key=lambda h: (h["novelty_score"], bool(h["chronovision_anchor"]), h["support_count"]), reverse=True)
        return candidates[: max(1, int(max_hypotheses))]

    def recompile(
        self,
        vault: Any,
        *,
        trigger_source: str = "chronovision",
        min_support: int = 2,
        window_s: float = 14400.0,
        max_nodes: int = 24,
        max_hypotheses: int = 10,
        prune_stale_below: float = 0.0,
        sync_incremental: bool = True,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Ejecuta un ciclo completo e idempotente de recompilación auto-organizadora sobre `vault`.
        """
        t0 = time.perf_counter()
        now = time.time()
        iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        recompile_id = f"recomp_{int(now)}_{hashlib.blake2b(f'{now}:{trigger_source}'.encode(), digest_size=3).hexdigest()}"

        # Etapa 1: asegurar sincronización incremental del índice temporal/causal antes de recompilar
        sync_stats: Dict[str, Any] = {}
        if sync_incremental and not dry_run:
            try:
                bf_emb = vault.backfill_temporal_embeddings(limit=500)
                bf_cau = vault.backfill_causal_index(limit=1000)
                sync_stats = {
                    "embeddings_backfilled": int(bf_emb.get("indexed", 0)),
                    "causal_events_tagged": int(bf_cau.get("events_tagged", 0)),
                }
            except Exception:
                pass

        nodes_promoted = 0
        relations_compiled = 0
        relations_pruned = 0
        hypotheses: List[Dict[str, Any]] = []

        with vault._lock:
            con = vault._connect()
            try:
                metrics_before = self._measure_graph_metrics(con)
                emergent = self._detect_chronovision_emergent_patterns(
                    con,
                    window_s=window_s,
                    min_support=min_support,
                )

                promoted_node_records: List[Tuple[str, str, str, str, int, float]] = []
                compiled_rel_records: List[Tuple[str, str, str, float, str]] = []

                # Etapa 2A: Promover patrones ChronoVision emergentes + sus mecanismos/efectos ontológicos
                for item in emergent["chronovision_topics"][: max(1, int(max_nodes // 2))]:
                    topic = item["topic"]
                    cnt = int(item["count"])
                    if cnt < max(1, int(min_support)):
                        continue
                    cv_lbl = _pretty_cv_label(topic)
                    spec = CHRONOVISION_CAUSAL_ONTOLOGY.get(topic, {})
                    dom = str(spec.get("domain") or "chronovision_dynamics")
                    mech = str(spec.get("mechanism") or topic)
                    eff = str(spec.get("effect") or "emergent_order")
                    weight = round(min(40.0, 1.5 + 1.8 * math.log1p(cnt)), 3)
                    summary = (
                        f"Patrón temporal emergente de ChronoVision ({cnt} apariciones): "
                        f"mecanismo {mech} -> efecto {eff} en dominio {dom}."
                    )
                    attrs = json.dumps(
                        {"origin": "akashic_recompiler", "tag": f"cv:{topic}", "support": cnt, "domain": dom},
                        ensure_ascii=False,
                    )
                    promoted_node_records.append(("chronovision_pattern", cv_lbl, summary, attrs, cnt, weight))

                    # Promover nodo de mecanismo/efecto causal y su arista dirigida
                    eff_lbl = _pretty_mech_label(eff)
                    eff_summary = f"Efecto/mecanismo causal compilado automáticamente desde ChronoVision ({topic} -> {eff})."
                    eff_attrs = json.dumps(
                        {"origin": "akashic_recompiler", "tag": f"effect:{eff}", "domain": dom},
                        ensure_ascii=False,
                    )
                    promoted_node_records.append(("causal_mechanism", eff_lbl, eff_summary, eff_attrs, cnt, round(weight * 0.85, 3)))
                    compiled_rel_records.append((
                        cv_lbl,
                        "causa",
                        eff_lbl,
                        round(min(10.0, 0.85 + 0.35 * math.log1p(cnt)), 3),
                        json.dumps({"origin": "akashic_recompiler", "recompile_id": recompile_id, "support": cnt}, ensure_ascii=False),
                    ))

                # Etapa 2B: Compilar transiciones temporales ChronoVision C_i --[precede_a]--> C_j
                for tr in emergent["transitions"]:
                    src_lbl = _pretty_cv_label(tr["source_topic"])
                    tgt_lbl = _pretty_cv_label(tr["target_topic"])
                    w_tr = round(min(10.0, 0.75 + 0.4 * math.log1p(tr["count"]) + max(0.0, tr["pmi"] * 0.2)), 3)
                    compiled_rel_records.append((
                        src_lbl,
                        "precede_a",
                        tgt_lbl,
                        w_tr,
                        json.dumps({
                            "origin": "akashic_recompiler",
                            "recompile_id": recompile_id,
                            "count": tr["count"],
                            "pmi": tr["pmi"],
                            "avg_delta_s": tr["avg_delta_s"],
                        }, ensure_ascii=False),
                    ))

                # Etapa 2C: Compilar resonancias temporales ChronoVision <-> Dominios Operacionales
                for res_item in emergent["temporal_resonances"][:16]:
                    cv_lbl = _pretty_cv_label(res_item["topic"])
                    dom_lbl = _pretty_domain_label(res_item["domain_tag"])
                    cnt = int(res_item["coactivations"])
                    dom_attrs = json.dumps(
                        {"origin": "akashic_recompiler", "tag": res_item["domain_tag"], "support": cnt},
                        ensure_ascii=False,
                    )
                    promoted_node_records.append((
                        "emergent_domain",
                        dom_lbl,
                        f"Dominio causal emergente auto-organizado en la Bóveda Akáshica ({res_item['domain_tag']}).",
                        dom_attrs,
                        cnt,
                        round(min(30.0, 1.2 + 1.4 * math.log1p(cnt)), 3),
                    ))
                    compiled_rel_records.append((
                        cv_lbl,
                        "resonancia_temporal",
                        dom_lbl,
                        round(min(10.0, 0.70 + 0.35 * math.log1p(cnt)), 3),
                        json.dumps({"origin": "akashic_recompiler", "recompile_id": recompile_id, "coactivations": cnt}, ensure_ascii=False),
                    ))

                # Etapa 2D: Compilar acoplamientos causales entre dominios operacionales (PMI + co-ocurrencia)
                for dc in emergent["domain_couplings"][:16]:
                    da = _pretty_domain_label(dc["domain_a"])
                    db = _pretty_domain_label(dc["domain_b"])
                    cooc = int(dc["cooccurrences"])
                    for d_lbl, d_tag in ((da, dc["domain_a"]), (db, dc["domain_b"])):
                        promoted_node_records.append((
                            "emergent_domain",
                            d_lbl,
                            f"Clúster de dominio causal auto-organizado ({d_tag}, co-ocurrencia={cooc}).",
                            json.dumps({"origin": "akashic_recompiler", "tag": d_tag, "support": cooc}, ensure_ascii=False),
                            cooc,
                            round(min(35.0, 1.5 + 1.5 * math.log1p(cooc)), 3),
                        ))
                    w_dc = round(min(12.0, 0.80 + 0.45 * math.log1p(cooc) + max(0.0, dc["pmi"] * 0.25)), 3)
                    compiled_rel_records.append((
                        da,
                        "acoplado_causalmente",
                        db,
                        w_dc,
                        json.dumps({
                            "origin": "akashic_recompiler",
                            "recompile_id": recompile_id,
                            "cooccurrences": cooc,
                            "pmi": dc["pmi"],
                        }, ensure_ascii=False),
                    ))

                # Deduplicar nodos promovidos preservando mayor peso
                unique_nodes: Dict[str, Tuple[str, str, str, str, int, float]] = {}
                for rec in promoted_node_records:
                    prev = unique_nodes.get(rec[1])
                    if prev is None or rec[5] > prev[5]:
                        unique_nodes[rec[1]] = rec

                # Deduplicar relaciones compiladas preservando mayor peso
                unique_rels: Dict[Tuple[str, str, str], Tuple[str, str, str, float, str]] = {}
                for rrec in compiled_rel_records:
                    rkey = (rrec[0], rrec[1], rrec[2])
                    prev_r = unique_rels.get(rkey)
                    if prev_r is None or rrec[3] > prev_r[3]:
                        unique_rels[rkey] = rrec

                if not dry_run:
                    for ntype, name, summary, attrs, mcount, weight in list(unique_nodes.values())[: max(4, int(max_nodes) * 2)]:
                        con.execute(
                            """INSERT INTO knowledge_nodes (
                                node_type, name, summary, attributes, mention_count, weight, created_ts, updated_ts
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(name) DO UPDATE SET
                                summary = excluded.summary,
                                attributes = excluded.attributes,
                                mention_count = MAX(knowledge_nodes.mention_count, excluded.mention_count),
                                weight = MAX(knowledge_nodes.weight, excluded.weight),
                                updated_ts = excluded.updated_ts""",
                            (ntype, name, summary, attrs, mcount, weight, now, now),
                        )
                        nodes_promoted += 1

                    for src_n, rel_n, tgt_n, w_val, meta_j in unique_rels.values():
                        con.execute(
                            """INSERT INTO knowledge_relations (
                                source_node, relation, target_node, weight, created_ts, meta
                            ) VALUES (?, ?, ?, ?, ?, ?)
                            ON CONFLICT(source_node, relation, target_node) DO UPDATE SET
                                weight = MAX(knowledge_relations.weight, excluded.weight),
                                meta = excluded.meta""",
                            (src_n, rel_n, tgt_n, w_val, now, meta_j),
                        )
                        relations_compiled += 1

                    # Poda sináptica opcional (conservadora: solo aristas no-protegidas debajo del umbral explícito)
                    if float(prune_stale_below) > 0.0:
                        cur_p = con.execute(
                            """DELETE FROM knowledge_relations
                               WHERE relation = 'asociado_con' AND weight < ?
                                 AND source_node NOT IN ({})
                                 AND target_node NOT IN ({})""".format(
                                ",".join("?" for _ in _PROTECTED_CORE_NODES),
                                ",".join("?" for _ in _PROTECTED_CORE_NODES),
                            ),
                            (float(prune_stale_below), *_PROTECTED_CORE_NODES, *_PROTECTED_CORE_NODES),
                        )
                        relations_pruned = int(cur_p.rowcount or 0)

                    # Etapa 3: Sintetizar hipótesis emergentes zero-shot sobre el grafo recompilado
                    hypotheses = self._synthesize_emergent_hypotheses(
                        con,
                        recompile_id=recompile_id,
                        now=now,
                        max_hypotheses=max_hypotheses,
                    )
                    for hyp in hypotheses:
                        con.execute(
                            """INSERT INTO akashic_hypotheses (
                                hypothesis_id, recompile_id, ts, source_concept, bridge_concept,
                                target_concept, relation_path, statement, novelty_score,
                                support_count, chronovision_anchor, status, meta
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(hypothesis_id) DO UPDATE SET
                                recompile_id = excluded.recompile_id,
                                ts = excluded.ts,
                                novelty_score = MAX(akashic_hypotheses.novelty_score, excluded.novelty_score),
                                support_count = MAX(akashic_hypotheses.support_count, excluded.support_count)""",
                            (
                                hyp["hypothesis_id"],
                                hyp["recompile_id"],
                                hyp["ts"],
                                hyp["source_concept"],
                                hyp["bridge_concept"],
                                hyp["target_concept"],
                                hyp["relation_path"],
                                hyp["statement"],
                                hyp["novelty_score"],
                                hyp["support_count"],
                                hyp["chronovision_anchor"],
                                hyp["status"],
                                json.dumps(hyp["meta"], ensure_ascii=False),
                            ),
                        )

                    con.commit()
                    metrics_after = self._measure_graph_metrics(con)
                    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

                    summary_txt = (
                        f"Recompilación Akáshica ({trigger_source}): "
                        f"{len(emergent['chronovision_topics'])} patrones ChronoVision, "
                        f"{nodes_promoted} nodos promovidos, {relations_compiled} aristas compiladas, "
                        f"{len(hypotheses)} hipótesis emergentes (ratio dirigido "
                        f"{metrics_before['directed_ratio']:.2%} -> {metrics_after['directed_ratio']:.2%})."
                    )
                    details_obj = {
                        "metrics_before": metrics_before,
                        "metrics_after": metrics_after,
                        "sync_stats": sync_stats,
                        "chronovision_topics_count": len(emergent["chronovision_topics"]),
                        "transitions_count": len(emergent["transitions"]),
                        "resonances_count": len(emergent["temporal_resonances"]),
                        "domain_couplings_count": len(emergent["domain_couplings"]),
                    }
                    con.execute(
                        """INSERT INTO akashic_recompilations (
                            recompile_id, ts, iso, trigger_source, chronovision_patterns_detected,
                            nodes_promoted, relations_compiled, hypotheses_generated, relations_pruned,
                            entropy_before, entropy_after, elapsed_ms, summary, details_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            recompile_id,
                            now,
                            iso,
                            str(trigger_source),
                            len(emergent["chronovision_topics"]),
                            nodes_promoted,
                            relations_compiled,
                            len(hypotheses),
                            relations_pruned,
                            metrics_before["relation_entropy"],
                            metrics_after["relation_entropy"],
                            elapsed_ms,
                            summary_txt,
                            json.dumps(details_obj, ensure_ascii=False),
                        ),
                    )
                    con.execute("PRAGMA optimize")
                    con.commit()
                else:
                    nodes_promoted = len(unique_nodes)
                    relations_compiled = len(unique_rels)
                    hypotheses = self._synthesize_emergent_hypotheses(
                        con,
                        recompile_id=recompile_id,
                        now=now,
                        max_hypotheses=max_hypotheses,
                    )
                    metrics_after = metrics_before
                    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    summary_txt = f"[DRY-RUN] {nodes_promoted} nodos y {relations_compiled} aristas candidatos."
            finally:
                con.close()

        return {
            "ok": True,
            "recompile_id": recompile_id,
            "iso": iso,
            "trigger_source": trigger_source,
            "dry_run": bool(dry_run),
            "chronovision_patterns_detected": len(emergent["chronovision_topics"]),
            "transitions_detected": len(emergent["transitions"]),
            "temporal_resonances_detected": len(emergent["temporal_resonances"]),
            "domain_couplings_detected": len(emergent["domain_couplings"]),
            "nodes_promoted": nodes_promoted,
            "relations_compiled": relations_compiled,
            "relations_pruned": relations_pruned,
            "hypotheses_generated": len(hypotheses),
            "hypotheses": hypotheses,
            "metrics_before": metrics_before,
            "metrics_after": metrics_after,
            "sync_stats": sync_stats,
            "summary": summary_txt,
            "elapsed_ms": elapsed_ms,
        }
