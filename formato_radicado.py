"""Fija cómo publica cada juzgado el radicado: largo, corto, auto o todo.
Uso: python3 formato_radicado.py                      (lista los formatos actuales)
     python3 formato_radicado.py corto "nombre o radicado"
"""
import json
import os
import re
import sys
import unicodedata

RUTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "radicados.json")
VALIDOS = ("largo", "corto", "auto", "todo")


def _n(t):
    s = unicodedata.normalize("NFD", str(t or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def main(a):
    datos = json.load(open(RUTA, encoding="utf-8"))
    procs = datos.get("procesos", [])
    if len(a) < 2:
        for p in procs:
            print("%-6s %s  %s" % (p.get("formato", "auto"), re.sub(r"\D", "", str(p.get("radicado", ""))), p.get("nombre", "")))
        print("Uso: python3 formato_radicado.py largo|corto|auto|todo <nombre o radicado>")
        return
    fmt = a[0].lower()
    if fmt not in VALIDOS:
        print("El formato debe ser largo, corto, auto o todo.")
        return
    q = _n(" ".join(a[1:])).strip()
    qd = re.sub(r"\D", "", q)
    import gestion_radicados as g
    with g.bloqueo_radicados(RUTA) as ruta_segura:
        with open(ruta_segura, encoding="utf-8") as f_in:
            datos = json.load(f_in)
        procs = datos.get("procesos", [])
        hit = [p for p in procs if (qd and qd in re.sub(r"\D", "", str(p.get("radicado", "")))) or (q and q in _n(p.get("nombre", "")))]
        if len(hit) != 1:
            print("Coinciden %d procesos; sé más específico." % len(hit))
            for p in hit:
                print("  -", p.get("nombre", ""))
            return
        hit[0]["formato"] = fmt
        g.guardar_db(datos, ruta=ruta_segura, _ya_bloqueado=True)
    print("Listo: %s -> %s" % (hit[0].get("nombre", ""), fmt))


if __name__ == "__main__":
    main(sys.argv[1:])
