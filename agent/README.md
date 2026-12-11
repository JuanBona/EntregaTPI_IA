# agent/

El "agente mediador": carga los 5 perfiles, arma un criterio de búsqueda combinado,
llama a `rag.retriever`, rankea los candidatos según afinidad grupal y le pide la
recomendación final al LLM con el tono de `/prompts`.

## Setup

Necesita `GOOGLE_API_KEY` en el `.env` (gratis en https://aistudio.google.com/apikey),
y que `/rag` ya haya corrido
`python -m rag.vectorstore` al menos una vez (o sea, que exista `data/chroma/`).

## Correr

```bash
python -m agent.mediador
```

Esto carga automáticamente todos los `perfiles/*.json` que haya en el repo.

## Archivos

- `perfil.py`: `Perfil` (dataclass) + `cargar_perfil()` / `cargar_todos_los_perfiles()`.
  También `validar_generos_contra_dataset()`, que avisa géneros de perfiles que no
  existen en el dataset. Ver `perfiles/README.md` para el esquema del JSON.
- `ranking.py`: `filtrar_excluidos()` descarta los candidatos con un género o título que
  alguien no banca o que se pidió evitar en una repregunta. `rankear_candidatos()` ordena
  el resto según cuántos perfiles los bancan (géneros favoritos), el rating y el score
  semántico que trae el retriever; si la repregunta pidió géneros, esos van primero. Ver
  los pesos y el diccionario de sinónimos de género al inicio del archivo.
- `repregunta.py`: `interpretar_repregunta()` le pide a Gemini que traduzca la repregunta
  a restricciones (géneros a excluir o preferir, títulos a descartar, texto para la
  búsqueda), y `acumular()` las suma a las que ya tenía la conversación.
- `historial.py`: guarda en SQLite (`data/historial.db`) los mensajes, las restricciones y
  el último resultado de cada conversación, para cerrar la app y retomarla.
- `mediador.py`: `recomendar_grupal(perfiles=None)`, la función principal, ahora una
  chain LCEL con memoria (`RunnableWithMessageHistory`) en vez de un `llm.invoke()`
  suelto. Internamente:
  1. Si es una repregunta, la interpreta y la suma a las restricciones guardadas.
  2. `construir_criterio_busqueda()` combina géneros/títulos de los 5 perfiles en una
     query por tipo (sin "no_banca" ni `notas_libres`, ver el docstring del porqué), más
     lo positivo de la repregunta.
  3. Llama a `rag.retriever(criterio, k=40, tipo=...)` para películas y para libros.
  4. Filtra los vetados, rankea con `ranking.rankear_candidatos()` y se queda con el top 3.
  5. Le pasa perfiles + top 3 a la chain (Gemini + system prompt de `/prompts`), guarda el
     resultado en SQLite y devuelve la recomendación final en texto.

## Contrato con /notebook

`recomendar_grupal(perfiles=None, mensaje=..., session_id=None) -> dict` con
`recomendacion`, `recomendacion_peliculas`, `recomendacion_libros`,
`candidatos_rankeados_peliculas`, `candidatos_rankeados_libros`, `excluidos_peliculas`,
`excluidos_libros`, `criterio_busqueda_peliculas`, `criterio_busqueda_libros`,
`restricciones`, `session_id` y `resultado_anterior`.
