"""merge_gemini_examples.py — F4 E5: convergen la única fuente del corpus.

Une dos copias de gemini_examples.json en un solo archivo canónico de forma
idempotente y determinista:

  - keys = "{category}:{genero}" (mismo formato que GeminiExamplesDB).
  - Dentro de cada key, dedupe por `id` del ejemplo; si una entrada no tiene
    id, se deriva un id estable del contenido (ideal_output + ollama_output).
  - Prioridad: gana la copia PRINCIPAL cuando un id existe en ambas; la copia
    ADDITIONAL solo aporta entradas que la principal no tiene.
  - Orden estable por (score_after desc, id) para que el output no cambie entre
    corridas (idempotencia: merge(x,y) == merge(merge(x,y), y)).

Uso (host o contenedor con ambas rutas visibles):
  python3 scripts/merge_gemini_examples.py \
      uploads/gemini_examples.json orchestrator/uploads/gemini_examples.json

Solo escribe el archivo PRINCIPAL. No toca la copia adicional (queda como
referencia/git).
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path


def _stable_id(entry: dict) -> str:
    """Id estable derivado del contenido cuando la entrada no trae `id`."""
    payload = json.dumps(
        {
            "ideal": entry.get("ideal_output", ""),
            "ollama": entry.get("ollama_output", ""),
            "cat": entry.get("category", ""),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _load(path: Path) -> dict:
    if not path.exists():
        print(f"  ✗ no existe: {path}")
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def merge(primary: dict, additional: dict) -> dict:
    """Union de ejemplo por key → lista dedupe por id (gana primary)."""
    resolved: dict[str, dict[str, dict]] = {}
    for src, label in ((additional, "add"), (primary, "pri")):
        for key, entries in src.items():
            bucket = resolved.setdefault(key, {})
            for e in entries or []:
                if not isinstance(e, dict):
                    continue
                eid = (e.get("id") or _stable_id(e)).strip()
                if label == "pri" or eid not in bucket:
                    bucket[eid] = e
    merged: dict[str, list[dict]] = {}
    for key in sorted(resolved.keys()):
        entries = sorted(
            resolved[key].values(),
            key=lambda e: (float(e.get("score_after", 0.0) or 0.0), e.get("id", "") or ""),
            reverse=True,
        )
        merged[key] = entries
    return merged


def main() -> int:
    primary = Path(sys.argv[1])
    additional = Path(sys.argv[2])

    p = _load(primary)
    a = _load(additional)
    print(f"principal:   {len(p)} keys / {sum(len(v) for v in p.values())} ejemplos")
    print(f"adicional:   {len(a)} keys / {sum(len(v) for v in a.values())} ejemplos")

    merged = merge(p, a)
    only_add = sorted(
        {
            k
            for k in a
            if k not in p
        }
    )

    n_before = sum(len(v) for v in p.values())
    n_after = sum(len(v) for v in merged.values())
    primary.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"merge → {len(merged)} keys / {n_after} ejemplos ({n_after - n_before:+d} vs principal)")
    if only_add:
        print(f"  keys aportadas por adicional: {only_add}")
    print(f"escrito: {primary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())