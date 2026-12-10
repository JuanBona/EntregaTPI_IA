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


def test_repregunta_cambia_candidatos_y_excluye_antes_del_llm(tmp_path, monkeypatch):
    """Flujo completo sin red: recomendación inicial, repregunta "sin terror", y los
    títulos de terror no llegan al prompt de Gemini."""
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    import agent.mediador as m

    monkeypatch.setenv("HISTORIAL_DB_PATH", str(tmp_path / "h.db"))
    base = [
        {"titulo": "It", "tipo": "pelicula", "generos": "Terror", "rating": 9, "score": 0.1, "sinopsis": "payaso"},
        {"titulo": "Shrek", "tipo": "pelicula", "generos": "Comedia|Animación", "rating": 7, "score": 0.5, "sinopsis": "ogro"},
    ]
    monkeypatch.setattr(m, "retriever", lambda q, k, tipo: [c for c in base if c["tipo"] == tipo])
    llm = FakeListChatModel(responses=["## Pelicula\nIt\n## Libro\nnada", "## Pelicula\nShrek\n## Libro\nnada"])
    prompts_enviados = []
    llm_invoke = FakeListChatModel.invoke
    monkeypatch.setattr(m, "_get_llm", lambda: llm)
    monkeypatch.setattr(
        FakeListChatModel, "invoke",
        lambda self, inp, *a, **kw: (prompts_enviados.append(str(inp)), llm_invoke(self, inp, *a, **kw))[1],
    )
    perfiles = [_perfil("Test", peliculas_fav=["Terror"])]

    inicial = m.recomendar_grupal(perfiles, session_id="s1")
    assert inicial["candidatos_rankeados_peliculas"][0]["titulo"] == "It"

    despues = m.recomendar_grupal(perfiles, mensaje="algo más liviano, sin terror", session_id="s1")

    assert [c["titulo"] for c in despues["candidatos_rankeados_peliculas"]] == ["Shrek"]
    assert [c["titulo"] for c in despues["excluidos_peliculas"]] == ["It"]
    assert despues["resultado_anterior"]["candidatos_rankeados_peliculas"][0]["titulo"] == "It"
    assert "payaso" not in prompts_enviados[-1]

    # "Reabrir la app": el estado y la memoria siguen en SQLite.
    from agent import historial as db

    assert db.cargar_estado("s1")["restricciones"]["generos_excluir"]
    assert len(db.HistorialSQLite("s1").messages) == 4
