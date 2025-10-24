#!/usr/bin/env python3
"""
Utility script to retrieve poster URLs (and optionally download the images) for
the movie catalogue handled by the recommendation system.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tmdb_posters import (  # noqa: E402
    TMDBCredentials,
    TMDBPosterClient,
    load_local_poster_index,
    read_movie_catalog,
    write_manifest,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download TMDB poster assets for the catalogue.")
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("data/tmdb_5000_movies.csv"),
        help="Archivo de películas a procesar (pickle o CSV).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("artifacts/posters"),
        help="Directorio donde guardar los pósters descargados.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("artifacts/posters_manifest.json"),
        help="Ruta del manifiesto JSON con las URLs detectadas.",
    )
    parser.add_argument(
        "--image-size",
        default="w500",
        help="Tamaño de la imagen solicitado a TMDB (por ejemplo w342, w500, original).",
    )
    parser.add_argument(
        "--language",
        default="en-US",
        help="Código de idioma para la petición TMDB.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Procesar solo las primeras N películas (útil para pruebas).",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="No sobrescribir imágenes que ya existan en disco.",
    )
    parser.add_argument(
        "--urls-only",
        action="store_true",
        help="Solo generar el manifiesto de URLs sin descargar las imágenes.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Mostrar la simulación sin escribir archivos.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    credentials = TMDBCredentials.from_env()
    catalog: List[Tuple[int, str]] = []
    source = args.source
    catalog_iter = None
    try:
        catalog_iter = read_movie_catalog(source)
    except ImportError as exc:  # pragma: no cover
        if source.suffix != ".csv":
            fallback = Path("data/tmdb_5000_movies.csv")
            try:
                catalog_iter = read_movie_catalog(fallback)
                source = fallback
            except Exception as inner_exc:  # pragma: no cover
                print(
                    f"No se pudo leer el catálogo desde {args.source}: {exc}. "
                    f"Intento con {fallback} falló: {inner_exc}",
                    file=sys.stderr,
                )
                return 1
        else:
            print(f"No se pudo leer el catálogo desde {args.source}: {exc}", file=sys.stderr)
            return 1
    except Exception as exc:  # pragma: no cover
        print(f"No se pudo leer el catálogo desde {args.source}: {exc}", file=sys.stderr)
        return 1

    if catalog_iter is None:
        print("No se pudo construir el catálogo de películas.", file=sys.stderr)
        return 1

    if args.limit:
        catalog = [item for _, item in zip(range(args.limit), catalog_iter)]
    else:
        catalog = list(catalog_iter)

    if not catalog:
        print("No se encontraron películas para procesar.", file=sys.stderr)
        return 0

    fallback_index = load_local_poster_index(Path("data/tmdb_5000_movies.csv"))
    client = TMDBPosterClient(
        credentials,
        image_size=args.image_size,
        language=args.language,
        fallback_index=fallback_index,
    )

    # Stats
    total = len(catalog)
    downloaded = 0
    skipped = 0
    missing = 0
    failures = 0

    manifest_entries: List[Tuple[int, str, Optional[str]]] = []

    print(f"Procesando {total} películas desde {args.source}...")
    for index, (movie_id, title) in enumerate(catalog, start=1):
        poster_url = client.get_poster_url(movie_id)
        if poster_url:
            manifest_entries.append((movie_id, title, poster_url))
            if not args.urls_only and not args.dry_run:
                target = client.download_poster(
                    movie_id,
                    args.output_dir,
                    overwrite=not args.skip_existing,
                )
                if target:
                    if target.exists():
                        downloaded += 1
                    else:
                        failures += 1
                else:
                    failures += 1
            elif args.urls_only:
                skipped += 1
        else:
            manifest_entries.append((movie_id, title, None))
            missing += 1

        if index % 50 == 0 or index == total:
            print(
                f"[{index}/{total}] descargados={downloaded} sin_descarga={skipped} "
                f"faltantes={missing} errores={failures}",
                flush=True,
            )

    if not args.dry_run and manifest_entries:
        try:
            write_manifest(manifest_entries, args.manifest)
        except Exception as exc:  # pragma: no cover
            print(f"No se pudo escribir el manifiesto en {args.manifest}: {exc}", file=sys.stderr)
            return 1

    print("Proceso completado.")
    print(
        f"Pósters descargados: {downloaded}, sin descargar (solo URL): {skipped}, "
        f"sin póster: {missing}, errores: {failures}",
    )
    if args.dry_run:
        print("Nota: se ejecutó en modo dry-run, no se escribieron archivos.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
