"""Rankea los candidatos que trajo rag.retriever según qué tan bien le cierran a los 5 perfiles."""

import unicodedata

from agent.perfil import Perfil

PESO_GENERO_FAVORITO = 1.0
PESO_RATING = 0.1  # rating típico 0-10, así aporta hasta +1 al score
PESO_SEMANTICO = 0.3  # score del retriever es una distancia (más bajo = más parecido)

# El dataset usa los términos de TMDB/Google Books ("Suspense", "Crimen").
_SINONIMOS_GENERO = {
    "thriller": "suspense",
    "policial": "crimen",
}


def _normalizar(texto: str) -> str:
    """Minúsculas y sin tildes: "Ciencia ficción" y "ciencia ficcion" comparan igual."""
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return sin_tildes.lower()


def _normalizar_genero(genero: str) -> str:
    """`_normalizar` más el mapeo de sinónimos entre géneros de libro y de película."""
    normalizado = _normalizar(genero)
    return _SINONIMOS_GENERO.get(normalizado, normalizado)


def _generos_favoritos_para_tipo(perfil: Perfil, tipo: str) -> set[str]:
    generos = (
        perfil.generos_favoritos_peliculas if tipo == "pelicula" else perfil.generos_favoritos_libros
    )
    return {_normalizar_genero(g) for g in generos}


def _titulos_no_bancados(perfil: Perfil) -> set[str]:
    return {_normalizar(item.titulo) for item in perfil.no_banca_titulos}


def _generos_de(candidato: dict) -> set[str]:
    return {_normalizar_genero(g) for g in (candidato.get("generos") or "").split("|") if g}


def motivo_exclusion(
    candidato: dict,
    perfiles: list[Perfil],
    generos_excluir: list[str] | None = None,
    titulos_excluir: list[str] | None = None,
) -> str | None:
    """Devuelve por qué el candidato queda afuera, o None si pasa.

    Lo que alguien del grupo "no banca" o lo que se pidió evitar en una repregunta
    no le llega nunca a Gemini."""
    generos = _generos_de(candidato)
    titulo = _normalizar(candidato.get("titulo") or "")

    pedidos = {_normalizar_genero(g) for g in (generos_excluir or [])}
    if generos & pedidos:
        return f"repregunta: sin {', '.join(sorted(generos & pedidos))}"
    if titulo in {_normalizar(t) for t in (titulos_excluir or [])}:
        return "repregunta: título rechazado"

    for perfil in perfiles:
        no_bancados = {_normalizar_genero(g) for g in perfil.no_banca_generos}
        if generos & no_bancados:
            return f"{perfil.nombre} no banca {', '.join(sorted(generos & no_bancados))}"
        if titulo in _titulos_no_bancados(perfil):
            return f"{perfil.nombre} no banca el título"
    return None


def filtrar_excluidos(
    candidatos: list[dict],
    perfiles: list[Perfil],
    generos_excluir: list[str] | None = None,
    titulos_excluir: list[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Separa en (aceptados, excluidos). Cada excluido lleva la key 'motivo_exclusion'."""
    aceptados, excluidos = [], []
    for c in candidatos:
        motivo = motivo_exclusion(c, perfiles, generos_excluir, titulos_excluir)
        if motivo:
            excluidos.append({**c, "motivo_exclusion": motivo})
        else:
            aceptados.append(c)
    return aceptados, excluidos


def _score_candidato(candidato: dict, perfiles: list[Perfil]) -> float:
    """Los "no banca" no restan acá: esos candidatos ya los sacó `filtrar_excluidos`."""
    generos_candidato = _generos_de(candidato)
    tipo = candidato.get("tipo")

    score = 0.0
    for perfil in perfiles:
        favoritos = _generos_favoritos_para_tipo(perfil, tipo)
        score += PESO_GENERO_FAVORITO * len(generos_candidato & favoritos)

    rating = candidato.get("rating")
    if rating:
        score += PESO_RATING * rating

    distancia_semantica = candidato.get("score")
    if distancia_semantica is not None:
        score -= PESO_SEMANTICO * distancia_semantica

    return score


def rankear_candidatos(
    candidatos: list[dict], perfiles: list[Perfil], generos_preferir: list[str] | None = None
) -> list[dict]:
    """Ordena `candidatos` de mayor a menor afinidad grupal. Agrega la key 'score_grupal'.

    Si una repregunta pidió géneros (`generos_preferir`), primero van los candidatos que
    los tienen y después el resto, cada grupo ordenado por score. Así "algo más liviano"
    no pierde contra una película de acción que suma un favorito por cada perfil."""
    pedidos = {_normalizar_genero(g) for g in (generos_preferir or [])}
    con_score = []
    for c in candidatos:
        c = {**c, "score_grupal": _score_candidato(c, perfiles)}
        con_score.append(c)

    return sorted(
        con_score,
        key=lambda c: (len(_generos_de(c) & pedidos), c["score_grupal"]),
        reverse=True,
    )
