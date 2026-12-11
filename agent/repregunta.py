"""Convierte una repregunta del usuario ("algo más liviano y que no sea de terror") en
restricciones que cambian la búsqueda y el ranking, no solo el texto de la respuesta.

- `generos_excluir` / `titulos_excluir`: se descartan antes de mandarle los candidatos a Gemini.
- `generos_preferir`: suman puntos en el ranking.
- `texto_busqueda`: se agrega a la query del retriever (solo términos positivos, porque
  el embedding no entiende la negación).

Las restricciones se acumulan en la conversación: un "sin terror" sigue vigente en la
repregunta siguiente.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from pydantic import BaseModel, Field

from agent.ranking import _normalizar

# Géneros que existen en data/dataset.csv, para que Gemini devuelva "Terror" y no "horror".
GENEROS_DATASET = [
    "Acción", "Animación", "Aventura", "Bélica", "Ciencia ficción", "Comedia", "Crimen",
    "Documental", "Drama", "Familia", "Fantasía", "Historia", "Misterio", "Música",
    "Romance", "Suspense", "Terror", "ficción", "poesía", "biografía",
]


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
    resultado = list(a)
    vistos = {_normalizar(x) for x in a}
    for x in b:
        if _normalizar(x) not in vistos:
            resultado.append(x)
            vistos.add(_normalizar(x))
    return resultado


def acumular(previas: Restricciones, nuevas: Restricciones) -> Restricciones:
    """Suma las restricciones nuevas a las previas. Si un género que se excluía ahora
    se pide (o al revés), gana lo último que dijo el usuario."""
    preferir_nuevo = {_normalizar(g) for g in nuevas.generos_preferir}
    excluir_nuevo = {_normalizar(g) for g in nuevas.generos_excluir}

    excluir = [g for g in previas.generos_excluir if _normalizar(g) not in preferir_nuevo]
    preferir = [g for g in previas.generos_preferir if _normalizar(g) not in excluir_nuevo]

    texto = previas.texto_busqueda
    if nuevas.texto_busqueda and nuevas.texto_busqueda not in texto:
        texto = f"{texto}, {nuevas.texto_busqueda}" if texto else nuevas.texto_busqueda

    return Restricciones(
        generos_excluir=_union(excluir, nuevas.generos_excluir),
        generos_preferir=_union(preferir, nuevas.generos_preferir),
        titulos_excluir=_union(previas.titulos_excluir, nuevas.titulos_excluir),
        texto_busqueda=texto,
    )


class _RestriccionesLLM(BaseModel):
    generos_excluir: list[str] = Field(
        default_factory=list,
        description="Géneros que el usuario pide evitar (ej. 'sin terror' -> ['Terror']).",
    )
    generos_preferir: list[str] = Field(
        default_factory=list,
        description="Géneros que el usuario pide o que encajan con lo que pide "
        "(ej. 'algo liviano' -> ['Comedia', 'Animación']).",
    )
    titulos_excluir: list[str] = Field(
        default_factory=list,
        description="Títulos que el usuario rechaza o que ya se recomendaron si pide otra opción.",
    )
    texto_busqueda: str = Field(
        default="",
        description="Términos positivos para buscar por similitud. Nunca negaciones.",
    )


_PROMPT_INTERPRETAR = """\
El usuario de un recomendador grupal de películas y libros hizo una repregunta.
Convertila en restricciones de búsqueda.

Géneros que existen en la base: {generos}.
Usá solo nombres de esa lista en generos_excluir y generos_preferir.
"Liviano", "ligero" o "tranqui" significa preferir géneros como Comedia o Animación y
excluir Terror y Suspense.
Títulos que ya se recomendaron: {titulos_previos}.
Si el usuario pide otra opción o rechaza alguno de esos títulos, ponelos en titulos_excluir.
Si la repregunta no pide ningún cambio de contenido (ej. "explicalo mejor"), devolvé
todo vacío.

Repregunta: {mensaje}"""


def interpretar_repregunta(mensaje: str, llm, titulos_previos: list[str] | None = None) -> Restricciones:
    """Le pide a Gemini que traduzca la repregunta a restricciones con salida estructurada.
    Si la llamada falla, sigue sin restricciones nuevas para que la app no se caiga."""
    try:
        respuesta = llm.with_structured_output(_RestriccionesLLM).invoke(
            _PROMPT_INTERPRETAR.format(
                generos=", ".join(GENEROS_DATASET),
                titulos_previos=", ".join(titulos_previos or []) or "(ninguno)",
                mensaje=mensaje,
            )
        )
    except Exception:
        return Restricciones()
    return Restricciones(**respuesta.model_dump())
