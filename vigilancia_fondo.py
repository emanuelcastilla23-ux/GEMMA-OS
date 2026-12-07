import json
import vigilancia_rama as vr
est = vr.ciclo_vigilancia(notificar=False)
h = est.get("hallazgos_nuevos") or []
if h:
    cuerpo = "\n".join("- %s: %s" % (x["nombre"], x["titulo"]) for x in h[:3])
    try:
        vr._notificar_escritorio("Novedad en Rama Judicial", cuerpo)
    except Exception:
        pass
print("__HALLAZGOS__" + json.dumps(h))
