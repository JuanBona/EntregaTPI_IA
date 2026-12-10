"""Convierte una repregunta del usuario ("algo más liviano y que no sea de terror") en
restricciones concretas que modifican la búsqueda y el ranking.

Antes, la repregunta solo llegaba al LLM final: podía cambiar el texto de la respuesta
pero los candidatos recuperados eran siempre los mismos. Ahora la repregunta se
interpreta ANTES de buscar:

- `generos_excluir` / `titulos_excluir`: se descartan del todo (filtro duro) antes de
  mandarle los candidatos a Gemini.
- `generos_preferir`: suman puntos en el ranking.
- `texto_busqueda`: se agrega a la query del retriever (solo términos positivos, para
  no confundir al embedding con negaciones).

La interpretación usa Gemini con salida estructurada y, si falla (sin API key, error
de red, etc.), cae a reglas simples por palabras clave. Las restricciones se acumulan
a lo largo de la conversación: un "sin terror" sigue vigente en la repregunta siguiente.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from pydantic import BaseModel, Field

from agent.ranking import _normalizar


@dataclass
class Restricciones:
    generos_excluir: list[str] = field(default_factory=list)
    generos_preferir: list[str] = field(default_factory=list)
    titulos_excluir: list[str] = field(default_factory=list)
    texto_busqueda: str = ""

    def vacia(self) -> bool:
        return not (
            self.generos_excluir or self.generos_preferir or self.titulos_excluir or self.texto_busqueda
        )

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, datos: dict | None) -> "Restricciones":
        datos = datos or {}
        return cls(
            generos_excluir=list(datos.get("generos_excluir", [])),
            generos_preferir=list(datos.get("generos_preferir", [])),
            titulos_excluir=list(datos.get("titulos_excluir", [])),
            texto_busqueda=datos.get("texto_busqueda", ""),
        )


def _union(a: list[str], b: list[str]) -> list[str]:
    vistos = {_normalizar(x) for x in a}
    return a + [x for x in b if _normalizar(x) not in vistos and not vistos.add(_normalizar(x))]


def acumular(previas: Restricciones, nuevas: Restricciones) -> Restricciones:
    """Suma las restricciones nuevas a las previas. Si algo que antes se excluía ahora
    se pide explícitamente (o al revés), gana lo último que dijo el usuario."""
    preferir_nuevo = {_normalizar(g) for g in nuevas.generos_preferir}
    excluir_nuevo = {_normalizar(g) for g in nuevas.generos_excluir}

    excluir = [g for g in previas.generos_excluir if _normalizar(g) not in preferir_nuevo]
    preferir = [g for g in previas.generos_preferir if _normalizar(g) not in excluir_nuevo]

    return Restricciones(
        generos_excluir=_union(excluir, nuevas.generos_excluir),
        generos_preferir=_union(preferir, nuevas.generos_preferir),
        titulos_excluir=_union(previas.titulos_excluir, nuevas.titulos_excluir),
        texto_busqueda=" ".join(t for t in (previas.texto_busqueda, nuevas.texto_busqueda) if t),
    )


# --- Interpretación por reglas (fallback sin LLM) ---------------------------------

# Palabra que puede usar el usuario -> géneros del dataset (TMDB / Google Books).
_GENEROS_POR_PALABRA = {
    "terror": ["Terror"],
    "miedo": ["Terror"],
    "horror": ["Terror"],
    "suspenso": ["Suspense"],
    "suspense": ["Suspense"],
    "thriller": ["Suspense"],
    "comedia": ["Comedia"],
    "drama": ["Drama"],
    "romance": ["Romance"],
    "romantica": ["Romance"],
    "romanticas": ["Romance"],
    "accion": ["Acción"],
    "aventura": ["Aventura"],
    "ciencia ficcion": ["Ciencia ficción"],
    "fantasia": ["Fantasía"],
    "animacion": ["Animación"],
    "animadas": ["Animación"],
    "infantil": ["Familia"],
    "familia": ["Familia"],
    "familiar": ["Familia"],
    "policial": ["Crimen"],
    "crimen": ["Crimen"],
    "misterio": ["Misterio"],
    "historia": ["Historia"],
    "historica": ["Historia"],
    "belica": ["Bélica"],
    "guerra": ["Bélica"],
    "musical": ["Música"],
    "documental": ["Documental"],
    "poesia": ["poesía"],
    "biografia": ["biografía"],
}

_LIVIANO = ["Comedia", "Animación", "Familia", "Romance"]
_PESADO = ["Terror", "Suspense", "Bélica"]

# "sin terror", "que no sea de terror", "nada de terror", "no quiero terror", ...
_NEGACION = r"(?:sin|nada de|ni|no (?:sea|sean|tenga|tengan|quiero|queremos|me gusta|nos gusta)(?: de| nada de)?|que no (?:sea|sean|tenga|tengan)(?: de| nada de)?|evita(?:r|nd[oa])?|menos)"


def interpretar_con_reglas(mensaje: str) -> Restricciones:
    texto = _normalizar(mensaje)
    excluir: list[str] = []
    preferir: list[str] = []

    # Recorremos las palabras más largas primero ("ciencia ficcion" antes que "ficcion").
    for palabra in sorted(_GENEROS_POR_PALABRA, key=len, reverse=True):
        patron = rf"\b{palabra}\b"
        if not re.search(patron, texto):
            continue
        generos = _GENEROS_POR_PALABRA[palabra]
        if re.search(rf"{_NEGACION}\s+(?:\w+\s+){{0,3}}?{patron}", texto):
            excluir += generos
        else:
            preferir += generos
        texto = re.sub(patron, " ", texto)  # evita que una palabra corta matchee de nuevo

    if re.search(r"\b(livian[oa]s?|liger[oa]s?|tranqui|relajad[oa]s?|divertid[oa]s?|para reir)\b", texto):
        preferir += _LIVIANO
        excluir += [g for g in _PESADO if g not in preferir]

    excluir = _union([], excluir)
    preferir = [g for g in _union([], preferir) if g not in excluir]

    return Restricciones(
        generos_excluir=excluir,
        generos_preferir=preferir,
        texto_busqueda=", ".join(preferir),
    )


# --- Interpretación con Gemini ----------------------------------------------------


class _RestriccionesLLM(BaseModel):
    generos_excluir: list[str] = Field(
        default_factory=list,
        description="Géneros que el usuario pide evitar (ej. 'sin terror' -> ['Terror']).",
    )
    generos_preferir: list[str] = Field(
        default_factory=list,
        description="Géneros que el usuario pide o que encajan con lo que pide "
        "(ej. 'algo liviano' -> ['Comedia', 'Animación', 'Familia']).",
    )
    titulos_excluir: list[str] = Field(
        default_factory=list,
        description="Títulos concretos que el usuario rechaza (ej. 'esa no, ya la vimos').",
    )
    texto_busqueda: str = Field(
        default="",
        description="Términos POSITIVOS para buscar por similitud semántica. Nunca negaciones.",
    )


_PROMPT_INTERPRETAR = """\
Sos un parser. El usuario de un recomendador grupal de películas y libros hizo una
repregunta. Convertila en restricciones de búsqueda.

Géneros disponibles en la base: {generos}.
Usá solo nombres de esa lista para generos_excluir y generos_preferir.
"Liviano/ligero/tranqui" implica preferir géneros como Comedia, Animación o Familia y
excluir Terror y Suspense. Si el usuario rechaza una recomendación anterior por nombre,
ponela en titulos_excluir. Títulos recomendados antes: {titulos_previos}.
Si la repregunta no pide ningún cambio de contenido (ej. "explicalo mejor"), devolvé
todo vacío.

Repregunta: {mensaje}"""

GENEROS_DATASET = sorted(
    {g for gs in _GENEROS_POR_PALABRA.values() for g in gs} | set(_LIVIANO) | {"Ciencia ficción"}
)


def interpretar_con_llm(mensaje: str, llm, titulos_previos: list[str] | None = None) -> Restricciones:
    estructurado = llm.with_structured_output(_RestriccionesLLM)
    respuesta = estructurado.invoke(
        _PROMPT_INTERPRETAR.format(
            generos=", ".join(GENEROS_DATASET),
            titulos_previos=", ".join(titulos_previos or []) or "(ninguno)",
            mensaje=mensaje,
        )
    )
    return Restricciones(**respuesta.model_dump())


def interpretar_repregunta(
    mensaje: str, llm=None, titulos_previos: list[str] | None = None
) -> tuple[Restricciones, str]:
    """Devuelve (restricciones, fuente) donde fuente es "llm" o "reglas".

    Las reglas siempre corren y se combinan con lo del LLM: así un "sin terror"
    explícito nunca se pierde aunque el LLM lo omita.
    """
    por_reglas = interpretar_con_reglas(mensaje)
    if llm is None:
        return por_reglas, "reglas"
    try:
        por_llm = interpretar_con_llm(mensaje, llm, titulos_previos)
    except Exception:
        return por_reglas, "reglas"
    return acumular(por_llm, Restricciones(
        generos_excluir=por_reglas.generos_excluir,
        titulos_excluir=por_reglas.titulos_excluir,
    )), "llm"
