from langchain_core.messages import AIMessage, HumanMessage

from agent import historial as db


def test_mensajes_sobreviven_a_reabrir(tmp_path):
    path = str(tmp_path / "h.db")
    db.HistorialSQLite("conv1", db_path=path).add_messages(
        [HumanMessage("hola"), AIMessage("che, mirá esta")]
    )

    # "Reabrir la app": instancia nueva, misma base.
    mensajes = db.HistorialSQLite("conv1", db_path=path).messages

    assert [m.content for m in mensajes] == ["hola", "che, mirá esta"]
    assert isinstance(mensajes[0], HumanMessage)


def test_conversaciones_separadas_y_listadas(tmp_path):
    path = str(tmp_path / "h.db")
    db.HistorialSQLite("a", db_path=path).add_messages([HumanMessage("1")])
    db.HistorialSQLite("b", db_path=path).add_messages([HumanMessage("2"), AIMessage("3")])

    ids = {c["id"]: c["cantidad_mensajes"] for c in db.listar_conversaciones(path)}

    assert ids == {"a": 1, "b": 2}
    assert db.HistorialSQLite("c", db_path=path).messages == []


def test_estado_se_guarda_y_recupera(tmp_path):
    path = str(tmp_path / "h.db")
    db.guardar_estado("x", {"generos_excluir": ["Terror"]}, {"recomendacion": "Alien"}, db_path=path)

    estado = db.cargar_estado("x", db_path=path)

    assert estado["restricciones"] == {"generos_excluir": ["Terror"]}
    assert estado["ultimo_resultado"] == {"recomendacion": "Alien"}


def test_borrar_conversacion_borra_mensajes(tmp_path):
    path = str(tmp_path / "h.db")
    db.HistorialSQLite("x", db_path=path).add_messages([HumanMessage("1")])
    db.borrar_conversacion("x", db_path=path)

    assert db.listar_conversaciones(path) == []
