import json
import sys
import vigilancia_rama as vr


def _emitir(linea):
    if sys.stdout is not None:
        try:
            print(linea, flush=True)
        except Exception:
            pass


def main():
    try:
        est = vr.ciclo_vigilancia(notificar=False)
    except Exception as exc:
        payload = {
            "ok": False,
            "en_curso": False,
            "errores_portal": 1,
            "procesos_activos": 0,
            "hallazgos": [],
            "detalle_error": str(exc)[:400],
        }
        _emitir("__VIGILANCIA__" + json.dumps(payload, ensure_ascii=False))
        _emitir("__HALLAZGOS__[]")
        return 1

    h = est.get("hallazgos_nuevos") or []
    meta = est.get("resumen_excel") or {}
    errores = int(meta.get("errores_portal", 0) or 0)
    en_curso = bool(est.get("en_curso", False))
    aviso = str(est.get("aviso") or "").strip()
    if en_curso and not aviso:
        aviso = "Otra copia ya está vigilando"
    if en_curso:
        _emitir(aviso)
    if h:
        cuerpo = "\n".join(vr.formatear_linea_hallazgo(x) for x in h[:3])
        try:
            vr._notificar_escritorio("Novedad en Rama Judicial", cuerpo)
        except Exception:
            pass
    payload = {
        "ok": bool(est.get("revisar_ok", False)),
        "ultima_revision": str(est.get("ultima_revision") or ""),
        "en_curso": en_curso,
        "aviso": aviso,
        "degradado": bool(est.get("degradado", False)),
        "reanudable": bool(est.get("reanudable", False)),
        "causa_real": str(est.get("causa_real") or "")[:320],
        "errores_portal": errores,
        "radicados_no_confirmados": est.get("radicados_no_confirmados") or [],
        "procesos_no_confirmados": est.get("procesos_no_confirmados") or [],
        "procesos_activos": int(est.get("procesos_activos", 0) or 0),
        "hallazgos": h,
        "detalle_error": str(est.get("detalle_error") or "")[:400],
    }
    _emitir("__VIGILANCIA__" + json.dumps(payload, ensure_ascii=False))
    _emitir("__HALLAZGOS__" + json.dumps(h, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
