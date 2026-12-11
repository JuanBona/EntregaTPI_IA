from agent.repregunta import Restricciones, _RestriccionesLLM, acumular, interpretar_repregunta


class _LLMFalso:
    """Simula la salida estructurada de Gemini sin llamar a la API."""

    def __init__(self, respuesta=None, falla=False):
        self.respuesta = respuesta
        self.falla = falla
        self.prompt = None

    def with_structured_output(self, _modelo):
        return self

    def invoke(self, prompt):
        if self.falla:
            raise RuntimeError("sin red")
        self.prompt = prompt
        return self.respuesta


def test_interpreta_la_respuesta_de_gemini():
    llm = _LLMFalso(_RestriccionesLLM(generos_excluir=["Terror"], generos_preferir=["Comedia"]))

    r = interpretar_repregunta("algo más liviano y que no sea de terror", llm)

    assert r.generos_excluir == ["Terror"]
    assert r.generos_preferir == ["Comedia"]


def test_le_pasa_a_gemini_los_generos_del_dataset_y_lo_ya_recomendado():
    llm = _LLMFalso(_RestriccionesLLM())

    interpretar_repregunta("dame otra opción", llm, titulos_previos=["Alien"])

    assert "Terror" in llm.prompt
    assert "Alien" in llm.prompt


def test_si_falla_gemini_sigue_sin_restricciones_nuevas():
    assert interpretar_repregunta("sin terror", _LLMFalso(falla=True)).vacia()


def test_acumular_mantiene_exclusiones_previas_sin_duplicar():
    previas = Restricciones(generos_excluir=["Terror"], texto_busqueda="Comedia")
    nuevas = Restricciones(generos_excluir=["terror"], generos_preferir=["Comedia"], texto_busqueda="Comedia")

    r = acumular(previas, nuevas)

    assert r.generos_excluir == ["Terror"]
    assert r.generos_preferir == ["Comedia"]
    assert r.texto_busqueda == "Comedia"


def test_acumular_lo_ultimo_que_pide_el_usuario_gana():
    previas = Restricciones(generos_excluir=["Terror"])
    nuevas = Restricciones(generos_preferir=["Terror"])

    r = acumular(previas, nuevas)

    assert r.generos_excluir == []
    assert r.generos_preferir == ["Terror"]
