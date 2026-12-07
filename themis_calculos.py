"""Themis · cálculos jurídicos (derecho colombiano) hechos en Python, no con la IA.

Cada resultado indica la norma aplicada y los valores usados. Son estimaciones
para apoyar al abogado: verifica siempre las normas y los valores vigentes.
Prueba: python3 themis_calculos.py "calcula indemnización salario=2000000 inicio=2020-03-01 fin=2026-12-01"
"""
import calendar
import json
import os
import re
import sys
import unicodedata
from datetime import date, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_PARAMS = os.path.join(BASE, "themis_parametros.json")
PARAMS_BASE = {
    "2023": {"smmlv": 1160000, "aux_transporte": 140606},
    "2024": {"smmlv": 1300000, "aux_transporte": 162000},
    "2025": {"smmlv": 1423500, "aux_transporte": 200000},
    "2026": {"smmlv": 1750905, "aux_transporte": 249095},
}
NOTAS_ANIO = {
    "2026": "El decreto del salario mínimo 2026 tiene demandas ante el Consejo de Estado; confirma el valor vigente.",
}
MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
         "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}

EJ_IND = "calcula indemnización salario=2500000 inicio=2020-03-01 fin=2026-12-01 contrato=indefinido (para término fijo agrega pactada=2027-03-01)"
EJ_LIQ = "liquidación salario=2500000 inicio=2020-03-01 fin=2026-12-01 (opcional: vacaciones_tomadas=30 auxilio=no mora_dias=40)"
EJ_ALI = "calcula cuota de alimentos ingresos=3000000 gastos=1200000 ingresos_otro=1500000 hijos=1"
EJ_INT = "calcula intereses legales capital=10000000 desde=2025-01-01 hasta=2026-01-01 (moratorios: tipo=moratorio tasa=25.5)"


class _Faltan(Exception):
    def __init__(self, tema, campos, ejemplo):
        Exception.__init__(self, tema)
        self.tema, self.campos, self.ejemplo = tema, campos, ejemplo


def _norm(t):
    s = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def cop(x):
    return "$" + "{:,.0f}".format(round(x)).replace(",", ".")


def _fmt_fecha(d):
    return d.strftime("%Y-%m-%d")


# ---------- parámetros por año ----------
def _cargar_parametros():
    datos = dict(PARAMS_BASE)
    try:
        with open(RUTA_PARAMS, encoding="utf-8") as f:
            extra = json.load(f)
        for k, v in extra.items():
            if isinstance(v, dict) and "smmlv" in v and "aux_transporte" in v:
                datos[str(k)] = {"smmlv": float(v["smmlv"]), "aux_transporte": float(v["aux_transporte"])}
    except Exception:
        pass
    return datos


def parametros(anio):
    datos = _cargar_parametros()
    anios = sorted(int(k) for k in datos)
    usar = max([a for a in anios if a <= anio] or [anios[0]])
    p = dict(datos[str(usar)])
    p["anio"] = usar
    p["exacto"] = (usar == anio)
    return p


def _avisos_params(par, anio):
    av = []
    if not par["exacto"]:
        av.append("No hay parámetros para %d; se usaron los de %d. Actualiza themis_parametros.json." % (anio, par["anio"]))
    nota = NOTAS_ANIO.get(str(par["anio"]))
    if nota:
        av.append(nota)
    av.append("Verifica el salario mínimo y el auxilio de transporte con el decreto del año.")
    return av


# ---------- fechas y montos ----------
def _mk(y, m, d):
    try:
        return date(int(y), int(m), int(d))
    except Exception:
        return None


def _fechas(texto):
    t = _norm(texto)
    out = []
    for m in re.finditer(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        out.append((m.start(), _mk(m.group(1), m.group(2), m.group(3))))
    for m in re.finditer(r"(?<![\d/-])(\d{1,2})/(\d{1,2})/(\d{4})", t):
        out.append((m.start(), _mk(m.group(3), m.group(2), m.group(1))))
    for m in re.finditer(r"(\d{1,2})\s+de\s+([a-z]+)\s+(?:del?\s+)?(\d{4})", t):
        mes = MESES.get(m.group(2))
        if mes:
            out.append((m.start(), _mk(m.group(3), mes, m.group(1))))
    out = [(p, d) for p, d in out if d]
    out.sort(key=lambda x: x[0])
    return [d for _, d in out]


def _fecha_texto(v):
    f = _fechas(v or "")
    return f[0] if f else None


def _valor(tok):
    tok = (tok or "").strip().lower().replace("$", "").strip()
    if "millon" in tok:
        m = re.search(r"\d+(?:[.,]\d+)?", tok)
        return float(m.group().replace(",", ".")) * 1000000
    num = re.sub(r"[^\d.,]", "", tok).strip(".,")
    if not num:
        raise ValueError("sin número")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", num):
        return float(re.sub(r"[.,]", "", num))
    if re.fullmatch(r"\d+[.,]\d{1,2}", num):
        return float(num.replace(",", "."))
    return float(re.sub(r"[.,]", "", num))


def _num(v):
    try:
        return _valor(v) if v not in (None, "") else None
    except Exception:
        return None


_MONTO = r"(\$?\s*\d[\d.,]*(?:\s*millon(?:es)?)?)"
RE_SAL = re.compile(r"(?:salario|sueldo|devenga\w*|gana\w*|ingresos?|remuneracion)\D{0,25}?" + _MONTO)
RE_GASTOS = re.compile(r"(?:gastos|necesidades|cuesta\w*)\D{0,25}?" + _MONTO)
RE_CAPITAL = re.compile(r"(?:capital|deuda|suma|prestamo|obligacion)\D{0,25}?" + _MONTO)


def _kv(t):
    return {k: v.strip(",;") for k, v in re.findall(r"\b([a-z_]+)\s*=\s*([^\s;]+)", t)}


def _buscar(regex, t):
    m = regex.search(t)
    return _num(m.group(1)) if m else None


# ---------- días (año comercial de 360 días) ----------
def dias360(ini, fin):
    """Días entre dos fechas con meses de 30 días, ambos extremos incluidos."""
    if fin < ini:
        return 0
    d1 = min(ini.day, 30)
    ultimo_feb = fin.month == 2 and fin.day == calendar.monthrange(fin.year, 2)[1]
    d2 = 30 if ultimo_feb else min(fin.day, 30)
    return (fin.year - ini.year) * 360 + (fin.month - ini.month) * 30 + (d2 - d1) + 1


# ---------- datos laborales ----------
def _datos_laborales(t, kv):
    sal = None
    if kv.get("salario"):
        sal = "minimo" if kv["salario"].startswith("minim") else _num(kv["salario"])
    else:
        sal = _buscar(RE_SAL, t)
    inicio, fin, pactada = _fecha_texto(kv.get("inicio")), _fecha_texto(kv.get("fin")), _fecha_texto(kv.get("pactada"))
    if not (inicio or fin):
        f = _fechas(t)
        inicio = f[0] if len(f) > 0 else None
        fin = f[1] if len(f) > 1 else None
        pactada = pactada or (f[2] if len(f) > 2 else None)
    contrato, supuesto = "indefinido", True
    v = kv.get("contrato", "")
    if v.startswith("fij") or re.search(r"termino fijo", t):
        contrato, supuesto = "fijo", False
    elif v.startswith("obra") or re.search(r"obra o labor|obra labor|por obra", t):
        contrato, supuesto = "obra", False
    elif v.startswith("indef") or re.search(r"termino indefinido|contrato indefinido", t):
        supuesto = False
    return {"salario": sal, "inicio": inicio, "fin": fin, "pactada": pactada,
            "contrato": contrato, "supuesto_contrato": supuesto, "faltantes": _num(kv.get("faltantes"))}


# ---------- indemnización por despido sin justa causa ----------
def _calc_indemnizacion(t, kv):
    d = _datos_laborales(t, kv)
    faltan = []
    if d["salario"] is None:
        faltan.append("salario mensual")
    if not d["inicio"]:
        faltan.append("fecha de inicio del contrato")
    if not d["fin"]:
        faltan.append("fecha del despido")
    if d["contrato"] in ("fijo", "obra") and not d["pactada"] and d["faltantes"] is None:
        faltan.append("fecha de terminación pactada (o días faltantes)")
    if faltan:
        raise _Faltan("la indemnización por despido sin justa causa", faltan, EJ_IND)
    inicio, fin = d["inicio"], d["fin"]
    if fin < inicio:
        raise ValueError("la fecha del despido es anterior al inicio del contrato")
    par = parametros(fin.year)
    smmlv = par["smmlv"]
    sal = smmlv if d["salario"] == "minimo" else d["salario"]
    contrato = d["contrato"]
    dias = dias360(inicio, fin)
    datos = ["Contrato: %s%s" % (contrato, " (supuesto: no se indicó el tipo)" if d["supuesto_contrato"] else ""),
             "Salario mensual: " + cop(sal), "Inicio: " + _fmt_fecha(inicio) + " · Despido: " + _fmt_fecha(fin),
             "Días laborados (año de 360 días): %d" % dias, "SMMLV %d: %s" % (par["anio"], cop(smmlv))]
    if contrato == "indefinido":
        alto = sal >= 10 * smmlv
        base, adic = (20, 15) if alto else (30, 20)
        dias_ind = base if dias <= 360 else base + adic * (dias - 360) / 360.0
        regla = ("Salario de 10 o más SMMLV: %d días por el primer año y %d por cada año siguiente (proporcional por fracción)" if alto
                 else "Salario menor a 10 SMMLV: %d días por el primer año y %d por cada año siguiente (proporcional por fracción)") % (base, adic)
        datos.append(regla)
    else:
        if contrato == "fijo" and d["faltantes"] is None:
            faltantes = dias360(fin + timedelta(days=1), d["pactada"])
        elif d["faltantes"] is not None:
            faltantes = d["faltantes"]
        else:
            faltantes = dias360(fin + timedelta(days=1), d["pactada"])
        datos.append("Días que faltaban del contrato: %d" % faltantes)
        if contrato == "obra":
            dias_ind = max(faltantes, 15)
            datos.append("Obra o labor: tiempo que faltaba, con mínimo de 15 días")
        else:
            dias_ind = faltantes
    valor = sal / 30.0 * dias_ind
    resultado = ["Días de indemnización: %.2f" % dias_ind, "Valor de la indemnización: " + cop(valor)]
    avisos = ["Base: el salario informado (si es variable, debe ser el promedio). No se sumó auxilio de transporte.",
              "No incluye prestaciones sociales, vacaciones ni indemnización moratoria (art. 65 CST).",
              "Confirma que no hubo justa causa ni fuero o estabilidad laboral reforzada (otras consecuencias)."]
    avisos += _avisos_params(par, fin.year)
    return _bloque("Indemnización por despido sin justa causa",
                   ["Art. 64 del Código Sustantivo del Trabajo (modificado por la Ley 789 de 2002, art. 28)"],
                   datos, resultado, avisos)


# ---------- liquidación de prestaciones ----------
def _calc_liquidacion(t, kv):
    d = _datos_laborales(t, kv)
    faltan = []
    if d["salario"] is None:
        faltan.append("salario mensual")
    if not d["inicio"]:
        faltan.append("fecha de inicio del contrato")
    if not d["fin"]:
        faltan.append("fecha de terminación")
    if faltan:
        raise _Faltan("la liquidación de prestaciones", faltan, EJ_LIQ)
    inicio, fin = d["inicio"], d["fin"]
    if fin < inicio:
        raise ValueError("la fecha de terminación es anterior al inicio del contrato")
    par = parametros(fin.year)
    smmlv, aux = par["smmlv"], par["aux_transporte"]
    sal = smmlv if d["salario"] == "minimo" else d["salario"]
    v_aux = kv.get("auxilio", "")
    con_aux = (v_aux not in ("no", "n", "false")) if v_aux else (sal <= 2 * smmlv)
    base_prest = sal + (aux if con_aux else 0)
    desde_ces = _fecha_texto(kv.get("desde_cesantias")) or date(fin.year, 1, 1)
    desde_prima = _fecha_texto(kv.get("desde_prima")) or date(fin.year, 1 if fin.month <= 6 else 7, 1)
    ini_ces, ini_prima = max(inicio, desde_ces), max(inicio, desde_prima)
    d_ces, d_prima, d_tot = dias360(ini_ces, fin), dias360(ini_prima, fin), dias360(inicio, fin)
    ces = base_prest * d_ces / 360.0
    int_ces = ces * d_ces * 0.12 / 360.0
    prima = base_prest * d_prima / 360.0
    tomadas = _num(kv.get("vacaciones_tomadas")) or 0
    caus = d_tot * 15 / 360.0
    pend = max(caus - tomadas, 0)
    vac = sal / 30.0 * pend
    total = ces + int_ces + prima + vac
    datos = ["Salario mensual: " + cop(sal), "Auxilio de transporte incluido en la base de cesantías y prima: %s (%s)" % ("sí" if con_aux else "no", cop(aux)),
             "Base de cesantías y prima: " + cop(base_prest),
             "Inicio: " + _fmt_fecha(inicio) + " · Terminación: " + _fmt_fecha(fin),
             "Cesantías: %d días desde %s" % (d_ces, _fmt_fecha(ini_ces)),
             "Prima: %d días desde %s" % (d_prima, _fmt_fecha(ini_prima)),
             "Vacaciones: %.2f días hábiles causados, %.2f tomados, %.2f pendientes" % (caus, tomadas, pend)]
    resultado = ["Cesantías: " + cop(ces), "Intereses sobre cesantías (12 % anual): " + cop(int_ces),
                 "Prima de servicios: " + cop(prima), "Vacaciones pendientes: " + cop(vac),
                 "TOTAL prestaciones: " + cop(total)]
    avisos = ["Supone que las cesantías de años anteriores ya fueron consignadas y la prima anterior pagada; si no, indica desde_cesantias= y desde_prima=.",
              "La base de vacaciones no incluye auxilio de transporte.",
              "No incluye salarios pendientes ni aportes a seguridad social."]
    normas = ["Cesantías: arts. 249 y ss. CST y Ley 50 de 1990", "Intereses: Ley 52 de 1975",
              "Prima: art. 306 CST", "Vacaciones: arts. 186 y 189 CST"]
    mora = _num(kv.get("mora_dias"))
    if mora:
        if sal > smmlv and mora > 720:
            valor_mora = sal / 30.0 * 720
            resultado.append("Indemnización moratoria (24 meses): " + cop(valor_mora))
            avisos.append("Pasados 24 meses se causan intereses moratorios a la tasa máxima certificada por la Superfinanciera (no calculados).")
        else:
            valor_mora = sal / 30.0 * mora
            resultado.append("Indemnización moratoria (%d días): %s" % (mora, cop(valor_mora)))
        normas.append("Mora: art. 65 CST (Ley 789 de 2002, art. 29)")
        avisos.append("La moratoria exige analizar la buena o mala fe del empleador.")
    avisos += _avisos_params(par, fin.year)
    return _bloque("Liquidación de prestaciones sociales", normas, datos, resultado, avisos)


# ---------- alimentos ----------
def _calc_alimentos(t, kv):
    ing = _num(kv.get("ingresos")) if kv.get("ingresos") else _buscar(RE_SAL, t)
    gas = _num(kv.get("gastos")) if kv.get("gastos") else _buscar(RE_GASTOS, t)
    otro = _num(kv.get("ingresos_otro")) or 0
    hijos = int(_num(kv.get("hijos")) or 1)
    faltan = []
    if ing is None:
        faltan.append("ingresos mensuales de quien debe los alimentos")
    if gas is None:
        faltan.append("gastos mensuales del menor")
    if faltan:
        raise _Faltan("la cuota de alimentos", faltan, EJ_ALI)
    total = ing + otro
    prop = ing / total if total > 0 else 1.0
    cuota_prop = gas * prop
    tope = 0.5 * ing
    tope_hijo = tope / max(hijos, 1)
    sugerida = min(cuota_prop, tope_hijo)
    datos = ["Ingresos de quien debe los alimentos: " + cop(ing), "Ingresos del otro progenitor: " + cop(otro),
             "Gastos mensuales del menor: " + cop(gas), "Hijos con derecho a alimentos de este obligado: %d" % hijos]
    resultado = ["Proporción a cargo del obligado: %.1f %%" % (prop * 100),
                 "Cuota proporcional a sus ingresos: " + cop(cuota_prop),
                 "Tope de referencia por hijo (50 %% de los ingresos entre %d): %s" % (hijos, cop(tope_hijo)),
                 "Cuota mensual estimada: " + cop(sugerida)]
    avisos = ["Es una estimación: el juez fija la cuota según la necesidad del alimentario y la capacidad del obligado, con las pruebas del caso.",
              "El tope del 50 % es la referencia de embargo para cuotas alimentarias; no es una cuota automática.",
              "Verifica las normas citadas antes de usarlas en un escrito."]
    return _bloque("Cuota de alimentos (estimación)",
                   ["Código de la Infancia y la Adolescencia (Ley 1098 de 2006, arts. 24 y 129)",
                    "Código Civil, arts. 411 y 419", "Código Sustantivo del Trabajo, art. 156 (tope de embargo)"],
                   datos, resultado, avisos)


# ---------- intereses civiles ----------
def _calc_intereses(t, kv):
    capital = _num(kv.get("capital")) if kv.get("capital") else _buscar(RE_CAPITAL, t)
    desde, hasta = _fecha_texto(kv.get("desde")), _fecha_texto(kv.get("hasta"))
    if not (desde or hasta):
        f = _fechas(t)
        desde = f[0] if len(f) > 0 else None
        hasta = f[1] if len(f) > 1 else None
    tipo = kv.get("tipo", "")
    moratorio = tipo.startswith("morat") or ("moratori" in t and not tipo)
    tasa = _num(kv.get("tasa"))
    if tasa is None:
        m = re.search(r"tasa\D{0,15}?(\d+(?:[.,]\d+)?)\s*%", t)
        tasa = _num(m.group(1)) if m else None
    faltan = []
    if capital is None:
        faltan.append("capital")
    if not desde:
        faltan.append("fecha desde la cual corren los intereses")
    if moratorio and tasa is None:
        faltan.append("tasa efectiva anual de mora (la certificada por la Superfinanciera para el período)")
    if faltan:
        raise _Faltan("los intereses", faltan, EJ_INT)
    avisos = []
    if not hasta:
        hasta = date.today()
        avisos.append("No indicaste fecha final; se usó hoy (%s)." % _fmt_fecha(hasta))
    if hasta < desde:
        raise ValueError("la fecha final es anterior a la inicial")
    dias = (hasta - desde).days
    datos = ["Capital: " + cop(capital), "Desde: " + _fmt_fecha(desde) + " · Hasta: " + _fmt_fecha(hasta),
             "Días calendario: %d" % dias]
    if moratorio:
        ea = tasa / 100.0 if tasa > 1 else tasa
        interes = capital * ((1 + ea) ** (dias / 365.0) - 1)
        datos.append("Tasa efectiva anual de mora: %.2f %%" % (ea * 100))
        normas = ["Código de Comercio, art. 884 (interés moratorio, límite de usura)", "Código Civil, art. 1617"]
        avisos.append("La tasa la debes verificar en la certificación de la Superfinanciera de cada período; el cálculo usa una sola tasa.")
        avisos.append("Cálculo con conversión de tasa efectiva anual a días (base 365).")
    else:
        interes = capital * 0.06 * dias / 365.0
        datos.append("Interés legal civil: 6 % anual simple")
        normas = ["Código Civil, art. 1617 (interés legal del 6 % anual)"]
    resultado = ["Intereses: " + cop(interes), "Capital más intereses: " + cop(capital + interes)]
    return _bloque("Intereses " + ("moratorios" if moratorio else "legales civiles"), normas, datos, resultado, avisos)


# ---------- formato y punto de entrada ----------
def _bloque(titulo, normas, datos, resultado, avisos):
    L = ["[CÁLCULO · RESULTADO · hecho en Python]",
         "Usa EXACTAMENTE estas cifras: no las recalcules ni las cambies. Preséntalas con su norma, los supuestos y los avisos.",
         "Concepto: " + titulo, "Normas: " + "; ".join(normas), "Datos usados:"]
    L += ["- " + x for x in datos]
    L.append("Resultado:")
    L += ["- " + x for x in resultado]
    if avisos:
        L.append("Avisos:")
        L += ["- " + x for x in avisos]
    L.append("[FIN DEL CÁLCULO]")
    return "\n".join(L)


def _bloque_faltan(e):
    return ("[CÁLCULO · FALTAN DATOS] Para calcular %s falta: %s. Pídele esos datos al usuario; "
            "no los supongas ni inventes cifras. Ejemplo de formato: %s\n[FIN DEL CÁLCULO]") % (e.tema, ", ".join(e.campos), e.ejemplo)


def calcular(texto):
    """Devuelve el bloque de cálculo para el motor, o '' si el mensaje no pide un cálculo."""
    t = _norm(texto)
    if not re.search(r"calcul|liquid|cuanto|cuanta|cuota|indemniz|a cuanto", t):
        return ""
    kv = _kv(t)
    tareas = []
    if re.search(r"alimento", t):
        tareas.append(_calc_alimentos)
    elif re.search(r"interes", t):
        tareas.append(_calc_intereses)
    else:
        if re.search(r"liquid|cesantia|prima|vacacion", t):
            tareas.append(_calc_liquidacion)
        if re.search(r"indemniz|despid|justa causa", t):
            tareas.append(_calc_indemnizacion)
    bloques = []
    for fn in tareas:
        try:
            bloques.append(fn(t, kv))
        except _Faltan as e:
            bloques.append(_bloque_faltan(e))
        except Exception as e:
            bloques.append("[CÁLCULO · ERROR] No se pudo calcular: %s. Pide al usuario revisar los datos.\n[FIN DEL CÁLCULO]" % e)
    return "\n\n".join(bloques)


if __name__ == "__main__":
    print(calcular(" ".join(sys.argv[1:])))
