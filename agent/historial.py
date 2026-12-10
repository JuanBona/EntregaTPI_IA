"""Historial de conversaciones persistido en SQLite.

Antes la memoria del agente vivía en un dict en RAM: al cerrar la app se perdía todo.
Ahora cada conversación queda guardada en `data/historial.db` (configurable con la
variable de entorno HISTORIAL_DB_PATH) con:

- sus mensajes (los que usa LangChain como memoria del LLM),
- las restricciones acumuladas de las repreguntas (ej. "sin terror"),
- el último resultado (candidatos y recomendación) para volver a mostrarlo al retomar.

`HistorialSQLite` implementa la interfaz `BaseChatMessageHistory` de LangChain, así que
se enchufa directo en `RunnableWithMessageHistory`.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime

from langchain_core.chat_history import BaseChatMessageHistory
from langchain_core.messages import BaseMessage, messages_from_dict, message_to_dict

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS conversaciones (
    id TEXT PRIMARY KEY,
    titulo TEXT NOT NULL DEFAULT '',
    creada TEXT NOT NULL,
    actualizada TEXT NOT NULL,
    restricciones TEXT NOT NULL DEFAULT '{}',
    ultimo_resultado TEXT
);
CREATE TABLE IF NOT EXISTS mensajes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversacion_id TEXT NOT NULL REFERENCES conversaciones(id) ON DELETE CASCADE,
    mensaje TEXT NOT NULL,
    creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mensajes_conversacion ON mensajes(conversacion_id, id);
"""


def ruta_db() -> str:
    return os.getenv("HISTORIAL_DB_PATH", "./data/historial.db")


def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _conectar(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or ruta_db()
    carpeta = os.path.dirname(path)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_ESQUEMA)
    return conn


def asegurar_conversacion(session_id: str, titulo: str = "", db_path: str | None = None) -> None:
    with closing(_conectar(db_path)) as conn, conn:
        conn.execute(
            "INSERT OR IGNORE INTO conversaciones (id, titulo, creada, actualizada) VALUES (?, ?, ?, ?)",
            (session_id, titulo, _ahora(), _ahora()),
        )
        if titulo:
            conn.execute(
                "UPDATE conversaciones SET titulo = ? WHERE id = ? AND titulo = ''",
                (titulo, session_id),
            )


def listar_conversaciones(db_path: str | None = None) -> list[dict]:
    """Conversaciones guardadas, la más reciente primero."""
    with closing(_conectar(db_path)) as conn:
        filas = conn.execute(
            """SELECT c.id, c.titulo, c.creada, c.actualizada, COUNT(m.id) AS cantidad_mensajes
               FROM conversaciones c LEFT JOIN mensajes m ON m.conversacion_id = c.id
               GROUP BY c.id ORDER BY c.actualizada DESC, c.creada DESC"""
        ).fetchall()
    return [dict(f) for f in filas]


def borrar_conversacion(session_id: str, db_path: str | None = None) -> None:
    with closing(_conectar(db_path)) as conn, conn:
        conn.execute("DELETE FROM conversaciones WHERE id = ?", (session_id,))


def guardar_estado(
    session_id: str,
    restricciones: dict | None = None,
    ultimo_resultado: dict | None = None,
    db_path: str | None = None,
) -> None:
    asegurar_conversacion(session_id, db_path=db_path)
    with closing(_conectar(db_path)) as conn, conn:
        if restricciones is not None:
            conn.execute(
                "UPDATE conversaciones SET restricciones = ?, actualizada = ? WHERE id = ?",
                (json.dumps(restricciones, ensure_ascii=False), _ahora(), session_id),
            )
        if ultimo_resultado is not None:
            conn.execute(
                "UPDATE conversaciones SET ultimo_resultado = ?, actualizada = ? WHERE id = ?",
                (json.dumps(ultimo_resultado, ensure_ascii=False, default=str), _ahora(), session_id),
            )


def cargar_estado(session_id: str, db_path: str | None = None) -> dict:
    """Devuelve {"restricciones": dict, "ultimo_resultado": dict | None}."""
    with closing(_conectar(db_path)) as conn:
        fila = conn.execute(
            "SELECT restricciones, ultimo_resultado FROM conversaciones WHERE id = ?", (session_id,)
        ).fetchone()
    if fila is None:
        return {"restricciones": {}, "ultimo_resultado": None}
    return {
        "restricciones": json.loads(fila["restricciones"] or "{}"),
        "ultimo_resultado": json.loads(fila["ultimo_resultado"]) if fila["ultimo_resultado"] else None,
    }


class HistorialSQLite(BaseChatMessageHistory):
    """Memoria de chat de LangChain guardada en SQLite, una por `session_id`."""

    def __init__(self, session_id: str, db_path: str | None = None):
        self.session_id = session_id
        self.db_path = db_path
        asegurar_conversacion(session_id, db_path=db_path)

    @property
    def messages(self) -> list[BaseMessage]:
        with closing(_conectar(self.db_path)) as conn:
            filas = conn.execute(
                "SELECT mensaje FROM mensajes WHERE conversacion_id = ? ORDER BY id",
                (self.session_id,),
            ).fetchall()
        return messages_from_dict([json.loads(f["mensaje"]) for f in filas])

    def add_messages(self, messages: list[BaseMessage]) -> None:
        with closing(_conectar(self.db_path)) as conn, conn:
            conn.executemany(
                "INSERT INTO mensajes (conversacion_id, mensaje, creado) VALUES (?, ?, ?)",
                [
                    (self.session_id, json.dumps(message_to_dict(m), ensure_ascii=False), _ahora())
                    for m in messages
                ],
            )
            conn.execute(
                "UPDATE conversaciones SET actualizada = ? WHERE id = ?", (_ahora(), self.session_id)
            )

    def clear(self) -> None:
        with closing(_conectar(self.db_path)) as conn, conn:
            conn.execute("DELETE FROM mensajes WHERE conversacion_id = ?", (self.session_id,))
