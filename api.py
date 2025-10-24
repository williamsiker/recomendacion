"""
Servicio web (FastAPI) para exponer el modelo de recomendación de películas.

Instrucciones rápidas:
1. Asegúrate de haber generado los artefactos con `notebooks/model_creation.ipynb`.
2. Instala las dependencias (`fastapi`, `uvicorn`) dentro del entorno virtual.
3. Ejecuta `uvicorn api:app --reload`.
"""

import ast
import os
import pickle
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from tmdb_posters import TMDBPosterClient, load_local_poster_index

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"
DATA_DIR = Path(__file__).resolve().parent / "data"
MOVIES_PICKLE = ARTIFACTS_DIR / "movies.pkl"
SIMILARITY_PICKLE = ARTIFACTS_DIR / "similarity.pkl"
MOVIES_RAW_CSV = DATA_DIR / "tmdb_5000_movies.csv"
CREDITS_RAW_CSV = DATA_DIR / "tmdb_5000_credits.csv"


def load_artifacts() -> tuple[pd.DataFrame, List[List[float]]]:
    """Carga los artefactos de disco y devuelve (movies_df, similarity_matrix)."""
    if not MOVIES_PICKLE.exists() or not SIMILARITY_PICKLE.exists():
        raise FileNotFoundError(
            "No se encontraron los artefactos necesarios. Ejecuta el cuaderno "
            "`notebooks/model_creation.ipynb` para generarlos."
        )

    with MOVIES_PICKLE.open("rb") as fp:
        movies_df = pickle.load(fp)
    with SIMILARITY_PICKLE.open("rb") as fp:
        similarity = pickle.load(fp)

    if not isinstance(movies_df, pd.DataFrame):
        raise TypeError("movies.pkl no contiene un DataFrame de pandas válido.")

    num_movies = len(movies_df)
    if num_movies < 100:
        raise ValueError(
            f"El archivo movies.pkl solo contiene {num_movies} registros. "
            "Vuelve a generar los artefactos con `python scripts/build_artifacts.py`."
        )

    similarity_shape = getattr(similarity, "shape", (0, 0))
    if similarity_shape[0] != num_movies:
        raise ValueError(
            "La matriz de similitud no coincide con el número de películas. "
            "Vuelve a generar los artefactos con `python scripts/build_artifacts.py`."
        )

    return movies_df, similarity


def _safe_literal_eval(text, default=None):
    if pd.isna(text):
        return default if default is not None else []
    try:
        value = ast.literal_eval(text)
        if isinstance(value, list):
            return value
    except (ValueError, SyntaxError):
        pass
    return default if default is not None else []


def load_metadata() -> Dict[int, Dict[str, Any]]:
    """Carga metadatos enriquecidos (overview, géneros, reparto, etc.) desde los CSV originales."""
    if not MOVIES_RAW_CSV.exists():
        return {}

    movies_raw = pd.read_csv(MOVIES_RAW_CSV)

    if "movie_id" not in movies_raw.columns:
        if "id" in movies_raw.columns:
            movies_raw = movies_raw.rename(columns={"id": "movie_id"})
        else:
            raise KeyError("El dataset de películas no contiene las columnas 'movie_id' ni 'id'.")

    movies_raw["release_year"] = pd.to_datetime(
        movies_raw["release_date"], errors="coerce"
    ).dt.year
    movies_raw["genres_list"] = movies_raw["genres"].apply(
        lambda x: [item["name"] for item in _safe_literal_eval(x) if isinstance(item, dict)]
    )
    movies_raw["keywords_list"] = movies_raw["keywords"].apply(
        lambda x: [item["name"] for item in _safe_literal_eval(x) if isinstance(item, dict)]
    )

    metadata: Dict[int, Dict[str, Any]] = {}
    for row in movies_raw.itertuples(index=False):
        movie_id = int(row.movie_id)
        metadata[movie_id] = {
            "movie_id": movie_id,
            "title": row.title,
            "original_title": row.original_title,
            "overview": row.overview,
            "release_year": int(row.release_year) if pd.notna(row.release_year) else None,
            "runtime": int(row.runtime) if pd.notna(row.runtime) else None,
            "vote_average": float(row.vote_average) if pd.notna(row.vote_average) else None,
            "vote_count": int(row.vote_count) if pd.notna(row.vote_count) else None,
            "popularity": float(row.popularity) if pd.notna(row.popularity) else None,
            "budget": int(row.budget) if pd.notna(row.budget) else None,
            "homepage": row.homepage if isinstance(row.homepage, str) else None,
            "genres": row.genres_list,
            "keywords": row.keywords_list,
        }

    if CREDITS_RAW_CSV.exists():
        credits_raw = pd.read_csv(CREDITS_RAW_CSV)
        title_to_id = {meta["title"]: movie_id for movie_id, meta in metadata.items()}
        for row in credits_raw.itertuples(index=False):
            movie_id = title_to_id.get(row.title)
            if movie_id is None:
                continue
            cast_list = [
                member.get("name")
                for member in _safe_literal_eval(row.cast)
                if isinstance(member, dict) and "name" in member
            ][:5]
            director = None
            for member in _safe_literal_eval(row.crew):
                if isinstance(member, dict) and member.get("job") == "Director":
                    director = member.get("name")
                    break

            metadata[movie_id]["cast"] = cast_list
            metadata[movie_id]["director"] = director

    return metadata


def build_catalog(movies_df: pd.DataFrame, metadata: Dict[int, Dict[str, Any]]):
    """Construye una lista de películas con información básica para navegación."""
    catalog: List[Dict[str, Any]] = []
    for row in movies_df.sort_values("title").itertuples(index=False):
        movie_id = int(row.movie_id)
        meta = metadata.get(movie_id, {})
        search_parts = [row.title.lower()]
        search_parts.extend(word.lower() for word in meta.get("genres", []))
        search_parts.extend(word.lower() for word in meta.get("keywords", []))

        catalog.append(
            {
                "movie_id": movie_id,
                "title": row.title,
                "release_year": meta.get("release_year"),
                "genres": meta.get("genres", []),
                "vote_average": meta.get("vote_average"),
                "search_blob": " ".join(search_parts),
            }
        )
    return catalog


movies_df, similarity_matrix = load_artifacts()
MOVIE_METADATA = load_metadata()
CATALOG = build_catalog(movies_df, MOVIE_METADATA)
POSTER_INDEX = load_local_poster_index(DATA_DIR / "tmdb_5000_movies.csv")
POSTER_CLIENT = TMDBPosterClient.from_env(fallback_index=POSTER_INDEX)

app = FastAPI(
    title="API de Recomendaciones de Películas",
    description="Servicio ligero basado en el modelo de similitud de contenido.",
    version="1.0.0",
)

# Permitir CORS básico para pruebas desde frontends locales
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("API_CORS_ALLOW_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)


def serialize_movie(movie_row: pd.Series, score: float | None = None) -> Dict[str, Any]:
    """Convierte una fila del DataFrame en un diccionario listo para respuesta JSON."""
    movie_id = int(movie_row["movie_id"])
    meta = MOVIE_METADATA.get(movie_id, {})
    payload = {
        "title": movie_row["title"],
        "movie_id": movie_id,
        "score": float(score) if score is not None else None,
        "poster_url": POSTER_CLIENT.get_poster_url(movie_id),
        "release_year": meta.get("release_year"),
        "runtime": meta.get("runtime"),
        "vote_average": meta.get("vote_average"),
        "vote_count": meta.get("vote_count"),
        "genres": meta.get("genres", []),
        "keywords": meta.get("keywords", []),
        "overview": meta.get("overview"),
        "cast": meta.get("cast", []),
        "director": meta.get("director"),
        "popularity": meta.get("popularity"),
        "budget": meta.get("budget"),
    }
    return payload


def recomendar(titulo: str, top_n: int = 5):
    """Devuelve una lista de recomendaciones para el título indicado."""
    if movies_df.empty:
        raise ValueError("El catálogo de películas está vacío.")

    titles_lower = movies_df["title"].str.lower()
    title_lower = titulo.lower()
    matches = movies_df.index[titles_lower == title_lower]

    if len(matches) == 0:
        raise ValueError(f"La película '{titulo}' no se encuentra en el catálogo.")

    idx = matches[0]
    distances = list(enumerate(similarity_matrix[idx]))
    distances = sorted(distances, key=lambda x: x[1], reverse=True)

    recomendaciones = []
    for movie_index, score in distances[1 : top_n + 1]:
        movie_row = movies_df.iloc[movie_index]
        recomendaciones.append(serialize_movie(movie_row, score=float(score)))

    return recomendaciones, movies_df.iloc[idx]


@app.get("/healthz", tags=["Monitorización"])
def healthcheck():
    """Verificación simple de estado."""
    return {"status": "ok", "movies": len(movies_df)}


@app.get("/recommendations", tags=["Recomendaciones"])
def get_recommendations(
    title: str = Query(..., description="Título exacto de la película base"),
    top_n: int = Query(5, ge=1, le=20, description="Número de recomendaciones"),
):
    """Obtiene recomendaciones basadas en similitud de contenido."""
    try:
        data, base_row = recomendar(title, top_n=top_n)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    base_metadata = serialize_movie(base_row, score=None)
    return {"title": title, "count": len(data), "results": data, "base": base_metadata}


@app.get("/movies", tags=["Recomendaciones"])
def list_movies(
    query: str | None = Query(None, description="Filtro por coincidencia parcial del título"),
    limit: int = Query(50, ge=1, le=5000, description="Cantidad máxima de resultados"),
):
    """Devuelve una lista de títulos disponibles para alimentar interfaces cliente."""
    if query:
        query_lower = query.lower()
        matches = [entry for entry in CATALOG if query_lower in entry["search_blob"]]
    else:
        matches = CATALOG

    total = len(matches)
    matches = matches[:limit]

    titles = [
        {
            "movie_id": entry["movie_id"],
            "title": entry["title"],
            "release_year": entry.get("release_year"),
            "genres": entry.get("genres", []),
            "vote_average": entry.get("vote_average"),
        }
        for entry in matches
    ]

    return {"count": len(titles), "total": total, "results": titles}


@app.get("/movies/details", tags=["Recomendaciones"])
def get_movie_details(
    movie_id: int | None = Query(None, description="Identificador TMDB de la película"),
    title: str | None = Query(None, description="Título exacto de la película"),
):
    """Retorna metadatos enriquecidos para una película concreta."""
    if movie_id is None and not title:
        raise HTTPException(status_code=400, detail="Debes proporcionar movie_id o title.")

    resolved_id = movie_id
    if resolved_id is None and title:
        normalized = title.lower()
        for entry in CATALOG:
            if entry["title"].lower() == normalized:
                resolved_id = entry["movie_id"]
                break
        if resolved_id is None:
            raise HTTPException(status_code=404, detail=f"No se encontró '{title}'.")

    meta = MOVIE_METADATA.get(resolved_id)
    if not meta:
        raise HTTPException(status_code=404, detail=f"No hay metadatos para movie_id={resolved_id}.")

    data = dict(meta)
    data["poster_url"] = POSTER_CLIENT.get_poster_url(resolved_id)
    return data
