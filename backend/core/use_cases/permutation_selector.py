"""
PermutationSelector — Selector y scorer de semillas narrativas
===============================================================
Toma la lista de NarrativeSeed generadas por NarrativeMatrix y selecciona
las mejores para una generación específica, considerando:

  1. Score base (rareza × potencial visual) — calculado en NarrativeSeed
  2. Diversidad de ejes — evita que todas las ideas vengan del mismo eje
  3. Compatibilidad con el brief del cliente (si existe)
  4. Compatibilidad con el estilo aprendido (si existe)
  5. Rotación aleatoria controlada — introduce variación entre generaciones
     del mismo libro sin repetir las mismas combinaciones

El selector devuelve exactamente `n_ideas` semillas, una por idea a generar,
distribuidas entre ejes para maximizar variedad creativa.
"""
from __future__ import annotations

import hashlib
import random
import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger("permutation_selector")


@dataclass
class SelectionConfig:
    """Parámetros que afectan cómo se seleccionan las semillas."""
    n_ideas:            int   = 15     # cuántas ideas se van a generar
    min_ejes:           int   = 4      # mínimo de ejes distintos en la selección
    rareza_weight:      float = 0.55   # peso de rareza en el score final
    visual_weight:      float = 0.35   # peso de visual_score en el score final
    brief_boost:        float = 0.15   # boost para seeds compatibles con el brief
    diversity_penalty:  float = 0.20   # penalización al eje ya representado
    rotation_factor:    float = 0.25   # aleatorización (0=determinista, 1=aleatorio)


class PermutationSelector:
    """
    Selecciona y ordena NarrativeSeeds para una generación de ideas.

    Uso:
        selector = PermutationSelector(config)
        best     = selector.select(seeds, n=15, brief="...", run_id="book_id")
        section  = selector.to_prompt_section(best)
    """

    def __init__(self, config: Optional[SelectionConfig] = None):
        self.cfg = config or SelectionConfig()

    def _score_seed(
        self,
        seed,
        brief_lower: str,
        eje_counts: dict[str, int],
        run_entropy: float,
    ) -> float:
        """
        Calcula el score ajustado de una seed para esta selección concreta.

        Factores:
        - base_score: rareza + visual (configurables)
        - brief_boost: sube si la seed menciona conceptos del brief
        - diversity_penalty: baja si el eje ya tiene representación
        - run_entropy: pequeña variación aleatoria reproducible por run_id
        """
        score = (
            seed.rareza_score   * self.cfg.rareza_weight +
            seed.visual_score   * self.cfg.visual_weight
        )

        # Brief boost: si el brief menciona conceptos de la seed
        if brief_lower:
            seed_text = (
                seed.elemento_a + " " +
                seed.elemento_b + " " +
                seed.elemento_c + " " +
                seed.tension
            ).lower()
            brief_words = set(w for w in brief_lower.split() if len(w) > 4)
            matches = sum(1 for w in brief_words if w in seed_text)
            if matches > 0:
                score += self.cfg.brief_boost * min(1.0, matches / 3)

        # Diversity penalty: penalizar si el eje ya está representado
        count = eje_counts.get(seed.eje, 0)
        if count > 0:
            score -= self.cfg.diversity_penalty * min(count, 3)

        # Rotación: pequeña variación aleatoria reproducible
        score += run_entropy * self.cfg.rotation_factor

        return max(0.0, min(1.5, score))

    def select(
        self,
        seeds: list,
        n: int = 15,
        brief: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> list:
        """
        Selecciona las mejores `n` seeds para una generación.

        Args:
            seeds:   Lista de NarrativeSeed (output de NarrativeMatrix.build())
            n:       Número de seeds a retornar
            brief:   Brief del cliente (opcional, mejora la selección)
            run_id:  ID del libro o job (para entropía reproducible por run)

        Returns:
            Lista de NarrativeSeed de tamaño `n`, ordenada por score ajustado.
        """
        if not seeds:
            return []

        brief_lower = (brief or "").lower()

        # Entropía por run: reproducible dado el mismo run_id, variada entre runs
        if run_id:
            h = int(hashlib.md5(run_id.encode()).hexdigest()[:8], 16)
            rng = random.Random(h)
        else:
            rng = random.Random()

        # Calcular entropías individuales por seed (1 float por seed)
        entropies = [rng.uniform(0, 1) for _ in seeds]

        # Primera pasada: score y ordenar
        eje_counts: dict[str, int] = {}
        scored: list[tuple[float, int, object]] = []  # (score, idx_original, seed)

        for i, seed in enumerate(seeds):
            s = self._score_seed(seed, brief_lower, eje_counts, entropies[i])
            scored.append((s, i, seed))

        scored.sort(key=lambda x: x[0], reverse=True)

        # Segunda pasada: seleccionar con control de diversidad
        selected: list = []
        eje_counts_sel: dict[str, int] = {}
        remaining: list = []

        # Primero asegurar cobertura mínima de ejes distintos
        for _score, _idx, seed in scored:
            if seed.eje not in eje_counts_sel:
                selected.append(seed)
                eje_counts_sel[seed.eje] = 1
                if len(eje_counts_sel) >= self.cfg.min_ejes:
                    break
            else:
                remaining.append((_score, seed))

        # Completar con los de mayor score sin importar eje
        remaining_scored = [
            (_score, seed) for _score, _idx, seed in scored
            if seed not in selected
        ]
        remaining_scored.sort(key=lambda x: x[0], reverse=True)

        for _score, seed in remaining_scored:
            if len(selected) >= n:
                break
            selected.append(seed)
            eje_counts_sel[seed.eje] = eje_counts_sel.get(seed.eje, 0) + 1

        # Shuffle suave final (mantiene calidad, introduce variación superficial)
        if len(selected) > 6:
            top    = selected[:4]
            rest   = selected[4:]
            rng.shuffle(rest)
            selected = top + rest

        result = selected[:n]

        logger.info(
            f"PermutationSelector.select() → {len(result)}/{len(seeds)} seeds "
            f"ejes_cubiertos={list(eje_counts_sel.keys())} "
            f"run_id={run_id or 'random'}"
        )

        return result

    def to_prompt_section(
        self,
        seeds: list,
        titulo: str = "",
        genero: str = "",
    ) -> str:
        """
        Serializa las seeds seleccionadas como sección del prompt de generate_ideas().

        El formato está optimizado para llama3.1:8b — directivas cortas y concretas,
        sin texto decorativo que consuma tokens innecesariamente.
        """
        if not seeds:
            return ""

        lines = [
            "━━━ MATRIX DE PERMUTACIONES NARRATIVAS ━━━",
            f"Libro: {titulo}" if titulo else "",
            f"Género: {genero}" if genero else "",
            "",
            "Tienes exactamente estas combinaciones cruzadas como PUNTO DE PARTIDA FORZADO.",
            "Cada idea que generes DEBE nacer de una semilla distinta.",
            "No ilustres la semilla — úsala como energía para algo que nadie esperaría.",
            "",
        ]

        # Limpiar líneas vacías del header
        lines = [l for l in lines if l != ""]
        lines.append("")

        for i, seed in enumerate(seeds, 1):
            lines.append(f"[S{i}] EJE: {seed.eje.upper()}")
            lines.append(f"  A: {seed.elemento_a[:180]}")
            lines.append(f"  B: {seed.elemento_b[:180]}")
            if seed.elemento_c:
                lines.append(f"  C: {seed.elemento_c[:120]}")
            if seed.tension:
                lines.append(f"  TENSIÓN: {seed.tension[:100]}")
            if seed.tecnica_visual:
                lines.append(f"  TÉCNICA: {seed.tecnica_visual[:120]}")
            if seed.composicion:
                lines.append(f"  COMPOSICIÓN: {seed.composicion[:120]}")
            lines.append("")

        lines.append(
            "REGLA: idea[i] ancla en semilla S[i] como punto de partida. "
            "Transforma, subvierte, intensifica — pero que la semilla sea reconocible "
            "en el resultado. Una idea que pueda generarse sin las semillas es genérica."
        )

        return "\n".join(lines)
