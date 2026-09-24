"""eval_finetune.py — F5: eval offline del modelo base vs fine-tune (bake-in).

Compara la calidad de las ideas generadas por dos modelos sobre los libros ya
analizados en el sistema, usando el motor de criterio offline (same functions
que /api/v2/ideas/criterio):

  - base:     modelo proposer actual (config.ollama_model / OLLAMA_PROPOSER_MODEL)
  - finetune: FINETUNE_MODEL_NAME (madways-llama3, creado por run_finetune)

Por cada modelo y libro genera ideas nuevas (sin persistirlas) y reporta por
libro y agregado: idea_score, cumplimiento, %SIN_ANGULO y %con ángulo.

Importante: el modelo del paso de ideas sale de settings (pydantic) y NO cambia
mutando os.environ — este script construye un OllamaConfig propio por corrida
con proposer_model explícito, evitando el hack de env que usaba /activate.

Uso (contra el entorno real, dentro del container backend):
  python -m scripts.eval_finetune --max-ideas 4 --limit 3
  python -m scripts.eval_finetune --models base,finetune --max-ideas 2 --out /app/uploads/f5_eval.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from config import settings
from core.domain.entities import DesignIdea, LlmMode, OllamaConfig
from core.use_cases.idea_score import (
    UMBRAL_PARROTING,
    creatividad,
    cumplimiento,
    idea_score,
    parroting_score,
    reglas,
)
from infrastructure.gemini import FINETUNE_MODEL_NAME, GeminiExamplesDB
from infrastructure.ollama import OllamaLlmAdapter
from infrastructure.postgres import PostgresBookRepository, create_tables, init_engine
from infrastructure.redis import RedisLlmConfigPort


def _make_adapter(proposer_model: str) -> OllamaLlmAdapter:
    cfg = OllamaConfig(
        url=settings.ollama_local_url,
        token=settings.ollama_local_token,
        model=settings.ollama_model,
        mode=LlmMode(settings.llm_default_mode),
        proposer_model=proposer_model,
    )
    port = RedisLlmConfigPort(
        redis_url=settings.redis_url,
        default_config=cfg,
        remote_url=settings.ollama_remote_url,
        remote_token=settings.ollama_remote_token,
    )
    return OllamaLlmAdapter(port)


def _score_idea(idea: DesignIdea, corpus: list[dict]) -> dict:
    reg = reglas(idea)
    cum = cumplimiento(idea)
    crr = creatividad(idea)
    pt = parroting_score(idea, corpus)
    angulo = (getattr(idea, "angulo", "") or "").strip()
    return {
        "nombre": idea.nombre,
        "angulo": angulo,
        "idea_score": round(idea_score(idea), 3),
        "creatividad": round(crr, 3),
        "cumplimiento": round(cum, 3),
        "reglas": {str(k): v for k, v in reg.items()},
        "parroting": pt,
        "parroting_bloqueado": pt >= UMBRAL_PARROTING,
    }


def _aggregate(scored: list[dict]) -> dict:
    if not scored:
        return {"ideas": 0, "avg_idea_score": None, "avg_cumplimiento": None,
                "pct_sin_angulo": None, "pct_con_angulo": None}
    n = len(scored)
    return {
        "ideas": n,
        "avg_idea_score": round(sum(s["idea_score"] for s in scored) / n, 3),
        "avg_cumplimiento": round(sum(s["cumplimiento"] for s in scored) / n, 3),
        "pct_sin_angulo": round(100 * sum(1 for s in scored if not s["angulo"]) / n, 1),
        "pct_con_angulo": round(100 * sum(1 for s in scored if s["angulo"]) / n, 1),
    }


async def _run_model(adapter: OllamaLlmAdapter, books: list, corpus: dict[str, list[dict]],
                     max_ideas: int) -> dict:
    per_book = {}
    for book in books:
        titulo = (book.analysis.titulo if book.analysis else "") or book.filename
        print(f"    generando ideas ({book.id[:8]} · {titulo})…", flush=True)
        ideas = await adapter.generate_ideas(book.analysis)
        scored = [_score_idea(idea, corpus.get((book.analysis.genero or "") or "", []))
                  for idea in (ideas or [])[:max_ideas]]
        per_book[book.id] = {
            "title": titulo,
            "genero": (book.analysis.genero or "") if book.analysis else "",
            "ideas": scored,
            "stats": _aggregate(scored),
        }
    return per_book


async def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="F5: eval offline base vs fine-tune")
    ap.add_argument("--models", default="base,finetune",
                    help="modelos a comparar: base, finetune (default: base,finetune)")
    ap.add_argument("--max-ideas", type=int, default=3,
                    help="máx ideas scoreadas por libro por modelo (default 3)")
    ap.add_argument("--limit", type=int, default=0,
                    help="límite de libros evaluados (0 = todos los analizados)")
    ap.add_argument("--out", default="",
                    help="path JSON de salida (default: junto al corpus)")
    ap.add_argument("--book-ids", default="", help="ids de libros (separados por coma)")
    args = ap.parse_args(argv)

    init_engine(settings.postgres_url)
    await create_tables()

    repo = PostgresBookRepository()
    books = [b for b in await repo.find_all_async() if b.analysis is not None]
    if args.book_ids:
        wanted = {x.strip() for x in args.book_ids.split(",") if x.strip()}
        books = [b for b in books if b.id in wanted]
    if args.limit > 0:
        books = books[: args.limit]
    if not books:
        print("No hay libros analizados para evaluar.")
        return 1
    print(f"Libros evaluados: {len(books)}")
    for b in books:
        titulo = (b.analysis.titulo if b.analysis else "") or b.filename
        print(f"  - {b.id[:8]}  {titulo}  ({b.analysis.genero or '-'})")

    db = GeminiExamplesDB(Path(settings.uploads_dir))
    corpus = {}
    for b in books:
        if b.analysis:
            g = (b.analysis.genero or "") or ""
            corpus[g] = db.generate_idea_corpus(g)

    base_model = os.getenv("OLLAMA_PROPOSER_MODEL", "") or settings.ollama_model
    candidates = {
        "base": base_model,
        "finetune": FINETUNE_MODEL_NAME,
    }
    selected = [m.strip() for m in args.models.split(",") if m.strip()]
    for m in selected:
        if m not in candidates:
            print(f"modelo desconocido: {m!r} (opciones: {list(candidates)})")
            return 2

    print(f"\nModelo base : {base_model}")
    print(f"Modelo ft   : {FINETUNE_MODEL_NAME}\n")

    report = {}
    for m in selected:
        label = f"{m} ({candidates[m]})"
        print(f"== {label} ==")
        adapter = _make_adapter(candidates[m])
        report[m] = await _run_model(adapter, books, corpus, args.max_ideas)

    summary = {}
    for m, data in report.items():
        all_score = [s for b in data.values() for s in b["ideas"]]
        agg = _aggregate(all_score)
        summary[m] = {"model": candidates[m], **agg}
        print(f"{m}: avg_idea_score={agg['avg_idea_score']}  "
              f"avg_cumplimiento={agg['avg_cumplimiento']}  "
              f"pct_sin_angulo={agg['pct_sin_angulo']}%  pct_con_angulo={agg['pct_con_angulo']}%  "
              f"(total ideas {agg['ideas']})")
        for bid, binfo in data.items():
            st = binfo["stats"]
            sub = round(100 * sum(1 for s in binfo["ideas"] if not s["angulo"]) / max(len(binfo["ideas"]), 1), 1)
            print(f"    {bid[:8]} {binfo['title'] or '':<24} avg={st['avg_idea_score']}  "
                  f"cum={st['avg_cumplimiento']}  sin_angulo={sub}%")

    out = {
        "fecha": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "models": summary,
        "per_book": report,
    }
    out_path = args.out or (Path(settings.uploads_dir) / "f5_eval.json")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nReporte → {out_path}")

    if "base" in report and "finetune" in report:
        a = summary["base"]["avg_idea_score"]
        f = summary["finetune"]["avg_idea_score"]
        if a is not None and f is not None:
            delta = round(f - a, 3)
            verdict = "mejora" if delta > 0 else ("empeora" if delta < 0 else "sin cambio")
            print(f"Δ idea_score base→finetune: {delta:+0.3f} → {verdict}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))