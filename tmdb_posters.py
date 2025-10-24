"""
Utilities to fetch and optionally download movie posters from TMDB.

This module centralises poster retrieval so the Streamlit app, FastAPI service,
and standalone scripts can share the same, battle-tested implementation.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Iterator, Optional, Sequence, Tuple

import requests


TMDB_API_URL = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE_URL = "https://image.tmdb.org/t/p"


class MissingCredentialsError(RuntimeError):
    """Raised when no TMDB credentials are available."""


@dataclass
class TMDBCredentials:
    api_key: Optional[str] = None
    bearer_token: Optional[str] = None

    @property
    def available(self) -> bool:
        return bool(self.api_key or self.bearer_token)

    @classmethod
    def from_env(cls) -> "TMDBCredentials":
        return cls(
            api_key=os.environ.get("TMDB_API_KEY"),
            bearer_token=os.environ.get("TMDB_BEARER_TOKEN"),
        )


class TMDBPosterClient:
    """
    Helper for retrieving TMDB poster URLs or downloading poster images.

    The client supports graceful handling of rate limits (HTTP 429), transient
    network failures, and basic in-memory caching to avoid repeated lookups.
    """

    def __init__(
        self,
        credentials: TMDBCredentials,
        *,
        image_size: str = "w500",
        language: str = "en-US",
        timeout: float = 8.0,
        max_retries: int = 4,
        backoff_factor: float = 0.75,
        session: Optional[requests.Session] = None,
        fallback_index: Optional[Dict[int, str]] = None,
        allow_scraping: bool = True,
    ) -> None:
        self.credentials = credentials
        self.image_size = image_size
        self.language = language
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self._session = session or requests.Session()
        self._cache: Dict[int, Optional[str]] = {}
        self._fallback_index = fallback_index or {}
        self.allow_scraping = allow_scraping

    @classmethod
    def from_env(
        cls,
        *,
        image_size: str = "w500",
        language: str = "en-US",
        timeout: float = 8.0,
        max_retries: int = 4,
        backoff_factor: float = 0.75,
        fallback_index: Optional[Dict[int, str]] = None,
        allow_scraping: bool = True,
    ) -> "TMDBPosterClient":
        credentials = TMDBCredentials.from_env()
        return cls(
            credentials,
            image_size=image_size,
            language=language,
            timeout=timeout,
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            fallback_index=fallback_index,
            allow_scraping=allow_scraping,
        )

    @property
    def session(self) -> requests.Session:
        return self._session

    def get_poster_url(self, movie_id: int) -> Optional[str]:
        """Return a TMDB image URL for ``movie_id`` or ``None`` if unavailable."""
        if movie_id in self._cache:
            return self._cache[movie_id]

        fallback_url = None
        poster_path = self._fallback_index.get(movie_id)
        if poster_path:
            fallback_url = self._build_image_url(poster_path)

        if not self.credentials.available:
            if fallback_url is not None:
                self._cache[movie_id] = fallback_url
                return fallback_url
            if self.allow_scraping:
                scraped_path = self._scrape_poster_path(movie_id)
                if scraped_path:
                    poster_url = self._build_image_url(scraped_path)
                    self._fallback_index[movie_id] = scraped_path
                    self._cache[movie_id] = poster_url
                    return poster_url
            self._cache[movie_id] = None
            return None

        endpoint = f"{TMDB_API_URL}/movie/{movie_id}"
        params = {"language": self.language}
        headers = {"Accept": "application/json"}
        if self.credentials.bearer_token:
            headers["Authorization"] = f"Bearer {self.credentials.bearer_token}"
        elif self.credentials.api_key:
            params["api_key"] = self.credentials.api_key

        attempt = 0
        last_error = None
        while attempt < self.max_retries:
            attempt += 1
            try:
                response = self.session.get(
                    endpoint, params=params, headers=headers, timeout=self.timeout
                )
                if response.status_code == 404:
                    poster_url = None
                    break
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after else self._compute_backoff(attempt)
                    time.sleep(delay)
                    continue
                response.raise_for_status()
                payload = response.json()
                poster_path = payload.get("poster_path")
                poster_url = (
                    f"{TMDB_IMAGE_BASE_URL}/{self.image_size}{poster_path}" if poster_path else None
                )
                break
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    poster_url = None
                    break
                time.sleep(self._compute_backoff(attempt))
        else:
            poster_url = None

        if poster_url is None:
            if fallback_url is None and self.allow_scraping:
                scraped_path = self._scrape_poster_path(movie_id)
                if scraped_path:
                    self._fallback_index[movie_id] = scraped_path
                    fallback_url = self._build_image_url(scraped_path)
            poster_url = fallback_url

        self._cache[movie_id] = poster_url
        return poster_url

    def download_poster(
        self,
        movie_id: int,
        destination_dir: Path,
        *,
        filename: Optional[str] = None,
        overwrite: bool = False,
    ) -> Optional[Path]:
        """
        Download the poster image for ``movie_id`` into ``destination_dir``.

        Returns the path to the downloaded file, or ``None`` when the poster is not
        available. Existing files are preserved unless ``overwrite`` is set to True.
        """
        poster_url = self.get_poster_url(movie_id)
        if not poster_url:
            return None

        destination_dir = Path(destination_dir)
        destination_dir.mkdir(parents=True, exist_ok=True)

        target_name = filename or f"{movie_id}{Path(poster_url).suffix or '.jpg'}"
        target_path = destination_dir / target_name

        if target_path.exists() and not overwrite:
            return target_path

        attempt = 0
        while attempt < self.max_retries:
            attempt += 1
            try:
                response = self.session.get(poster_url, timeout=self.timeout)
                response.raise_for_status()
                target_path.write_bytes(response.content)
                return target_path
            except requests.RequestException:
                if attempt >= self.max_retries:
                    break
                time.sleep(self._compute_backoff(attempt))
        return None

    def _compute_backoff(self, attempt: int) -> float:
        return self.backoff_factor * (2 ** max(attempt - 1, 0))

    def _build_image_url(self, poster_path: str) -> str:
        normalized = poster_path if poster_path.startswith("/") else f"/{poster_path}"
        return f"{TMDB_IMAGE_BASE_URL}/{self.image_size}{normalized}"

    def _scrape_poster_path(self, movie_id: int) -> Optional[str]:
        endpoint = f"https://www.themoviedb.org/movie/{movie_id}"
        params = {"language": self.language}
        headers = {
            "Accept": "text/html,application/xhtml+xml",
            "User-Agent": "Mozilla/5.0 (compatible; PosterBot/1.0)",
        }
        try:
            response = self.session.get(
                endpoint, params=params, headers=headers, timeout=self.timeout
            )
            if response.status_code >= 400:
                return None
            html = response.text
        except requests.RequestException:
            return None

        match = re.search(
            r'<meta property="og:image" content="https://media\.themoviedb\.org/t/p/[^/]+(?P<path>/[^"]+)"',
            html,
        )
        if match:
            return match.group("path")
        return None


def read_movie_catalog(source: Path) -> Iterator[Tuple[int, str]]:
    """
    Yield (movie_id, title) pairs from ``source``.

    ``source`` may point to a pickle file produced by the project notebooks (expects a
    pandas DataFrame with a ``movie_id`` column) or a CSV file containing TMDB movie
    metadata (expects an ``id`` or ``movie_id`` column plus ``title``).
    """
    source = Path(source)
    if not source.exists():
        raise FileNotFoundError(f"No se encontró el archivo {source}")

    if source.suffix == ".pkl":
        try:
            import pandas as pd  # type: ignore
        except ImportError as exc:  # pragma: no cover - depends on runtime env
            raise ImportError(
                "Se requiere pandas para leer archivos pickle con los datos de películas."
            ) from exc
        df = pd.read_pickle(source)
        if "movie_id" not in df.columns or "title" not in df.columns:
            raise ValueError(f"{source} debe contener columnas 'movie_id' y 'title'.")
        for row in df[["movie_id", "title"]].itertuples(index=False):
            yield int(row.movie_id), str(row.title)
        return

    if source.suffix == ".csv":
        import csv

        with source.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None:
                raise ValueError(f"{source} no contiene encabezados válidos.")
            id_field = "movie_id" if "movie_id" in reader.fieldnames else "id"
            if id_field not in reader.fieldnames or "title" not in reader.fieldnames:
                raise ValueError(f"{source} debe contener columnas '{id_field}' y 'title'.")
            for row in reader:
                try:
                    movie_id = int(row[id_field])
                except (TypeError, ValueError):
                    continue
                title = row.get("title") or ""
                if not title:
                    continue
                yield movie_id, title
        return

    raise ValueError(f"Formato de archivo no soportado: {source}")


def write_manifest(
    data: Sequence[Tuple[int, str, Optional[str]]],
    target: Path,
) -> None:
    """
    Persist a manifest with (movie_id, title, poster_url) triples as JSON.
    """
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)

    manifest = [
        {"movie_id": movie_id, "title": title, "poster_url": poster_url}
        for movie_id, title, poster_url in data
    ]

    target.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")


def load_local_poster_index(source: Path) -> Dict[int, str]:
    """
    Build a {movie_id: poster_path} mapping from a TMDB CSV file.
    """
    source = Path(source)
    if not source.exists() or source.suffix.lower() != ".csv":
        return {}

    import csv

    mapping: Dict[int, str] = {}
    with source.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None:
            return mapping

        id_field = "movie_id" if "movie_id" in reader.fieldnames else "id"
        poster_field = "poster_path"
        if id_field not in reader.fieldnames or poster_field not in reader.fieldnames:
            return mapping

        for row in reader:
            poster_path = (row.get(poster_field) or "").strip()
            if not poster_path:
                continue
            try:
                movie_id = int(row[id_field])
            except (TypeError, ValueError):
                continue
            mapping[movie_id] = poster_path
    return mapping


__all__ = [
    "MissingCredentialsError",
    "TMDBPosterClient",
    "TMDBCredentials",
    "read_movie_catalog",
    "write_manifest",
    "load_local_poster_index",
]
