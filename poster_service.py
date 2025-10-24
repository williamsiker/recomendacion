"""
FastAPI service to fetch and optionally download movie posters from TMDB.

Run with::

    uvicorn poster_service:app --reload

Puedes definir ``TMDB_API_KEY`` o ``TMDB_BEARER_TOKEN`` para usar la API oficial; si no lo haces,
el servicio recurrirá a un fallback público (scraping ligero) para obtener los pósters.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from tmdb_posters import (
    TMDBPosterClient,
    load_local_poster_index,
    read_movie_catalog,
    write_manifest,
)

BASE_DIR = Path(__file__).resolve().parent
ARTIFACTS_DIR = BASE_DIR / "artifacts"
DATA_DIR = BASE_DIR / "data"
POSTERS_DIR = ARTIFACTS_DIR / "posters"
MANIFEST_PATH = ARTIFACTS_DIR / "posters_manifest.json"
PRIMARY_SOURCE = ARTIFACTS_DIR / "movies.pkl"
FALLBACK_SOURCE = DATA_DIR / "tmdb_5000_movies.csv"


def load_catalog() -> List[Dict[str, Any]]:
    """Build a lightweight catalogue of movies (id + title + optional metadata)."""
    sources: Iterable[Path] = (
        source
        for source in (PRIMARY_SOURCE, FALLBACK_SOURCE)
        if source.exists()
    )

    for source in sources:
        try:
            entries = [
                {"movie_id": movie_id, "title": title}
                for movie_id, title in read_movie_catalog(source)
            ]
        except Exception:
            continue

        if not entries:
            continue

        if source.suffix == ".csv":
            _enrich_with_release_year(entries, source)
        else:
            csv_source = FALLBACK_SOURCE
            if csv_source.exists():
                _enrich_with_release_year(entries, csv_source)

        return entries

    return []


def _enrich_with_release_year(catalog: List[Dict[str, Any]], csv_path: Path) -> None:
    """Add release_year metadata when available in the raw TMDB CSV."""
    try:
        import csv
    except ImportError:
        return

    index = {item["movie_id"]: item for item in catalog}

    try:
        with csv_path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            id_field = "movie_id" if "movie_id" in reader.fieldnames else "id"
            for row in reader:
                try:
                    movie_id = int(row[id_field])
                except (TypeError, ValueError, KeyError):
                    continue
                entry = index.get(movie_id)
                if not entry:
                    continue
                release_date = row.get("release_date", "")
                release_year = _extract_year(release_date)
                if release_year:
                    entry["release_year"] = release_year
    except Exception:
        return


def _extract_year(date_str: str) -> Optional[int]:
    parts = (date_str or "").split("-")
    if not parts or len(parts[0]) != 4 or not parts[0].isdigit():
        return None
    return int(parts[0])


CATALOG = load_catalog()
CATALOG_BY_ID = {item["movie_id"]: item for item in CATALOG}
POSTER_INDEX = load_local_poster_index(FALLBACK_SOURCE)
POSTER_CLIENT = TMDBPosterClient.from_env(fallback_index=POSTER_INDEX)

app = FastAPI(
    title="Poster Retrieval API",
    description="Servicio auxiliar para obtener y descargar pósters de TMDB.",
    version="1.0.0",
)


class PosterResult(BaseModel):
    movie_id: int
    title: str
    release_year: Optional[int] = None
    poster_url: Optional[str] = None
    status: str = Field(description="ok, not_available o download_failed")
    downloaded: bool = False
    file_path: Optional[str] = None


class PosterBatchRequest(BaseModel):
    movie_ids: Optional[List[int]] = Field(
        default=None,
        description="Lista de IDs TMDB a procesar. Si se omite, se usa el catálogo completo.",
    )
    limit: Optional[int] = Field(
        default=None,
        ge=1,
        description="Procesar solo las primeras N películas (aplica cuando no se dan IDs).",
    )
    download: bool = Field(default=False, description="Descargar las imágenes además de obtener la URL.")
    overwrite: bool = Field(
        default=False,
        description="Reemplazar archivos existentes al descargar.",
    )
    write_manifest: bool = Field(
        default=False,
        description="Persistir un manifiesto JSON con los resultados en artifacts/posters_manifest.json.",
    )


@app.get("/healthz")
def healthcheck() -> Dict[str, Any]:
    return {
        "status": "ok",
        "catalog_size": len(CATALOG),
        "credentials_available": POSTER_CLIENT.credentials.available,
        "posters_dir": str(POSTERS_DIR),
        "scraping_enabled": POSTER_CLIENT.allow_scraping,
    }


@app.get("/catalog")
def get_catalog(
    query: Optional[str] = Query(
        default=None, description="Filtro por coincidencia en el título (insensible a mayúsculas)."
    ),
    limit: int = Query(default=50, ge=1, le=5000, description="Cantidad máxima de resultados."),
) -> Dict[str, Any]:
    if not CATALOG:
        raise HTTPException(status_code=404, detail="No hay catálogo de películas disponible.")

    matches = CATALOG
    if query:
        normalized = query.strip().lower()
        matches = [
            entry
            for entry in CATALOG
            if normalized in entry["title"].lower()
        ]

    total = len(matches)
    matches = matches[:limit]
    return {"count": len(matches), "total": total, "results": matches}


@app.get("/posters/{movie_id}", response_model=PosterResult)
def get_poster(
    movie_id: int,
    download: bool = Query(default=False, description="Descargar el póster además de devolver la URL."),
    overwrite: bool = Query(default=False, description="Reemplazar archivos existentes al descargar."),
) -> PosterResult:
    result = _collect_poster(movie_id, download=download, overwrite=overwrite)
    if result.poster_url is None and result.status == "not_available":
        raise HTTPException(
            status_code=503,
            detail="No se pudo obtener el póster. Verifica las credenciales de TMDB o el movie_id.",
        )
    if result.status == "download_failed":
        raise HTTPException(
            status_code=502,
            detail="Fallo al descargar el póster desde TMDB.",
        )
    return result


@app.post("/posters/batch")
def batch_posters(payload: PosterBatchRequest) -> Dict[str, Any]:
    ids = _resolve_movie_ids(payload)
    if not ids:
        raise HTTPException(status_code=404, detail="No hay películas para procesar.")

    results: List[PosterResult] = []
    for movie_id in ids:
        result = _collect_poster(movie_id, download=payload.download, overwrite=payload.overwrite)
        results.append(result)

    if payload.write_manifest:
        manifest_data = [
            (item.movie_id, item.title, item.poster_url)
            for item in results
        ]
        write_manifest(manifest_data, MANIFEST_PATH)

    summary = {
        "total": len(results),
        "ok": sum(1 for item in results if item.status == "ok"),
        "not_available": sum(1 for item in results if item.status == "not_available"),
        "download_failed": sum(1 for item in results if item.status == "download_failed"),
    }

    return {"summary": summary, "results": results}


@app.get("/posters/manifest")
def get_manifest() -> Dict[str, Any]:
    if not MANIFEST_PATH.exists():
        raise HTTPException(status_code=404, detail="No existe manifiesto. Ejecuta /posters/batch con write_manifest.")
    try:
        import json
    except ImportError as exc:  # pragma: no cover
        raise HTTPException(status_code=500, detail="json module not available.") from exc

    content = MANIFEST_PATH.read_text(encoding="utf-8")
    data = json.loads(content)
    return {"count": len(data), "results": data}


def _resolve_movie_ids(payload: PosterBatchRequest) -> List[int]:
    if payload.movie_ids:
        unknown = [movie_id for movie_id in payload.movie_ids if movie_id not in CATALOG_BY_ID]
        if unknown:
            raise HTTPException(
                status_code=404,
                detail=f"IDs desconocidos: {', '.join(map(str, unknown))}",
            )
        return payload.movie_ids

    limit = payload.limit if payload.limit is not None else len(CATALOG)
    limit = max(0, min(limit, len(CATALOG)))
    return [entry["movie_id"] for entry in CATALOG[:limit]]


def _collect_poster(movie_id: int, *, download: bool, overwrite: bool) -> PosterResult:
    movie = CATALOG_BY_ID.get(movie_id)
    if not movie:
        raise HTTPException(status_code=404, detail=f"No se encontró movie_id={movie_id}.")

    if not POSTER_CLIENT.credentials.available:
        return PosterResult(
            movie_id=movie_id,
            title=movie["title"],
            release_year=movie.get("release_year"),
            poster_url=None,
            status="not_available",
        )

    poster_url = POSTER_CLIENT.get_poster_url(movie_id)
    if not poster_url:
        return PosterResult(
            movie_id=movie_id,
            title=movie["title"],
            release_year=movie.get("release_year"),
            poster_url=None,
            status="not_available",
        )

    file_path: Optional[str] = None
    downloaded = False
    status = "ok"

    if download:
        previous: Set[Path] = {path.resolve() for path in POSTERS_DIR.glob(f"{movie_id}.*")}
        target = POSTER_CLIENT.download_poster(
            movie_id,
            POSTERS_DIR,
            overwrite=overwrite,
        )
        if target:
            file_path = str(target)
            downloaded = target.resolve() not in previous or overwrite
        else:
            status = "download_failed"

    return PosterResult(
        movie_id=movie_id,
        title=movie["title"],
        release_year=movie.get("release_year"),
        poster_url=poster_url,
        status=status,
        downloaded=downloaded,
        file_path=file_path,
    )


__all__ = ["app"]
