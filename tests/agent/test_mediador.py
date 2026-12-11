from agent.mediador import _separar_recomendacion, construir_criterio_busqueda
from agent.perfil import ItemContenido, Perfil


def _perfil(nombre, peliculas_fav=None, libros_fav=None, contenido_favorito=None):
    return Perfil(
        nombre=nombre,
        generos_favoritos_peliculas=peliculas_fav or [],
        generos_favoritos_libros=libros_fav or [],
        contenido_favorito=contenido_favorito or [],
    )


def test_criterio_pelicula_no_incluye_generos_de_libros():
    """Regresión: antes se armaba una sola query mezclando géneros de película y de
    libro, lo que hacía que el vocabulario de películas (casi el doble en el dataset)
    ahogara al de libros y el retriever casi no trajera libros como candidatos."""
    perfil = _perfil("Test", peliculas_fav=["terror"], libros_fav=["policial"])

    criterio = construir_criterio_busqueda([perfil], tipo="pelicula")

    assert "terror" in criterio
    assert "policial" not in criterio


def test_criterio_libro_no_incluye_generos_de_peliculas():
    perfil = _perfil("Test", peliculas_fav=["terror"], libros_fav=["policial"])

    criterio = construir_criterio_busqueda([perfil], tipo="libro")

    assert "policial" in criterio
    assert "terror" not in criterio


def test_criterio_incluye_titulos_del_tipo_correspondiente():
    perfil = _perfil(
        "Test",
        contenido_favorito=[
            ItemContenido(titulo="El resplandor", tipo="pelicula"),
            ItemContenido(titulo="Mientras dormían", tipo="libro"),
            ItemContenido(titulo="Sin tipo aclarado"),
        ],
    )

    criterio_pelicula = construir_criterio_busqueda([perfil], tipo="pelicula")
    criterio_libro = construir_criterio_busqueda([perfil], tipo="libro")

    assert "El resplandor" in criterio_pelicula
    assert "Mientras dormían" not in criterio_pelicula
    assert "Sin tipo aclarado" in criterio_pelicula

    assert "Mientras dormían" in criterio_libro
    assert "El resplandor" not in criterio_libro
    assert "Sin tipo aclarado" in criterio_libro


def test_separar_recomendacion_corta_en_el_encabezado_de_libro():
    texto = "## Pelicula\nVa por acá.\n\n## Libro\nVa por allá."

    peliculas, libro = _separar_recomendacion(texto)

    assert peliculas == "## Pelicula\nVa por acá."
    assert libro == "## Libro\nVa por allá."


def test_separar_recomendacion_sin_encabezado_devuelve_todo_en_ambos():
    texto = "El LLM no respetó el formato pedido."

    peliculas, libro = _separar_recomendacion(texto)

    assert peliculas == texto
    assert libro == texto


def test_flujo_de_repregunta_y_retomar_sin_red(tmp_path, monkeypatch):
    """Recomendación inicial, repregunta "sin terror", "dame otra opción" y reabrir la
    app, con el retriever y Gemini simulados."""
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    import agent.mediador as m
    from agent import historial as db
    from agent.repregunta import _RestriccionesLLM

    monkeypatch.setenv("HISTORIAL_DB_PATH", str(tmp_path / "h.db"))
    base = [
        {"titulo": "It", "tipo": "pelicula", "generos": "Terror", "rating": 9, "score": 0.1, "sinopsis": "payaso"},
        {"titulo": "Shrek", "tipo": "pelicula", "generos": "Comedia|Animación", "rating": 7, "score": 0.5, "sinopsis": "ogro"},
        {"titulo": "Up", "tipo": "pelicula", "generos": "Comedia|Animación", "rating": 6, "score": 0.6, "sinopsis": "globos"},
    ]
    monkeypatch.setattr(m, "retriever", lambda q, k, tipo: [c for c in base if c["tipo"] == tipo])

    interpretaciones = iter([
        _RestriccionesLLM(generos_excluir=["Terror"], generos_preferir=["Comedia"]),
        _RestriccionesLLM(titulos_excluir=["Shrek"]),
    ])
    prompts_enviados = []

    class LLMFalso(FakeListChatModel):
        def with_structured_output(self, _modelo):
            class Estructurado:
                def invoke(self, _prompt):
                    return next(interpretaciones)
            return Estructurado()

        def invoke(self, entrada, *args, **kwargs):
            prompts_enviados.append(str(entrada))
            return super().invoke(entrada, *args, **kwargs)

    llm = LLMFalso(responses=["## Pelicula\nIt\n## Libro\nnada", "## Pelicula\nShrek\n## Libro\nnada",
                              "## Pelicula\nUp\n## Libro\nnada"])
    monkeypatch.setattr(m, "_get_llm", lambda: llm)
    perfiles = [_perfil("Test", peliculas_fav=["Terror"])]

    inicial = m.recomendar_grupal(perfiles, session_id="s1")
    assert inicial["candidatos_rankeados_peliculas"][0]["titulo"] == "It"

    sin_terror = m.recomendar_grupal(perfiles, mensaje="algo más liviano, sin terror", session_id="s1")
    assert [c["titulo"] for c in sin_terror["candidatos_rankeados_peliculas"]] == ["Shrek", "Up"]
    assert [c["titulo"] for c in sin_terror["excluidos_peliculas"]] == ["It"]
    assert sin_terror["resultado_anterior"]["candidatos_rankeados_peliculas"][0]["titulo"] == "It"
    assert "payaso" not in prompts_enviados[-1]

    # "Reabrir la app": el "sin terror" sigue guardado y "otra opción" descarta Shrek.
    otra = m.recomendar_grupal(perfiles, mensaje="dame otra opción", session_id="s1")
    assert [c["titulo"] for c in otra["candidatos_rankeados_peliculas"]] == ["Up"]
    assert len(db.HistorialSQLite("s1").messages) == 6


def test_sin_session_id_arranca_una_conversacion_nueva(tmp_path, monkeypatch):
    """Si no, cada corrida de la notebook se sumaría a la misma conversación guardada."""
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    import agent.mediador as m

    monkeypatch.setenv("HISTORIAL_DB_PATH", str(tmp_path / "h.db"))
    monkeypatch.setattr(m, "retriever", lambda q, k, tipo: [])
    monkeypatch.setattr(m, "_get_llm", lambda: FakeListChatModel(responses=["## Pelicula\na\n## Libro\nb"]))

    primera = m.recomendar_grupal([_perfil("Test")])
    segunda = m.recomendar_grupal([_perfil("Test")])

    assert primera["session_id"] != segunda["session_id"]
    assert segunda["resultado_anterior"] is None
