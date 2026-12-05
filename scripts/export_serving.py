"""Phase 8: export the Chroma index to the files the serving path reads (``serving/index``).

    python scripts/export_serving.py            # write serving/index from the Chroma index
    python scripts/export_serving.py --check    # write nothing; exit 1 unless serving/index is
                                                # exactly what the Chroma index gives

The Chroma index stays the one place the index is built and verified (``make embed``); the serving
path has no Chroma, so it reads these files instead (``common/vectorstore.py``). The export is
exact: the vectors, texts and metadata are the index's own, and the same index always gives the
same bytes. The index is refused unless it matches the embedding model and the chunk configuration
this code runs with, like any other use of it.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.chroma import (  # noqa: E402
    assert_config_match,
    assert_model_match,
    get_client,
    get_collection,
)
from common.errors import AppError  # noqa: E402
from common.vectorstore import index_files, write_index  # noqa: E402
from config.aliases import load_aliases  # noqa: E402
from config.settings import get_settings  # noqa: E402
from ingest.chunk import config_hash  # noqa: E402


def build_files() -> dict[str, bytes]:
    """The files of the serving index, from the Chroma index named in the settings."""
    settings = get_settings()
    collection = get_collection(get_client(settings.chroma_path), settings.collection)
    assert_model_match(collection, settings)
    assert_config_match(collection, config_hash(load_aliases()))
    stored = collection.get(include=["embeddings", "documents", "metadatas"])
    return index_files(
        collection.name,
        stored["ids"],
        stored["documents"],
        stored["metadatas"],
        np.asarray(stored["embeddings"], dtype=np.float32),
        dict(collection.metadata or {}),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only check that it is current")
    parser.add_argument("--out", type=Path, default=None, help="where (default serving/index)")
    args = parser.parse_args(argv)
    out = args.out or get_settings().serving_dir / "index"

    try:
        files = build_files()
    except AppError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.check:
        stale = [
            name
            for name, data in files.items()
            if not (out / name).is_file() or (out / name).read_bytes() != data
        ]
        if stale:
            print(
                f"{out} is not what the Chroma index gives ({', '.join(stale)}): run `make export`",
                file=sys.stderr,
            )
            return 1
        print(f"{out} is current ({len(files)} files)")
        return 0
    write_index(out, files)
    print(f"wrote {out} ({', '.join(f'{n} {len(d):,} bytes' for n, d in files.items())})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
