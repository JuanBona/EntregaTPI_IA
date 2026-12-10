from agent.repregunta import Restricciones, acumular, interpretar_con_reglas, interpretar_repregunta


def test_sin_terror_excluye_terror():
    r = interpretar_con_reglas("algo que no sea de terror")
    assert "Terror" in r.generos_excluir
    assert "Terror" not in r.generos_preferir


def test_liviano_prefiere_comedia_y_excluye_pesados():
    r = interpretar_con_reglas("algo más liviano y que no sea de terror")
    assert "Comedia" in r.generos_preferir
    assert {"Terror", "Suspense"} <= set(r.generos_excluir)
    assert "terror" not in r.texto_busqueda.lower()  # sin negaciones en la query


def test_pedido_positivo_va_a_preferir():
    r = interpretar_con_reglas("dame algo de ciencia ficción")
    assert r.generos_preferir == ["Ciencia ficción"]
    assert r.generos_excluir == []


def test_repregunta_sin_contenido_no_restringe():
    assert interpretar_con_reglas("explicalo mejor").vacia()


def test_acumular_mantiene_exclusiones_previas():
    previas = Restricciones(generos_excluir=["Terror"])
    nuevas = Restricciones(generos_preferir=["Comedia"])
    r = acumular(previas, nuevas)
    assert r.generos_excluir == ["Terror"]
    assert r.generos_preferir == ["Comedia"]


def test_acumular_lo_ultimo_que_pide_el_usuario_gana():
    previas = Restricciones(generos_excluir=["Terror"])
    nuevas = Restricciones(generos_preferir=["Terror"])
    r = acumular(previas, nuevas)
    assert r.generos_excluir == []
    assert r.generos_preferir == ["Terror"]


class _LLMQueFalla:
    def with_structured_output(self, _):
        raise RuntimeError("sin red")


def test_si_falla_el_llm_usa_reglas():
    r, fuente = interpretar_repregunta("sin terror", llm=_LLMQueFalla())
    assert fuente == "reglas"
    assert "Terror" in r.generos_excluir
