"""Interfaz Streamlit para editar perfiles y generar la recomendación grupal.

Correr con: streamlit run ui/app.py
No se usa en Colab (ver notebook/ para el entregable de Colab).
"""

import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from agent import historial as db
from agent.mediador import recomendar_grupal
from agent.perfil import Perfil, cargar_perfil, listar_paths_perfiles
from prompts.system_prompt import MENSAJE_DEFAULT
from rag.vectorstore import cargar_vectorstore, construir_vectorstore
from ui.perfil_forms import (
    combinar_generos,
    generos_disponibles,
    guardar_perfil,
    items_a_texto,
    parsear_items_texto,
)

st.set_page_config(page_title="Recomendador grupal", page_icon="🎬", layout="wide")


@st.cache_data
def _cargar_dataset() -> pd.DataFrame:
    csv_path = os.getenv("DATASET_CSV_PATH", "./data/dataset.csv")
    return pd.read_csv(csv_path)


@st.cache_resource(show_spinner="Preparando la base vectorial (puede tardar la primera vez)...")
def _asegurar_vectorstore() -> None:
    persist_dir = os.getenv("CHROMA_PERSIST_DIR", "./data/chroma")
    if os.path.isdir(persist_dir) and os.listdir(persist_dir):
        cargar_vectorstore(persist_dir)
    else:
        construir_vectorstore(persist_directory=persist_dir)


def _cargar_perfiles_con_paths() -> list[tuple[Path, Perfil]]:
    return [(Path(p), cargar_perfil(p)) for p in listar_paths_perfiles()]


st.title("🎬 Recomendador grupal de películas y libros")
st.caption("TP2 - Sistemas Inteligentes, editá los perfiles y generá la recomendación del grupo.")

try:
    _asegurar_vectorstore()
    dataset = _cargar_dataset()
except Exception as e:
    st.error(f"No se pudo cargar el dataset o la base vectorial: {e}")
    st.stop()

opciones_pelicula = generos_disponibles(dataset, tipo="pelicula")
opciones_libro = generos_disponibles(dataset, tipo="libro")

try:
    perfiles_con_paths = _cargar_perfiles_con_paths()
except (RuntimeError, ValueError, KeyError) as e:
    st.error(f"No se pudieron cargar los perfiles: {e}")
    st.stop()

if not perfiles_con_paths:
    st.error("No hay perfiles en perfiles/. Cada integrante debe cargar el suyo.")
    st.stop()

tabs = st.tabs([perfil.nombre for _, perfil in perfiles_con_paths])

for tab, (path, perfil) in zip(tabs, perfiles_con_paths):
    with tab:
        st.subheader(f"Perfil de {perfil.nombre}")

        col1, col2 = st.columns(2)
        with col1:
            sel_peliculas = st.multiselect(
                "Géneros favoritos (películas)",
                options=sorted(set(opciones_pelicula) | set(perfil.generos_favoritos_peliculas)),
                default=perfil.generos_favoritos_peliculas,
                key=f"peliculas_generos_{path.stem}",
            )
            otros_peliculas = st.text_input(
                "Otros géneros de películas (separados por coma, opcional)",
                key=f"peliculas_otros_{path.stem}",
            )
        with col2:
            sel_libros = st.multiselect(
                "Géneros favoritos (libros)",
                options=sorted(set(opciones_libro) | set(perfil.generos_favoritos_libros)),
                default=perfil.generos_favoritos_libros,
                key=f"libros_generos_{path.stem}",
            )
            otros_libros = st.text_input(
                "Otros géneros de libros (separados por coma, opcional)",
                key=f"libros_otros_{path.stem}",
            )

        contenido_texto = st.text_area(
            "Contenido favorito (uno por línea; formato 'Título | tipo', tipo opcional)",
            value=items_a_texto(perfil.contenido_favorito),
            key=f"contenido_{path.stem}",
            help=(
                "Una película o libro que ya viste/leíste y te gustó, uno por línea. "
                "El tipo es 'pelicula' o 'libro', y es opcional: si lo dejás vacío "
                "(solo el título, sin '|'), el sistema lo tiene en cuenta para ambas "
                "listas. Ejemplo: 'El nombre del viento | libro'."
            ),
        )

        sel_no_banca_generos = st.multiselect(
            "Géneros que no banca (de películas y de libros, todo junto)",
            options=sorted(set(opciones_pelicula) | set(opciones_libro) | set(perfil.no_banca_generos)),
            default=perfil.no_banca_generos,
            key=f"no_banca_generos_{path.stem}",
            help=(
                "Esta lista es una sola para los dos tipos: un género acá se descarta "
                "tanto si aparece en una película candidata como en un libro."
            ),
        )

        no_banca_titulos_texto = st.text_area(
            "Títulos que no banca (uno por línea; formato 'Título | tipo')",
            value=items_a_texto(perfil.no_banca_titulos),
            key=f"no_banca_titulos_{path.stem}",
            help="Mismo formato que 'Contenido favorito': 'Título | tipo', tipo opcional.",
        )

        notas = st.text_area(
            "Notas libres",
            value=perfil.notas_libres,
            key=f"notas_{path.stem}",
        )

        if st.button("Guardar cambios", key=f"guardar_{path.stem}"):
            nuevo_perfil = Perfil(
                nombre=perfil.nombre,
                generos_favoritos_peliculas=combinar_generos(sel_peliculas, otros_peliculas),
                generos_favoritos_libros=combinar_generos(sel_libros, otros_libros),
                contenido_favorito=parsear_items_texto(contenido_texto),
                no_banca_generos=sel_no_banca_generos,
                no_banca_titulos=parsear_items_texto(no_banca_titulos_texto),
                notas_libres=notas,
            )
            guardar_perfil(nuevo_perfil, str(path))
            st.success(f"Perfil de {perfil.nombre} guardado en {path.name}.")

st.divider()
st.header("Recomendación grupal")

if "chat_session_id" not in st.session_state:
    st.session_state.chat_session_id = str(uuid.uuid4())
if "resultado" not in st.session_state:
    st.session_state.resultado = None


def _retomar(session_id: str) -> None:
    st.session_state.chat_session_id = session_id
    st.session_state.resultado = db.cargar_estado(session_id)["ultimo_resultado"]


def _nueva_conversacion() -> None:
    st.session_state.chat_session_id = str(uuid.uuid4())
    st.session_state.resultado = None


def _borrar(session_id: str) -> None:
    db.borrar_conversacion(session_id)
    if session_id == st.session_state.chat_session_id:
        _nueva_conversacion()


# Barra lateral: conversaciones guardadas en la base de datos.
with st.sidebar:
    st.header("Conversaciones")
    st.caption(f"Guardadas en `{db.ruta_db()}`")
    st.button("Nueva conversación", on_click=_nueva_conversacion, use_container_width=True)
    conversaciones = [c for c in db.listar_conversaciones() if c["cantidad_mensajes"]]
    if not conversaciones:
        st.caption("Todavía no hay conversaciones guardadas.")
    for c in conversaciones:
        actual = c["id"] == st.session_state.chat_session_id
        etiqueta = f"{c['titulo'] or c['creada']}{' (actual)' if actual else ''}"
        with st.container(border=True):
            st.markdown(f"**{etiqueta}**")
            st.caption(f"{c['cantidad_mensajes'] // 2} turnos, última vez {c['actualizada'].replace('T', ' ')}")
            col_a, col_b = st.columns(2)
            col_a.button("Retomar", key=f"retomar_{c['id']}", on_click=_retomar, args=(c["id"],),
                         disabled=actual, use_container_width=True)
            col_b.button("Borrar", key=f"borrar_{c['id']}", on_click=_borrar, args=(c["id"],),
                         use_container_width=True)

if not os.getenv("GOOGLE_API_KEY"):
    st.error(
        "Falta GOOGLE_API_KEY. Completá tu .env (ver .env.example) con una key "
        "gratis de https://aistudio.google.com/apikey y reiniciá la app."
    )
    st.stop()


def _pedir_recomendacion(mensaje: str | None = None) -> None:
    session_id = st.session_state.chat_session_id
    kwargs = {"session_id": session_id}
    if mensaje:
        kwargs["mensaje"] = mensaje
    try:
        with st.spinner("Buscando candidatos y armando la recomendación..."):
            db.asegurar_conversacion(session_id, titulo=datetime.now().strftime("Charla del %d/%m %H:%M"))
            perfiles_actuales = [cargar_perfil(p) for p in listar_paths_perfiles()]
            st.session_state.resultado = recomendar_grupal(perfiles_actuales, **kwargs)
    except Exception as e:
        st.error(f"Falló la llamada al LLM: {e}")


_COLUMNAS = ["titulo", "generos", "rating", "anio", "score_grupal"]


def _tabla(candidatos: list[dict], columnas=_COLUMNAS) -> None:
    if not candidatos:
        st.caption("(ninguno)")
        return
    df = pd.DataFrame(candidatos)
    st.dataframe(df[[c for c in columnas if c in df.columns]], hide_index=True, use_container_width=True)


def _mostrar_tipo(resultado: dict, clave: str, titulo: str) -> None:
    st.subheader(titulo)
    st.caption(f"Búsqueda: {resultado[f'criterio_busqueda_{clave}'] or '(vacía)'}")
    anterior = resultado.get("resultado_anterior")
    if anterior and resultado.get("mensaje") != MENSAJE_DEFAULT:
        st.markdown("**Antes de la repregunta**")
        _tabla(anterior.get(f"candidatos_rankeados_{clave}", []))
        st.markdown("**Después de la repregunta**")
    _tabla(resultado[f"candidatos_rankeados_{clave}"])
    excluidos = resultado.get(f"excluidos_{clave}", [])
    with st.expander(f"{len(excluidos)} excluidos antes de enviar a Gemini"):
        _tabla(excluidos, ["titulo", "generos", "motivo_exclusion"])
    st.markdown(resultado[f"recomendacion_{clave}"])


# El historial se dibuja acá pero se completa al final, cuando ya se procesó el pedido.
caja_historial = st.container()

if st.button("Generar recomendación grupal", type="primary"):
    # La recomendación inicial arranca una conversación nueva, sin filtros de antes.
    _nueva_conversacion()
    _pedir_recomendacion()

resultado = st.session_state.resultado
if resultado:
    restricciones = resultado.get("restricciones") or {}
    activos = []
    if restricciones.get("generos_excluir"):
        activos.append("excluye " + ", ".join(restricciones["generos_excluir"]))
    if restricciones.get("generos_preferir"):
        activos.append("suma " + ", ".join(restricciones["generos_preferir"]))
    if restricciones.get("titulos_excluir"):
        activos.append("descarta " + ", ".join(restricciones["titulos_excluir"]))
    if activos:
        st.info("**Filtros de la conversación:** " + "; ".join(activos))

    col_peliculas, col_libros = st.columns(2)
    with col_peliculas:
        _mostrar_tipo(resultado, "peliculas", "Películas")
    with col_libros:
        _mostrar_tipo(resultado, "libros", "Libros")

    st.divider()
    st.caption(
        "¿Querés otra opción o algo distinto? La repregunta cambia la búsqueda y el ranking, "
        "y la conversación queda guardada: podés cerrar la app y retomarla desde la barra lateral."
    )
    with st.form("repregunta", clear_on_submit=True):
        repregunta = st.text_input(
            "Pedile algo puntual al agente (ej. \"algo más liviano y que no sea de terror\")"
        )
        if st.form_submit_button("Pedir de nuevo") and repregunta.strip():
            _pedir_recomendacion(repregunta.strip())
            st.rerun()


# Historial de la conversación, leído de SQLite (así se ve también al retomar).
mensajes = db.HistorialSQLite(st.session_state.chat_session_id).messages
if mensajes:
    with caja_historial.expander(f"Historial de esta conversación ({len(mensajes) // 2} turnos)"):
        for msg in mensajes:
            rol = "user" if msg.type == "human" else "assistant"
            contenido = msg.content
            if rol == "user":
                contenido = contenido.split("\n\n(Filtros activos")[0]
                if contenido == MENSAJE_DEFAULT:
                    contenido = "_(recomendación inicial)_"
            with st.chat_message(rol):
                st.markdown(contenido)
