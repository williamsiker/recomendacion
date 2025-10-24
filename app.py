"""
Aplicación web de Streamlit para el recomendador de películas basado en TMDB.

Ejecuta `streamlit run app.py` después de generar `artifacts/movies.pkl` y
`artifacts/similarity.pkl` con el cuaderno `notebooks/model_creation.ipynb`.
"""

import os
import pickle
from pathlib import Path
from typing import List, Tuple

import pandas as pd
import streamlit as st
from tmdb_posters import TMDBPosterClient, load_local_poster_index

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"
DATA_DIR = Path(__file__).resolve().parent / "data"
MOVIES_PICKLE = ARTIFACTS_DIR / "movies.pkl"
SIMILARITY_PICKLE = ARTIFACTS_DIR / "similarity.pkl"
POSTER_INDEX = load_local_poster_index(DATA_DIR / "tmdb_5000_movies.csv")
POSTER_CLIENT = TMDBPosterClient.from_env(fallback_index=POSTER_INDEX)


@st.cache_data(show_spinner=False)
def load_artifacts() -> Tuple[pd.DataFrame, List[List[float]]]:
    """Carga desde disco los datos procesados de películas y la matriz de similitud."""
    if not MOVIES_PICKLE.exists() or not SIMILARITY_PICKLE.exists():
        raise FileNotFoundError(
            "Missing artifacts. Run the notebook in `notebooks/model_creation.ipynb` "
            "to generate movies.pkl and similarity.pkl."
        )

    with MOVIES_PICKLE.open("rb") as fp:
        movies_df = pickle.load(fp)

    with SIMILARITY_PICKLE.open("rb") as fp:
        similarity_matrix = pickle.load(fp)

    if not isinstance(movies_df, pd.DataFrame):
        raise TypeError("movies.pkl does not contain a pandas DataFrame.")

    num_movies = len(movies_df)
    if num_movies < 100:
        raise ValueError(
            f"El artefacto movies.pkl solo contiene {num_movies} películas. "
            "Regenera los artefactos ejecutando `python scripts/build_artifacts.py`."
        )

    if getattr(similarity_matrix, "shape", (0, 0))[0] != num_movies:
        raise ValueError(
            "La matriz de similitud no coincide con el número de películas. "
            "Regenera los artefactos ejecutando `python scripts/build_artifacts.py`."
        )

    return movies_df, similarity_matrix


def recommend_movie(
    title: str, movies_df: pd.DataFrame, similarity_matrix, top_n: int = 5
) -> List[Tuple[str, int]]:
    """Devuelve las `top_n` películas más parecidas al título indicado."""
    if movies_df.empty:
        raise ValueError("El catálogo de películas está vacío.")

    titles_lower = movies_df["title"].str.lower()
    title_lower = title.lower()

    matches = movies_df.index[titles_lower == title_lower]
    if len(matches) == 0:
        raise ValueError(f"La película '{title}' no se encuentra en el catálogo.")

    idx = matches[0]
    distances = list(enumerate(similarity_matrix[idx]))
    distances = sorted(distances, key=lambda x: x[1], reverse=True)

    recommendations: List[Tuple[str, int]] = []
    for movie_index, _ in distances[1 : top_n + 1]:
        movie_row = movies_df.iloc[movie_index]
        recommendations.append((movie_row["title"], int(movie_row["movie_id"])))

    return recommendations


def main() -> None:
    st.title("Sistema de Recomendación de Películas")
    st.caption("Recomendaciones basadas en contenido usando el conjunto TMDB 5000.")

    try:
        movies_df, similarity_matrix = load_artifacts()
    except (FileNotFoundError, TypeError, ValueError) as exc:
        st.error(str(exc))
        st.stop()

    movie_titles = movies_df["title"].tolist()

    selected_movie = st.selectbox("Elige una película que te guste:", movie_titles)

    if st.button("Mostrar recomendaciones"):
        try:
            recommendations = recommend_movie(
                selected_movie, movies_df, similarity_matrix
            )
        except ValueError as exc:
            st.error(str(exc))
            return

        cols = st.columns(len(recommendations))
        for col, (name, movie_id) in zip(cols, recommendations):
            with col:
                poster_url = POSTER_CLIENT.get_poster_url(movie_id)
                if poster_url:
                    col.image(poster_url, use_container_width=True)
                col.markdown(f"**{name}**")

        if not POSTER_CLIENT.credentials.available and not POSTER_CLIENT.allow_scraping:
            st.info(
                "Para mostrar pósters necesitas credenciales de TMDB. Define TMDB_API_KEY "
                "o TMDB_BEARER_TOKEN y vuelve a ejecutar la aplicación."
            )


if __name__ == "__main__":
    main()
