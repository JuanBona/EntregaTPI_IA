"""Agente mediador: cruza los 5 perfiles, busca candidatos vía RAG, rankea y le pide
al LLM la recomendación final con el tono de prompts/system_prompt.py.
"""

import os

from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables.history import RunnableWithMessageHistory
from langchain_google_genai import ChatGoogleGenerativeAI

from agent import historial as db
from agent.perfil import Perfil, cargar_todos_los_perfiles
from agent.ranking import filtrar_excluidos, rankear_candidatos
from agent.repregunta import Restricciones, acumular, interpretar_repregunta
from prompts.system_prompt import MENSAJE_DEFAULT, prompt
from rag.retriever import retriever

# Se traen más candidatos de los que se muestran porque el filtro duro (no banca +
# exclusiones de la repregunta) puede descartar varios antes de rankear.
K_CANDIDATOS_RAG = 40
K_CANDIDATOS_FINALES = 3


def construir_criterio_busqueda(perfiles: list[Perfil], tipo: str) -> str:
    """Combina los gustos de los 5 perfiles en una query de texto para el retriever,
    separada por tipo ("pelicula" o "libro").

    Antes se armaba una sola query mezclando géneros y títulos de películas y libros
    de los 5 perfiles, y se buscaba una sola vez. Como el dataset tiene casi el doble
    de películas que de libros, esa query mezclada quedaba dominada por vocabulario
    de películas y el retriever casi no traía libros entre los candidatos, aunque el
    grupo tuviera géneros de libros favoritos. Separar la query por tipo, junto con el
    filtro `tipo=` que ya soporta `rag.retriever`, garantiza que se busquen y rankeen
    candidatos de cada tipo por separado.

    Los "no banca" y las `notas_libres` NO entran acá, se filtran/usan después
    (ranking.py y el prompt del LLM), para no confundir al embedding con negaciones
    (los modelos de embeddings no manejan bien la negación semántica, ej. "no me gusta
    terror" puede quedar cerca de "terror" en el espacio vectorial, y las notas libres
    suelen tener negaciones mezcladas con gustos positivos).
    """
    generos_favoritos = (
        [g for perfil in perfiles for g in perfil.generos_favoritos_peliculas]
        if tipo == "pelicula"
        else [g for perfil in perfiles for g in perfil.generos_favoritos_libros]
    )
    titulos = [
        item.titulo
        for perfil in perfiles
        for item in perfil.contenido_favorito
        if item.tipo in (None, tipo)
    ]
    return ", ".join(generos_favoritos + titulos)


def _resumen_perfiles_para_prompt(perfiles: list[Perfil]) -> str:
    lineas = []
    for p in perfiles:
        lineas.append(
            f"- {p.nombre}: le gustan {p.generos_favoritos_peliculas + p.generos_favoritos_libros}, "
            f"vio/leyó y le gustó {[i.titulo for i in p.contenido_favorito]}, "
            f"no banca {p.no_banca_generos + [i.titulo for i in p.no_banca_titulos]}. "
            f"Notas: {p.notas_libres or '-'}"
        )
    return "\n".join(lineas)


def _resumen_candidatos_para_prompt(candidatos: list[dict]) -> str:
    if not candidatos:
        return "(no se encontró ningún candidato de este tipo)"
    lineas = []
    for c in candidatos:
        lineas.append(
            f"- \"{c['titulo']}\" ({c['tipo']}, {c.get('anio', '?')}, rating {c.get('rating', '?')}): "
            f"{c['sinopsis'][:300]}"
        )
    return "\n".join(lineas)


# Encabezado que separa película y libro en la respuesta del LLM (ver prompts/system_prompt.py).
_MARCA_SEPARACION_LIBRO = "## Libro"


def _separar_recomendacion(texto: str) -> tuple[str, str]:
    """Separa el texto del LLM en (sección película, sección libro) usando el
    encabezado que le pedimos en el prompt. Si el LLM no lo respetó, devuelve el texto
    completo en ambas partes en vez de perder contenido."""
    if _MARCA_SEPARACION_LIBRO not in texto:
        return texto, texto
    peliculas, libro = texto.split(_MARCA_SEPARACION_LIBRO, 1)
    return peliculas.strip(), (_MARCA_SEPARACION_LIBRO + libro).strip()


def _get_llm() -> ChatGoogleGenerativeAI:
    modelo = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")
    return ChatGoogleGenerativeAI(model=modelo, temperature=0.7)


def _historial(session_id: str) -> db.HistorialSQLite:
    """Memoria del LLM persistida en SQLite (ver agent/historial.py)."""
    return db.HistorialSQLite(session_id)


def _buscar_y_rankear(
    perfiles: list[Perfil], tipo: str, restricciones: Restricciones | None = None
) -> tuple[str, list[dict], list[dict]]:
    """Busca, filtra y rankea candidatos de un tipo.

    Devuelve (criterio, candidatos_finales, excluidos). Los excluidos (por "no banca"
    o por la repregunta) se devuelven solo para mostrarlos en la UI: nunca llegan al LLM.
    """
    restricciones = restricciones or Restricciones()
    criterio = construir_criterio_busqueda(perfiles, tipo)
    if restricciones.texto_busqueda:
        # La repregunta se pone primero para que pese más en el embedding.
        criterio = f"{restricciones.texto_busqueda}, {criterio}" if criterio else restricciones.texto_busqueda
    candidatos = retriever(criterio, k=K_CANDIDATOS_RAG, tipo=tipo)
    aceptados, excluidos = filtrar_excluidos(
        candidatos, perfiles, restricciones.generos_excluir, restricciones.titulos_excluir
    )
    rankeados = rankear_candidatos(aceptados, perfiles, restricciones.generos_preferir)
    return criterio, rankeados[:K_CANDIDATOS_FINALES], excluidos


def _describir_restricciones(r: Restricciones) -> str:
    partes = []
    if r.generos_excluir:
        partes.append(f"sin {', '.join(r.generos_excluir)}")
    if r.generos_preferir:
        partes.append(f"preferir {', '.join(r.generos_preferir)}")
    if r.titulos_excluir:
        partes.append(f"descartar {', '.join(r.titulos_excluir)}")
    return "; ".join(partes)


def _titulos(resultado: dict | None) -> list[str]:
    if not resultado:
        return []
    return [
        c["titulo"]
        for clave in ("candidatos_rankeados_peliculas", "candidatos_rankeados_libros")
        for c in resultado.get(clave, [])
    ]


def recomendar_grupal(
    perfiles: list[Perfil] | None = None,
    mensaje: str = MENSAJE_DEFAULT,
    session_id: str = "default",
) -> dict:
    """Función principal del módulo. Busca y rankea películas y libros por separado
    (ver `construir_criterio_busqueda`) y le pide al LLM una recomendación de cada tipo
    en una sola llamada.

    Devuelve un dict con, para cada tipo ("_peliculas"/"_libros"): el criterio de
    búsqueda usado y los candidatos rankeados; más "recomendacion" (el texto completo
    del LLM, con ambas secciones) y "recomendacion_peliculas"/"recomendacion_libros"
    (el mismo texto separado por sección, para mostrar cada una por su lado en la UI).

    Args:
        perfiles: si no se pasa, carga automáticamente todos los perfiles/*.json.
        mensaje: pedido puntual ("dame otra opción", etc). Por default pide la
            recomendación inicial.
        session_id: separa el historial de memoria entre conversaciones distintas.
    """
    perfiles = perfiles or cargar_todos_los_perfiles()
    llm = _get_llm()

    # Estado guardado de esta conversación (sobrevive a cerrar la app).
    estado = db.cargar_estado(session_id)
    resultado_anterior = estado["ultimo_resultado"]
    restricciones = Restricciones.from_dict(estado["restricciones"])

    # La repregunta ahora modifica la búsqueda y el ranking, no solo el texto del LLM.
    es_repregunta = mensaje != MENSAJE_DEFAULT
    restricciones_nuevas, fuente = Restricciones(), None
    if es_repregunta:
        restricciones_nuevas, fuente = interpretar_repregunta(mensaje, llm, _titulos(resultado_anterior))
        restricciones = acumular(restricciones, restricciones_nuevas)

    criterio_peliculas, candidatos_peliculas, excluidos_peliculas = _buscar_y_rankear(
        perfiles, "pelicula", restricciones
    )
    criterio_libros, candidatos_libros, excluidos_libros = _buscar_y_rankear(
        perfiles, "libro", restricciones
    )

    mensaje_llm = mensaje
    if not restricciones.vacia():
        mensaje_llm += (
            f"\n\n(Filtros activos ya aplicados a los candidatos: "
            f"{_describir_restricciones(restricciones)}. Elegí solo entre los candidatos de arriba.)"
        )

    chain = prompt | llm | StrOutputParser()
    chain_con_memoria = RunnableWithMessageHistory(
        chain, _historial, input_messages_key="mensaje", history_messages_key="historial"
    )
    texto = chain_con_memoria.invoke(
        {
            "perfiles_resumen": _resumen_perfiles_para_prompt(perfiles),
            "candidatos_resumen_peliculas": _resumen_candidatos_para_prompt(candidatos_peliculas),
            "candidatos_resumen_libros": _resumen_candidatos_para_prompt(candidatos_libros),
            "mensaje": mensaje_llm,
        },
        config={"configurable": {"session_id": session_id}},
    )
    recomendacion_peliculas, recomendacion_libros = _separar_recomendacion(texto)

    resultado = {
        "mensaje": mensaje,
        "recomendacion": texto,
        "recomendacion_peliculas": recomendacion_peliculas,
        "recomendacion_libros": recomendacion_libros,
        "candidatos_rankeados_peliculas": candidatos_peliculas,
        "candidatos_rankeados_libros": candidatos_libros,
        "criterio_busqueda_peliculas": criterio_peliculas,
        "criterio_busqueda_libros": criterio_libros,
        "excluidos_peliculas": excluidos_peliculas,
        "excluidos_libros": excluidos_libros,
        "restricciones": restricciones.to_dict(),
        "restricciones_nuevas": restricciones_nuevas.to_dict(),
        "fuente_interpretacion": fuente,
    }
    db.guardar_estado(session_id, restricciones.to_dict(), resultado)
    # El resultado anterior se adjunta después de guardar, para no anidar historiales.
    resultado["resultado_anterior"] = resultado_anterior
    return resultado


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    resultado = recomendar_grupal()
    print(resultado["recomendacion"])
