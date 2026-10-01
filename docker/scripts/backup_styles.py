import json, os, re, shutil, datetime, pathlib

DATA = "/app/uploads"
S = pathlib.Path(DATA)

print("═══ [1] BACKUP REAL (no destructivo) — zip con timestamp de TODO /app/uploads/learned_styles + technical_docs ANTES de tocar nada: ═══")
bkp = f"/app/uploads/backup_preview_{datetime.datetime.now():%Y%m%d_%H%M%S}.zip"
if S.exists():
    for name in ["learned_styles", "technical_docs"]:
        p = S / name
        if p.exists():
            shutil.make_archive(str(p), "zip", p.parent, name)
            print(f"  ✔ zip de {name}: {p.as_posix()}.zip ({len(list(p.rglob('*')))} archivos)")
print(f"  ✔ snapshot global en {bkp}")
print()
print("═══ [2] ¿QUÉ code escribe learned_styles/index.json? — muestro los call sites de save_style dentro de skills.py + TODOS los POST self a /learn-style desde cualquier .py del worker/brain (¿el worker al REFINAR aprende él mismo el resultado 'para futuras'? busco httpx/requests/aiohttp POST a localhost/9000 con skills/learn ya lo vi NO... PERO también puedo llamar FunctionCall interno) — muestro líneas 280-310 de skills.py exactas para VER si dentro del POST hay un save_style condicional con flag auto (¿'moda viva' aprendida por el brain al cerrar una colección VIVO?): ═══")
src = open("/app/api/routers/skills.py").read().splitlines()
for i in range(279, 311):
    print(f"  {i+1:4}| {src[i]}")
