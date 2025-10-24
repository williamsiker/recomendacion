#!/usr/bin/env python3
"""
Generates the serialized artifacts used by the recommendation system:
`movies.pkl`, `similarity.pkl`, and `vectorizer.pkl`.

This script mirrors the transformation steps defined in
`notebooks/model_creation.ipynb`, ensuring that the full TMDB 5000 dataset is
processed. Run it whenever the source CSV files change or when you need to
refresh the model artifacts for the web applications.
"""

from __future__ import annotations

import argparse
import ast
import pickle
import sys
from pathlib import Path
from typing import Iterable, List

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.metrics.pairwise import cosine_similarity

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = REPO_ROOT / "data"
DEFAULT_ARTIFACTS_DIR = REPO_ROOT / "artifacts"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build recommendation artifacts (movies.pkl, similarity.pkl, vectorizer.pkl)."
    )
    parser.add_argument(
        "--movies-csv",
        type=Path,
        default=DEFAULT_DATA_DIR / "tmdb_5000_movies.csv",
        help="Ruta al CSV con información de películas.",
    )
    parser.add_argument(
        "--credits-csv",
        type=Path,
        default=DEFAULT_DATA_DIR / "tmdb_5000_credits.csv",
        help="Ruta al CSV con información de créditos.",
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=DEFAULT_ARTIFACTS_DIR,
        help="Directorio donde se guardarán los artefactos.",
    )
    parser.add_argument(
        "--max-features",
        type=int,
        default=5000,
        help="Número máximo de términos para el CountVectorizer.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Procesar solo las primeras N películas (útil para pruebas rápidas).",
    )
    return parser.parse_args()


def safe_literal_eval(text, default=None):
    """Parse stringified lists found in TMDB CSV columns."""
    if pd.isna(text):
        return default if default is not None else []
    try:
        value = ast.literal_eval(text)
    except Exception:
        return default if default is not None else []
    if isinstance(value, list):
        return value
    return default if default is not None else []


def clean_name(name: str) -> str:
    if not isinstance(name, str):
        return ""
    return name.replace(" ", "").lower()


def parse_name_list(text: str, limit: int | None = None) -> List[str]:
    data = safe_literal_eval(text, default=[])
    names = [clean_name(item["name"]) for item in data if isinstance(item, dict) and "name" in item]
    if limit is not None:
        return names[:limit]
    return names


def extract_director(text: str) -> List[str]:
    data = safe_literal_eval(text, default=[])
    for member in data:
        if isinstance(member, dict) and member.get("job") == "Director":
            director = member.get("name")
            if isinstance(director, str):
                return [clean_name(director)]
    return []


def tokenize_overview(text: str) -> List[str]:
    if not isinstance(text, str):
        return []
    return text.lower().split()


def load_datasets(movies_csv: Path, credits_csv: Path, limit: int | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    if not movies_csv.exists():
        raise FileNotFoundError(f"No se encontró el archivo de películas: {movies_csv}")
    if not credits_csv.exists():
        raise FileNotFoundError(f"No se encontró el archivo de créditos: {credits_csv}")

    movies_df = pd.read_csv(movies_csv)
    credits_df = pd.read_csv(credits_csv)

    if limit is not None:
        movies_df = movies_df.head(limit).copy()
        if "movie_id" in movies_df.columns:
            keep_ids = movies_df["movie_id"]
        elif "id" in movies_df.columns:
            keep_ids = movies_df["id"]
        else:
            keep_ids = None
        if keep_ids is not None and "movie_id" in credits_df.columns:
            credits_df = credits_df[credits_df["movie_id"].isin(keep_ids)].copy()
        else:
            credits_df = credits_df[credits_df["title"].isin(movies_df["title"])].copy()

    return movies_df, credits_df


def build_processed_dataframe(
    movies_df: pd.DataFrame,
    credits_df: pd.DataFrame,
) -> pd.DataFrame:
    if "movie_id" not in movies_df.columns:
        if "id" in movies_df.columns:
            movies_df = movies_df.rename(columns={"id": "movie_id"})
        else:
            raise KeyError("No se encontró la columna 'movie_id' ni 'id' en el dataset de películas.")

    credits_subset = credits_df[["movie_id", "cast", "crew"]].copy()
    merged = movies_df.merge(credits_subset, on="movie_id", how="left")

    selected_columns = ["movie_id", "title", "overview", "genres", "keywords", "cast", "crew"]
    merged = merged[selected_columns].copy()

    merged["overview"] = merged["overview"].fillna("")
    merged["genres"] = merged["genres"].fillna("[]")
    merged["keywords"] = merged["keywords"].fillna("[]")
    merged["cast"] = merged["cast"].fillna("[]")
    merged["crew"] = merged["crew"].fillna("[]")

    merged["overview_tokens"] = merged["overview"].apply(tokenize_overview)
    merged["genre_tokens"] = merged["genres"].apply(parse_name_list)
    merged["keyword_tokens"] = merged["keywords"].apply(parse_name_list)
    merged["cast_tokens"] = merged["cast"].apply(lambda x: parse_name_list(x, limit=3))
    merged["director_tokens"] = merged["crew"].apply(extract_director)

    merged["tags"] = (
        merged["overview_tokens"]
        + merged["genre_tokens"]
        + merged["keyword_tokens"]
        + merged["cast_tokens"]
        + merged["director_tokens"]
    )

    processed_df = merged[["movie_id", "title", "tags"]].copy()
    processed_df = processed_df.dropna(subset=["movie_id", "title"])
    processed_df["movie_id"] = processed_df["movie_id"].astype(int)
    processed_df["title"] = processed_df["title"].astype(str)
    processed_df["tags"] = processed_df["tags"].apply(lambda tokens: " ".join(tokens))

    duplicates = processed_df["movie_id"].duplicated().sum()
    if duplicates:
        processed_df = processed_df.drop_duplicates(subset="movie_id")

    if processed_df.empty:
        raise ValueError("El DataFrame procesado está vacío después de la transformación.")

    return processed_df


def compute_similarity(
    processed_df: pd.DataFrame,
    max_features: int,
) -> tuple[CountVectorizer, np.ndarray]:
    vectorizer = CountVectorizer(max_features=max_features, stop_words="english")
    vectors = vectorizer.fit_transform(processed_df["tags"])

    similarity_matrix = cosine_similarity(vectors)
    similarity_matrix = similarity_matrix.astype(np.float32, copy=False)
    return vectorizer, similarity_matrix


def persist_artifacts(
    processed_df: pd.DataFrame,
    vectorizer: CountVectorizer,
    similarity_matrix: np.ndarray,
    artifacts_dir: Path,
) -> Iterable[Path]:
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    movies_path = artifacts_dir / "movies.pkl"
    similarity_path = artifacts_dir / "similarity.pkl"
    vectorizer_path = artifacts_dir / "vectorizer.pkl"

    with movies_path.open("wb") as fp:
        pickle.dump(processed_df, fp)
    with similarity_path.open("wb") as fp:
        pickle.dump(similarity_matrix, fp)
    with vectorizer_path.open("wb") as fp:
        pickle.dump(vectorizer, fp)

    return movies_path, similarity_path, vectorizer_path


def main() -> int:
    args = parse_args()

    try:
        movies_df, credits_df = load_datasets(args.movies_csv, args.credits_csv, args.limit)
    except Exception as exc:
        print(f"Error al cargar los CSV: {exc}", file=sys.stderr)
        return 1

    if len(movies_df) < 10:
        print(
            f"Advertencia: el dataset de películas contiene solo {len(movies_df)} filas. "
            "Revisa los archivos de origen.",
            file=sys.stderr,
        )

    try:
        processed_df = build_processed_dataframe(movies_df, credits_df)
    except Exception as exc:
        print(f"Error durante la preparación del dataset: {exc}", file=sys.stderr)
        return 1

    print(f"Películas procesadas: {len(processed_df)}")

    try:
        vectorizer, similarity_matrix = compute_similarity(processed_df, args.max_features)
    except Exception as exc:
        print(f"Error al vectorizar o calcular similitud: {exc}", file=sys.stderr)
        return 1

    print(
        f"Vectorizador con {len(vectorizer.get_feature_names_out())} términos. "
        f"Matriz de similitud: {similarity_matrix.shape}"
    )

    try:
        saved_paths = persist_artifacts(processed_df, vectorizer, similarity_matrix, args.artifacts_dir)
    except Exception as exc:
        print(f"Error al guardar los artefactos: {exc}", file=sys.stderr)
        return 1

    print("Artefactos guardados en:")
    for path in saved_paths:
        print(f" - {path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
