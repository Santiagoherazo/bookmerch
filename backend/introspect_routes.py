import sys

from app.main import app

routes = app.routes
hits = []
for r in routes:
    path = getattr(r, "path", "") or ""
    if "image" in path or "skills/styles" in path:
        methods = sorted(getattr(r, "methods", set()) or []) or ["ANY"]
        name = getattr(r, "name", "") or ""
        ep = getattr(r, "endpoint", None)
        loc = ""
        if ep is not None:
            loc = (getattr(ep, "__module__", "") or "") + "." + (getattr(ep, "__name__", "") or "")
        hits.append((tuple(methods), path, name, loc))

print("rutas con image o skills/styles (" + str(len(hits)) + "):")
for methods, path, name, loc in sorted(hits, key=lambda t: t[1]):
    print("  " + str(methods) + " " + path + "  name=" + name + " -> " + loc)

# y el handler del <img> que SIEMPRE salio 200-null: repite el GET exacto:
print("")
print("re-GET del probe (debe seguir dando el mismo resultado):")
