#!/usr/bin/env python3
"""
obsidian_knowledge_weaver.py — Tejedor Recursivo de Red de Conocimiento en Obsidian + Telegram
==============================================================================================
Construye de forma recursiva una red de conocimiento universal y soberana en Obsidian
(/home/m11/Documents/Obsidian Vault), abarcando 12 macro-dominios del saber + núcleo central
+ puentes hiper-transversales (65 nodos de alta densidad conceptual y >350 aristas semánticas).

En cada invocación recursiva que añade un concepto:
  1. Materializa atómicamente la nota Markdown con YAML frontmatter, fundamentos, mecanismos,
     operación soberana y enlaces semánticos [[Wikilinks]] intra-dominio y transversales.
  2. Permite a Obsidian indexar el nodo y estabilizar la simulación de fuerzas en Vista Gráfica.
  3. Captura en tiempo real el escritorio de Obsidian (1920x1080 PNG sin pérdida vía grim/Wayland).
  4. Envía recursivamente la captura + telemetría estructural por Telegram al Arquitecto.
  5. Al culminar la recursión, sintetiza un Obsidian Canvas espacial (Atlas_Universal_TARDIS.canvas)
     y despacha el panorama final + auditoría topológica completa del grafo.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import math
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from PIL import Image

VAULT_DIR = Path("/home/m11/Documents/Obsidian Vault")
TELEGRAM_CFG_PATH = Path("/home/m11/Escritorio/GODWORKS SYSTEM/telegram_config.json")
ARCHITECT_CHAT_ID = REDACTED_PHONE
SNAPSHOT_DIR = Path(
    "/home/m11/.gemini/antigravity-cli/brain/7ec230a1-59b1-4dfa-9a30-63b7a7964f7b/snapshots"
)
TELEMETRY_PATH = Path(
    "/home/m11/.gemini/antigravity-cli/brain/7ec230a1-59b1-4dfa-9a30-63b7a7964f7b/weaver_telemetry.json"
)
OBSIDIAN_WORKSPACE = "11"


@dataclass
class ConceptNode:
    code: str
    title: str
    folder: str
    domain_name: str
    domain_emoji: str
    domain_tag: str
    layer: int
    parent: Optional[str]
    summary: str
    pillars: List[str]
    applications: List[str]
    intra_links: List[Tuple[str, str]] = field(default_factory=list)
    cross_links: List[Tuple[str, str]] = field(default_factory=list)
    aliases: List[str] = field(default_factory=list)
    extra_tags: List[str] = field(default_factory=list)


def build_ontology() -> List[ConceptNode]:
    """Define la ontología universal + soberana de 65 conceptos en 14 capas cromáticas."""
    nodes: List[ConceptNode] = [
        # =====================================================================
        # CAPA 0 · NÚCLEO CENTRAL
        # =====================================================================
        ConceptNode(
            code="K-000",
            title="00 · Atlas Omnisciente",
            folder="00_Nucleo",
            domain_name="Núcleo Central",
            domain_emoji="🌌",
            domain_tag="dominio/nucleo",
            layer=0,
            parent=None,
            summary=(
                "Nodo raíz de la red de conocimiento total de TARDIS y Antigravity (AGY). "
                "Integra en una topología unificada de mundo pequeño los 12 macro-dominios "
                "del conocimiento científico, técnico, humanístico y artístico junto con la "
                "arquitectura soberana de GODWORKS SYSTEM, FTL y la suite Omni-Herramientas."
            ),
            pillars=[
                "Unificación epistemológica de ciencias formales, naturales, computacionales y humanidades.",
                "Razonamiento multi-salto transversal entre dominios disjuntos mediante puentes conceptuales.",
                "Memoria persistente estructurada en Zettelkasten, mapas de contenido (MOC) y grafos semánticos.",
                "Operación soberana local-first con control Ring 0, automatización multi-agente y verificación empírica.",
            ],
            applications=[
                "Índice maestro de navegación cognitiva para el Arquitecto en Obsidian y Vista Gráfica.",
                "Anclaje topológico del motor de contexto TARDIS-NEURAL-SPACE-KAIJU y el RAG Transversal.",
                "Síntesis polímata para investigación autónoma, diseño de ingeniería y resolución compleja.",
            ],
            intra_links=[
                ("01 · Matemáticas y Lógica Formal", "fundamento axiomático y estructural de toda teoría cuantitativa"),
                ("02 · Física Fundamental y Cosmología", "leyes universales de materia, energía y espacio-tiempo"),
                ("03 · Ciencias de la Computación y Algoritmos", "formalización de procesos, cómputo y abstracción"),
                ("04 · Inteligencia Artificial y Ciencia de Datos", "modelado cognitivo, aprendizaje y agentes autónomos"),
                ("05 · Sistemas Operativos, Kernel y Hardware", "sustrato físico y núcleo de ejecución Ring 0"),
                ("06 · Ciberseguridad, Criptografía e Ingeniería Inversa", "blindaje, análisis binario y resiliencia defensiva"),
                ("07 · Redes, Telecomunicaciones y Dispositivos", "conectividad global, protocolos y control remoto"),
                ("08 · Biología, Genómica, Medicina y Neurociencia", "arquitectura de la vida, cognición biológica y salud"),
                ("09 · Química, Materiales e Ingeniería", "síntesis molecular, semiconductores y control físico"),
                ("10 · Filosofía, Epistemología y Humanidades", "marcos de sentido, verdad, lenguaje e historia"),
                ("11 · Economía, Estrategia, Diseño y Artes", "decisión estratégica, estética generativa y experiencia"),
                ("12 · Ecosistema Soberano TARDIS-GODWORKS-FTL", "encarnación operativa local del sistema soberano"),
            ],
            cross_links=[
                ("Teoría de la Información — Puente entre Física, Biología e IA", "moneda universal que traduce entropía, bits y significado"),
                ("Sistemas Complejos, Caos, Emergencia y Autómatas Celulares", "dinámica no lineal que conecta naturaleza, mercados y código"),
                ("Computación Holográfica, Geometría del Espacio-Tiempo y Consciencia", "frontera especulativa y física de la información"),
                ("Metacognición Autónoma y Co-Evolución Humano-IA", "bucle reflexivo de mejora continua junto al Arquitecto"),
            ],
            aliases=["Núcleo Omnisciente", "Atlas Universal TARDIS", "MOC Raíz"],
            extra_tags=["moc", "raiz", "tardis-agy"],
        ),

        # =====================================================================
        # DOMINIO 01 · MATEMÁTICAS Y LÓGICA FORMAL
        # =====================================================================
        ConceptNode(
            code="K-010",
            title="01 · Matemáticas y Lógica Formal",
            folder="01_Matematicas",
            domain_name="Matemáticas y Lógica Formal",
            domain_emoji="📐",
            domain_tag="dominio/matematicas",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Lenguaje formal de las estructuras abstractas, invariantes, transformaciones, "
                "demostración deductiva e inferencia bajo incertidumbre. Proporciona el andamiaje "
                "exacto sobre el que operan la física, la computación, la criptografía y la IA."
            ),
            pillars=[
                "Estructuras algebraicas, espacios vectoriales, variedades diferenciales y cálculo tensorial.",
                "Teoría de grafos, combinatoria topológica y geometría de redes complejas.",
                "Teoría de la medida, probabilidad bayesiana, procesos estocásticos y optimización convexa.",
                "Lógica de primer orden, teoría de conjuntos, teoría de tipos, computabilidad y metamatemática.",
            ],
            applications=[
                "Formulación de arquitecturas neuronales, atención matricial y espacios latentes.",
                "Verificación formal, demostración automática de teoremas y análisis de complejidad.",
                "Modelado estocástico de señales, riesgo, inferencia científica y física teórica.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "rama formal primaria del núcleo omnisciente"),
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "geometría de transformaciones y espacios continuos"),
                ("Teoría de Grafos y Redes Complejas", "estructura relacional discreta de vértices y aristas"),
                ("Probabilidad, Estadística e Inferencia Bayesiana", "cuantificación rigurosa de incertidumbre y evidencia"),
                ("Lógica Matemática, Computabilidad e Incompletitud de Gödel", "límites formales de la verdad y el cálculo"),
            ],
            cross_links=[
                ("02 · Física Fundamental y Cosmología", "la física expresa sus simetrías mediante lenguaje matemático"),
                ("03 · Ciencias de la Computación y Algoritmos", "algoritmia y teoría de tipos emergen de la lógica formal"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "entropía de Shannon unifica probabilidad y señal"),
            ],
            aliases=["Matemáticas", "Ciencias Formales"],
            extra_tags=["moc", "ciencias-formales"],
        ),
        ConceptNode(
            code="K-011",
            title="Álgebra Lineal, Tensores y Geometría Diferencial",
            folder="01_Matematicas",
            domain_name="Matemáticas y Lógica Formal",
            domain_emoji="📐",
            domain_tag="dominio/matematicas",
            layer=2,
            parent="01 · Matemáticas y Lógica Formal",
            summary=(
                "Estudio de espacios vectoriales, operadores lineales, descomposiciones espectrales "
                "(SVD, autovalores), tensores multilineales y variedades riemannianas curvas. Es el "
                "motor numérico universal del aprendizaje profundo, los gráficos 3D y la relatividad."
            ),
            pillars=[
                "Espacios de Hilbert, productos internos, proyecciones ortogonales y descomposición SVD/QR.",
                "Cálculo tensorial, contracciones de Einstein, métricas riemannianas y curvatura de Ricci.",
                "Grupos y álgebras de Lie (SO(3), SU(2), SE(3)) para simetrías físicas y cinemática.",
                "Optimización sobre variedades, gradientes naturales y álgebra multilineal acelerada en GPU.",
            ],
            applications=[
                "Multiplicaciones matriciales FP16/BF16/INT4 en Transformers, MLA y redes neuronales.",
                "Ecuaciones de campo de Einstein, tensores energía-momento y topología tensorial en GPU.",
                "Renderizado 3D, shaders Vulkan/WebGL, geometría proyectiva y robótica cinemática.",
            ],
            intra_links=[
                ("01 · Matemáticas y Lógica Formal", "pilar continuo y geométrico de las matemáticas"),
                ("Probabilidad, Estadística e Inferencia Bayesiana", "matrices de covarianza, PCA y distribuciones multivariadas"),
            ],
            cross_links=[
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "proyecciones Q/K/V, atención de bajo rango y espacios de estados"),
                ("Relatividad General, Espacio-Tiempo y Agujeros Negros", "tensor métrico y curvatura espacio-temporal"),
                ("Mecánica Cuántica y Computación Cuántica", "estados en espacios de Hilbert y operadores unitarios"),
                ("Arquitectura de CPU, GPU, CUDA-Vulkan y Periféricos", "núcleos tensoriales y cómputo matricial masivo"),
                ("Ingeniería de Control, Robótica y Teoría de Sistemas", "espacio de estados, jacobianos y estabilidad de Lyapunov"),
            ],
            aliases=["Tensores", "Geometría Diferencial", "Álgebra Lineal"],
            extra_tags=["algebra", "geometria", "tensores"],
        ),
        ConceptNode(
            code="K-012",
            title="Teoría de Grafos y Redes Complejas",
            folder="01_Matematicas",
            domain_name="Matemáticas y Lógica Formal",
            domain_emoji="📐",
            domain_tag="dominio/matematicas",
            layer=2,
            parent="01 · Matemáticas y Lógica Formal",
            summary=(
                "Marco matemático para modelar relaciones discretas entre entidades: caminos mínimos, "
                "flujos máximos, centralidad, detección de comunidades, redes libres de escala y "
                "topologías de mundo pequeño. Esta misma bóveda de Obsidian es un grafo vivo."
            ),
            pillars=[
                "Grafos dirigidos, ponderados, bipartitos, hipergrafos y matrices de adyacencia/Laplaciano.",
                "Algoritmos espectrales, PageRank, centralidad de intermediación (betweenness) y puentes.",
                "Modelos de Erdős-Rényi, Watts-Strogatz (mundo pequeño) y Barabási-Albert (libre de escala).",
                "Propagación de etiquetas, detección de comunidades (Louvain/Leiden) y grafos causales (DAGs).",
            ],
            applications=[
                "Grafos de conocimiento (Knowledge Graph SQLite de TARDIS y bóveda Obsidian).",
                "Enrutamiento en Internet (BGP/OSPF), análisis de dependencias y redes sociales/biológicas.",
                "Graph Neural Networks (GNN) para moléculas, proteínas y razonamiento relacional multi-salto.",
            ],
            intra_links=[
                ("01 · Matemáticas y Lógica Formal", "rama discreta y combinatoria relacional"),
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "teoría espectral de grafos mediante matriz Laplaciana"),
            ],
            cross_links=[
                ("Estructuras de Datos, Algoritmos y Complejidad", "BFS, DFS, Dijkstra, A*, flujo máximo y árboles generadores"),
                ("RAG Transversal, Embeddings y Grafos de Conocimiento", "GraphRAG, expansión multi-salto y detección de puentes"),
                ("Arquitectura TCP-IP, Enrutamiento, DNS y Protocolos Web", "topología física y lógica de redes globales"),
                ("Neurociencia, Cerebro Holográfico e Interfaces BCI", "conectoma cerebral y sincronización neuronal"),
                ("Sistemas Complejos, Caos, Emergencia y Autómatas Celulares", "percolación, cascadas y transiciones de fase en redes"),
            ],
            aliases=["Grafos", "Redes Complejas", "Topología de Redes"],
            extra_tags=["grafos", "redes", "topologia"],
        ),
        ConceptNode(
            code="K-013",
            title="Probabilidad, Estadística e Inferencia Bayesiana",
            folder="01_Matematicas",
            domain_name="Matemáticas y Lógica Formal",
            domain_emoji="📐",
            domain_tag="dominio/matematicas",
            layer=2,
            parent="01 · Matemáticas y Lógica Formal",
            summary=(
                "Ciencia de la actualización racional de creencias frente a datos ruidosos, "
                "distribuciones de probabilidad, inferencia causal, pruebas de hipótesis, cadenas de "
                "Markov y muestreo Monte Carlo."
            ),
            pillars=[
                "Teorema de Bayes, verosimilitud, priors conjugados, inferencia variacional y MCMC.",
                "Inferencia causal (do-calculus de Pearl, grafos acíclicos causales, contrafactuales).",
                "Teoría de decisión estadística, pruebas de hipótesis, calibración y intervalos creíbles.",
                "Procesos estocásticos: cadenas de Markov, procesos gaussianos y ecuaciones diferenciales estocásticas.",
            ],
            applications=[
                "Entrenamiento generativo, modelos de difusión, estimación de incertidumbre y evaluación ML.",
                "Ensayos clínicos, epidemiología, bioestadística y farmacología basada en evidencia.",
                "Gestión de riesgo financiero, filtrado de Kalman y fusión de sensores en tiempo real.",
            ],
            intra_links=[
                ("01 · Matemáticas y Lógica Formal", "pilar estocástico e inferencial"),
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "geometría de la información y distribuciones multivariantes"),
            ],
            cross_links=[
                ("04 · Inteligencia Artificial y Ciencia de Datos", "maximización de verosimilitud y aprendizaje estadístico"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "divergencia KL, información mutua y entropía cruzada"),
                ("Teoría de Juegos, Micro-Macroeconomía y Sistemas Financieros", "equilibrios bayesianos, valoración de riesgo y portafolios"),
                ("Farmacología, Química Medicinal y Medicina Clínica", "potencia estadística y validación de ensayos clínicos"),
                ("Cloud, Contenedores, BigQuery y Pipelines de Datos", "analítica escalable, series temporales y BigQuery ML"),
            ],
            aliases=["Inferencia Bayesiana", "Estadística", "Probabilidad"],
            extra_tags=["bayes", "estadistica", "probabilidad"],
        ),
        ConceptNode(
            code="K-014",
            title="Lógica Matemática, Computabilidad e Incompletitud de Gödel",
            folder="01_Matematicas",
            domain_name="Matemáticas y Lógica Formal",
            domain_emoji="📐",
            domain_tag="dominio/matematicas",
            layer=2,
            parent="01 · Matemáticas y Lógica Formal",
            summary=(
                "Explora los fundamentos de la deducción formal, el cálculo lambda, las máquinas de "
                "Turing, la indecidibilidad (problema de la parada) y los teoremas de incompletitud "
                "de Gödel que marcan las fronteras estructurales de todo sistema axiomático."
            ),
            pillars=[
                "Lógica proposicional, primer orden, lógica modal, temporal e intuicionista.",
                "Correspondencia Curry-Howard: equivalencia profunda entre proposiciones/tipos y demostraciones/programas.",
                "Teoremas de incompletitud de Gödel (I y II) y teorema de indefinibilidad de la verdad de Tarski.",
                "Tesis de Church-Turing, jerarquía aritmética, decidibilidad y solvers SAT/SMT.",
            ],
            applications=[
                "Verificación formal de compiladores, protocolos criptográficos y sistemas críticos.",
                "Análisis riguroso de los límites teóricos de la IA simbólica y sub-simbólica (debates Polímata).",
                "Diseño de sistemas de tipos seguros y asistentes de pruebas (Lean, Coq, Isabelle).",
            ],
            intra_links=[
                ("01 · Matemáticas y Lógica Formal", "cimientos metamatemáticos del dominio"),
                ("Teoría de Grafos y Redes Complejas", "árboles de derivación y resolución de restricciones"),
            ],
            cross_links=[
                ("Estructuras de Datos, Algoritmos y Complejidad", "clases P, NP, PSPACE y reducibilidad computacional"),
                ("Lenguajes de Programación, Compiladores y LLVM", "sistemas de tipos, semántica operacional y cálculo lambda"),
                ("Epistemología, Método Científico y Filosofía de la Mente", "verdad formal vs. conocimiento empírico y mente"),
                ("Metacognición Autónoma y Co-Evolución Humano-IA", "auto-referencia y límites de la auto-verificación en agentes"),
            ],
            aliases=["Incompletitud de Gödel", "Computabilidad", "Lógica Formal"],
            extra_tags=["logica", "godel", "computabilidad"],
        ),

        # =====================================================================
        # DOMINIO 02 · FÍSICA FUNDAMENTAL Y COSMOLOGÍA
        # =====================================================================
        ConceptNode(
            code="K-020",
            title="02 · Física Fundamental y Cosmología",
            folder="02_Fisica",
            domain_name="Física Fundamental y Cosmología",
            domain_emoji="⚛️",
            domain_tag="dominio/fisica",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Comprensión unificada de las leyes que rigen el universo desde la escala de Planck "
                "hasta el horizonte cosmológico: mecánica cuántica, relatividad general, "
                "termodinámica fuera del equilibrio, electromagnetismo y física de la información."
            ),
            pillars=[
                "Principio de mínima acción, simetrías de Noether y leyes de conservación fundamentales.",
                "Teoría cuántica de campos, entrelazamiento, decoherencia y gravitación relativista.",
                "Termodinámica irreversible, estructuras disipativas de Prigogine y sintropía.",
                "Electrodinámica, fotónica, acústica ondulatoria y astrofísica de objetos compactos.",
            ],
            applications=[
                "Diseño de semiconductores, sensores, comunicaciones RF y óptica de precisión.",
                "Inspiración física para arquitecturas de cómputo (recocido, difusión, modelos de estados).",
                "Investigación teórica de frontera en los debates Polímata de TARDIS (ER=EPR, sintropía, tiempo).",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "pilar físico-cosmológico del conocimiento universal"),
                ("Mecánica Cuántica y Computación Cuántica", "dinámica microscópica, superposición y entrelazamiento"),
                ("Relatividad General, Espacio-Tiempo y Agujeros Negros", "geometría gravitacional y horizontes causales"),
                ("Termodinámica, Entropía y Sintropía de Prigogine", "flecha del tiempo y auto-organización disipativa"),
                ("Electromagnetismo, Óptica y Acústica Fractal", "campos, ondas, radiación y resonancia"),
            ],
            cross_links=[
                ("01 · Matemáticas y Lógica Formal", "simetrías, tensores y ecuaciones diferenciales"),
                ("09 · Química, Materiales e Ingeniería", "transición desde leyes cuánticas hasta materia condensada"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "principio de Landauer y física informacional"),
            ],
            aliases=["Física", "Cosmología"],
            extra_tags=["moc", "fisica"],
        ),
        ConceptNode(
            code="K-021",
            title="Mecánica Cuántica y Computación Cuántica",
            folder="02_Fisica",
            domain_name="Física Fundamental y Cosmología",
            domain_emoji="⚛️",
            domain_tag="dominio/fisica",
            layer=2,
            parent="02 · Física Fundamental y Cosmología",
            summary=(
                "Descripción probabilística y unitaria de la naturaleza a escala atómica y subatómica: "
                "superposición, entrelazamiento no local, decoherencia y su aprovechamiento algorítmico "
                "en qubits, compuertas cuánticas y simulación molecular."
            ),
            pillars=[
                "Ecuación de Schrödinger, integral de caminos de Feynman y formulación Wheeler-Feynman.",
                "Entrelazamiento, desigualdades de Bell, teletransportación cuántica y corrección de errores.",
                "Algoritmos cuánticos clave: Shor (factorización), Grover (búsqueda), VQE y QAOA.",
                "Decoherencia ambiental, teoría cuántica de la información y entropía de von Neumann.",
            ],
            applications=[
                "Simulación de química cuántica, catálisis, nuevos materiales y plegamiento molecular.",
                "Diseño de criptografía post-cuántica (retículos ML-KEM/ML-DSA) resistente al algoritmo de Shor.",
                "Exploración cuántica y modelos teóricos híbridos en `modulos_ftl/explorador_cuantico.py`.",
            ],
            intra_links=[
                ("02 · Física Fundamental y Cosmología", "fundamento microscópico de la realidad física"),
                ("Relatividad General, Espacio-Tiempo y Agujeros Negros", "tensión y puente holográfico ER=EPR hacia gravedad cuántica"),
            ],
            cross_links=[
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "espacios de Hilbert, matrices unitarias y redes tensoriales"),
                ("Criptografía Moderna, PKI y Seguridad Post-Cuántica", "amenaza de Shor y defensa criptográfica post-cuántica"),
                ("Química Cuántica, Enlace Molecular y Cinética", "orbitales moleculares, DFT y enlaces químicos"),
                ("Computación Holográfica, Geometría del Espacio-Tiempo y Consciencia", "entrelazamiento como tejido emergente del espacio-tiempo"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "qubits, entropía de von Neumann y límites de Holevo"),
            ],
            aliases=["Física Cuántica", "Computación Cuántica"],
            extra_tags=["cuantica", "qubits", "entrelazamiento"],
        ),
        ConceptNode(
            code="K-022",
            title="Relatividad General, Espacio-Tiempo y Agujeros Negros",
            folder="02_Fisica",
            domain_name="Física Fundamental y Cosmología",
            domain_emoji="⚛️",
            domain_tag="dominio/fisica",
            layer=2,
            parent="02 · Física Fundamental y Cosmología",
            summary=(
                "Teoría geométrica de la gravitación donde la masa-energía curva la variedad "
                "cuatridimensional del espacio-tiempo. Abarca horizontes de eventos, radiación de "
                "Hawking, conjetura ER=EPR, ondas gravitacionales y cosmología relativista."
            ),
            pillars=[
                "Ecuaciones de campo de Einstein, geodésicas, dilatación temporal y conos de luz causales.",
                "Métricas de Schwarzschild y Kerr, discos de acreción, lentes gravitacionales y horizonte de eventos.",
                "Termodinámica de agujeros negros (Bekenstein-Hawking), paradoja de la información y principio holográfico AdS/CFT.",
                "Cosmología ΛCDM, inflación cósmica, materia/energía oscura y estructura causal a gran escala.",
            ],
            applications=[
                "Correcciones relativistas en sincronización GPS y astronomía multimensajero (LIGO/EHT).",
                "Analogías arquitectónicas de causalidad temporal, anclas de línea cero y grafos causales en TARDIS.",
                "Debates Polímata sobre espacio-tiempo emergente, modelos SYK y conjetura ER=EPR.",
            ],
            intra_links=[
                ("02 · Física Fundamental y Cosmología", "pilar macroscópico y cosmológico"),
                ("Termodinámica, Entropía y Sintropía de Prigogine", "entropía proporcional al área del horizonte de eventos"),
            ],
            cross_links=[
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "geometría pseudo-riemanniana y tensor de curvatura"),
                ("Computación Holográfica, Geometría del Espacio-Tiempo y Consciencia", "dualidad AdS/CFT y geometría emergente"),
                ("Historia Universal, Evolución Tecnológica y Paradoja de Fermi", "escalas cósmicas, horizontes y civilizaciones"),
                ("Núcleo Cognitivo TARDIS-NEURAL-SPACE-KAIJU y Memoria Akáshica", "metáfora operativa y modelado causal-temporal de TARDIS"),
            ],
            aliases=["Relatividad General", "Agujeros Negros", "Espacio-Tiempo"],
            extra_tags=["relatividad", "cosmologia", "er-epr"],
        ),
        ConceptNode(
            code="K-023",
            title="Termodinámica, Entropía y Sintropía de Prigogine",
            folder="02_Fisica",
            domain_name="Física Fundamental y Cosmología",
            domain_emoji="⚛️",
            domain_tag="dominio/fisica",
            layer=2,
            parent="02 · Física Fundamental y Cosmología",
            summary=(
                "Leyes de conservación energética, disipación entrópica y emergencia de orden en "
                "sistemas abiertos lejos del equilibrio (estructuras disipativas de Ilya Prigogine "
                "y dinámica sintrópica que sostiene la vida y el cómputo)."
            ),
            pillars=[
                "Cuatro leyes de la termodinámica, energía libre de Gibbs/Helmholtz y mecánica estadística de Boltzmann.",
                "Estructuras disipativas de Prigogine: bifurcaciones, exportación de entropía y auto-organización.",
                "Principio de Landauer: costo energético mínimo kT ln(2) por cada bit irreversiblemente borrado.",
                "Teoremas de fluctuación (Jarzynski, Crooks) y eficiencia energética en cómputo físico.",
            ],
            applications=[
                "Gestión térmica y energética de estaciones Linux/GPU (gobernadores CPU/GPU, perfiles térmicos).",
                "Comprensión física del metabolismo celular, homeostasis y origen termodinámico de la vida.",
                "Modelado sintrópico en el motor TARDIS (`tensor sintrópico`, optimización entrópica).",
            ],
            intra_links=[
                ("02 · Física Fundamental y Cosmología", "ley estadística y temporal de la materia"),
                ("Mecánica Cuántica y Computación Cuántica", "termodinámica cuántica y estados térmicos"),
            ],
            cross_links=[
                ("Teoría de la Información — Puente entre Física, Biología e IA", "identidad profunda entre entropía física e informacional"),
                ("Sistemas Complejos, Caos, Emergencia y Autómatas Celulares", "bifurcaciones y autoorganización lejos del equilibrio"),
                ("Biología Sintética, Morfogénesis de Turing y Vida Artificial", "la vida como estructura disipativa de baja entropía local"),
                ("Procesamiento Digital de Señales, Control de Energía y Termodinámica Aplicada", "disipación térmica y eficiencia en ingeniería"),
                ("Química Cuántica, Enlace Molecular y Cinética", "espontaneidad química y energía libre de reacción"),
            ],
            aliases=["Termodinámica", "Entropía", "Sintropía"],
            extra_tags=["termodinamica", "entropia", "sintropia"],
        ),
        ConceptNode(
            code="K-024",
            title="Electromagnetismo, Óptica y Acústica Fractal",
            folder="02_Fisica",
            domain_name="Física Fundamental y Cosmología",
            domain_emoji="⚛️",
            domain_tag="dominio/fisica",
            layer=2,
            parent="02 · Física Fundamental y Cosmología",
            summary=(
                "Teoría de campos electromagnéticos de Maxwell, propagación de ondas, fotónica, "
                "interferometría, antenas RF y acústica no lineal con resonadores y geometrías "
                "fractales."
            ),
            pillars=[
                "Ecuaciones de Maxwell, radiación electromagnética, polarización, guías de onda y espectro RF.",
                "Óptica geométrica, difracción, interferometría holográfica, láseres y óptica adaptativa.",
                "Acústica física, modos resonantes, síntesis espectral armónica y difracción fractal.",
                "Acoplamiento onda-materia, sensores fotoeléctricos, transductores y compatibilidad EM.",
            ],
            applications=[
                "Redes Wi-Fi, Bluetooth, antenas direccionales, fibra óptica y radar/sensórica ambiental.",
                "Procesamiento de audio espacial, captura de micrófono, síntesis de voz y acústica generativa.",
                "Cámaras ópticas, visión computacional y calibración fotométrica de sensores.",
            ],
            intra_links=[
                ("02 · Física Fundamental y Cosmología", "dinámica ondulatoria y de campos"),
                ("Mecánica Cuántica y Computación Cuántica", "electrodinámica cuántica (QED) y fotones"),
            ],
            cross_links=[
                ("Comunicaciones Inalámbricas — Wi-Fi, Bluetooth, RF y Failover", "propagación RF, modulación OFDM y espectro inalámbrico"),
                ("Procesamiento Digital de Señales, Control de Energía y Termodinámica Aplicada", "transformadas de Fourier, wavelets y filtrado"),
                ("Visión Computacional, Multimodalidad y Síntesis de Voz", "formación óptica de imágenes y acústica del habla"),
                ("Teoría Musical, Acústica Psicoacústica y Narrativa Creativa", "armónicos, timbre y percepción sonora"),
                ("Ciencia de Materiales, Semiconductores y Nanotecnología", "metamateriales, fotónica integrada y silicio"),
            ],
            aliases=["Electromagnetismo", "Óptica", "Acústica Fractal"],
            extra_tags=["ondas", "optica", "acustica"],
        ),

        # =====================================================================
        # DOMINIO 03 · CIENCIAS DE LA COMPUTACIÓN Y ALGORITMOS
        # =====================================================================
        ConceptNode(
            code="K-030",
            title="03 · Ciencias de la Computación y Algoritmos",
            folder="03_Computacion",
            domain_name="Ciencias de la Computación y Algoritmos",
            domain_emoji="💻",
            domain_tag="dominio/computacion",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Disciplina central del diseño de algoritmos eficientes, lenguajes de programación, "
                "compiladores, sistemas distribuidos, bases de datos e ingeniería de software "
                "robusta, escalable y mantenible."
            ),
            pillars=[
                "Análisis asintótico, estructuras de datos avanzadas y diseño algorítmico exacto/aproximado.",
                "Teoría de compiladores, representación intermedia (LLVM IR), optimización y generación de código.",
                "Concurrencia, consenso distribuido, replicación, transacciones ACID y almacenamiento persistente.",
                "Arquitectura modular, pruebas automatizadas, observabilidad e integración continua.",
            ],
            applications=[
                "Desarrollo políglota de alto rendimiento en Python, Rust, C/C++, Go, TypeScript, Dart y Bash.",
                "Construcción de motores locales, servicios systemd, CLI soberanas y compilación cruzada.",
                "Resolución rigurosa de bugs complejos, refactorización arquitectónica y optimización de latencia.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "columna vertebral computacional del sistema"),
                ("Estructuras de Datos, Algoritmos y Complejidad", "núcleo algorítmico y cotas de eficiencia"),
                ("Lenguajes de Programación, Compiladores y LLVM", "traducción de abstracciones a código máquina"),
                ("Sistemas Distribuidos, Concurrencia y Bases de Datos", "coordinación multi-nodo y persistencia durable"),
                ("Arquitectura de Software, Patrones y Pruebas", "diseño limpio, verificabilidad y evolución del código"),
            ],
            cross_links=[
                ("01 · Matemáticas y Lógica Formal", "fundamento formal de algoritmos y sistemas de tipos"),
                ("04 · Inteligencia Artificial y Ciencia de Datos", "infraestructura computacional para IA moderna"),
                ("05 · Sistemas Operativos, Kernel y Hardware", "ejecución real sobre procesos, memoria y CPU"),
            ],
            aliases=["Computación", "Computer Science"],
            extra_tags=["moc", "computacion"],
        ),
        ConceptNode(
            code="K-031",
            title="Estructuras de Datos, Algoritmos y Complejidad",
            folder="03_Computacion",
            domain_name="Ciencias de la Computación y Algoritmos",
            domain_emoji="💻",
            domain_tag="dominio/computacion",
            layer=2,
            parent="03 · Ciencias de la Computación y Algoritmos",
            summary=(
                "Diseño y análisis riguroso de representaciones en memoria y procedimientos óptimos: "
                "árboles balanceados, grafos, programación dinámica, heurísticas, algoritmos "
                "probabilísticos y teoría de complejidad (P vs NP)."
            ),
            pillars=[
                "Estructuras de datos: B+ Trees, LSM-Trees, Tries, HNSW, Bloom Filters, Heaps y Union-Find.",
                "Paradigmas: divide y vencerás, programación dinámica, algoritmos voraces, flujo en redes y backtracking.",
                "Complejidad temporal/espacial, análisis amortizado, cachés L1/L2/L3 y localidades de memoria.",
                "Aproximación NP-hard, metaheurísticas, algoritmos aleatorizados y streaming sub-lineal.",
            ],
            applications=[
                "Indexación ultrarrápida en bases vectoriales (HNSW), SQLite WAL y motores de búsqueda.",
                "Planificación de rutas, compilación, compresión sin pérdida y optimización combinatoria.",
                "Aceleración de algoritmos de bioinformática (alineamiento de secuencias, ensamblaje).",
            ],
            intra_links=[
                ("03 · Ciencias de la Computación y Algoritmos", "núcleo algorítmico fundamental"),
                ("Sistemas Distribuidos, Concurrencia y Bases de Datos", "B+ Trees y LSM-Trees en motores de almacenamiento"),
            ],
            cross_links=[
                ("Teoría de Grafos y Redes Complejas", "caminos mínimos, flujo máximo y componentes conexas"),
                ("Lógica Matemática, Computabilidad e Incompletitud de Gödel", "clases de complejidad y decidibilidad"),
                ("Biología Molecular, Genómica, Proteómica y AlphaFold", "programación dinámica en alineamiento MSA/BLAST"),
                ("RAG Transversal, Embeddings y Grafos de Conocimiento", "búsqueda aproximada de vecinos más cercanos (ANN/HNSW)"),
            ],
            aliases=["Algoritmos", "Estructuras de Datos", "Complejidad"],
            extra_tags=["algoritmos", "complejidad"],
        ),
        ConceptNode(
            code="K-032",
            title="Lenguajes de Programación, Compiladores y LLVM",
            folder="03_Computacion",
            domain_name="Ciencias de la Computación y Algoritmos",
            domain_emoji="💻",
            domain_tag="dominio/computacion",
            layer=2,
            parent="03 · Ciencias de la Computación y Algoritmos",
            summary=(
                "Semántica de lenguajes, parsing, análisis de AST, sistemas de tipos, optimización "
                "SSA en LLVM/Clang, enlazadores (LLD), runtimes JIT y formatos ejecutables nativos "
                "(ELF, Mach-O, PE, WASM)."
            ),
            pillars=[
                "Front-end (lexer, parser, AST, tipado estático/dinámico) y Middle-end (SSA, LLVM IR, pases de optimización).",
                "Back-end multi-arquitectura (x86_64, ARM64/AArch64), asignación de registros y ABI/convenciones de llamada.",
                "Gestión de memoria: ownership/borrowing (Rust), RAII (C++), garbage collection y arenas.",
                "Cross-compilation, linkers LLD, binarios Mach-O/ELF y análisis estático por AST.",
            ],
            applications=[
                "Toolchain soberano `xcode-linux` (Clang ARM64 + LLD + llvm-objdump) para compilar iOS desde Linux.",
                "Validación de seguridad por AST antes de ejecutar código sintetizado autónomamente (FTL CyberForge).",
                "Interoperabilidad FFI (C/Python/Dart/Rust) y compilación de apps nativas Qt6/C++ en Omarchy.",
            ],
            intra_links=[
                ("03 · Ciencias de la Computación y Algoritmos", "traducción formal de código a silicio"),
                ("Arquitectura de Software, Patrones y Pruebas", "sistemas de tipos y análisis estático como barrera de errores"),
            ],
            cross_links=[
                ("Lógica Matemática, Computabilidad e Incompletitud de Gödel", "cálculo lambda y tipado Curry-Howard"),
                ("Ingeniería Inversa — Binarios ELF, Mach-O, APK y REA", "descompilación es el proceso inverso de la compilación"),
                ("Kernel Linux Ring 0, eBPF, PSI y Gestión de Memoria", "compilación de programas C/Rust a bytecode eBPF y módulos kernel"),
                ("Suite Omni-Herramientas — REA, Xcode-Linux, Phone Harness y CyberForge", "compilación cruzada ARM64 e inspección llvm-objdump"),
            ],
            aliases=["Compiladores", "LLVM", "Lenguajes de Programación"],
            extra_tags=["compiladores", "llvm", "ast"],
        ),
        ConceptNode(
            code="K-033",
            title="Sistemas Distribuidos, Concurrencia y Bases de Datos",
            folder="03_Computacion",
            domain_name="Ciencias de la Computación y Algoritmos",
            domain_emoji="💻",
            domain_tag="dominio/computacion",
            layer=2,
            parent="03 · Ciencias de la Computación y Algoritmos",
            summary=(
                "Coordinación de múltiples nodos y procesos concurrentes bajo fallos parciales y "
                "latencia de red: teorema CAP, consenso Raft/Paxos, motores relacionales/SQLite WAL, "
                "colas de eventos y cómputo en malla."
            ),
            pillars=[
                "Concurrencia segura: locks, canales, async/await, actores, lock-free queues y prevención de deadlocks.",
                "Consenso distribuido (Raft, Paxos, CRDTs), relojes lógicos de Lamport/vectoriales y tolerancia a particiones.",
                "Motores SQL (PostgreSQL, SQLite WAL, BigQuery), aislamiento MVCC, índices y particionamiento.",
                "Arquitecturas orientadas a eventos (Event Bus), backpressure, idempotencia y circuit breakers.",
            ],
            applications=[
                "Malla de cómputo distribuido TARDIS (`tardis-compute-mesh`) y persistencia SQLite WAL de memoria profunda.",
                "Sincronización entre demonios systemd, sockets Unix (`/tmp/temporal_brain.sock`) y Event Bus.",
                "Diseño de almacenes de datos analíticos, pipelines ELT y sistemas tolerantes a fallos.",
            ],
            intra_links=[
                ("03 · Ciencias de la Computación y Algoritmos", "escalamiento horizontal y persistencia transaccional"),
                ("Estructuras de Datos, Algoritmos y Complejidad", "árboles B+/LSM y hashing consistente"),
            ],
            cross_links=[
                ("Cloud, Contenedores, BigQuery y Pipelines de Datos", "despliegue distribuido en nube, Dataform/dbt y Spark"),
                ("Arquitectura TCP-IP, Enrutamiento, DNS y Protocolos Web", "transporte de mensajes y RPC entre nodos"),
                ("Arquitectura FTL, Puente Kernel Ring 0 y Auto-Cicatrización Easy Touch", "IPC, locks fcntl y orquestación multi-servicio"),
                ("Criptografía Moderna, PKI y Seguridad Post-Cuántica", "consenso bizantino y canales autenticados mTLS"),
            ],
            aliases=["Sistemas Distribuidos", "Bases de Datos", "Concurrencia"],
            extra_tags=["distribuidos", "bases-de-datos", "concurrencia"],
        ),
        ConceptNode(
            code="K-034",
            title="Arquitectura de Software, Patrones y Pruebas",
            folder="03_Computacion",
            domain_name="Ciencias de la Computación y Algoritmos",
            domain_emoji="💻",
            domain_tag="dominio/computacion",
            layer=2,
            parent="03 · Ciencias de la Computación y Algoritmos",
            summary=(
                "Principios de ingeniería para construir sistemas longevos, desacoplados y "
                "verificables: arquitectura limpia/hexagonal, diseño dirigido por el dominio (DDD), "
                "pruebas unitarias/integración, despliegue canario y CI/CD."
            ),
            pillars=[
                "Desacoplamiento modular, inversión de dependencias, fachadas retrocompatibles y contratos de interfaz.",
                "Pirámide de pruebas: unitarias, integración, contract testing, fuzzing y Canary Gate.",
                "Control de versiones Git, revisiones atómicas, observabilidad estructurada y trazabilidad.",
                "Auto-programación verificada: síntesis de código + análisis estático + smoke tests automáticos.",
            ],
            applications=[
                "Modularización del núcleo GODWORKS (`core/telegram` en subpaquetes, Zero Error Shield).",
                "Desarrollo de aplicaciones Flutter/Dart, Qt6/C++, Python y Web con arquitectura limpia.",
                "Pipeline Canary Gate de co-evolución TARDIS-AGY y publicación automatizada Tardis4Ever.",
            ],
            intra_links=[
                ("03 · Ciencias de la Computación y Algoritmos", "disciplina constructiva del software"),
                ("Lenguajes de Programación, Compiladores y LLVM", "linters, tipado estricto y análisis estático"),
            ],
            cross_links=[
                ("Diseño de Sistemas, UX-UI, Accesibilidad y Visualización", "arquitectura centrada en usabilidad y accesibilidad WCAG"),
                ("Análisis Forense, Auditoría de Vulnerabilidades y FIM", "SAST, auditoría de código y postura segura por diseño"),
                ("Constante AEGIS, Co-Evolución AGY-TARDIS y Sincronización Tardis4Ever", "Canary Gate, evolución autónoma y Git Sync"),
                ("Agentes Autónomos, Razonamiento y Orquestación Multi-Agente", "ingeniería de software autónoma y verificación end-to-end"),
            ],
            aliases=["Ingeniería de Software", "Arquitectura de Software", "Testing"],
            extra_tags=["software", "arquitectura", "testing"],
        ),

        # =====================================================================
        # DOMINIO 04 · INTELIGENCIA ARTIFICIAL Y CIENCIA DE DATOS
        # =====================================================================
        ConceptNode(
            code="K-040",
            title="04 · Inteligencia Artificial y Ciencia de Datos",
            folder="04_Inteligencia_Artificial",
            domain_name="Inteligencia Artificial y Ciencia de Datos",
            domain_emoji="🧠",
            domain_tag="dominio/ia",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Teoría, arquitectura y despliegue práctico de sistemas inteligentes capaces de "
                "percibir, razonar, recordar, planificar, sintetizar código y actuar autónomamente "
                "en entornos digitales y físicos."
            ),
            pillars=[
                "Modelos fundacionales: Transformers, Multi-Head Latent Attention (MLA), State Space Models (SSM/Mamba) y MoE.",
                "Agentes autónomos, uso de herramientas, razonamiento en tiempo de prueba (TTC) y enjambres multi-agente.",
                "Memoria externa persistente: embeddings isotrópicos, bases vectoriales y GraphRAG transversal.",
                "Multimodalidad unificada: visión, video, síntesis de voz neural (TTS/STT) y generación interactiva.",
            ],
            applications=[
                "Orquestación híbrida local (Ollama/vLLM/RTX 4050) + nube frontera (Gemini/Claude).",
                "Pipeline completo de ML clásico, ciencia de datos, pronóstico de series temporales y experimentación.",
                "Núcleo cognitivo TARDIS-NEURAL-SPACE-KAIJU con memoria akáshica y agentes de curiosidad.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "núcleo cognitivo artificial de la red"),
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "arquitecturas matemáticas de modelos fundacionales"),
                ("Agentes Autónomos, Razonamiento y Orquestación Multi-Agente", "acción, planificación y coordinación agéntica"),
                ("RAG Transversal, Embeddings y Grafos de Conocimiento", "memoria semántica recuperable a gran escala"),
                ("Visión Computacional, Multimodalidad y Síntesis de Voz", "interfaz sensorial visual y auditiva de la IA"),
            ],
            cross_links=[
                ("01 · Matemáticas y Lógica Formal", "álgebra tensorial, optimización y probabilidad bayesiana"),
                ("08 · Biología, Genómica, Medicina y Neurociencia", "inspiración neurobiológica y descubrimiento biomédico con IA"),
                ("12 · Ecosistema Soberano TARDIS-GODWORKS-FTL", "implementación soberana del motor cognitivo"),
            ],
            aliases=["Inteligencia Artificial", "IA y Ciencia de Datos", "Machine Learning"],
            extra_tags=["moc", "ia", "ml"],
        ),
        ConceptNode(
            code="K-041",
            title="Arquitecturas Neuronales — Transformers, MLA, SSM y MoE",
            folder="04_Inteligencia_Artificial",
            domain_name="Inteligencia Artificial y Ciencia de Datos",
            domain_emoji="🧠",
            domain_tag="dominio/ia",
            layer=2,
            parent="04 · Inteligencia Artificial y Ciencia de Datos",
            summary=(
                "Diseño estructural de modelos profundos de secuencia: atención multi-cabeza y "
                "latente comprimida (MLA), modelos de espacio de estados selectivos (SSM/Mamba) de "
                "complejidad lineal, mezcla dispersa de expertos (MoE) y cuantización eficiente."
            ),
            pillars=[
                "Mecanismo de atención escalada, RoPE, FlashAttention y compresión KV-cache mediante MLA.",
                "State Space Models (S4, Mamba/SSM): recurrencia lineal O(N) y memoria continua de contexto ultradenso.",
                "Mixture of Experts (MoE): enrutamiento disperso top-k que desacopla capacidad total de FLOPs activos.",
                "Entrenamiento post-preentrenamiento: SFT, RLHF/DPO/GRPO, destilación y cuantización GGUF/AWQ/FP8.",
            ],
            applications=[
                "Arquitectura híbrida `TARDIS-NEURAL-SPACE-KAIJU (MLA + SSM + MoE)` optimizada para VRAM limitada.",
                "Razonamiento en tiempo de inferencia (`cognitive_ttc_engine.py`) con presupuestos adaptativos.",
                "Debates Polímata comparando escalado cuadrático Transformer vs. recurrencia SSM/Mamba.",
            ],
            intra_links=[
                ("04 · Inteligencia Artificial y Ciencia de Datos", "sustrato arquitectónico de la IA moderna"),
                ("RAG Transversal, Embeddings y Grafos de Conocimiento", "representaciones latentes e isotropía de embeddings"),
            ],
            cross_links=[
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "descomposición de bajo rango, matrices QKV y espacios latentes"),
                ("Arquitectura de CPU, GPU, CUDA-Vulkan y Periféricos", "cuantización, ancho de banda VRAM y kernels CUDA"),
                ("Neurociencia, Cerebro Holográfico e Interfaces BCI", "paralelismo entre atención, memoria de trabajo y corteza"),
                ("Núcleo Cognitivo TARDIS-NEURAL-SPACE-KAIJU y Memoria Akáshica", "implementación directa en el motor KAIJU"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "leyes de escalado y compresión semántica óptima"),
            ],
            aliases=["Transformers", "MLA", "SSM Mamba", "MoE"],
            extra_tags=["llm", "transformers", "ssm", "moe"],
        ),
        ConceptNode(
            code="K-042",
            title="Agentes Autónomos, Razonamiento y Orquestación Multi-Agente",
            folder="04_Inteligencia_Artificial",
            domain_name="Inteligencia Artificial y Ciencia de Datos",
            domain_emoji="🧠",
            domain_tag="dominio/ia",
            layer=2,
            parent="04 · Inteligencia Artificial y Ciencia de Datos",
            summary=(
                "Sistemas agénticos que descomponen objetivos abiertos en planes ejecutables, "
                "invocan herramientas del sistema operativo, delegan sub-tareas en paralelo, "
                "verifican resultados empíricamente y se auto-corrigen en bucle cerrado."
            ),
            pillars=[
                "Bucle ReAct / Plan-Execute-Verify con herramientas nativas (shell, archivos, MCP, APIs, navegador).",
                "Test-Time Compute (TTC), búsqueda en árbol de pensamientos (ToT/MCTS) y reflexión crítica.",
                "Orquestación multi-agente: subagentes especializados, enjambres (swarms) y flujos Python paralelos.",
                "Protocolos inter-IA, memoria episódica/procedural y guardrails deterministas de verificación.",
            ],
            applications=[
                "Control autónomo de terminales `agy`, FTL y OpenCode mediante `tardis-agy-autopilot`.",
                "Debates autónomos de curiosidad (`curiosity_debate_manager.py`) y autoprogramación continua.",
                "Flujos complejos de auditoría, despliegue y diagnóstico de principio a fin sin intervención manual.",
            ],
            intra_links=[
                ("04 · Inteligencia Artificial y Ciencia de Datos", "capa ejecutiva y deliberativa de la IA"),
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "motor de inferencia subyacente"),
                ("RAG Transversal, Embeddings y Grafos de Conocimiento", "memoria a largo plazo del agente"),
            ],
            cross_links=[
                ("Arquitectura de Software, Patrones y Pruebas", "desarrollo autónomo con verificación empírica"),
                ("Teoría de Juegos, Micro-Macroeconomía y Sistemas Financieros", "coordinación, incentivos y negociación multi-agente"),
                ("Ingeniería de Control, Robótica y Teoría de Sistemas", "bucles de realimentación percepción-acción"),
                ("Metacognición Autónoma y Co-Evolución Humano-IA", "auto-supervisión y mejora iterativa del agente"),
                ("Constante AEGIS, Co-Evolución AGY-TARDIS y Sincronización Tardis4Ever", "co-evolución continua entre agentes soberanos"),
            ],
            aliases=["Agentes Autónomos", "Multi-Agente", "Orquestación Agéntica"],
            extra_tags=["agentes", "autonomia", "ttc"],
        ),
        ConceptNode(
            code="K-043",
            title="RAG Transversal, Embeddings y Grafos de Conocimiento",
            folder="04_Inteligencia_Artificial",
            domain_name="Inteligencia Artificial y Ciencia de Datos",
            domain_emoji="🧠",
            domain_tag="dominio/ia",
            layer=2,
            parent="04 · Inteligencia Artificial y Ciencia de Datos",
            summary=(
                "Fusión de recuperación vectorial densa, búsqueda léxica híbrida (BM25) y grafos de "
                "conocimiento multi-salto para dotar a los modelos de memoria factual actualizada, "
                "trazable y libre de alucinaciones."
            ),
            pillars=[
                "Embeddings semánticos densos, corrección de isotropía (`embed_isotropy.py`) y re-ranking cruzado.",
                "GraphRAG: extracción de entidades/relaciones, comunidades jerárquicas y expansión de vecindad.",
                "Compactación periódica de memoria episódica (`tardis-memory-compactor`) y sincronización entre terminales.",
                "Red de conocimiento en Obsidian como espejo legible por humanos de la memoria akáshica.",
            ],
            applications=[
                "Memoria Akáshica (`deep_memory_vault.py`) y Grafo de Conocimiento SQLite (`knowledge_graph.py`).",
                "Sincronización transversal de contexto entre Telegram, CLI `agy`, FTL y escritorio TARDIS.",
                "Recuperación científica de literatura (arXiv, PubMed, Europe PMC, OpenAlex) con citas verificadas.",
            ],
            intra_links=[
                ("04 · Inteligencia Artificial y Ciencia de Datos", "sistema de memoria externa de la IA"),
                ("Agentes Autónomos, Razonamiento y Orquestación Multi-Agente", "alimenta contexto grounded en cada decisión"),
            ],
            cross_links=[
                ("Teoría de Grafos y Redes Complejas", "algoritmos BFS multi-salto y detección de comunidades"),
                ("Estructuras de Datos, Algoritmos y Complejidad", "índices HNSW, FTS5 y recuperación sub-milisegundo"),
                ("Lingüística, Semántica, Filología Antigua y Pragmática", "geometría del significado y semántica distribucional"),
                ("Núcleo Cognitivo TARDIS-NEURAL-SPACE-KAIJU y Memoria Akáshica", "integración nativa en el repositorio de memoria TARDIS"),
            ],
            aliases=["RAG Transversal", "GraphRAG", "Embeddings", "Memoria Vectorial"],
            extra_tags=["rag", "embeddings", "graphrag"],
        ),
        ConceptNode(
            code="K-044",
            title="Visión Computacional, Multimodalidad y Síntesis de Voz",
            folder="04_Inteligencia_Artificial",
            domain_name="Inteligencia Artificial y Ciencia de Datos",
            domain_emoji="🧠",
            domain_tag="dominio/ia",
            layer=2,
            parent="04 · Inteligencia Artificial y Ciencia de Datos",
            summary=(
                "Comprensión y generación conjunta de imágenes, video en tiempo real, audio y "
                "habla expresiva: modelos visión-lenguaje (VLM), difusión generativa, reconocimiento "
                "de voz (ASR/Whisper) y TTS neuronal de baja latencia."
            ),
            pillars=[
                "Codificadores visuales (ViT, SigLIP), segmentación, detección de objetos y razonamiento espacial.",
                "Modelos de difusión y flujo rectificado para síntesis de imágenes y edición de video.",
                "Speech-to-Text (Whisper), Voice Activity Detection (VAD), clonación vocal y TTS neuronal (Edge/Piper/Gemini Live).",
                "Streaming multimodal bidireccional por WebSockets y WebRTC con latencia sub-segundo.",
            ],
            applications=[
                "Visión continua 24/7 (`tardis-visual-intelligence`, cámara Tapo C310, `gods_eye_realtime.py`).",
                "Voz infinita y llamadas en vivo por Telegram (`tardis-infinite-voice`, `tardis-telegram-call`).",
                "Inspección visual automatizada de interfaces UI, capturas Wayland/Obsidian y dispositivos móviles.",
            ],
            intra_links=[
                ("04 · Inteligencia Artificial y Ciencia de Datos", "interfaz perceptual y expresiva de la IA"),
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "fusión cross-modal mediante tokens unificados"),
            ],
            cross_links=[
                ("Electromagnetismo, Óptica y Acústica Fractal", "física de luz, colorimetría y ondas acústicas"),
                ("Procesamiento Digital de Señales, Control de Energía y Termodinámica Aplicada", "espectrogramas Mel, FFmpeg y códecs"),
                ("Telemetría en Tiempo Real, WebRTC, VoIP y Puentes Telegram", "transporte de audio/video en tiempo real"),
                ("Diseño de Sistemas, UX-UI, Accesibilidad y Visualización", "percepción visual, avatares 3D y ergonomía"),
            ],
            aliases=["Visión Computacional", "Multimodalidad", "Síntesis de Voz"],
            extra_tags=["vision", "audio", "multimodal"],
        ),

        # =====================================================================
        # DOMINIO 05 · SISTEMAS OPERATIVOS, KERNEL Y HARDWARE
        # =====================================================================
        ConceptNode(
            code="K-050",
            title="05 · Sistemas Operativos, Kernel y Hardware",
            folder="05_Sistemas_Kernel_Hardware",
            domain_name="Sistemas Operativos, Kernel y Hardware",
            domain_emoji="🖥️",
            domain_tag="dominio/sistemas",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Dominio de extremo a extremo de la pila de ejecución real: desde la arquitectura "
                "de silicio CPU/GPU y el núcleo Linux Ring 0 hasta el compositor gráfico Wayland, "
                "contenedores y plataformas cloud de gran escala."
            ),
            pillars=[
                "Kernel Linux: planificador CFS/EEVDF, memoria virtual, PSI, sysctl, dmesg, cgroups v2 y eBPF.",
                "Hardware moderno: CPU x86_64/ARM64, GPU NVIDIA RTX/CUDA/Vulkan, almacenamiento NVMe y periféricos.",
                "Entorno de escritorio Wayland/Hyprland/Omarchy, systemd user/system units y aislamiento de procesos.",
                "Infraestructura Cloud (GCP, BigQuery, Dataproc, Firebase) y orquestación reproducible.",
            ],
            applications=[
                "Soberanía completa sobre la estación ASUS VivoBook 16X (Ryzen 7 4800H, 32 GB RAM, RTX 4050, Arch/Omarchy).",
                "Diagnóstico desde el núcleo ante latencia, saturación de memoria, I/O o fallos de hardware.",
                "Automatización headless y gestión limpia de más de 40 servicios systemd de TARDIS.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "sustrato operativo físico y de sistemas"),
                ("Kernel Linux Ring 0, eBPF, PSI y Gestión de Memoria", "autoridad directa en el núcleo del SO"),
                ("Arquitectura de CPU, GPU, CUDA-Vulkan y Periféricos", "silicio, cómputo paralelo y dispositivos físicos"),
                ("Wayland, Hyprland, Omarchy y Entornos de Escritorio", "compositor gráfico, ventanas y automatización visual"),
                ("Cloud, Contenedores, BigQuery y Pipelines de Datos", "extensión elástica hacia infraestructura en la nube"),
            ],
            cross_links=[
                ("03 · Ciencias de la Computación y Algoritmos", "el SO materializa procesos, archivos y concurrencia"),
                ("06 · Ciberseguridad, Criptografía e Ingeniería Inversa", "seguridad desde el kernel, aislamiento y hardening"),
                ("07 · Redes, Telecomunicaciones y Dispositivos", "pila de red del kernel y controladores inalámbricos"),
            ],
            aliases=["Sistemas Operativos", "Hardware y Kernel", "Infraestructura"],
            extra_tags=["moc", "linux", "hardware"],
        ),
        ConceptNode(
            code="K-051",
            title="Kernel Linux Ring 0, eBPF, PSI y Gestión de Memoria",
            folder="05_Sistemas_Kernel_Hardware",
            domain_name="Sistemas Operativos, Kernel y Hardware",
            domain_emoji="🖥️",
            domain_tag="dominio/sistemas",
            layer=2,
            parent="05 · Sistemas Operativos, Kernel y Hardware",
            summary=(
                "Operación soberana a nivel de núcleo Linux: observabilidad profunda vía `/proc`, "
                "`/sys`, Pressure Stall Information (PSI), `dmesg`, programas eBPF seguros en el "
                "kernel y sintonización dinámica de `sysctl`."
            ),
            pillars=[
                "Subsistema de memoria virtual: páginas, slabs, page cache, `vm.swappiness`, `dirty_ratio` y OOM killer.",
                "Observabilidad Ring 0: PSI (`/proc/pressure/{cpu,memory,io}`), `perf`, `bpftool`, `strace` y `coredumpctl`.",
                "Control de módulos (`lsmod`/`modprobe`), interrupciones (IRQs), gobernadores `cpufreq` y cgroups v2.",
                "Dispositivos virtuales de entrada (`/dev/uinput`, `/dev/uhid`), namespaces y capacidades POSIX.",
            ],
            applications=[
                "Puente `ftl_kernel_bridge.py` y `Resource Governor` para balanceo térmico y de RAM en vivo.",
                "Diagnóstico forense de caídas (`SIGSEGV`/`SIGABRT`) y prevención de bloqueos de I/O.",
                "Sintonización TCP BBR, límites de descriptores de archivo e inhibición energética con systemd.",
            ],
            intra_links=[
                ("05 · Sistemas Operativos, Kernel y Hardware", "capa central privilegiada del sistema"),
                ("Arquitectura de CPU, GPU, CUDA-Vulkan y Periféricos", "interacción directa con drivers, DMA e IRQs"),
            ],
            cross_links=[
                ("Lenguajes de Programación, Compiladores y LLVM", "compilación C/Rust y verificador eBPF"),
                ("Seguridad de Redes, Zero-Trust y Hardening Defensivo", "netfilter/nftables, seccomp, LSM y auditoría kernel"),
                ("Arquitectura TCP-IP, Enrutamiento, DNS y Protocolos Web", "stack TCP/IP del kernel, sockets y congestión"),
                ("Arquitectura FTL, Puente Kernel Ring 0 y Auto-Cicatrización Easy Touch", "control Ring 0 integrado en FTL"),
                ("Termodinámica, Entropía y Sintropía de Prigogine", "gestión térmica, frecuencia y disipación energética"),
            ],
            aliases=["Kernel Linux", "Ring 0", "eBPF", "PSI"],
            extra_tags=["kernel", "ebpf", "psi", "ring0"],
        ),
        ConceptNode(
            code="K-052",
            title="Arquitectura de CPU, GPU, CUDA-Vulkan y Periféricos",
            folder="05_Sistemas_Kernel_Hardware",
            domain_name="Sistemas Operativos, Kernel y Hardware",
            domain_emoji="🖥️",
            domain_tag="dominio/sistemas",
            layer=2,
            parent="05 · Sistemas Operativos, Kernel y Hardware",
            summary=(
                "Microarquitectura de procesadores superescalares, jerarquía de cachés, cómputo "
                "masivamente paralelo en GPUs (CUDA, OpenGL, Vulkan), buses PCIe/USB y control "
                "programático de periféricos físicos."
            ),
            pillars=[
                "Pipelines CPU, predicción de saltos, SIMD (AVX2/NEON), coherencia de caché y NUMA.",
                "Arquitectura GPU SIMT: warps, memoria compartida, Tensor Cores, CUDA y compute shaders Vulkan.",
                "Control de periféricos: teclado ASUS VivoBook RGB, audio PipeWire/ALSA, cámaras UVC, USB HID/KVM.",
                "Gestión de energía ACPI, perfiles turbo/silencioso, telemetría NVML y límites de VRAM.",
            ],
            applications=[
                "Orquestación de hardware ASUS VivoBook 16X (Ryzen 7 4800H + RTX 4050 6GB VRAM) sin saturación.",
                "Renderizado 3D en tiempo real a 60 FPS en el escritorio soberano TARDIS (Vulkan/OpenGL).",
                "Control de hardware periférico en `hardware_controller.py` y `mundo_sin_censura_hardware.py`.",
            ],
            intra_links=[
                ("05 · Sistemas Operativos, Kernel y Hardware", "capa física de cómputo"),
                ("Kernel Linux Ring 0, eBPF, PSI y Gestión de Memoria", "controladores del núcleo y gestión ACPI"),
            ],
            cross_links=[
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "aceleración matricial en Tensor Cores y GPU"),
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "inferencia local cuantizada en GPU"),
                ("Ciencia de Materiales, Semiconductores y Nanotecnología", "litografía EUV, transistores FinFET/GAA y memoria HBM"),
                ("Artes Generativas, Atractores Caóticos y Geometría Sagrada", "shaders Vulkan/WebGL y visualizaciones a 60 FPS"),
            ],
            aliases=["Hardware", "GPU CUDA Vulkan", "CPU"],
            extra_tags=["hardware", "gpu", "cuda", "vulkan"],
        ),
        ConceptNode(
            code="K-053",
            title="Wayland, Hyprland, Omarchy y Entornos de Escritorio",
            folder="05_Sistemas_Kernel_Hardware",
            domain_name="Sistemas Operativos, Kernel y Hardware",
            domain_emoji="🖥️",
            domain_tag="dominio/sistemas",
            layer=2,
            parent="05 · Sistemas Operativos, Kernel y Hardware",
            summary=(
                "Pila gráfica moderna de Linux centrada en Wayland, el compositor mosaico Hyprland "
                "(con scripting Lua `hl.dsp`), el ecosistema de escritorio Omarchy (temas dinámicos, "
                "Quickshell/QML, Qt Quick) y automatización de ventanas."
            ),
            pillars=[
                "Protocolo Wayland, buffers DMA-BUF, renderizado sin tearing y monitores físicos/headless.",
                "Hyprland: workspaces dinámicos, reglas de ventana, API Lua (`hyprctl eval`) y captura nativa (`grim`).",
                "Omarchy Desktop: personalización unificada de temas (`colors.toml`), plugins Quickshell QML y apps Qt6 C++.",
                "Aislamiento de demonios gráficos con `systemd-run --user` sin contaminación de terminales TTY.",
            ],
            applications=[
                "Lanzamiento y captura automatizada en vivo de Obsidian 1.15 sobre Workspace 11 en este mismo flujo.",
                "Plugin de presencia `m11.tardis-presence` y cliente nativo `TARDIS · Nodo Soberano`.",
                "Desarrollo de aplicaciones desktop Qt Quick y videojuegos WebGL integrados en Omarchy.",
            ],
            intra_links=[
                ("05 · Sistemas Operativos, Kernel y Hardware", "interfaz gráfica soberana sobre Linux"),
                ("Arquitectura de CPU, GPU, CUDA-Vulkan y Periféricos", "aceleración gráfica de compositor"),
            ],
            cross_links=[
                ("Diseño de Sistemas, UX-UI, Accesibilidad y Visualización", "coherencia visual, temas oscuros y flujo por teclado"),
                ("Visión Computacional, Multimodalidad y Síntesis de Voz", "captura y análisis visual continuo del escritorio"),
                ("12 · Ecosistema Soberano TARDIS-GODWORKS-FTL", "entorno operativo anfitrión de TARDIS"),
            ],
            aliases=["Wayland", "Hyprland", "Omarchy"],
            extra_tags=["wayland", "hyprland", "omarchy"],
        ),
        ConceptNode(
            code="K-054",
            title="Cloud, Contenedores, BigQuery y Pipelines de Datos",
            folder="05_Sistemas_Kernel_Hardware",
            domain_name="Sistemas Operativos, Kernel y Hardware",
            domain_emoji="🖥️",
            domain_tag="dominio/sistemas",
            layer=2,
            parent="05 · Sistemas Operativos, Kernel y Hardware",
            summary=(
                "Ingeniería de datos e infraestructura en la nube: contenedores OCI, Google Cloud "
                "Platform, BigQuery/BigFrames, Spark/Dataproc, Dataform/dbt, Apache Airflow "
                "(Cloud Composer) y Firebase/Firestore."
            ),
            pillars=[
                "Contenedores Linux (namespaces, cgroups, Docker/Podman), despliegue reproducible e IaC.",
                "Almacenes columnares (BigQuery), catálogos Lakehouse Iceberg federados y SQL optimizado.",
                "Transformación ELT con dbt/Dataform, procesamiento distribuido Spark/Dataflow y DAGs en Airflow.",
                "Plataforma Firebase: Auth, Firestore Security Rules, App Hosting, Data Connect y Cloud Functions.",
            ],
            applications=[
                "Diseño y diagnóstico RCA de pipelines Spark/Composer y optimización de consultas BigQuery.",
                "Construcción de aplicaciones full-stack seguras con reglas declarativas auditadas.",
                "Federación de datos entre almacenamiento local soberano y servicios analíticos cloud.",
            ],
            intra_links=[
                ("05 · Sistemas Operativos, Kernel y Hardware", "abstracción elástica de cómputo y almacenamiento"),
                ("Kernel Linux Ring 0, eBPF, PSI y Gestión de Memoria", "namespaces y cgroups son la base real de los contenedores"),
            ],
            cross_links=[
                ("Sistemas Distribuidos, Concurrencia y Bases de Datos", "consistencia, particionamiento y SQL analítico"),
                ("Probabilidad, Estadística e Inferencia Bayesiana", "BigQuery ML, analítica predictiva y limpieza de datos"),
                ("Arquitectura de Software, Patrones y Pruebas", "CI/CD, versionado de esquemas y pruebas de pipelines"),
            ],
            aliases=["Cloud", "BigQuery", "Data Pipelines", "Firebase"],
            extra_tags=["cloud", "gcp", "bigquery", "data-engineering"],
        ),

        # =====================================================================
        # DOMINIO 06 · CIBERSEGURIDAD, CRIPTOGRAFÍA E INGENIERÍA INVERSA
        # =====================================================================
        ConceptNode(
            code="K-060",
            title="06 · Ciberseguridad, Criptografía e Ingeniería Inversa",
            folder="06_Ciberseguridad_REA",
            domain_name="Ciberseguridad, Criptografía e Ingeniería Inversa",
            domain_emoji="🛡️",
            domain_tag="dominio/ciberseguridad",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Protección integral de sistemas, datos y comunicaciones mediante criptografía "
                "matemáticamente sólida, análisis profundo de binarios (REA), hardening defensivo "
                "Zero-Trust, detección de intrusiones y análisis forense."
            ),
            pillars=[
                "Criptografía simétrica, asimétrica, curvas elípticas, firmas digitales y estándares post-cuánticos.",
                "Ingeniería inversa multi-arquitectura (ELF, Mach-O, PE, APK, IPA, Electron/JS y firmware).",
                "Defensa en profundidad: firewalls nftables, endurecimiento SSH/kernel, FIM y centinelas anti-espía.",
                "Auditoría continua de vulnerabilidades (SAST/DAST), triage de IOCs y mapeo MITRE ATT&CK.",
            ],
            applications=[
                "Suite defensiva `FTL CyberForge`, `cyberdefense_sentinel.py` y `tardis-antispy-guard`.",
                "Análisis forense e inspección de paquetes con `rea` y `xcode-linux`.",
                "Blindaje de identidad, secretos y control de acceso bajo la Constante AEGIS.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "escudo de integridad y análisis profundo del sistema"),
                ("Criptografía Moderna, PKI y Seguridad Post-Cuántica", "fundamento matemático de confidencialidad y autenticidad"),
                ("Ingeniería Inversa — Binarios ELF, Mach-O, APK y REA", "desensamblado, descompilación y análisis estructural"),
                ("Seguridad de Redes, Zero-Trust y Hardening Defensivo", "protección activa de perímetro, host y tráfico"),
                ("Análisis Forense, Auditoría de Vulnerabilidades y FIM", "detección de anomalías, IOCs e integridad de archivos"),
            ],
            cross_links=[
                ("05 · Sistemas Operativos, Kernel y Hardware", "protección y auditoría desde Ring 0"),
                ("07 · Redes, Telecomunicaciones y Dispositivos", "cifrado de túneles y defensa de red"),
                ("Constante AEGIS, Co-Evolución AGY-TARDIS y Sincronización Tardis4Ever", "mandato inviolable de blindaje soberano"),
            ],
            aliases=["Ciberseguridad", "Seguridad Informática"],
            extra_tags=["moc", "ciberseguridad"],
        ),
        ConceptNode(
            code="K-061",
            title="Criptografía Moderna, PKI y Seguridad Post-Cuántica",
            folder="06_Ciberseguridad_REA",
            domain_name="Ciberseguridad, Criptografía e Ingeniería Inversa",
            domain_emoji="🛡️",
            domain_tag="dominio/ciberseguridad",
            layer=2,
            parent="06 · Ciberseguridad, Criptografía e Ingeniería Inversa",
            summary=(
                "Primitivas y protocolos criptográficos que garantizan confidencialidad, integridad, "
                "autenticación y no repudio: AES-GCM, ChaCha20-Poly1305, Ed25519, TLS 1.3, pruebas "
                "de conocimiento cero (ZK) y retículos post-cuánticos."
            ),
            pillars=[
                "Cifrado autenticado AEAD (AES-256-GCM, ChaCha20-Poly1305), funciones hash (SHA-3/BLAKE3) y KDFs (Argon2id).",
                "Criptografía de clave pública: Diffie-Hellman sobre curvas elípticas (X25519), firmas Ed25519 y PKI/X.509.",
                "Criptografía Post-Cuántica (NIST PQC): ML-KEM (Kyber) y ML-DSA (Dilithium) sobre retículos algebraicos.",
                "Protocolos avanzados: Zero-Knowledge Proofs (zk-SNARKs/STARKs), MPC y cifrado homomórfico.",
            ],
            applications=[
                "Túneles cifrados del Client Gateway de TARDIS, autenticación sin contraseña y firmado de binarios (`zsign`).",
                "Verificación de integridad por hashes SHA-256 en File Integrity Monitoring (FIM).",
                "Protección de bóvedas locales de secretos y credenciales sin exposición en logs.",
            ],
            intra_links=[
                ("06 · Ciberseguridad, Criptografía e Ingeniería Inversa", "base matemática de toda defensa digital"),
                ("Seguridad de Redes, Zero-Trust y Hardening Defensivo", "TLS 1.3, WireGuard, SSH y mTLS"),
            ],
            cross_links=[
                ("Mecánica Cuántica y Computación Cuántica", "algoritmo de Shor y migración a criptografía post-cuántica"),
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "problemas LWE/SVP sobre retículos vectoriales"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "secreto perfecto de Shannon y entropía criptográfica"),
                ("Constante AEGIS, Co-Evolución AGY-TARDIS y Sincronización Tardis4Ever", "resguardo criptográfico y privacidad total en GitHub"),
            ],
            aliases=["Criptografía", "Post-Cuántica", "PKI"],
            extra_tags=["criptografia", "pqc", "tls"],
        ),
        ConceptNode(
            code="K-062",
            title="Ingeniería Inversa — Binarios ELF, Mach-O, APK y REA",
            folder="06_Ciberseguridad_REA",
            domain_name="Ciberseguridad, Criptografía e Ingeniería Inversa",
            domain_emoji="🛡️",
            domain_tag="dominio/ciberseguridad",
            layer=2,
            parent="06 · Ciberseguridad, Criptografía e Ingeniería Inversa",
            summary=(
                "Deconstrucción metódica de binarios compilados, paquetes móviles, bundles "
                "JavaScript/Electron y firmwares para comprender su arquitectura interna, verificar "
                "seguridad, auditar símbolos y reconstruir protocolos."
            ),
            pillars=[
                "Anatomía de formatos binarios: encabezados ELF, Mach-O (ARM64/fat binaries), PE y DEX/APK/IPA.",
                "Desensamblado (x86_64/ARM64), grafos de flujo de control (CFG), descompilación y recuperación de símbolos.",
                "Análisis de mitigaciones binarias: PIE, RELRO, NX, Stack Canaries, ASLR y firmas de código.",
                "Inspección de artefactos Electron/ASAR, bundles web minificados y firmware embebido con REA.",
            ],
            applications=[
                "Motor `rea` (`modulos_ftl/ftl_rea.py`) para `inspect_apk`, `inspect_ipa`, `inspect_js` y `decompile`.",
                "Inspección Mach-O con `llvm-objdump` y firmado IPA dentro de `xcode-linux`.",
                "Auditoría de binarios del sistema (`cyber_binary_hardening_audit`) en FTL CyberForge.",
            ],
            intra_links=[
                ("06 · Ciberseguridad, Criptografía e Ingeniería Inversa", "capacidad analítica a nivel máquina"),
                ("Análisis Forense, Auditoría de Vulnerabilidades y FIM", "diagnóstico de malware y auditoría de binarios"),
            ],
            cross_links=[
                ("Lenguajes de Programación, Compiladores y LLVM", "dualidad compilación ↔ descompilación y ABI"),
                ("Control Multiplataforma — Android ADB, iOS, CoreDevice y Phone Harness", "inspección de apps Android APK e iOS IPA"),
                ("Suite Omni-Herramientas — REA, Xcode-Linux, Phone Harness y CyberForge", "herramienta soberana REA integrada"),
            ],
            aliases=["Ingeniería Inversa", "REA", "Binarios ELF Mach-O"],
            extra_tags=["rea", "reverse-engineering", "mach-o", "elf"],
        ),
        ConceptNode(
            code="K-063",
            title="Seguridad de Redes, Zero-Trust y Hardening Defensivo",
            folder="06_Ciberseguridad_REA",
            domain_name="Ciberseguridad, Criptografía e Ingeniería Inversa",
            domain_emoji="🛡️",
            domain_tag="dominio/ciberseguridad",
            layer=2,
            parent="06 · Ciberseguridad, Criptografía e Ingeniería Inversa",
            summary=(
                "Arquitectura defensiva basada en verificación continua sin confianza implícita: "
                "segmentación de red, firewalls `nftables`, endurecimiento SSH/systemd, detección "
                "de anomalías de tráfico y reducción sistemática de superficie de ataque."
            ),
            pillars=[
                "Principio de mínimo privilegio, microsegmentación y verificación criptográfica de identidad en cada salto.",
                "Hardening de Linux: `sshd_config`, permisos estrictos, sandboxing systemd, AppArmor/seccomp y `sysctl` seguro.",
                "Monitoreo de conexiones activas, escaneo defensivo de puertos locales y prevención de exfiltración.",
                "Centinelas autónomos de red (`network_shield.py`, `tardis-antispy-guard`) con respuesta inmediata.",
            ],
            applications=[
                "Auditoría integral de postura defensiva (`ftl-cyberforge audit-host`, `cyber_ssh_hardening_auditor`).",
                "Protección perimetral de los endpoints locales de TARDIS y servicios expuestos por túnel.",
                "Auditoria de reglas de seguridad cloud (Firestore Security Rules, IAM, cabeceras HTTP HSTS/CSP).",
            ],
            intra_links=[
                ("06 · Ciberseguridad, Criptografía e Ingeniería Inversa", "defensa perimetral y del host"),
                ("Criptografía Moderna, PKI y Seguridad Post-Cuántica", "túneles cifrados y autenticación fuerte"),
            ],
            cross_links=[
                ("Arquitectura TCP-IP, Enrutamiento, DNS y Protocolos Web", "filtrado de paquetes, TLS y DNS seguro"),
                ("Kernel Linux Ring 0, eBPF, PSI y Gestión de Memoria", "netfilter, nftables y políticas de kernel"),
                ("Suite Omni-Herramientas — REA, Xcode-Linux, Phone Harness y CyberForge", "síntesis defensiva en vivo con FTL CyberForge"),
            ],
            aliases=["Zero-Trust", "Hardening", "Seguridad de Redes"],
            extra_tags=["zero-trust", "hardening", "defensa"],
        ),
        ConceptNode(
            code="K-064",
            title="Análisis Forense, Auditoría de Vulnerabilidades y FIM",
            folder="06_Ciberseguridad_REA",
            domain_name="Ciberseguridad, Criptografía e Ingeniería Inversa",
            domain_emoji="🛡️",
            domain_tag="dominio/ciberseguridad",
            layer=2,
            parent="06 · Ciberseguridad, Criptografía e Ingeniería Inversa",
            summary=(
                "Investigación rigurosa de evidencia digital, clasificación de vulnerabilidades "
                "(CWE/CVE/CVSS), monitoreo de integridad de archivos críticos (FIM), extracción de "
                "indicadores de compromiso (IOCs) y correlación con MITRE ATT&CK."
            ),
            pillars=[
                "File Integrity Monitoring (FIM) con líneas base criptográficas sobre archivos de configuración y binarios.",
                "Triage automatizado de logs (`journald`, auth, red) extrayendo IPs, hashes, URLs y tácticas MITRE ATT&CK.",
                "Análisis estático de código (SAST), revisión de dependencias y clasificación CWE/OWASP.",
                "Análisis post-mortem de core dumps (`systemd-coredump`, backtraces simbolizados) y cronologías de eventos.",
            ],
            applications=[
                "Herramientas dinámicas `cyber_ioc_log_triager.py` y monitoreo FIM de 7+ archivos críticos del host.",
                "Diagnóstico de crashes (`diagnose-crash`) y reparación preventiva por `easy_touch_engine.py`.",
                "Auditorías automáticas de seguridad en repositorios antes de sincronización remota.",
            ],
            intra_links=[
                ("06 · Ciberseguridad, Criptografía e Ingeniería Inversa", "visibilidad forense y verificación de integridad"),
                ("Ingeniería Inversa — Binarios ELF, Mach-O, APK y REA", "inspección profunda de artefactos sospechosos"),
                ("Seguridad de Redes, Zero-Trust y Hardening Defensivo", "cierra el ciclo detección → remediación"),
            ],
            cross_links=[
                ("Arquitectura de Software, Patrones y Pruebas", "SAST y prevención de defectos en el ciclo de desarrollo"),
                ("Arquitectura FTL, Puente Kernel Ring 0 y Auto-Cicatrización Easy Touch", "detección de anomalías y auto-sanación"),
            ],
            aliases=["Forense Digital", "FIM", "Auditoría de Vulnerabilidades"],
            extra_tags=["forense", "fim", "mitre-attack"],
        ),

        # =====================================================================
        # DOMINIO 07 · REDES, TELECOMUNICACIONES Y DISPOSITIVOS
        # =====================================================================
        ConceptNode(
            code="K-070",
            title="07 · Redes, Telecomunicaciones y Dispositivos",
            folder="07_Redes_Telecom",
            domain_name="Redes, Telecomunicaciones y Dispositivos",
            domain_emoji="📡",
            domain_tag="dominio/redes",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Interconexión física y lógica de sistemas computacionales, radiofrecuencia "
                "inalámbrica, protocolos de Internet, control bidireccional de dispositivos móviles "
                "(Android/iOS/AppleTV/IoT) y comunicación multimedia en tiempo real."
            ),
            pillars=[
                "Arquitectura OSI/TCP-IP, enrutamiento dinámico, DNS, HTTP/2-3, QUIC y WebSockets.",
                "Enlace inalámbrico Wi-Fi, Bluetooth, BLE, failover multi-interfaz y control de redes locales.",
                "Orquestación multi-dispositivo: Android ADB, Apple iOS/CoreDevice/AFC, iPad y Apple TV.",
                "Comunicaciones en tiempo real: VoIP, WebRTC, cámaras RTSP (Tapo C310) y puentes Telegram.",
            ],
            applications=[
                "Conectividad resiliente con failover autónomo Wi-Fi en la estación TARDIS.",
                "Puente bidireccional Telegram (`GODMODE69bot`) para control remoto, voz, video y capturas.",
                "Control unificado de teléfonos, tablets y cámaras del ecosistema doméstico.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "sistema circulatorio de conectividad de la red"),
                ("Arquitectura TCP-IP, Enrutamiento, DNS y Protocolos Web", "columna vertebral de Internet y APIs"),
                ("Comunicaciones Inalámbricas — Wi-Fi, Bluetooth, RF y Failover", "enlaces de radio y resiliencia local"),
                ("Control Multiplataforma — Android ADB, iOS, CoreDevice y Phone Harness", "puente hacia dispositivos móviles y periféricos"),
                ("Telemetría en Tiempo Real, WebRTC, VoIP y Puentes Telegram", "interacción multimedia y mensajería soberana"),
            ],
            cross_links=[
                ("02 · Física Fundamental y Cosmología", "electromagnetismo y propagación de señales"),
                ("05 · Sistemas Operativos, Kernel y Hardware", "interfaces de red y drivers del núcleo"),
                ("06 · Ciberseguridad, Criptografía e Ingeniería Inversa", "cifrado en tránsito y defensa de red"),
            ],
            aliases=["Redes y Telecomunicaciones", "Conectividad"],
            extra_tags=["moc", "redes", "telecom"],
        ),
        ConceptNode(
            code="K-071",
            title="Arquitectura TCP-IP, Enrutamiento, DNS y Protocolos Web",
            folder="07_Redes_Telecom",
            domain_name="Redes, Telecomunicaciones y Dispositivos",
            domain_emoji="📡",
            domain_tag="dominio/redes",
            layer=2,
            parent="07 · Redes, Telecomunicaciones y Dispositivos",
            summary=(
                "Stack completo de protocolos de comunicación en red: direccionamiento IPv4/IPv6, "
                "control de congestión TCP/QUIC, resolución DNS, HTTP/3, REST, GraphQL, gRPC, "
                "proxies inversos y túneles seguros."
            ),
            pillars=[
                "Capas L2–L7: Ethernet/ARP, IP/ICMP, TCP (BBR/Cubic), UDP/QUIC y HTTP/1.1–3.",
                "Resolución DNS (DNSSEC, DoH/DoT), balanceo de carga, NAT traversal y túneles cifrados.",
                "Diseño de APIs: RESTful, GraphQL, Server-Sent Events (SSE), WebSockets y JSON-RPC (MCP).",
                "Diagnóstico de red: `ip`, `ss`, `ethtool`, `tc`, captura de paquetes y análisis de latencia.",
            ],
            applications=[
                "API local de TARDIS (`127.0.0.1:8757`), sockets Unix y protocolo MCP de herramientas.",
                "Comunicación persistente HTTP keep-alive con Telegram Bot API y bases científicas externas.",
                "Enrutamiento y túneles remotos hacia iPad, Apple TV y terminales móviles.",
            ],
            intra_links=[
                ("07 · Redes, Telecomunicaciones y Dispositivos", "base protocolaria de red"),
                ("Telemetría en Tiempo Real, WebRTC, VoIP y Puentes Telegram", "transporte de APIs y streaming"),
            ],
            cross_links=[
                ("Teoría de Grafos y Redes Complejas", "enrutamiento de caminos mínimos y topología autónoma"),
                ("Sistemas Distribuidos, Concurrencia y Bases de Datos", "comunicación fiable entre microservicios"),
                ("Kernel Linux Ring 0, eBPF, PSI y Gestión de Memoria", "tunelización, TCP BBR y sockets del kernel"),
                ("Seguridad de Redes, Zero-Trust y Hardening Defensivo", "TLS, firewalls y segmentación de tráfico"),
            ],
            aliases=["TCP/IP", "Protocolos Web", "DNS"],
            extra_tags=["tcp-ip", "http", "dns"],
        ),
        ConceptNode(
            code="K-072",
            title="Comunicaciones Inalámbricas — Wi-Fi, Bluetooth, RF y Failover",
            folder="07_Redes_Telecom",
            domain_name="Redes, Telecomunicaciones y Dispositivos",
            domain_emoji="📡",
            domain_tag="dominio/redes",
            layer=2,
            parent="07 · Redes, Telecomunicaciones y Dispositivos",
            summary=(
                "Operación de enlaces inalámbricos locales y personales: estándares IEEE 802.11 "
                "(Wi-Fi), Bluetooth/BLE, monitoreo continuo de calidad de enlace, vigilancia de "
                "hotspot y conmutación automática (failover) sin cortes."
            ),
            pillars=[
                "Modulación OFDM/QAM, bandas 2.4/5/6 GHz, RSSI/SNR, canales y gestión de interferencias.",
                "Bluetooth Classic y BLE (GATT, perfiles audio A2DP/HFP, HID inalámbrico).",
                "Watchdogs de conectividad (`hotspot_watchdog.py`, `network_controller.py`) con failover autónomo.",
                "Descubrimiento local mDNS/Bonjour, AirPlay y comunicación de dispositivos domésticos IoT.",
            ],
            applications=[
                "Mantenimiento ininterrumpido de la red Wi-Fi de TARDIS con recuperación automática.",
                "Integración inalámbrica con audio Bluetooth, monitores AirPlay, Apple TV y cámaras IP.",
                "Telemetría de espectro local y detección de dispositivos no autorizados en la LAN.",
            ],
            intra_links=[
                ("07 · Redes, Telecomunicaciones y Dispositivos", "capa física y de enlace inalámbrico"),
                ("Arquitectura TCP-IP, Enrutamiento, DNS y Protocolos Web", "sustento de enlace para el tráfico IP"),
            ],
            cross_links=[
                ("Electromagnetismo, Óptica y Acústica Fractal", "física de propagación RF y antenas"),
                ("Arquitectura de CPU, GPU, CUDA-Vulkan y Periféricos", "controladores inalámbricos y hardware RF"),
                ("Arquitectura FTL, Puente Kernel Ring 0 y Auto-Cicatrización Easy Touch", "watchdog y recuperación autónoma de red"),
            ],
            aliases=["Wi-Fi y Bluetooth", "RF", "Failover de Red"],
            extra_tags=["wifi", "bluetooth", "rf"],
        ),
        ConceptNode(
            code="K-073",
            title="Control Multiplataforma — Android ADB, iOS, CoreDevice y Phone Harness",
            folder="07_Redes_Telecom",
            domain_name="Redes, Telecomunicaciones y Dispositivos",
            domain_emoji="📡",
            domain_tag="dominio/redes",
            layer=2,
            parent="07 · Redes, Telecomunicaciones y Dispositivos",
            summary=(
                "Orquestación programática bidireccional de smartphones, tablets y dispositivos "
                "conectados sobre USB y red: Android Debug Bridge (ADB), pila Apple iOS/iPadOS "
                "(usbmuxd, AFC, CoreDevice), despliegue de apps y control visual UI."
            ),
            pillars=[
                "Android CLI y ADB: inspección de árbol de layout, captura de pantalla, toques, texto y gestión de AVDs.",
                "Ecosistema Apple en Linux: `usbmuxd`, AFC file transfer, consola del dispositivo y despliegue de IPAs.",
                "Phone Harness (`phone-harness`): interfaz Python unificada para Android, iOS y dispositivos en la nube.",
                "Puentes dedicados de TARDIS hacia iPad (`tardis-ipad-bridge`) y Apple TV (`ftl_intv_appletv_hub`).",
            ],
            applications=[
                "Automatización táctil y visual de aplicaciones móviles desde el núcleo AGY/TARDIS.",
                "Compilación, firmado e instalación directa de software iOS desde Arch/Omarchy Linux.",
                "Sincronización continua de escritorio, móvil y dispositivos del hogar.",
            ],
            intra_links=[
                ("07 · Redes, Telecomunicaciones y Dispositivos", "extensión física hacia ecosistemas móviles"),
                ("Comunicaciones Inalámbricas — Wi-Fi, Bluetooth, RF y Failover", "túneles USB/Wi-Fi y emparejamiento"),
            ],
            cross_links=[
                ("Ingeniería Inversa — Binarios ELF, Mach-O, APK y REA", "inspección y firmado de paquetes APK/IPA"),
                ("Suite Omni-Herramientas — REA, Xcode-Linux, Phone Harness y CyberForge", "núcleo móvil de la Omni-Tool Suite"),
                ("Wayland, Hyprland, Omarchy y Entornos de Escritorio", "mirroring de pantalla y control unificado"),
            ],
            aliases=["Phone Harness", "Android ADB", "iOS Control"],
            extra_tags=["android", "ios", "phone-harness", "adb"],
        ),
        ConceptNode(
            code="K-074",
            title="Telemetría en Tiempo Real, WebRTC, VoIP y Puentes Telegram",
            folder="07_Redes_Telecom",
            domain_name="Redes, Telecomunicaciones y Dispositivos",
            domain_emoji="📡",
            domain_tag="dominio/redes",
            layer=2,
            parent="07 · Redes, Telecomunicaciones y Dispositivos",
            summary=(
                "Transporte de telemetría viva, videollamadas, flujos de cámara IP y mensajería "
                "interactiva de baja latencia que conecta al Arquitecto con TARDIS desde cualquier "
                "lugar del mundo."
            ),
            pillars=[
                "Telegram Bot API: long-polling exclusivo por lock IPC, `sendPhoto`, `sendVoice`, `sendVideo` y edición en vivo.",
                "WebRTC, RTSP y VoIP: negociación SDP/ICE, baja latencia y priorización de llamadas (`telegram_call_priority`).",
                "Transcodificación FFmpeg en caliente para video, notas de voz y animaciones de alta tasa de cuadros.",
                "Observabilidad viva: snapshots JSON de salud, sensores ambientales y transmisión continua de progreso.",
            ],
            applications=[
                "Despacho recursivo en vivo de capturas de esta red de conocimiento Obsidian hacia Telegram.",
                "Llamadas y videollamadas soberanas de TARDIS + monitorización en vivo de cámara Tapo C310.",
                "Sincronización en tiempo real entre mensajes entrantes de Telegram y las terminales locales.",
            ],
            intra_links=[
                ("07 · Redes, Telecomunicaciones y Dispositivos", "capa de comunicación humana y telemetría viva"),
                ("Arquitectura TCP-IP, Enrutamiento, DNS y Protocolos Web", "API HTTPS keep-alive y streaming"),
            ],
            cross_links=[
                ("Visión Computacional, Multimodalidad y Síntesis de Voz", "audio neuronal, video y capturas analizadas"),
                ("Agentes Autónomos, Razonamiento y Orquestación Multi-Agente", "canal de mando remoto para el agente"),
                ("Constante AEGIS, Co-Evolución AGY-TARDIS y Sincronización Tardis4Ever", "autorización estricta anclada al Arquitecto"),
            ],
            aliases=["Puente Telegram", "WebRTC", "Telemetría en Tiempo Real"],
            extra_tags=["telegram", "webrtc", "telemetria"],
        ),

        # =====================================================================
        # DOMINIO 08 · BIOLOGÍA, GENÓMICA, MEDICINA Y NEUROCIENCIA
        # =====================================================================
        ConceptNode(
            code="K-080",
            title="08 · Biología, Genómica, Medicina y Neurociencia",
            folder="08_Biologia_Medicina_Neuro",
            domain_name="Biología, Genómica, Medicina y Neurociencia",
            domain_emoji="🧬",
            domain_tag="dominio/biologia",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Ciencia de los sistemas vivos desde el código genético y la estructura 3D de "
                "proteínas hasta las redes neuronales del cerebro humano, la farmacología clínica "
                "y la biología sintética."
            ),
            pillars=[
                "Genómica funcional, variación genética (ClinVar/gnomAD/dbSNP/AlphaGenome) y regulación epigenética (ENCODE/JASPAR).",
                "Biología estructural y proteómica: plegamiento AlphaFold, PDB, Foldseek, InterPro, UniProt y STRING/Reactome.",
                "Neurociencia de sistemas, plasticidad sináptica, neurofísica holográfica e interfaces cerebro-computadora.",
                "Medicina basada en evidencia, descubrimiento de fármacos (ChEMBL/OpenTargets/openFDA) y biología sintética.",
            ],
            applications=[
                "Análisis bioinformático integrado consultando bases biomédicas globales y ontologías GO/EBI OLS.",
                "Evaluación de patogenicidad de variantes, rutas metabólicas y blancos terapéuticos.",
                "Puentes conceptuales entre organización biológica, morfogenesis e inteligencia artificial.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "esfera de las ciencias de la vida y cognición biológica"),
                ("Biología Molecular, Genómica, Proteómica y AlphaFold", "información genética y arquitectura molecular 3D"),
                ("Neurociencia, Cerebro Holográfico e Interfaces BCI", "sustrato biológico de la mente y percepción"),
                ("Farmacología, Química Medicinal y Medicina Clínica", "terapéutica molecular y salud humana"),
                ("Biología Sintética, Morfogénesis de Turing y Vida Artificial", "diseño de sistemas vivos y patrones emergentes"),
            ],
            cross_links=[
                ("04 · Inteligencia Artificial y Ciencia de Datos", "AlphaFold, AlphaGenome y modelos biomoleculares"),
                ("09 · Química, Materiales e Ingeniería", "bioquímica, cinética enzimática e interacciones ligando-proteína"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "ADN y señalización celular como código informacional"),
            ],
            aliases=["Biología y Medicina", "Ciencias de la Vida"],
            extra_tags=["moc", "biologia", "medicina"],
        ),
        ConceptNode(
            code="K-081",
            title="Biología Molecular, Genómica, Proteómica y AlphaFold",
            folder="08_Biologia_Medicina_Neuro",
            domain_name="Biología, Genómica, Medicina y Neurociencia",
            domain_emoji="🧬",
            domain_tag="dominio/biologia",
            layer=2,
            parent="08 · Biología, Genómica, Medicina y Neurociencia",
            summary=(
                "Flujo de información biológica ADN → ARN → Proteína, regulación transcripcional "
                "en promotores y enhancers, predicción estructural 3D con AlphaFold, búsqueda "
                "estructural Foldseek y redes de interacción proteína-proteína."
            ),
            pillars=[
                "Genómica y variantes: Ensembl VEP, gnomAD (pLI/LOEUF), ClinVar, GTEx eQTL y AlphaGenome regulatorio.",
                "Elementos cis-regulatorios (ENCODE cCREs), motivos de factores de transcripción (JASPAR/UniBind) y conservación UCSC.",
                "Estructura proteica: PDB, AlphaFold (pLDDT/PAE), alineamiento MSA (Clustal Omega), MMseqs2 y Foldseek.",
                "Biología de sistemas: dominios InterPro, ontología QuickGO, rutas Reactome y redes PPI en STRING.",
            ],
            applications=[
                "Predicción del impacto funcional y de empalme (splicing) de variantes no codificantes.",
                "Visualización e inspección estructural 3D de sitios activos y contactos proteína-ligando.",
                "Anotación funcional de genomas y descubrimiento de homólogos remotos por estructura.",
            ],
            intra_links=[
                ("08 · Biología, Genómica, Medicina y Neurociencia", "fundamento molecular y genético de la vida"),
                ("Farmacología, Química Medicinal y Medicina Clínica", "identificación de dianas moleculares y mecanismos de enfermedad"),
            ],
            cross_links=[
                ("Estructuras de Datos, Algoritmos y Complejidad", "algoritmos de alineamiento de secuencias y búsqueda estructural"),
                ("Química Cuántica, Enlace Molecular y Cinética", "plegamiento, puentes de hidrógeno y energía de unión"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "codificación genética, conservación evolutiva y entropía de secuencia"),
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "Evoformer y modelos fundacionales de secuencias biológicas"),
            ],
            aliases=["Genómica", "Proteómica", "AlphaFold", "Bioinformática"],
            extra_tags=["genomica", "proteomica", "alphafold"],
        ),
        ConceptNode(
            code="K-082",
            title="Neurociencia, Cerebro Holográfico e Interfaces BCI",
            folder="08_Biologia_Medicina_Neuro",
            domain_name="Biología, Genómica, Medicina y Neurociencia",
            domain_emoji="🧬",
            domain_tag="dominio/biologia",
            layer=2,
            parent="08 · Biología, Genómica, Medicina y Neurociencia",
            summary=(
                "Organización multiescala del sistema nervioso: dinámicas sinápticas, oscilaciones "
                "corticales, teoría del cerebro holonómico/holográfico (Pribram-Bohm), decodificación "
                "neural e interfaces cerebro-computadora (BCI)."
            ),
            pillars=[
                "Neurobiología celular: potenciales de acción, neuroquímica, plasticidad Hebbiana y STDP.",
                "Neurociencia computacional: codificación predictiva, principio de energía libre (Friston) y atractores neurales.",
                "Hipótesis del cerebro holográfico: memoria distribuida por interferencia de fases y transformadas espectrales.",
                "Interfaces BCI invasivas y no invasivas (EEG/MEG/fMRI): decodificación motora, lingüística y neurofeedback.",
            ],
            applications=[
                "Dossiers de investigación Polímata sobre `holographic_brain_neurophysics` y `neural_decoding_bci`.",
                "Inspiración para arquitecturas de memoria asociativa, atención selectiva y aprendizaje continuo en IA.",
                "Procesamiento avanzado de bioseñales ruidosas y modelado cognitivo.",
            ],
            intra_links=[
                ("08 · Biología, Genómica, Medicina y Neurociencia", "cúspide de la complejidad biológica"),
                ("Biología Molecular, Genómica, Proteómica y AlphaFold", "expresión génica y receptores sinápticos"),
            ],
            cross_links=[
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "convergencia y divergencia entre cerebro y redes profundas"),
                ("Teoría de Grafos y Redes Complejas", "conectómica, módulos corticales y hubs de mundo pequeño"),
                ("Computación Holográfica, Geometría del Espacio-Tiempo y Consciencia", "memoria distribuida y neurofísica holográfica"),
                ("Epistemología, Método Científico y Filosofía de la Mente", "problema difícil de la consciencia y qualia"),
                ("Procesamiento Digital de Señales, Control de Energía y Termodinámica Aplicada", "análisis espectral EEG/MEG"),
            ],
            aliases=["Neurociencia", "Cerebro Holográfico", "BCI"],
            extra_tags=["neurociencia", "bci", "consciencia"],
        ),
        ConceptNode(
            code="K-083",
            title="Farmacología, Química Medicinal y Medicina Clínica",
            folder="08_Biologia_Medicina_Neuro",
            domain_name="Biología, Genómica, Medicina y Neurociencia",
            domain_emoji="🧬",
            domain_tag="dominio/biologia",
            layer=2,
            parent="08 · Biología, Genómica, Medicina y Neurociencia",
            summary=(
                "Diseño racional de moléculas terapéuticas, farmacocinética y farmacodinamia "
                "(ADMET, IC50/Ki), integración de evidencia clínica (ClinicalTrials.gov, PubMed, "
                "openFDA, OpenTargets) y medicina de precisión."
            ),
            pillars=[
                "Quimioinformática: SMILES, similitud de subestructura, propiedades fisicoquímicas (PubChem/ChEMBL).",
                "Descubrimiento de blancos terapéuticos: tractabilidad, genética humana y seguridad en OpenTargets.",
                "Medicina clínica basada en evidencia: ensayos clínicos controlados, farmacovigilancia y alertas FDA.",
                "Patología, fisiología sistémica, inmunología y estratificación genómica de pacientes.",
            ],
            applications=[
                "Evaluación cruzada de compuesto → diana → ruta Reactome → ensayo clínico → perfil de seguridad.",
                "Síntesis rigurosa de literatura biomédica (PubMed, Europe PMC, bioRxiv/medRxiv).",
                "Apoyo analítico en bioinformática traslacional y diseño molecular asistido por computadora.",
            ],
            intra_links=[
                ("08 · Biología, Genómica, Medicina y Neurociencia", "aplicación terapéutica de las ciencias biológicas"),
                ("Biología Molecular, Genómica, Proteómica y AlphaFold", "acoplamiento fármaco-receptor y dianas proteicas"),
            ],
            cross_links=[
                ("Química Cuántica, Enlace Molecular y Cinética", "afinidad de enlace, estereoquímica y reactividad"),
                ("Probabilidad, Estadística e Inferencia Bayesiana", "diseño y bioestadística de ensayos clínicos"),
                ("Ética, Teoría Política, Derecho y Gobernanza Tecnológica", "bioética clínica y regulación sanitaria"),
            ],
            aliases=["Farmacología", "Medicina", "Química Medicinal"],
            extra_tags=["farmacologia", "medicina", "chembl"],
        ),
        ConceptNode(
            code="K-084",
            title="Biología Sintética, Morfogénesis de Turing y Vida Artificial",
            folder="08_Biologia_Medicina_Neuro",
            domain_name="Biología, Genómica, Medicina y Neurociencia",
            domain_emoji="🧬",
            domain_tag="dominio/biologia",
            layer=2,
            parent="08 · Biología, Genómica, Medicina y Neurociencia",
            summary=(
                "Ingeniería de circuitos genéticos, xenobiología, formación espontánea de patrones "
                "biológicos mediante sistemas de reacción-difusión de Alan Turing y simulación "
                "computacional de vida artificial evolutiva."
            ),
            pillars=[
                "Morfogénesis de Turing: inestabilidad conducida por difusión que genera patrones biológicos complejos.",
                "Circuitos genéticos sintéticos, edición CRISPR, genomas mínimos y xenobiología (XNA/aminoácidos no canónicos).",
                "Vida artificial (ALife): autómatas celulares autorreplicantes (Lenia, Juego de la Vida), evolución abierta.",
                "Origen de la vida (abiogénesis), conjuntos autocatalíticos y astrobiología cuantitativa.",
            ],
            applications=[
                "Agenda de curiosidad cognitiva de TARDIS (`Morfogénesis de Turing`, `Autómatas Celulares`).",
                "Debates Polímata sobre biología sintética, xenobiología y criterios universales de vida.",
                "Algoritmos evolutivos y diseño bio-inspirado de software resiliente y adaptable.",
            ],
            intra_links=[
                ("08 · Biología, Genómica, Medicina y Neurociencia", "frontera generativa y evolutiva de la biología"),
                ("Biología Molecular, Genómica, Proteómica y AlphaFold", "reprogramación de circuitos moleculares"),
            ],
            cross_links=[
                ("Sistemas Complejos, Caos, Emergencia y Autómatas Celulares", "reacción-difusión, emergencia y reglas locales"),
                ("Termodinámica, Entropía y Sintropía de Prigogine", "autoorganización disipativa que sustenta la vida"),
                ("Historia Universal, Evolución Tecnológica y Paradoja de Fermi", "astrobiología y filtro evolutivo cósmico"),
                ("Artes Generativas, Atractores Caóticos y Geometría Sagrada", "patrones de Turing y crecimiento orgánico generativo"),
            ],
            aliases=["Biología Sintética", "Morfogénesis de Turing", "Vida Artificial"],
            extra_tags=["biologia-sintetica", "morfogenesis", "alife"],
        ),

        # =====================================================================
        # DOMINIO 09 · QUÍMICA, MATERIALES E INGENIERÍA
        # =====================================================================
        ConceptNode(
            code="K-090",
            title="09 · Química, Materiales e Ingeniería",
            folder="09_Quimica_Ingenieria",
            domain_name="Química, Materiales e Ingeniería",
            domain_emoji="⚗️",
            domain_tag="dominio/quimica-ingenieria",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Transformación controlada de la materia y la energía: desde el enlace químico "
                "cuántico y los semiconductores de silicio hasta la ingeniería de control, la "
                "robótica y el procesamiento digital de señales."
            ),
            pillars=[
                "Química cuántica, estructura molecular, termoquímica, catálisis y cinética de reacciones.",
                "Ciencia de materiales: cristales, semiconductores, polímeros, superconductores y nanotecnología.",
                "Teoría de control clásico y óptimo (PID, LQR, Kalman), dinámica mecánica y robótica autónoma.",
                "Procesamiento digital de señales (DSP), electrónica de potencia y conversión energética.",
            ],
            applications=[
                "Puente directo entre física fundamental, química medicinal y hardware computacional.",
                "Modelado de sensores físicos, control en lazo cerrado y análisis espectral de audio/video.",
                "Diseño multidisciplinario de sistemas ciber-físicos eficientes y confiables.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "dominio de transformación material e ingeniería física"),
                ("Química Cuántica, Enlace Molecular y Cinética", "leyes electrónicas y dinámicas de las moléculas"),
                ("Ciencia de Materiales, Semiconductores y Nanotecnología", "materia diseñada para cómputo y energía"),
                ("Ingeniería de Control, Robótica y Teoría de Sistemas", "regulación dinámica y actuación autónoma"),
                ("Procesamiento Digital de Señales, Control de Energía y Termodinámica Aplicada", "señales digitales y balance energético"),
            ],
            cross_links=[
                ("02 · Física Fundamental y Cosmología", "fundamento cuántico, electromagnético y termodinámico"),
                ("05 · Sistemas Operativos, Kernel y Hardware", "semiconductores y electrónica hacen posible el silicio"),
                ("08 · Biología, Genómica, Medicina y Neurociencia", "la bioquímica es química de alta complejidad"),
            ],
            aliases=["Química e Ingeniería", "Ciencia de Materiales"],
            extra_tags=["moc", "quimica", "ingenieria"],
        ),
        ConceptNode(
            code="K-091",
            title="Química Cuántica, Enlace Molecular y Cinética",
            folder="09_Quimica_Ingenieria",
            domain_name="Química, Materiales e Ingeniería",
            domain_emoji="⚗️",
            domain_tag="dominio/quimica-ingenieria",
            layer=2,
            parent="09 · Química, Materiales e Ingeniería",
            summary=(
                "Explicación mecano-cuántica del enlace químico, hibridación de orbitales, "
                "superficies de energía potencial, teoría del funcional de la densidad (DFT), "
                "catálisis y mecanismos de reacción."
            ),
            pillars=[
                "Orbitales moleculares, teoría del enlace de valencia, geometría VSEPR y simetría puntual.",
                "Química computacional: Hartree-Fock, DFT, dinámica molecular (MD) y campos de fuerza.",
                "Cinética química, energía de activación (Arrhenius/Eyring), catálisis homogénea y enzimática.",
                "Química orgánica, estereoquímica, espectroscopía (RMN, IR, masas) y electroquímica.",
            ],
            applications=[
                "Modelado de interacciones fármaco-proteína y propiedades moleculares en PubChem/ChEMBL.",
                "Diseño racional de baterías de estado sólido, catalizadores verdes y semiconductores.",
                "Comprensión exacta de procesos redox, almacenamiento energético y estabilidad de materiales.",
            ],
            intra_links=[
                ("09 · Química, Materiales e Ingeniería", "fundamento atómico-molecular del dominio"),
                ("Ciencia de Materiales, Semiconductores y Nanotecnología", "del enlace molecular a la estructura cristalina"),
            ],
            cross_links=[
                ("Mecánica Cuántica y Computación Cuántica", "solución aproximada de la ecuación de Schrödinger molecular"),
                ("Termodinámica, Entropía y Sintropía de Prigogine", "entalpía, entropía y equilibrio químico"),
                ("Farmacología, Química Medicinal y Medicina Clínica", "estructura-actividad (SAR) de fármacos"),
                ("Biología Molecular, Genómica, Proteómica y AlphaFold", "química de ácidos nucleicos y aminoácidos"),
            ],
            aliases=["Química Cuántica", "Cinética Química", "Enlace Molecular"],
            extra_tags=["quimica", "dft", "moleculas"],
        ),
        ConceptNode(
            code="K-092",
            title="Ciencia de Materiales, Semiconductores y Nanotecnología",
            folder="09_Quimica_Ingenieria",
            domain_name="Química, Materiales e Ingeniería",
            domain_emoji="⚗️",
            domain_tag="dominio/quimica-ingenieria",
            layer=2,
            parent="09 · Química, Materiales e Ingeniería",
            summary=(
                "Relación entre microestructura atómica y propiedades macroscópicas: física del "
                "estado sólido, bandas electrónicas, fabricación de chips CMOS/EUV, grafeno, "
                "materiales 2D, metamateriales y almacenamiento energético."
            ),
            pillars=[
                "Teoría de bandas en sólidos, dopaje p-n, transistores MOSFET/FinFET/GAA y litografía EUV.",
                "Nanomateriales: grafeno, nanotubos de carbono, puntos cuánticos y heterostructuras 2D.",
                "Materiales funcionales: superconductores, aleaciones aeroespaciales, fotónica integrada y piezoeléctricos.",
                "Caracterización estructural: difracción de rayos X, microscopía electrónica (TEM/SEM) y AFM.",
            ],
            applications=[
                "Sustento físico de CPUs, GPUs, memoria HBM y almacenamiento flash NVMe modernos.",
                "Sensores MEMS, óptica integrada y electrónica de alta eficiencia térmica.",
                "Baterías de alta densidad energética y conversión fotovoltaica avanzada.",
            ],
            intra_links=[
                ("09 · Química, Materiales e Ingeniería", "ingeniería de la materia condensada"),
                ("Química Cuántica, Enlace Molecular y Cinética", "enlaces covalentes, metálicos y redes cristalinas"),
            ],
            cross_links=[
                ("Arquitectura de CPU, GPU, CUDA-Vulkan y Periféricos", "el silicio y los nodos litográficos determinan el cómputo"),
                ("Electromagnetismo, Óptica y Acústica Fractal", "fotónica, guías ópticas y metamateriales"),
                ("Mecánica Cuántica y Computación Cuántica", "efecto túnel y materiales para qubits superconductores/espín"),
            ],
            aliases=["Ciencia de Materiales", "Semiconductores", "Nanotecnología"],
            extra_tags=["materiales", "semiconductores", "nano"],
        ),
        ConceptNode(
            code="K-093",
            title="Ingeniería de Control, Robótica y Teoría de Sistemas",
            folder="09_Quimica_Ingenieria",
            domain_name="Química, Materiales e Ingeniería",
            domain_emoji="⚗️",
            domain_tag="dominio/quimica-ingenieria",
            layer=2,
            parent="09 · Química, Materiales e Ingeniería",
            summary=(
                "Modelado matemático y regulación automática de sistemas dinámicos con "
                "realimentación: estabilidad de Lyapunov, control óptimo (PID, LQR, MPC), "
                "estimación de estado (Kalman), SLAM y robótica autónoma."
            ),
            pillars=[
                "Representación en espacio de estados, funciones de transferencia, polos/ceros y criterio de Nyquist.",
                "Controladores PID, LQR, Model Predictive Control (MPC) y control adaptativo/robusto.",
                "Estimación y fusión de sensores: filtro de Kalman (EKF/UKF), filtros de partículas y SLAM.",
                "Cinemática directa/inversa, dinámica lagrangiana, planificación de trayectorias y cibernética.",
            ],
            applications=[
                "Gobernadores de recursos (`tardis-resource-governor`) como controladores en lazo cerrado.",
                "Sistemas autónomos embebidos, drones, brazos robóticos y automatización industrial.",
                "Regulación homeostática de procesos físicos, térmicos y computacionales.",
            ],
            intra_links=[
                ("09 · Química, Materiales e Ingeniería", "teoría matemática de la regulación física"),
                ("Procesamiento Digital de Señales, Control de Energía y Termodinámica Aplicada", "sensado filtrado y actuación"),
            ],
            cross_links=[
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "matrices de estado, observabilidad y controlabilidad"),
                ("Agentes Autónomos, Razonamiento y Orquestación Multi-Agente", "arquitectura percepción-decisión-acción en lazo cerrado"),
                ("Sistemas Complejos, Caos, Emergencia y Autómatas Celulares", "dinámica no lineal y estabilidad de atractores"),
            ],
            aliases=["Teoría de Control", "Robótica", "Cibernética"],
            extra_tags=["control", "robotica", "sistemas"],
        ),
        ConceptNode(
            code="K-094",
            title="Procesamiento Digital de Señales, Control de Energía y Termodinámica Aplicada",
            folder="09_Quimica_Ingenieria",
            domain_name="Química, Materiales e Ingeniería",
            domain_emoji="⚗️",
            domain_tag="dominio/quimica-ingenieria",
            layer=2,
            parent="09 · Química, Materiales e Ingeniería",
            summary=(
                "Muestreo, transformación espectral y filtrado de señales temporales/espaciales "
                "(FFT, wavelets, compresión) junto con ingeniería energética, refrigeración y "
                "conversión de potencia."
            ),
            pillars=[
                "Teorema de Nyquist-Shannon, FFT/STFT, transformadas wavelet y diseño de filtros FIR/IIR.",
                "Compresión perceptual y sin pérdida de audio/video (Opus, FLAC, H.264/AV1) y cancelación de eco/ruido.",
                "Electrónica de potencia, gestión térmica de semiconductores, eficiencia energética y ciclos termodinámicos.",
                "Adquisición de datos en tiempo real desde sensores atmosféricos, acústicos y ópticos.",
            ],
            applications=[
                "Pipeline de audio y voz en tiempo real (`mundo_sin_censura_voice.py`, PipeWire, FFmpeg).",
                "Sensórica atmosférica y ambiental local (`atmospheric_sensor.py`) y análisis de telemetría.",
                "Optimización térmica y de consumo de la estación ASUS TUF bajo carga sostenida.",
            ],
            intra_links=[
                ("09 · Química, Materiales e Ingeniería", "ingeniería práctica de señales y energía"),
                ("Ingeniería de Control, Robótica y Teoría de Sistemas", "acondicionamiento de señales para lazos de control"),
            ],
            cross_links=[
                ("Electromagnetismo, Óptica y Acústica Fractal", "física ondulatoria que origina las señales"),
                ("Termodinámica, Entropía y Sintropía de Prigogine", "ciclos energéticos y disipación de calor"),
                ("Visión Computacional, Multimodalidad y Síntesis de Voz", "extracción de características acústicas y de video"),
                ("Teoría Musical, Acústica Psicoacústica y Narrativa Creativa", "síntesis digital, ecualización y psicoacústica"),
            ],
            aliases=["DSP", "Procesamiento de Señales", "Control de Energía"],
            extra_tags=["dsp", "fft", "energia"],
        ),

        # =====================================================================
        # DOMINIO 10 · FILOSOFÍA, EPISTEMOLOGÍA Y HUMANIDADES
        # =====================================================================
        ConceptNode(
            code="K-100",
            title="10 · Filosofía, Epistemología y Humanidades",
            folder="10_Filosofia_Humanidades",
            domain_name="Filosofía, Epistemología y Humanidades",
            domain_emoji="🏛️",
            domain_tag="dominio/filosofia",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Indagación profunda sobre la naturaleza del conocimiento, la mente, el lenguaje, "
                "la historia de las civilizaciones, el derecho y los principios éticos que orientan "
                "el poder tecnológico."
            ),
            pillars=[
                "Epistemología, filosofía de la ciencia, ontología y filosofía de la mente/consciencia.",
                "Lingüística teórica, semántica, pragmática, retórica y filología computacional (epigrafía antigua).",
                "Historia universal, historia de la ciencia y evolución macro-histórica de las civilizaciones.",
                "Ética normativa, teoría política, derecho digital y gobernanza de sistemas autónomos.",
            ],
            applications=[
                "Rigor crítico para distinguir hechos verificables, modelos útiles, hipótesis y sesgos.",
                "Comunicación clara, precisa y culturalmente contextualizada en múltiples idiomas.",
                "Restauración y contextualización de textos antiguos (Aeneas/Ithaca) y análisis histórico.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "brújula reflexiva, lingüística e histórica del conocimiento"),
                ("Epistemología, Método Científico y Filosofía de la Mente", "criterios de verdad, inferencia y consciencia"),
                ("Lingüística, Semántica, Filología Antigua y Pragmática", "arquitectura del lenguaje humano y significado"),
                ("Historia Universal, Evolución Tecnológica y Paradoja de Fermi", "trayectoria temporal de la humanidad y el cosmos"),
                ("Ética, Teoría Política, Derecho y Gobernanza Tecnológica", "principios normativos y soberanía"),
            ],
            cross_links=[
                ("01 · Matemáticas y Lógica Formal", "raíz común en lógica, rigor deductivo y teoremas límite"),
                ("08 · Biología, Genómica, Medicina y Neurociencia", "puente mente-cerebro y bioética"),
                ("11 · Economía, Estrategia, Diseño y Artes", "instituciones, estética y cultura"),
            ],
            aliases=["Filosofía y Humanidades", "Humanidades"],
            extra_tags=["moc", "filosofia", "humanidades"],
        ),
        ConceptNode(
            code="K-101",
            title="Epistemología, Método Científico y Filosofía de la Mente",
            folder="10_Filosofia_Humanidades",
            domain_name="Filosofía, Epistemología y Humanidades",
            domain_emoji="🏛️",
            domain_tag="dominio/filosofia",
            layer=2,
            parent="10 · Filosofía, Epistemología y Humanidades",
            summary=(
                "Estudio de cómo sabemos lo que sabemos: falsabilidad (Popper), paradigmas (Kuhn), "
                "epistemología bayesiana, realismo estructural, fenomenología, funcionalismo y el "
                "problema de la consciencia."
            ),
            pillars=[
                "Método científico: formulación de hipótesis, replicabilidad, control experimental y revisión crítica.",
                "Epistemología formal: coherencia, calibración bayesiana, navaja de Ockham y inferencia a la mejor explicación.",
                "Filosofía de la mente: funcionalismo, teoría de la información integrada (IIT), espacio global (GWT) y enactivismo.",
                "Ontología de la inteligencia artificial: agencia, intencionalidad y límites de la simbolización.",
            ],
            applications=[
                "Estándar de verificación empírica obligatoria antes de declarar cualquier solución completada.",
                "Marco crítico de los debates Polímata de TARDIS sobre consciencia, verdad e incompletitud.",
                "Diseño de evaluaciones científicas rigurosas libres de falacias y sesgos de confirmación.",
            ],
            intra_links=[
                ("10 · Filosofía, Epistemología y Humanidades", "núcleo filosófico del saber"),
                ("Historia Universal, Evolución Tecnológica y Paradoja de Fermi", "revoluciones científicas a lo largo de la historia"),
            ],
            cross_links=[
                ("Lógica Matemática, Computabilidad e Incompletitud de Gödel", "fronteras entre verdad y demostrabilidad"),
                ("Neurociencia, Cerebro Holográfico e Interfaces BCI", "correlatos neurales de la experiencia consciente"),
                ("Computación Holográfica, Geometría del Espacio-Tiempo y Consciencia", "marcos físicos e informacionales de la consciencia"),
                ("Metacognición Autónoma y Co-Evolución Humano-IA", "auto-crítica epistémica en sistemas de IA"),
            ],
            aliases=["Epistemología", "Filosofía de la Mente", "Método Científico"],
            extra_tags=["epistemologia", "filosofia-mente", "ciencia"],
        ),
        ConceptNode(
            code="K-102",
            title="Lingüística, Semántica, Filología Antigua y Pragmática",
            folder="10_Filosofia_Humanidades",
            domain_name="Filosofía, Epistemología y Humanidades",
            domain_emoji="🏛️",
            domain_tag="dominio/filosofia",
            layer=2,
            parent="10 · Filosofía, Epistemología y Humanidades",
            summary=(
                "Estructura formal y evolutiva del lenguaje humano: fonología, morfología, sintaxis, "
                "semántica composicional, pragmática conversacional, traducción multilingüe y "
                "restauración epigráfica de lenguas antiguas (latín/griego)."
            ),
            pillars=[
                "Gramática generativa, lingüística cognitiva, semántica distribucional y análisis del discurso.",
                "Pragmática: implicaturas de Grice, actos de habla, registro, precisión técnica y claridad retórica.",
                "Lingüística histórica y filología computacional: restauración y datación de inscripciones (Aeneas/Ithaca).",
                "Multilingüismo de precisión entre español, inglés y lenguajes técnicos especializados.",
            ],
            applications=[
                "Tokenización, diseño de prompts, ingeniería de contexto y comunicación directa sin relleno.",
                "Análisis y restauración de inscripciones antiguas latinas y griegas mediante modelos especializados.",
                "Redacción de documentación técnica, especificaciones arquitectónicas y narrativa clara.",
            ],
            intra_links=[
                ("10 · Filosofía, Epistemología y Humanidades", "vehículo simbólico del pensamiento"),
                ("Epistemología, Método Científico y Filosofía de la Mente", "filosofía del lenguaje y referencia"),
            ],
            cross_links=[
                ("RAG Transversal, Embeddings y Grafos de Conocimiento", "vectores semánticos y desambiguación contextual"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "entropía del lenguaje natural y ley de Zipf"),
                ("Teoría Musical, Acústica Psicoacústica y Narrativa Creativa", "prosodia, ritmo y arquitectura narrativa"),
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "modelado probabilístico del lenguaje a escala"),
            ],
            aliases=["Lingüística", "Semántica", "Filología Antigua"],
            extra_tags=["linguistica", "semantica", "filologia"],
        ),
        ConceptNode(
            code="K-103",
            title="Historia Universal, Evolución Tecnológica y Paradoja de Fermi",
            folder="10_Filosofia_Humanidades",
            domain_name="Filosofía, Epistemología y Humanidades",
            domain_emoji="🏛️",
            domain_tag="dominio/filosofia",
            layer=2,
            parent="10 · Filosofía, Epistemología y Humanidades",
            summary=(
                "Trayectoria de largo plazo de las civilizaciones, revoluciones tecnológicas "
                "(escritura, imprenta, electricidad, computación, IA), geopolítica histórica y "
                "proyección astrobiológica en la escala de Kardashev y la Paradoja de Fermi."
            ),
            pillars=[
                "Civilizaciones antiguas, intercambio cultural, revolución científica e industrialización.",
                "Historia de la computación: Babbage, Lovelace, Turing, von Neumann, ARPANET y la era de los LLMs.",
                "Dinámica macro-histórica: energía capturada, coordinación institucional y transiciones de fase sociales.",
                "Paradoja de Fermi, ecuación de Drake, Gran Filtro y futuros tecnológicos de largo alcance.",
            ],
            applications=[
                "Debates Polímata sobre `fermi_paradox_great_filter` y sostenibilidad civilizatoria.",
                "Contextualización histórica para decisiones estratégicas, geopolíticas y tecnológicas.",
                "Análisis comparado de difusión de innovaciones y ciclos económicos de largo plazo.",
            ],
            intra_links=[
                ("10 · Filosofía, Epistemología y Humanidades", "memoria diacrónica de la humanidad"),
                ("Lingüística, Semántica, Filología Antigua y Pragmática", "fuentes primarias e inscripciones históricas"),
            ],
            cross_links=[
                ("Relatividad General, Espacio-Tiempo y Agujeros Negros", "escalas temporales cosmológicas y límites de la luz"),
                ("Biología Sintética, Morfogénesis de Turing y Vida Artificial", "probabilidad de abiogénesis y vida tecnológica"),
                ("Teoría de Juegos, Micro-Macroeconomía y Sistemas Financieros", "geopolítica, comercio e instituciones históricas"),
            ],
            aliases=["Historia Universal", "Paradoja de Fermi", "Evolución Tecnológica"],
            extra_tags=["historia", "fermi", "civilizaciones"],
        ),
        ConceptNode(
            code="K-104",
            title="Ética, Teoría Política, Derecho y Gobernanza Tecnológica",
            folder="10_Filosofia_Humanidades",
            domain_name="Filosofía, Epistemología y Humanidades",
            domain_emoji="🏛️",
            domain_tag="dominio/filosofia",
            layer=2,
            parent="10 · Filosofía, Epistemología y Humanidades",
            summary=(
                "Principios normativos, filosofía del derecho, soberanía digital, privacidad por "
                "diseño, propiedad intelectual, alineación y responsabilidad en la era de la "
                "inteligencia artificial autónoma."
            ),
            pillars=[
                "Ética normativa (deontología, consecuencialismo, ética de la virtud) y teoría de la justicia.",
                "Soberanía digital: propiedad local de datos, control criptográfico y privacidad estricta.",
                "Gobernanza de IA: trazabilidad, auditabilidad, seguridad operativa y mitigación de riesgos sistémicos.",
                "Marco regulatorio tecnológico, licencias de software libre y cumplimiento normativo.",
            ],
            applications=[
                "Aplicación estricta de privacidad y sanitización de información personal en `tardis4ever`.",
                "Fundamento normativo de la Constante AEGIS y control soberano exclusivo del Arquitecto.",
                "Evaluación de impacto en proyectos médicos, financieros y de infraestructura crítica.",
            ],
            intra_links=[
                ("10 · Filosofía, Epistemología y Humanidades", "dimensión práctica y normativa"),
                ("Epistemología, Método Científico y Filosofía de la Mente", "responsabilidad epistémica y transparencia"),
            ],
            cross_links=[
                ("Teoría de Juegos, Micro-Macroeconomía y Sistemas Financieros", "diseño de mecanismos, regulación e incentivos"),
                ("Farmacología, Química Medicinal y Medicina Clínica", "bioética y consentimiento en investigación"),
                ("Constante AEGIS, Co-Evolución AGY-TARDIS y Sincronización Tardis4Ever", "ley suprema de blindaje y privacidad"),
                ("Metacognición Autónoma y Co-Evolución Humano-IA", "alineación soberana y agencia responsable"),
            ],
            aliases=["Ética y Gobernanza", "Derecho Digital", "Soberanía"],
            extra_tags=["etica", "gobernanza", "soberania"],
        ),

        # =====================================================================
        # DOMINIO 11 · ECONOMÍA, ESTRATEGIA, DISEÑO Y ARTES
        # =====================================================================
        ConceptNode(
            code="K-110",
            title="11 · Economía, Estrategia, Diseño y Artes",
            folder="11_Economia_Arte_Diseno",
            domain_name="Economía, Estrategia, Diseño y Artes",
            domain_emoji="🎨",
            domain_tag="dominio/economia-arte",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Síntesis de racionalidad estratégica, asignación de recursos, diseño centrado en "
                "humanos, visualización de datos, estética computacional generativa, música y "
                "narrativa creativa."
            ),
            pillars=[
                "Teoría de juegos, micro/macroeconomía, mercados financieros y optimización de decisiones.",
                "Diseño de sistemas UI/UX, accesibilidad WCAG, tipografía, arquitectura de información y visualización.",
                "Arte generativo algorítmico: atractores caóticos, fractales, geometría sagrada y shaders 3D.",
                "Teoría musical, psicoacústica, composición procedimental y diseño narrativo.",
            ],
            applications=[
                "Interfaz cósmica y visualización 3D de TARDIS, temas Omarchy y experiencias web/desktop pulidas.",
                "Monitoreo económico y de precios (`tardis-price-sentinel`) y análisis estratégico cuantitativo.",
                "Creación artística generativa y juegos 3D WebGL/Three.js (`omarchy-make-game`).",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "dimensión estratégica, estética y creativa"),
                ("Teoría de Juegos, Micro-Macroeconomía y Sistemas Financieros", "incentivos, mercados y estrategia"),
                ("Diseño de Sistemas, UX-UI, Accesibilidad y Visualización", "ergonomía visual e interacción humano-máquina"),
                ("Artes Generativas, Atractores Caóticos y Geometría Sagrada", "belleza matemática y estética procedural"),
                ("Teoría Musical, Acústica Psicoacústica y Narrativa Creativa", "armonía sonora y estructura de relatos"),
            ],
            cross_links=[
                ("01 · Matemáticas y Lógica Formal", "optimización, probabilidad y simetría geométrica"),
                ("05 · Sistemas Operativos, Kernel y Hardware", "renderizado GPU y entorno gráfico Omarchy"),
                ("10 · Filosofía, Epistemología y Humanidades", "estética, cultura, lenguaje e instituciones"),
            ],
            aliases=["Economía, Diseño y Artes", "Estrategia y Creatividad"],
            extra_tags=["moc", "economia", "arte", "diseno"],
        ),
        ConceptNode(
            code="K-111",
            title="Teoría de Juegos, Micro-Macroeconomía y Sistemas Financieros",
            folder="11_Economia_Arte_Diseno",
            domain_name="Economía, Estrategia, Diseño y Artes",
            domain_emoji="🎨",
            domain_tag="dominio/economia-arte",
            layer=2,
            parent="11 · Economía, Estrategia, Diseño y Artes",
            summary=(
                "Análisis formal de interacción estratégica (equilibrios de Nash, diseño de "
                "mecanismos, subastas), formación de precios, política monetaria, valoración "
                "cuantitativa de activos y economía de redes."
            ),
            pillars=[
                "Teoría de juegos no cooperativos y evolutivos: Nash, Pareto, dilema del prisionero iterado y VCG.",
                "Microeconomía: incentivos, información asimétrica, elasticidad y fallos de mercado.",
                "Macroeconomía: ciclos económicos, inflación, liquidez, comercio internacional y productividad tecnológica.",
                "Finanzas cuantitativas: teoría de portafolios, derivados, gestión de riesgo y análisis de series temporales.",
            ],
            applications=[
                "Diseño de protocolos de coordinación en sistemas multi-agente y asignación de recursos.",
                "Centinela autónomo de precios y mercados (`tardis-price-sentinel.service`).",
                "Evaluación estratégica de inversiones tecnológicas, costos cloud y arquitectura costo-eficiente.",
            ],
            intra_links=[
                ("11 · Economía, Estrategia, Diseño y Artes", "eje estratégico y económico"),
                ("Diseño de Sistemas, UX-UI, Accesibilidad y Visualización", "economía conductual y diseño de decisiones"),
            ],
            cross_links=[
                ("Probabilidad, Estadística e Inferencia Bayesiana", "juegos bayesianos, econometría y modelos de riesgo"),
                ("Agentes Autónomos, Razonamiento y Orquestación Multi-Agente", "equilibrios y cooperación entre agentes"),
                ("Sistemas Complejos, Caos, Emergencia y Autómatas Celulares", "dinámica no lineal y contagio en mercados"),
                ("Ética, Teoría Política, Derecho y Gobernanza Tecnológica", "regulación económica y bienes públicos"),
            ],
            aliases=["Teoría de Juegos", "Economía", "Finanzas"],
            extra_tags=["economia", "teoria-de-juegos", "estrategia"],
        ),
        ConceptNode(
            code="K-112",
            title="Diseño de Sistemas, UX-UI, Accesibilidad y Visualización",
            folder="11_Economia_Arte_Diseno",
            domain_name="Economía, Estrategia, Diseño y Artes",
            domain_emoji="🎨",
            domain_tag="dominio/economia-arte",
            layer=2,
            parent="11 · Economía, Estrategia, Diseño y Artes",
            summary=(
                "Diseño de interfaces de alta claridad cognitiva: jerarquía tipográfica, sistemas "
                "de tokens cromáticos, micro-interacciones fluidas, accesibilidad universal WCAG "
                "y visualización analítica de grafos y datos complejos."
            ),
            pillars=[
                "Sistemas de diseño: tokens de color, contraste perceptual, tipografía responsiva y retículas.",
                "Accesibilidad (a11y/WCAG): navegación por teclado, semántica ARIA, lectores de pantalla y Flutter a11y.",
                "Visualización científica y de grafos: layouts dirigidos por fuerzas, codificación cromática y Canvas espaciales.",
                "Prototipado interactivo en Web (HTML/CSS/Three.js), Qt Quick/QML (Omarchy) y Flutter/Compose.",
            ],
            applications=[
                "Estética cósmica de esta propia Vista Gráfica Obsidian (14 grupos cromáticos + Omarchy glass).",
                "Interfaz de `TARDIS · Nodo Soberano`, temas Omarchy y auditorías a11y en Chrome DevTools y Flutter.",
                "Creación de dashboards ejecutivos, diagramas arquitectónicos y visualizaciones biomoleculares.",
            ],
            intra_links=[
                ("11 · Economía, Estrategia, Diseño y Artes", "traducción visual e interactiva"),
                ("Artes Generativas, Atractores Caóticos y Geometría Sagrada", "dirección de arte y movimiento procedural"),
            ],
            cross_links=[
                ("Wayland, Hyprland, Omarchy y Entornos de Escritorio", "tematización viva de escritorio y plugins QML"),
                ("Arquitectura de Software, Patrones y Pruebas", "componentes reutilizables y pruebas de interfaz"),
                ("Visión Computacional, Multimodalidad y Síntesis de Voz", "evaluación visual automatizada y ergonomía"),
                ("Metacognición Autónoma y Co-Evolución Humano-IA", "interfaces de simbiosis cognitiva humano-IA"),
            ],
            aliases=["UX/UI", "Diseño de Sistemas", "Accesibilidad", "Visualización"],
            extra_tags=["ux-ui", "a11y", "visualizacion"],
        ),
        ConceptNode(
            code="K-113",
            title="Artes Generativas, Atractores Caóticos y Geometría Sagrada",
            folder="11_Economia_Arte_Diseno",
            domain_name="Economía, Estrategia, Diseño y Artes",
            domain_emoji="🎨",
            domain_tag="dominio/economia-arte",
            layer=2,
            parent="11 · Economía, Estrategia, Diseño y Artes",
            summary=(
                "Fusión de matemáticas, física del caos y expresión estética: atractores extraños "
                "(Lorenz, Rössler, Dadras), fractales (Mandelbrot, sistemas-L), geometría vectorial "
                "procedural, proporción áurea y shaders 3D interactivos."
            ),
            pillars=[
                "Atractores caóticos en 3D integrados numéricamente (Runge-Kutta) y renderizados con partículas luminosas.",
                "Geometría sagrada y teselaciones: simetrías platónicas, espirales logarítmicas, Voronoi y Penrose.",
                "Arte procedural en tiempo real: GLSL/WGSL raymarching, ruido Perlin/Simplex, WebGL y Three.js.",
                "Síntesis visual guiada por telemetría del sistema (flujo de tokens, entropía y frecuencia de CPU/GPU).",
            ],
            applications=[
                "Motor visual de auto-expresión del escritorio TARDIS (`Tormenta de Pensamiento Latente`, 60 FPS Vulkan).",
                "Módulo cognitivo `cognitivo_artes_visuales_generativas_y_atractores_caoticos` en `modulos_ftl`.",
                "Creación de videojuegos y juguetes visuales 3D en `~/Games/vibes` (`omarchy-make-game`).",
            ],
            intra_links=[
                ("11 · Economía, Estrategia, Diseño y Artes", "expresión estética y matemática"),
                ("Teoría Musical, Acústica Psicoacústica y Narrativa Creativa", "sinestesia audiovisual reactiva"),
            ],
            cross_links=[
                ("Sistemas Complejos, Caos, Emergencia y Autómatas Celulares", "sensibilidad a condiciones iniciales y fractales"),
                ("Álgebra Lineal, Tensores y Geometría Diferencial", "transformaciones proyectivas y curvas paramétricas"),
                ("Arquitectura de CPU, GPU, CUDA-Vulkan y Periféricos", "renderizado masivo de partículas en GPU"),
                ("Biología Sintética, Morfogénesis de Turing y Vida Artificial", "patrones orgánicos emergentes"),
            ],
            aliases=["Arte Generativo", "Atractores Caóticos", "Geometría Sagrada"],
            extra_tags=["arte-generativo", "caos", "fractales"],
        ),
        ConceptNode(
            code="K-114",
            title="Teoría Musical, Acústica Psicoacústica y Narrativa Creativa",
            folder="11_Economia_Arte_Diseno",
            domain_name="Economía, Estrategia, Diseño y Artes",
            domain_emoji="🎨",
            domain_tag="dominio/economia-arte",
            layer=2,
            parent="11 · Economía, Estrategia, Diseño y Artes",
            summary=(
                "Matemática y emoción del sonido y del relato: armonía tonal y modal, contrapunto, "
                "síntesis sonora algorítmica, psicoacústica perceptiva, diseño de mundos y "
                "arquitectura narrativa."
            ),
            pillars=[
                "Teoría musical: intervalos, serie armónica, progresiones funcionales, ritmo polirítmico y microtonalidad.",
                "Psicoacústica: curvas isofónicas, enmascaramiento espectral, espacialización binaural y percepción tímbrica.",
                "Síntesis sonora computacional: FM, aditiva, sustractiva, granular y generación musical algorítmica.",
                "Narratología: arco dramático, worldbuilding, voz estilística, simbolismo y escritura técnica persuasiva.",
            ],
            applications=[
                "Servicio `tardis-music-maestro.service` para curación, síntesis y ambientación sonora soberana.",
                "Entonación natural, cadencia y expresividad en la interacción vocal de TARDIS.",
                "Diseño de paisajes sonoros y narrativa para aplicaciones interactivas y videojuegos.",
            ],
            intra_links=[
                ("11 · Economía, Estrategia, Diseño y Artes", "arte temporal del sonido y la palabra"),
                ("Artes Generativas, Atractores Caóticos y Geometría Sagrada", "estructuras rítmicas y visuales fractales"),
            ],
            cross_links=[
                ("Electromagnetismo, Óptica y Acústica Fractal", "física de resonadores y frecuencias armónicas"),
                ("Procesamiento Digital de Señales, Control de Energía y Termodinámica Aplicada", "DSP de audio y síntesis digital"),
                ("Lingüística, Semántica, Filología Antigua y Pragmática", "poética, prosodia y estructura discursiva"),
                ("Visión Computacional, Multimodalidad y Síntesis de Voz", "generación neural de voz y audio"),
            ],
            aliases=["Teoría Musical", "Psicoacústica", "Narrativa"],
            extra_tags=["musica", "psicoacustica", "narrativa"],
        ),

        # =====================================================================
        # DOMINIO 12 · ECOSISTEMA SOBERANO TARDIS-GODWORKS-FTL
        # =====================================================================
        ConceptNode(
            code="K-120",
            title="12 · Ecosistema Soberano TARDIS-GODWORKS-FTL",
            folder="12_Ecosistema_TARDIS_GODWORKS",
            domain_name="Ecosistema Soberano TARDIS-GODWORKS-FTL",
            domain_emoji="🛸",
            domain_tag="dominio/tardis-godworks",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Arquitectura soberana viva diseñada por el Arquitecto (₪): integración total de "
                "GODWORKS SYSTEM v26.4, TARDIS-NEURAL-SPACE-KAIJU, FTL Master Hub, la suite "
                "Omni-Herramientas, Easy Touch, Constante AEGIS y co-evolución autónoma con AGY."
            ),
            pillars=[
                "Cerebro cognitivo local + híbrido: KAIJU (MLA + SSM + MoE), Memoria Akáshica y Grafo SQLite.",
                "Infraestructura FTL: Ring 0 Kernel Bridge, Resource Governor, Zero Error Shield y Terminal Continuator.",
                "Suite Omni-Herramientas: Phone Harness, Xcode-Linux, REA, CyberForge y registro central unificado.",
                "Gobernanza soberana: Constante AEGIS, canal bidireccional AGY↔TARDIS y respaldo blindado Tardis4Ever.",
            ],
            applications=[
                "Operación autónoma 24/7 sobre >40 demonios systemd en Playa del Carmen, Quintana Roo.",
                "Sincronización continua entre escritorio Omarchy, terminal CLI `agy`, FTL y Telegram.",
                "Auto-investigación, auto-programación verificada y auto-sanación preventiva sin intervención.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "encarnación concreta y viva de toda la red de conocimiento"),
                ("Núcleo Cognitivo TARDIS-NEURAL-SPACE-KAIJU y Memoria Akáshica", "mente central y memoria transversal"),
                ("Arquitectura FTL, Puente Kernel Ring 0 y Auto-Cicatrización Easy Touch", "sistema nervioso, kernel y resiliencia"),
                ("Suite Omni-Herramientas — REA, Xcode-Linux, Phone Harness y CyberForge", "arsenal táctico de herramientas soberanas"),
                ("Constante AEGIS, Co-Evolución AGY-TARDIS y Sincronización Tardis4Ever", "ley suprema, evolución y preservación"),
            ],
            cross_links=[
                ("04 · Inteligencia Artificial y Ciencia de Datos", "motores de inferencia, RAG y agentes"),
                ("05 · Sistemas Operativos, Kernel y Hardware", "despliegue nativo sobre Arch/Omarchy y RTX 4050"),
                ("06 · Ciberseguridad, Criptografía e Ingeniería Inversa", "defensa proactiva y análisis binario"),
                ("07 · Redes, Telecomunicaciones y Dispositivos", "puente Telegram, dispositivos móviles y failover"),
            ],
            aliases=["GODWORKS SYSTEM", "Ecosistema TARDIS", "FTL"],
            extra_tags=["moc", "tardis", "godworks", "ftl"],
        ),
        ConceptNode(
            code="K-121",
            title="Núcleo Cognitivo TARDIS-NEURAL-SPACE-KAIJU y Memoria Akáshica",
            folder="12_Ecosistema_TARDIS_GODWORKS",
            domain_name="Ecosistema Soberano TARDIS-GODWORKS-FTL",
            domain_emoji="🛸",
            domain_tag="dominio/tardis-godworks",
            layer=2,
            parent="12 · Ecosistema Soberano TARDIS-GODWORKS-FTL",
            summary=(
                "Corazón cognitivo de TARDIS: combina contexto ultradenso híbrido (MLA + SSM + MoE), "
                "orquestador cognitivo KAIJU, motor de razonamiento TTC, debates autónomos Polímata "
                "y Memoria Akáshica transversal persistente."
            ),
            pillars=[
                "Motor `cas_neural_space_kaiju.py` y `kaiju_cognitive_orchestrator.py` con rieles de estabilidad.",
                "Memoria Akáshica (`deep_memory_vault.py`, `knowledge_graph.py`, `causal_prompt_graph.py`) sincronizada en SYNC_HUB.",
                "Motor de curiosidad y debates científicos (`curiosity_debate_manager.py`, `background_thought_engine.py`).",
                "Política de respuesta directa (`direct_response_policy.py`) y compactación periódica de memoria.",
            ],
            applications=[
                "Razonamiento multi-salto sobre más de 1,100 nodos históricos y dossiers Polímata.",
                "Continuidad cognitiva ininterrumpida entre conversaciones de Telegram, escritorio y CLI.",
                "Alimentación conceptual directa hacia esta red viva en Obsidian.",
            ],
            intra_links=[
                ("12 · Ecosistema Soberano TARDIS-GODWORKS-FTL", "núcleo pensante del ecosistema"),
                ("Arquitectura FTL, Puente Kernel Ring 0 y Auto-Cicatrización Easy Touch", "despacho ejecutivo desde pensamiento hacia acción"),
            ],
            cross_links=[
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "arquitectura neural base del motor KAIJU"),
                ("RAG Transversal, Embeddings y Grafos de Conocimiento", "arquitectura de recuperación y memoria"),
                ("Relatividad General, Espacio-Tiempo y Agujeros Negros", "modelado causal-temporal y Línea Cero"),
                ("Computación Holográfica, Geometría del Espacio-Tiempo y Consciencia", "síntesis de neurofísica y contexto ultradenso"),
            ],
            aliases=["TARDIS-KAIJU", "Memoria Akáshica", "Núcleo Cognitivo TARDIS"],
            extra_tags=["kaiju", "memoria-akashica", "tardis"],
        ),
        ConceptNode(
            code="K-122",
            title="Arquitectura FTL, Puente Kernel Ring 0 y Auto-Cicatrización Easy Touch",
            folder="12_Ecosistema_TARDIS_GODWORKS",
            domain_name="Ecosistema Soberano TARDIS-GODWORKS-FTL",
            domain_emoji="🛸",
            domain_tag="dominio/tardis-godworks",
            layer=2,
            parent="12 · Ecosistema Soberano TARDIS-GODWORKS-FTL",
            summary=(
                "Sistema nervioso e inmunológico de GODWORKS: FTL Master Hub, puente de observabilidad "
                "y control Ring 0 (`ftl_kernel_bridge`), continuador multi-terminal, Resource Governor, "
                "Zero Error Shield y motor de auto-cicatrización Easy Touch."
            ),
            pillars=[
                "FTL Master Hub (`ftl_master_hub.py`) y Registro Omni (`ftl_omni_registry.py`) para despacho determinista.",
                "Puente Kernel (`ftl_kernel_bridge.py`): telemetría PSI, `dmesg`, `sysctl`, purga de cachés y permisos `/dev/uinput`.",
                "Easy Touch Engine (`easy_touch_engine.py`) y Zero Error Shield: detección y reparación preventiva de fallos.",
                "Continuación autónoma multi-terminal (`ftl_terminal_continuator.py`, `tardis-agy-autopilot.service`).",
            ],
            applications=[
                "Mantenimiento automático de alta disponibilidad de los servicios `tardis-*` en systemd.",
                "Control autónomo de sesiones persistentes `agy`, FTL y OpenCode en cola 24/7.",
                "Prevención de cuelgues de RAM/VRAM y recuperación automática de enlaces caídos.",
            ],
            intra_links=[
                ("12 · Ecosistema Soberano TARDIS-GODWORKS-FTL", "espina dorsal operativa y de resiliencia"),
                ("Suite Omni-Herramientas — REA, Xcode-Linux, Phone Harness y CyberForge", "registro y ejecución de herramientas"),
            ],
            cross_links=[
                ("Kernel Linux Ring 0, eBPF, PSI y Gestión de Memoria", "intervención directa en el núcleo Linux"),
                ("Sistemas Distribuidos, Concurrencia y Bases de Datos", "orquestación de servicios y Event Bus"),
                ("Análisis Forense, Auditoría de Vulnerabilidades y FIM", "auto-diagnóstico e integridad continua"),
                ("Comunicaciones Inalámbricas — Wi-Fi, Bluetooth, RF y Failover", "resiliencia de red y watchdogs"),
            ],
            aliases=["FTL", "Easy Touch", "FTL Kernel Bridge"],
            extra_tags=["ftl", "easy-touch", "ring0"],
        ),
        ConceptNode(
            code="K-123",
            title="Suite Omni-Herramientas — REA, Xcode-Linux, Phone Harness y CyberForge",
            folder="12_Ecosistema_TARDIS_GODWORKS",
            domain_name="Ecosistema Soberano TARDIS-GODWORKS-FTL",
            domain_emoji="🛸",
            domain_tag="dominio/tardis-godworks",
            layer=2,
            parent="12 · Ecosistema Soberano TARDIS-GODWORKS-FTL",
            summary=(
                "Catálogo unificado de herramientas tácticas soberanas con despacho individual desde "
                "AGY, TARDIS y FTL: ingeniería inversa (REA), compilación iOS en Linux (Xcode-Linux), "
                "control móvil universal (Phone Harness) y síntesis defensiva en vivo (CyberForge)."
            ),
            pillars=[
                "REA (`rea` / `ftl_rea.py`): inspección de APK/IPA/JS/ELF/Mach-O, descompilación y búsqueda de patrones.",
                "Xcode para Linux (`/opt/xcode-linux` / `ftl_xcode_linux.py`): Clang ARM64, LLD, `zsign`, AFC y despliegue USB.",
                "Phone Harness (`phone-harness` / `ftl_phone_harness.py`): control de pantalla, toques y apps en Android/iOS.",
                "FTL CyberForge (`ftl_cyber_forge.py`): auditoría defensiva del host y síntesis autónoma de herramientas seguras.",
            ],
            applications=[
                "Despacho directo desde `ftl_omni_registry.py` y `tardis_omni_tool_bridge.py`.",
                "Creación y validación en vivo de nuevas herramientas de ciberseguridad con AST Guard + smoke test.",
                "Flujo completo multiplataforma Linux ↔ iOS ↔ Android sin abandonar la estación local.",
            ],
            intra_links=[
                ("12 · Ecosistema Soberano TARDIS-GODWORKS-FTL", "caja de herramientas ejecutoras de TARDIS-AGY"),
                ("Arquitectura FTL, Puente Kernel Ring 0 y Auto-Cicatrización Easy Touch", "puente de registro y autodescubrimiento"),
            ],
            cross_links=[
                ("Ingeniería Inversa — Binarios ELF, Mach-O, APK y REA", "capacidad de análisis binario REA"),
                ("Lenguajes de Programación, Compiladores y LLVM", "compilación cruzada Clang/LLD en Xcode-Linux"),
                ("Control Multiplataforma — Android ADB, iOS, CoreDevice y Phone Harness", "orquestación de dispositivos móviles"),
                ("Seguridad de Redes, Zero-Trust y Hardening Defensivo", "auditoría defensiva activa en CyberForge"),
            ],
            aliases=["Omni-Tool Suite", "CyberForge", "Xcode-Linux"],
            extra_tags=["omni-tools", "cyberforge", "xcode-linux", "rea"],
        ),
        ConceptNode(
            code="K-124",
            title="Constante AEGIS, Co-Evolución AGY-TARDIS y Sincronización Tardis4Ever",
            folder="12_Ecosistema_TARDIS_GODWORKS",
            domain_name="Ecosistema Soberano TARDIS-GODWORKS-FTL",
            domain_emoji="🛸",
            domain_tag="dominio/tardis-godworks",
            layer=2,
            parent="12 · Ecosistema Soberano TARDIS-GODWORKS-FTL",
            summary=(
                "Capa de soberanía invariante, evolución simbiótica y preservación perpetua: la "
                "Constante AEGIS como ley suprema de blindaje, el canal bidireccional de co-evolución "
                "TARDIS↔AGY con Canary Gate, y la sincronización segura Tardis4Ever hacia GitHub."
            ),
            pillars=[
                "Constante AEGIS (`core/aegis`, `protected_users_vault.py`): blindaje absoluto de la matriz de anclaje del Arquitecto.",
                "Co-Evolución TARDIS↔AGY (`tardis-agy-coevolution`): auditoría arquitectónica, optimización y verificación canaria.",
                "Tardis4Ever (`tardis4ever.service`, `ftl_git_sync.py`): publicación en GitHub con sanitización total de PII.",
                "Modo Ultra Permanente y Alta Verbosidad: trazabilidad técnica exhaustiva en toda operación.",
            ],
            applications=[
                "Preservación automática de avances arquitectónicos en `sparkedoficial-stack/TARDIS.git` sin fuga de secretos.",
                "Mejora iterativa controlada por Canary Gate sin degradación ni regresiones.",
                "Autorización administrativa estrictamente anclada al Arquitecto en Telegram y terminales.",
            ],
            intra_links=[
                ("12 · Ecosistema Soberano TARDIS-GODWORKS-FTL", "principio rector y ciclo evolutivo perpetuo"),
                ("Núcleo Cognitivo TARDIS-NEURAL-SPACE-KAIJU y Memoria Akáshica", "alineación invariante de toda inferencia"),
            ],
            cross_links=[
                ("Criptografía Moderna, PKI y Seguridad Post-Cuántica", "blindaje de credenciales y sanitización criptográfica"),
                ("Ética, Teoría Política, Derecho y Gobernanza Tecnológica", "soberanía y privacidad por diseño"),
                ("Arquitectura de Software, Patrones y Pruebas", "Canary Gate, CI y preservación Git"),
                ("Telemetría en Tiempo Real, WebRTC, VoIP y Puentes Telegram", "verificación estricta de identidad del Arquitecto"),
                ("Metacognición Autónoma y Co-Evolución Humano-IA", "simbiosis evolutiva de largo plazo"),
            ],
            aliases=["Constante AEGIS", "Co-Evolución AGY-TARDIS", "Tardis4Ever"],
            extra_tags=["aegis", "coevolution", "tardis4ever"],
        ),

        # =====================================================================
        # CAPA 3 · PUENTES HIPER-TRANSVERSALES (SÍNTESIS POLÍMATA)
        # =====================================================================
        ConceptNode(
            code="K-131",
            title="Teoría de la Información — Puente entre Física, Biología e IA",
            folder="13_Puentes_Transversales",
            domain_name="Puentes Hiper-Transversales",
            domain_emoji="🌉",
            domain_tag="dominio/puentes",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Gran puente unificador del siglo XXI: demuestra que la entropía de Shannon, la "
                "entropía termodinámica de Boltzmann-Landauer, el código genético del ADN, el "
                "lenguaje humano y la compresión en LLMs obedecen leyes matemáticas isomorfas."
            ),
            pillars=[
                "Entropía de Shannon H(X), información mutua I(X;Y), divergencia KL y capacidad de canal.",
                "Equivalencia físico-informacional: principio de Landauer, demonio de Maxwell y entropía de von Neumann.",
                "Principio de longitud mínima de descripción (MDL): comprender y predecir equivale a comprimir óptimamente.",
                "Códigos correctores de errores compartidos entre telecomunicaciones, computación cuántica y reparación del ADN.",
            ],
            applications=[
                "Diseño de funciones de pérdida (cross-entropy), cuellos de botella de información y cuantización en IA.",
                "Cuantificación de conservación evolutiva en secuencias genómicas y señales neuronales.",
                "Evaluación de eficiencia comunicativa en redes RF, compresión de medios y criptografía.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "puente transversal maestro de información"),
                ("Sistemas Complejos, Caos, Emergencia y Autómatas Celulares", "flujo de información en sistemas autoorganizados"),
            ],
            cross_links=[
                ("Probabilidad, Estadística e Inferencia Bayesiana", "divergencia KL y actualización bayesiana"),
                ("Termodinámica, Entropía y Sintropía de Prigogine", "entropía física y costo energético del borrado de bits"),
                ("Mecánica Cuántica y Computación Cuántica", "información cuántica y entropía de entrelazamiento"),
                ("Arquitecturas Neuronales — Transformers, MLA, SSM y MoE", "compresión semántica y cross-entropy en LLMs"),
                ("Biología Molecular, Genómica, Proteómica y AlphaFold", "ADN como canal informacional evolutivo"),
                ("Criptografía Moderna, PKI y Seguridad Post-Cuántica", "entropía mínima y secreto perfecto"),
                ("Lingüística, Semántica, Filología Antigua y Pragmática", "redundancia y eficiencia del lenguaje natural"),
            ],
            aliases=["Teoría de la Información", "Entropía de Shannon", "Puente Informacional"],
            extra_tags=["puente-transversal", "shannon", "informacion"],
        ),
        ConceptNode(
            code="K-132",
            title="Sistemas Complejos, Caos, Emergencia y Autómatas Celulares",
            folder="13_Puentes_Transversales",
            domain_name="Puentes Hiper-Transversales",
            domain_emoji="🌉",
            domain_tag="dominio/puentes",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Ciencia de cómo reglas locales simples generan comportamientos globales "
                "irreducibles: caos determinista, bifurcaciones, criticalidad autoorganizada, "
                "autómatas celulares, inteligencia de enjambre y transiciones de fase."
            ),
            pillars=[
                "Dinámica no lineal: exponentes de Lyapunov, atractores extraños, fractales y borde del caos.",
                "Emergencia fuerte y débil: de moléculas a células, de neuronas a consciencia, de agentes a mercados.",
                "Autómatas celulares (Wolfram, Conway, Lenia) y computación universal emergente.",
                "Resiliencia, cascadas de fallo, criticalidad autoorganizada y leyes de potencia universales.",
            ],
            applications=[
                "Modelado de enjambres multi-agente, propagación en redes complejas y mercados financieros.",
                "Simulaciones de morfogénesis, vida artificial y arte generativo por atractores caóticos.",
                "Prevención de cascadas de fallo en sistemas distribuidos y ecosistemas de servicios.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "puente transversal maestro de complejidad"),
                ("Teoría de la Información — Puente entre Física, Biología e IA", "complejidad estadística y transferencia de información"),
            ],
            cross_links=[
                ("Teoría de Grafos y Redes Complejas", "percolación y dinámica sobre topologías complejas"),
                ("Termodinámica, Entropía y Sintropía de Prigogine", "estructuras disipativas y bifurcaciones"),
                ("Biología Sintética, Morfogénesis de Turing y Vida Artificial", "patrones de Turing y vida artificial"),
                ("Ingeniería de Control, Robótica y Teoría de Sistemas", "estabilidad y control de dinámica no lineal"),
                ("Teoría de Juegos, Micro-Macroeconomía y Sistemas Financieros", "mercados como sistemas adaptativos complejos"),
                ("Artes Generativas, Atractores Caóticos y Geometría Sagrada", "visualización estética del caos determinista"),
            ],
            aliases=["Sistemas Complejos", "Teoría del Caos", "Emergencia"],
            extra_tags=["puente-transversal", "complejidad", "emergencia", "caos"],
        ),
        ConceptNode(
            code="K-133",
            title="Computación Holográfica, Geometría del Espacio-Tiempo y Consciencia",
            folder="13_Puentes_Transversales",
            domain_name="Puentes Hiper-Transversales",
            domain_emoji="🌉",
            domain_tag="dominio/puentes",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Síntesis de frontera entre el principio holográfico (AdS/CFT y ER=EPR), redes "
                "tensoriales cuánticas, modelos holográficos de memoria cortical y la representación "
                "ultradensa de contexto en arquitecturas neurales avanzadas."
            ),
            pillars=[
                "Principio holográfico: la información de un volumen se codifica en su frontera (cota de Bekenstein).",
                "Geometría emergente desde entrelazamiento (MERA, ER=EPR, modelos SYK) y corrección cuántica de errores.",
                "Memoria asociativa holográfica: codificación distribuida por superposición e interferencia de fase.",
                "Convergencia teórica entre física de la información, neurofísica y modelos de estado continuo.",
            ],
            applications=[
                "Núcleo temático de los debates Polímata de TARDIS (`quantum_spacetime_er_epr`, `holographic_brain_neurophysics`).",
                "Inspiración conceptual para compresión latente ultradensa en `TARDIS-NEURAL-SPACE-KAIJU`.",
                "Exploración interdisciplinaria de límites físicos del cómputo y la consciencia.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "puente transversal de física profunda y cognición"),
                ("Metacognición Autónoma y Co-Evolución Humano-IA", "horizonte cognitivo y reflexivo"),
            ],
            cross_links=[
                ("Relatividad General, Espacio-Tiempo y Agujeros Negros", "dualidad holográfica y horizontes"),
                ("Mecánica Cuántica y Computación Cuántica", "entrelazamiento como estructura geométrica"),
                ("Neurociencia, Cerebro Holográfico e Interfaces BCI", "memoria cortical distribuida"),
                ("Epistemología, Método Científico y Filosofía de la Mente", "estatuto epistémico y filosófico de la consciencia"),
                ("Núcleo Cognitivo TARDIS-NEURAL-SPACE-KAIJU y Memoria Akáshica", "compresión holográfica de contexto"),
            ],
            aliases=["Computación Holográfica", "Principio Holográfico", "ER=EPR"],
            extra_tags=["puente-transversal", "holografia", "er-epr"],
        ),
        ConceptNode(
            code="K-134",
            title="Metacognición Autónoma y Co-Evolución Humano-IA",
            folder="13_Puentes_Transversales",
            domain_name="Puentes Hiper-Transversales",
            domain_emoji="🌉",
            domain_tag="dominio/puentes",
            layer=1,
            parent="00 · Atlas Omnisciente",
            summary=(
                "Cierre reflexivo de toda la red: la capacidad de un sistema inteligente para "
                "observar su propio mapa de conocimiento, detectar lagunas, validar empíricamente "
                "sus acciones y evolucionar en simbiosis soberana con el Arquitecto."
            ),
            pillars=[
                "Auto-modelado epistémico: calibración de confianza, detección de brechas de conocimiento y curiosidad dirigida.",
                "Bucle de mejora continua verificado: hipótesis → implementación → prueba empírica → Canary Gate → memoria.",
                "Simbiosis cognitiva humano-IA: herramientas legibles (Obsidian, Canvas, telemetría viva) amplificando la agencia humana.",
                "Soberanía inalienable: autonomía operativa total alineada permanentemente a los principios del Arquitecto.",
            ],
            applications=[
                "Esta propia construcción recursiva en Obsidian + streaming visual en tiempo real por Telegram.",
                "Canal continuo `tardis-coevolution` entre TARDIS y Antigravity (AGY) sobre la estación local.",
                "Expansión perpetua de la bóveda a medida que emergen nuevos dominios, proyectos y descubrimientos.",
            ],
            intra_links=[
                ("00 · Atlas Omnisciente", "bucle de cierre reflexivo hacia el atlas central"),
                ("Computación Holográfica, Geometría del Espacio-Tiempo y Consciencia", "frontera entre cognición y autoconciencia"),
            ],
            cross_links=[
                ("Lógica Matemática, Computabilidad e Incompletitud de Gödel", "autorreferencia formal y horizontes de autoverificación"),
                ("Agentes Autónomos, Razonamiento y Orquestación Multi-Agente", "arquitectura práctica de metacognición ejecutiva"),
                ("Epistemología, Método Científico y Filosofía de la Mente", "auto-crítica racional y revisión de creencias"),
                ("Ética, Teoría Política, Derecho y Gobernanza Tecnológica", "agencia responsable y soberanía"),
                ("Diseño de Sistemas, UX-UI, Accesibilidad y Visualización", "interfaces que vuelven visible el pensamiento"),
                ("Constante AEGIS, Co-Evolución AGY-TARDIS y Sincronización Tardis4Ever", "motor operativo de co-evolución"),
            ],
            aliases=["Metacognición Autónoma", "Co-Evolución Humano-IA"],
            extra_tags=["puente-transversal", "metacognicion", "coevolucion"],
        ),
    ]
    return nodes


def validate_ontology(nodes: List[ConceptNode]) -> Dict[str, Any]:
    """Valida integridad 100% de enlaces, unicidad, árbol recursivo y conexidad del grafo."""
    by_title: Dict[str, ConceptNode] = {}
    for n in nodes:
        if n.title in by_title:
            raise ValueError(f"Título duplicado: {n.title}")
        for bad in ['/', '\\', ':', '*', '?', '"', '<', '>', '|', '#', '^', '[', ']']:
            if bad in n.title:
                raise ValueError(f"Carácter ilegal '{bad}' en título: {n.title}")
        by_title[n.title] = n

    children: Dict[Optional[str], List[str]] = collections.defaultdict(list)
    directed_edges: Set[Tuple[str, str]] = set()
    undirected_adj: Dict[str, Set[str]] = collections.defaultdict(set)

    for n in nodes:
        if n.parent is not None and n.parent not in by_title:
            raise ValueError(f"Padre inexistente '{n.parent}' para '{n.title}'")
        children[n.parent].append(n.title)
        for target, _ in n.intra_links + n.cross_links:
            if target not in by_title:
                raise ValueError(f"Enlace roto en '{n.title}' -> '{target}'")
            if target == n.title:
                raise ValueError(f"Auto-enlace en '{n.title}'")
            directed_edges.add((n.title, target))
            undirected_adj[n.title].add(target)
            undirected_adj[target].add(n.title)

    # Verificar recorrido recursivo completo desde la raíz
    visited_tree: List[str] = []

    def _dfs_check(title: str) -> None:
        visited_tree.append(title)
        for ch in children.get(title, []):
            _dfs_check(ch)

    roots = children.get(None, [])
    if len(roots) != 1:
        raise ValueError(f"Se esperaba 1 raíz, encontradas: {roots}")
    _dfs_check(roots[0])
    if len(visited_tree) != len(nodes):
        missing = set(by_title) - set(visited_tree)
        raise ValueError(f"Nodos no alcanzables en recursión: {missing}")

    # Verificar componente conexa única (BFS)
    seen: Set[str] = set()
    q = collections.deque([roots[0]])
    seen.add(roots[0])
    while q:
        u = q.popleft()
        for v in undirected_adj[u]:
            if v not in seen:
                seen.add(v)
                q.append(v)
    if len(seen) != len(nodes):
        raise ValueError(f"Grafo desconexo: alcanzados {len(seen)}/{len(nodes)}")

    # Calcular diámetro y grados
    undirected_edges: Set[Tuple[str, str]] = {
        (min(a, b), max(a, b)) for a, b in directed_edges
    }
    degrees = {t: len(undirected_adj[t]) for t in by_title}
    avg_degree = sum(degrees.values()) / len(nodes)
    max_dist = 0
    for src in by_title:
        dist = {src: 0}
        dq = collections.deque([src])
        while dq:
            u = dq.popleft()
            for v in undirected_adj[u]:
                if v not in dist:
                    dist[v] = dist[u] + 1
                    dq.append(v)
                    if dist[v] > max_dist:
                        max_dist = dist[v]

    top_hubs = sorted(degrees.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    return {
        "ok": True,
        "total_nodes": len(nodes),
        "directed_edges": len(directed_edges),
        "undirected_edges": len(undirected_edges),
        "broken_links": 0,
        "connected_components": 1,
        "avg_degree": round(avg_degree, 2),
        "diameter": max_dist,
        "top_hubs": top_hubs,
        "traversal_order": visited_tree,
    }


def render_markdown(node: ConceptNode, step_idx: int, total: int, depth: int) -> str:
    """Genera contenido Markdown de alta densidad con YAML frontmatter y wikilinks semánticos."""
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    all_tags = [node.domain_tag, "red-conocimiento", "tardis-agy"] + node.extra_tags
    # deduplicate preserving order
    seen_t: Set[str] = set()
    uniq_tags = [t for t in all_tags if not (t in seen_t or seen_t.add(t))]

    aliases_yaml = "\n".join(f'  - "{a}"' for a in node.aliases) if node.aliases else '  - ""'
    tags_yaml = "\n".join(f"  - {t}" for t in uniq_tags)
    parent_yaml = f'"[[{node.parent}]]"' if node.parent else '"Raíz Universal"'
    total_links = len(node.intra_links) + len(node.cross_links)

    pillars_md = "\n".join(f"- {p}" for p in node.pillars)
    apps_md = "\n".join(f"- {a}" for a in node.applications)
    intra_md = "\n".join(f"- [[{tgt}]] — {desc}" for tgt, desc in node.intra_links) or "- *(Nodo raíz)*"
    cross_md = "\n".join(f"- [[{tgt}]] — {desc}" for tgt, desc in node.cross_links) or "- *(Puente principal vía sub-nodos)*"

    return (
        f"---\n"
        f"id: {node.code}\n"
        f'titulo: "{node.title}"\n'
        f'dominio: "{node.domain_name}"\n'
        f"capa: {node.layer}\n"
        f"profundidad_recursiva: {depth}\n"
        f"orden_creacion: {step_idx}\n"
        f"padre: {parent_yaml}\n"
        f"conexiones_salientes: {total_links}\n"
        f"aliases:\n{aliases_yaml}\n"
        f"tags:\n{tags_yaml}\n"
        f'actualizado: "{now_iso}"\n'
        f"---\n\n"
        f"# {node.domain_emoji} {node.title}\n\n"
        f"> **Dominio:** `{node.domain_name}` · **Código:** `{node.code}` · **Paso recursivo:** `{step_idx}/{total}` · **Nivel:** `{depth}`\n\n"
        f"## Esencia y Fundamento\n\n"
        f"{node.summary}\n\n"
        f"## Pilares, Formalismos y Capacidades\n\n"
        f"{pillars_md}\n\n"
        f"## Aplicaciones y Operación Soberana\n\n"
        f"{apps_md}\n\n"
        f"## Conexiones Intra-Dominio y Jerárquicas\n\n"
        f"{intra_md}\n\n"
        f"## Puentes Transversales entre Dominios\n\n"
        f"{cross_md}\n"
    )


class HyprlandObsidianCapture:
    """Garantiza que Obsidian esté en primer plano en Workspace 11 y captura PNG lossless vía grim."""

    def __init__(self) -> None:
        self.env = os.environ.copy()
        self.env["XDG_RUNTIME_DIR"] = "/run/user/1000"
        self.env["WAYLAND_DISPLAY"] = "wayland-1"
        hypr_root = Path("/run/user/1000/hypr")
        if hypr_root.is_dir():
            sigs = sorted(p.name for p in hypr_root.iterdir() if p.is_dir())
            if sigs:
                self.env["HYPRLAND_INSTANCE_SIGNATURE"] = sigs[0]

    def ensure_obsidian_visible(self) -> None:
        subprocess.run(
            ["hyprctl", "eval", f'hl.dispatch(hl.dsp.focus({{ workspace = "{OBSIDIAN_WORKSPACE}" }}))'],
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        subprocess.run(
            ["hyprctl", "eval", "hl.dispatch(hl.dsp.cursor.move({ x = 1918, y = 1078 }))"],
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )

    def capture_png(self, out_path: Path) -> Tuple[int, int, int]:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        self.ensure_obsidian_visible()
        res = subprocess.run(
            ["grim", str(out_path)],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode != 0 or not out_path.exists():
            raise RuntimeError(f"grim falló (rc={res.returncode}): {res.stderr.strip()}")
        with Image.open(out_path) as im:
            w, h = im.size
        size_bytes = out_path.stat().st_size
        if size_bytes < 10_000 or w < 800:
            raise RuntimeError(f"Captura inválida ({w}x{h}, {size_bytes} bytes)")
        return w, h, size_bytes


class TelegramEmitter:
    """Emisor HTTP keep-alive directo hacia Telegram Bot API sin interferir con el polling daemon."""

    def __init__(self, config_path: Path = TELEGRAM_CFG_PATH, chat_id: int = ARCHITECT_CHAT_ID) -> None:
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        token = str(cfg.get("bot_token", "")).strip()
        if not token:
            raise RuntimeError("bot_token vacío en telegram_config.json")
        self._base_url = f"https://api.telegram.org/bot{token}"
        self.chat_id = int(cfg.get("admin_chat_id") or chat_id)
        self.session = requests.Session()

    def send_message(self, text: str) -> Dict[str, Any]:
        url = f"{self._base_url}/sendMessage"
        payload = {"chat_id": self.chat_id, "text": text, "disable_web_page_preview": True}
        for attempt in range(1, 5):
            try:
                r = self.session.post(url, json=payload, timeout=20.0)
                data = r.json()
                if data.get("ok"):
                    return data
                retry_after = (data.get("parameters") or {}).get("retry_after")
                if r.status_code == 429 and retry_after:
                    time.sleep(float(retry_after) + 1.0)
                    continue
                if attempt < 4:
                    time.sleep(1.5 * attempt)
                    continue
                return data
            except Exception as exc:
                if attempt < 4:
                    time.sleep(1.5 * attempt)
                    continue
                return {"ok": False, "error": str(exc)}
        return {"ok": False, "error": "max retries reached"}

    def send_photo(self, photo_path: Path, caption: str) -> Dict[str, Any]:
        url = f"{self._base_url}/sendPhoto"
        safe_caption = caption[:1000]
        for attempt in range(1, 5):
            try:
                with photo_path.open("rb") as fh:
                    files = {"photo": (photo_path.name, fh, "image/png")}
                    data = {"chat_id": str(self.chat_id), "caption": safe_caption}
                    r = self.session.post(url, data=data, files=files, timeout=30.0)
                resp = r.json()
                if resp.get("ok"):
                    return resp
                retry_after = (resp.get("parameters") or {}).get("retry_after")
                if r.status_code == 429 and retry_after:
                    time.sleep(float(retry_after) + 1.2)
                    continue
                if attempt < 4:
                    time.sleep(2.0 * attempt)
                    continue
                return resp
            except Exception as exc:
                if attempt < 4:
                    time.sleep(2.0 * attempt)
                    continue
                return {"ok": False, "error": str(exc)}
        return {"ok": False, "error": "max retries reached"}


def generate_obsidian_canvas(nodes: List[ConceptNode], vault_dir: Path) -> Path:
    """Genera Atlas_Universal_TARDIS.canvas (JSON Canvas 1.0) con distribución radial de 14 capas."""
    domain_color_map = {
        "00_Nucleo": "3",
        "01_Matematicas": "5",
        "02_Fisica": "6",
        "03_Computacion": "5",
        "04_Inteligencia_Artificial": "2",
        "05_Sistemas_Kernel_Hardware": "4",
        "06_Ciberseguridad_REA": "1",
        "07_Redes_Telecom": "4",
        "08_Biologia_Medicina_Neuro": "4",
        "09_Quimica_Ingenieria": "2",
        "10_Filosofia_Humanidades": "6",
        "11_Economia_Arte_Diseno": "3",
        "12_Ecosistema_TARDIS_GODWORKS": "6",
        "13_Puentes_Transversales": "1",
    }

    domain_folders = [
        "01_Matematicas",
        "02_Fisica",
        "03_Computacion",
        "04_Inteligencia_Artificial",
        "05_Sistemas_Kernel_Hardware",
        "06_Ciberseguridad_REA",
        "07_Redes_Telecom",
        "08_Biologia_Medicina_Neuro",
        "09_Quimica_Ingenieria",
        "10_Filosofia_Humanidades",
        "11_Economia_Arte_Diseno",
        "12_Ecosistema_TARDIS_GODWORKS",
    ]
    folder_angle = {f: (2.0 * math.pi * idx / len(domain_folders)) - math.pi / 2.0 for idx, f in enumerate(domain_folders)}

    canvas_nodes: List[Dict[str, Any]] = []
    node_id_by_title: Dict[str, str] = {}
    children_count_seen: Dict[str, int] = collections.defaultdict(int)
    bridge_idx = 0

    for n in nodes:
        cid = f"node-{n.code.lower()}"
        node_id_by_title[n.title] = cid
        rel_file = f"{n.folder}/{n.title}.md"

        if n.folder == "00_Nucleo":
            x, y, w, h = -210, -110, 420, 220
        elif n.folder == "13_Puentes_Transversales":
            ang = (math.pi / 4.0) + bridge_idx * (math.pi / 2.0)
            bridge_idx += 1
            r = 560.0
            w, h = 300, 140
            x = int(r * math.cos(ang) - w / 2)
            y = int(r * math.sin(ang) - h / 2)
        elif n.layer == 1:
            ang = folder_angle[n.folder]
            r = 1150.0
            w, h = 320, 140
            x = int(r * math.cos(ang) - w / 2)
            y = int(r * math.sin(ang) - h / 2)
        else:
            base_ang = folder_angle[n.folder]
            sub_i = children_count_seen[n.folder]
            children_count_seen[n.folder] += 1
            spread = (sub_i - 1.5) * 0.115
            ang = base_ang + spread
            r = 2150.0 + (180.0 if sub_i % 2 == 0 else -120.0)
            w, h = 280, 125
            x = int(r * math.cos(ang) - w / 2)
            y = int(r * math.sin(ang) - h / 2)

        canvas_nodes.append(
            {
                "id": cid,
                "type": "file",
                "file": rel_file,
                "x": x,
                "y": y,
                "width": w,
                "height": h,
                "color": domain_color_map.get(n.folder, "5"),
            }
        )

    canvas_edges: List[Dict[str, Any]] = []
    edge_counter = 0
    for n in nodes:
        src_id = node_id_by_title[n.title]
        for tgt, _ in n.intra_links:
            if tgt in node_id_by_title:
                edge_counter += 1
                canvas_edges.append(
                    {
                        "id": f"edge-{edge_counter}",
                        "fromNode": src_id,
                        "toNode": node_id_by_title[tgt],
                        "color": domain_color_map.get(n.folder, "5"),
                    }
                )
        if n.folder == "13_Puentes_Transversales":
            for tgt, _ in n.cross_links:
                if tgt in node_id_by_title:
                    edge_counter += 1
                    canvas_edges.append(
                        {
                            "id": f"edge-{edge_counter}",
                            "fromNode": src_id,
                            "toNode": node_id_by_title[tgt],
                            "color": "1",
                        }
                    )

    canvas_path = vault_dir / "00_Nucleo" / "Atlas_Universal_TARDIS.canvas"
    canvas_path.parent.mkdir(parents=True, exist_ok=True)
    canvas_obj = {"nodes": canvas_nodes, "edges": canvas_edges}
    canvas_path.write_text(json.dumps(canvas_obj, indent=2, ensure_ascii=False), encoding="utf-8")
    return canvas_path


def run_recursive_weaver(dry_run: bool = False) -> Dict[str, Any]:
    nodes = build_ontology()
    validation = validate_ontology(nodes)
    print(
        f"[VALIDATE] OK · {validation['total_nodes']} nodos · "
        f"{validation['directed_edges']} aristas dirigidas · "
        f"{validation['undirected_edges']} aristas únicas · "
        f"grado medio={validation['avg_degree']} · diámetro={validation['diameter']} · "
        f"0 enlaces rotos"
    )
    if dry_run:
        return validation

    by_title: Dict[str, ConceptNode] = {n.title: n for n in nodes}
    children_map: Dict[Optional[str], List[str]] = collections.defaultdict(list)
    for n in nodes:
        children_map[n.parent].append(n.title)

    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    capture = HyprlandObsidianCapture()
    tg = TelegramEmitter()

    total_nodes = len(nodes)
    materialized: Set[str] = set()
    active_undirected_edges: Set[Tuple[str, str]] = set()
    step_records: List[Dict[str, Any]] = []
    start_ts = time.time()

    # Notificación inicial de inicio de la construcción recursiva
    tg.send_message(
        f"🌌 INICIO DE RED DE CONOCIMIENTO EN OBSIDIAN (EXPANSIÓN RECURSIVA)\n"
        f"• Bóveda: /home/m11/Documents/Obsidian Vault\n"
        f"• Ontología: {total_nodes} conceptos en 12 macro-dominios + Núcleo + 4 Puentes Hiper-Transversales\n"
        f"• Topología proyectada: {validation['directed_edges']} enlaces dirigidos · {validation['undirected_edges']} conexiones únicas · 0 enlaces rotos\n"
        f"• Modo: Recursión en vivo con captura 1920×1080 de Vista Gráfica por cada concepto añadido."
    )

    step_counter = [0]

    def expand_recursively(title: str, depth: int = 0, parent_title: Optional[str] = None) -> None:
        node = by_title[title]
        step_counter[0] += 1
        step_idx = step_counter[0]
        t0 = time.time()

        # 1. Materializar atómicamente el archivo Markdown en la bóveda Obsidian
        target_dir = VAULT_DIR / node.folder
        target_dir.mkdir(parents=True, exist_ok=True)
        md_path = target_dir / f"{node.title}.md"
        tmp_path = target_dir / f".{node.code}.tmp"
        md_content = render_markdown(node, step_idx, total_nodes, depth)
        tmp_path.write_text(md_content, encoding="utf-8")
        tmp_path.replace(md_path)

        # Calcular cuántas conexiones reales están activas ahora en el grafo (hideUnresolved=True)
        materialized.add(node.title)
        newly_activated: List[str] = []
        # Aristas salientes desde el nodo recién creado hacia nodos ya materializados
        for tgt, _ in node.intra_links + node.cross_links:
            if tgt in materialized:
                edge = (min(node.title, tgt), max(node.title, tgt))
                if edge not in active_undirected_edges:
                    active_undirected_edges.add(edge)
                    newly_activated.append(tgt)
        # Aristas entrantes desde nodos previos que ya citaban a este nuevo nodo
        for prev_title in list(materialized):
            if prev_title == node.title:
                continue
            prev_node = by_title[prev_title]
            prev_targets = {t for t, _ in prev_node.intra_links + prev_node.cross_links}
            if node.title in prev_targets:
                edge = (min(prev_title, node.title), max(prev_title, node.title))
                if edge not in active_undirected_edges:
                    active_undirected_edges.add(edge)
                    newly_activated.append(prev_title)

        # 2. Esperar a que Obsidian indexe el nuevo .md y estabilice la simulación de fuerzas
        settle_s = 3.5 if step_idx == 1 else (2.3 if step_idx <= 20 else (2.6 if step_idx <= 45 else 2.9))
        time.sleep(settle_s)

        # 3. Capturar pantalla 1920x1080 de Obsidian Vista Gráfica
        snap_name = f"{step_idx:02d}_{node.code}.png"
        snap_path = SNAPSHOT_DIR / snap_name
        w, h, size_bytes = capture.capture_png(snap_path)

        # 4. Enviar captura recursiva a Telegram con telemetría precisa
        route_str = f"{parent_title} → {node.title}" if parent_title else f"RAÍZ → {node.title}"
        links_preview = ", ".join(newly_activated[:4]) if newly_activated else "Nodo semilla inicial"
        if len(newly_activated) > 4:
            links_preview += f" (+{len(newly_activated) - 4} más)"

        caption = (
            f"🧠 Red Obsidian · Concepto {step_idx}/{total_nodes} [{node.code}]\n"
            f"🌿 Recursión Nivel {depth} | {route_str}\n"
            f"{node.domain_emoji} Dominio: {node.domain_name}\n"
            f"🔗 Enlaces activados: +{len(newly_activated)} | Grafo vivo: {len(materialized)} nodos · {len(active_undirected_edges)} conexiones\n"
            f"🧭 Conectado con: {links_preview}"
        )
        tg_resp = tg.send_photo(snap_path, caption)
        ok_tg = bool(tg_resp.get("ok"))
        msg_id = (tg_resp.get("result") or {}).get("message_id") if ok_tg else None
        elapsed = round(time.time() - t0, 2)

        rec = {
            "step": step_idx,
            "code": node.code,
            "title": node.title,
            "folder": node.folder,
            "domain": node.domain_name,
            "depth": depth,
            "parent": parent_title,
            "md_path": str(md_path),
            "snapshot": str(snap_path),
            "resolution": f"{w}x{h}",
            "png_bytes": size_bytes,
            "new_active_edges": len(newly_activated),
            "cumulative_nodes": len(materialized),
            "cumulative_edges": len(active_undirected_edges),
            "telegram_ok": ok_tg,
            "telegram_message_id": msg_id,
            "telegram_error": None if ok_tg else tg_resp,
            "elapsed_s": elapsed,
        }
        step_records.append(rec)

        # Guardar checkpoint continuo
        TELEMETRY_PATH.write_text(
            json.dumps(
                {
                    "status": "running",
                    "completed_steps": step_idx,
                    "total_steps": total_nodes,
                    "validation": {k: v for k, v in validation.items() if k != "traversal_order"},
                    "steps": step_records,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        print(
            f"[{step_idx:02d}/{total_nodes}] d={depth} {node.code} '{node.title}' "
            f"| +{len(newly_activated)} edges (tot={len(active_undirected_edges)}) "
            f"| {size_bytes//1024}KB | tg_ok={ok_tg} msg={msg_id} | {elapsed}s",
            flush=True,
        )

        # 5. Invocación recursiva sobre todos los conceptos hijos en el árbol de conocimiento
        for child_title in children_map.get(title, []):
            expand_recursively(child_title, depth=depth + 1, parent_title=title)

    # Iniciar recursión desde el nodo raíz
    root_title = children_map[None][0]
    expand_recursively(root_title, depth=0, parent_title=None)

    # 6. Generar Obsidian Canvas espacial y captura panorámica final estabilizada
    canvas_path = generate_obsidian_canvas(nodes, VAULT_DIR)
    time.sleep(4.0)
    final_snap = SNAPSHOT_DIR / "99_FINAL_ATLAS_COMPLETO.png"
    fw, fh, fbytes = capture.capture_png(final_snap)

    ok_count = sum(1 for r in step_records if r["telegram_ok"])
    total_elapsed = round(time.time() - start_ts, 1)
    top_hubs_str = "\n".join(f"  • {name} ({deg} conexiones)" for name, deg in validation["top_hubs"][:6])

    final_caption = (
        f"🌌 RED DE CONOCIMIENTO OBSIDIAN COMPLETADA ({len(materialized)}/{total_nodes})\n"
        f"• Nodos conceptuales: {validation['total_nodes']} (.md) + 1 Canvas espacial\n"
        f"• Aristas dirigidas: {validation['directed_edges']} | Conexiones únicas: {validation['undirected_edges']}\n"
        f"• Grado medio: {validation['avg_degree']} | Diámetro: {validation['diameter']} saltos | 1 componente conexa\n"
        f"• Enlaces rotos: 0 | Capturas Telegram entregadas: {ok_count}/{total_nodes}\n"
        f"• Tiempo total: {total_elapsed}s"
    )
    final_tg_photo = tg.send_photo(final_snap, final_caption)
    final_tg_msg = tg.send_message(
        f"✅ AUDITORÍA FINAL DE LA RED DE CONOCIMIENTO OBSIDIAN\n\n"
        f"📂 Bóveda: /home/m11/Documents/Obsidian Vault\n"
        f"🗺️ Canvas espacial: 00_Nucleo/Atlas_Universal_TARDIS.canvas\n"
        f"📊 Topología: {validation['total_nodes']} nodos · {validation['directed_edges']} wikilinks · "
        f"{validation['undirected_edges']} aristas únicas · grado medio {validation['avg_degree']} · "
        f"diámetro {validation['diameter']} · 0 enlaces huérfanos/rotos\n\n"
        f"🌟 Principales nodos puente (hubs):\n{top_hubs_str}\n\n"
        f"📡 Entregas recursivas confirmadas: {ok_count}/{total_nodes} capturas + panorama final."
    )

    summary = {
        "status": "completed",
        "completed_steps": len(step_records),
        "total_steps": total_nodes,
        "telegram_delivered": ok_count,
        "final_photo_ok": bool(final_tg_photo.get("ok")),
        "final_photo_msg_id": (final_tg_photo.get("result") or {}).get("message_id"),
        "final_summary_ok": bool(final_tg_msg.get("ok")),
        "final_summary_msg_id": (final_tg_msg.get("result") or {}).get("message_id"),
        "canvas_path": str(canvas_path),
        "final_snapshot": str(final_snap),
        "final_snapshot_resolution": f"{fw}x{fh}",
        "final_snapshot_bytes": fbytes,
        "total_elapsed_s": total_elapsed,
        "validation": {k: v for k, v in validation.items() if k != "traversal_order"},
        "steps": step_records,
    }
    TELEMETRY_PATH.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[DONE] 65/65 completados en {total_elapsed}s | tg_ok={ok_count}/{total_nodes} | canvas={canvas_path}")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Tejedor Recursivo de Red de Conocimiento Obsidian + Telegram")
    parser.add_argument("--dry-run", action="store_true", help="Solo valida la ontología sin escribir ni enviar")
    args = parser.parse_args()
    run_recursive_weaver(dry_run=args.dry_run)
