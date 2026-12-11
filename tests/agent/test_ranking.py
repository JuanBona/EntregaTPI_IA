from agent.perfil import ItemContenido, Perfil
from agent.ranking import _score_candidato, filtrar_excluidos, rankear_candidatos


def _perfil(
    nombre,
    peliculas_fav=None,
    libros_fav=None,
    no_banca_generos=None,
    no_banca_titulos=None,
):
    return Perfil(
        nombre=nombre,
        generos_favoritos_peliculas=peliculas_fav or [],
        generos_favoritos_libros=libros_fav or [],
        no_banca_generos=no_banca_generos or [],
        no_banca_titulos=no_banca_titulos or [],
    )


def test_genero_favorito_sin_tilde_matchea_candidato_con_tilde():
    perfil = _perfil("Test", peliculas_fav=["ciencia ficcion", "accion"])
    candidato = {"tipo": "pelicula", "generos": "Ciencia ficción|Acción", "titulo": "X", "rating": 0}

    score = _score_candidato(candidato, [perfil])

    assert score == 2.0


def test_genero_no_banca_sin_tilde_excluye_candidato_con_tilde():
    perfil = _perfil("Test", no_banca_generos=["accion"])
    candidato = {"tipo": "pelicula", "generos": "Acción|Drama", "titulo": "X", "rating": 0}

    aceptados, excluidos = filtrar_excluidos([candidato], [perfil])

    assert aceptados == []
    assert excluidos[0]["motivo_exclusion"] == "Test no banca accion"


def test_titulo_no_banca_con_tilde_excluye_candidato_sin_tilde():
    perfil = _perfil("Test", no_banca_titulos=[ItemContenido(titulo="Amelie", tipo="pelicula")])
    candidato = {"tipo": "pelicula", "generos": "", "titulo": "Amélie", "rating": 0}

    aceptados, excluidos = filtrar_excluidos([candidato], [perfil])

    assert aceptados == []
    assert len(excluidos) == 1


def test_genero_favorito_thriller_matchea_candidato_suspense():
    """Regresión: los perfiles tipean 'thriller' (cine) o 'policial' (libros), pero
    el dataset etiqueta esos mismos géneros como 'Suspense' y 'Crimen'."""
    perfil = _perfil("Test", peliculas_fav=["thriller"])
    candidato = {"tipo": "pelicula", "generos": "Suspense|Drama", "titulo": "X", "rating": 0}

    score = _score_candidato(candidato, [perfil])

    assert score == 1.0


def test_score_semantico_del_retriever_desempata_entre_candidatos_parejos():
    """Regresión: el ranking ignoraba el 'score' (distancia) que trae rag.retriever(),
    así que dos candidatos con el mismo match de género quedaban empatados aunque uno
    fuera semánticamente mucho más relevante que el otro."""
    perfil = _perfil("Test", peliculas_fav=["terror"])
    candidato_cercano = {
        "tipo": "pelicula",
        "titulo": "Cercano",
        "generos": "Terror",
        "rating": 0,
        "score": 3.0,
    }
    candidato_lejano = {
        "tipo": "pelicula",
        "titulo": "Lejano",
        "generos": "Terror",
        "rating": 0,
        "score": 9.0,
    }

    rankeados = rankear_candidatos([candidato_lejano, candidato_cercano], [perfil])

    assert rankeados[0]["titulo"] == "Cercano"


def test_rankear_candidatos_prefiere_match_real_de_genero_por_sobre_generico():
    """Regresión: 'ciencia ficcion' (perfil, sin tilde) no matcheaba 'Ciencia ficción'
    (dataset, con tilde), lo que hacia que un candidato generico ganara siempre aunque
    no tuviera nada que ver con lo que el grupo pidio."""
    fan_de_ciencia_ficcion = _perfil("Fan", peliculas_fav=["ciencia ficcion"])

    candidato_sci_fi = {
        "tipo": "pelicula",
        "titulo": "Sci-Fi Movie",
        "generos": "Ciencia ficción|Drama",
        "rating": 7.0,
    }
    candidato_generico = {
        "tipo": "pelicula",
        "titulo": "Generic Movie",
        "generos": "Comedia|Familia",
        "rating": 7.0,
    }

    rankeados = rankear_candidatos([candidato_generico, candidato_sci_fi], [fan_de_ciencia_ficcion])

    assert rankeados[0]["titulo"] == "Sci-Fi Movie"


def test_filtro_excluye_genero_pedido_en_repregunta():
    candidatos = [
        {"titulo": "It", "tipo": "pelicula", "generos": "Terror|Suspense"},
        {"titulo": "Shrek", "tipo": "pelicula", "generos": "Comedia|Animación"},
        {"titulo": "Libro de miedo", "tipo": "libro", "generos": "terror"},
    ]

    aceptados, excluidos = filtrar_excluidos(candidatos, [_perfil("Test")], generos_excluir=["Terror"])

    assert [c["titulo"] for c in aceptados] == ["Shrek"]
    assert all("terror" in c["motivo_exclusion"] for c in excluidos)


def test_filtro_excluye_no_banca_de_perfil_aunque_haya_pocos_candidatos():
    perfil = _perfil("Juan", no_banca_generos=["romance"], no_banca_titulos=[ItemContenido("Titanic")])
    candidatos = [
        {"titulo": "Notting Hill", "tipo": "pelicula", "generos": "Romance|Comedia"},
        {"titulo": "Titanic", "tipo": "pelicula", "generos": "Drama"},
    ]

    aceptados, excluidos = filtrar_excluidos(candidatos, [perfil])

    assert aceptados == []
    assert len(excluidos) == 2


def test_genero_pedido_en_repregunta_le_gana_a_los_favoritos_del_grupo():
    """Con 5 perfiles, una película de acción suma un favorito por cada uno. Si el
    género pedido sumara como un favorito más, "algo más liviano" no cambiaría nada."""
    grupo = [_perfil(n, peliculas_fav=["Acción", "Aventura"]) for n in "ABCDE"]
    candidatos = [
        {"titulo": "Accion", "tipo": "pelicula", "generos": "Acción|Aventura", "rating": 8},
        {"titulo": "Comedia", "tipo": "pelicula", "generos": "Comedia", "rating": 7},
    ]

    rankeados = rankear_candidatos(candidatos, grupo, generos_preferir=["Comedia", "Animación"])

    assert rankeados[0]["titulo"] == "Comedia"
