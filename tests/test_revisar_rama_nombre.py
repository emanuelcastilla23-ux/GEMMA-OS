import revisar_rama


def _item(texto, **extra):
    return {"titulo": texto, "texto": "", **extra}


def test_nombre_ignora_homonimo_de_otro_despacho_y_conserva_mismo_despacho():
    proceso = {
        "parte_principal": "Juan Carlos Pérez",
        "despacho": "Juzgado 1 Civil Municipal de Cartagena",
    }
    items = [
        _item("Juzgado 2 Civil Municipal de Cartagena · Juan Carlos Pérez"),
        _item("Juzgado 1 Civil Municipal de Cartagena · Juan Pérez"),
    ]

    confirmados, posibles = revisar_rama.filtrar_por_nombre(items, proceso)

    assert confirmados == []
    assert posibles == [items[1]]

    con_radicado = _item("Juan Pérez", tiene_rad=True)
    assert revisar_rama.filtrar_por_nombre([con_radicado], {**proceso, "nombre": "Juan Carlos Pérez"}) == ([con_radicado], [])


def test_nombre_sin_despacho_exige_tres_tokens_o_dos_de_dos():
    proceso = {"parte_principal": "Juan Carlos Pérez"}
    items = [_item("Juan Carlos"), _item("Juan Carlos Pérez")]
    assert revisar_rama.filtrar_por_nombre(items, proceso) == ([], [items[1]])

    dos_nombres = {"parte_principal": "Juan Pérez"}
    candidato = _item("Juan Pérez")
    assert revisar_rama.filtrar_por_nombre([candidato], dos_nombres) == ([], [candidato])


def test_fase_nombre_degrada_solo_con_radicado_auto_verificado():
    proc = {"formato": "auto"}
    plan = ["largo", "corto", "nombre"]
    assert revisar_rama._puede_degradar_error_nombre(proc, plan, ["largo", "corto"], [])
    assert not revisar_rama._puede_degradar_error_nombre(proc, plan, ["largo"], [])
    assert not revisar_rama._puede_degradar_error_nombre(proc, plan, ["largo", "corto"], [("corto", "fallo")])
    assert not revisar_rama._puede_degradar_error_nombre({"formato": "largo"}, plan, ["largo", "corto"], [])
