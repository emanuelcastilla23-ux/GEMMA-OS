import datetime

import ui_html


def test_novedad_en_rango_incluye_hasta_tres_dias_calendario():
    hoy = datetime.date(2026, 12, 16)
    assert ui_html._novedad_en_rango("2026-12-13", hoy)
    assert ui_html._novedad_en_rango("2026-12-16", hoy)
    assert not ui_html._novedad_en_rango("2026-12-12", hoy)
    assert not ui_html._novedad_en_rango("2026-12-17", hoy)
    assert not ui_html._novedad_en_rango("", hoy)
