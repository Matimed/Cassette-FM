from cassette_relay.intentos import Intentos


def _intentos(ahora, **kw):
    return Intentos(reloj=lambda: ahora[0], **kw)


def test_bloquea_al_quinto_fallo_y_vuelve_a_los_60_s():
    ahora = [1000.0]
    i = _intentos(ahora)
    for _ in range(4):
        i.fallo()
        assert not i.bloqueado()
    i.fallo()
    assert i.bloqueado()
    ahora[0] += 59.9
    assert i.bloqueado()
    ahora[0] += 0.1
    assert not i.bloqueado()


def test_los_fallos_viejos_salen_de_la_ventana():
    ahora = [1000.0]
    i = _intentos(ahora)
    for _ in range(4):
        i.fallo()
    ahora[0] += 61
    i.fallo()
    assert not i.bloqueado()


def test_despues_del_bloqueo_se_empieza_de_cero():
    ahora = [1000.0]
    i = _intentos(ahora, max_fallos=2, bloqueo=10.0)
    i.fallo()
    i.fallo()
    assert i.bloqueado()
    ahora[0] += 10
    i.fallo()
    assert not i.bloqueado()
