"""Phase 8: export the Chroma index to the files the serving path reads (``serving/index``).

    python scripts/export_serving.py            # write serving/index from the Chroma index
    python scripts/export_serving.py --check    # write nothing; exit 1 unless serving/index is
                                                # what the Chroma index gives

The Chroma index stays the one place the index is built and verified (``make embed``); the serving
path has no Chroma, so it reads these files instead (``common/vectorstore.py``). The export is
exact: the vectors, texts and metadata are the index's own, and the same index always gives the
same bytes. The index is refused unless it matches the embedding model and the chunk configuration
this code runs with, like any other use of it.

``--check`` compares what the files hold, not their bytes. The rows (ids, texts, metadata) and the
index's settings must be equal. The vectors must agree to float rounding (``VECTOR_TOLERANCE``):
another machine's math library can differ from this one in the last bit of a float32, and that is
not a stale index. The time the Chroma index was built is not compared either, since every
``make embed`` gives it a new one.
"""

from __future__ import annotations

import argparse
import io
import json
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
from common.vectorstore import CHUNKS, INFO, VECTORS, index_files, write_index  # noqa: E402
from config.aliases import load_aliases  # noqa: E402
from config.settings import get_settings  # noqa: E402
from ingest.chunk import config_hash  # noqa: E402

# Unit vectors: machines differ in the last bit of a float32 (about 1e-7), never by this much.
VECTOR_TOLERANCE = 1e-5
# Facts about the build, not about the content; a new `make embed` changes them.
VOLATILE_METADATA = ("built_at",)


def same_vectors(made: bytes, kept: bytes) -> bool:
    """Whether two ``vectors.npy`` hold the same rows to float rounding. Unreadable is not equal."""
    try:
        new = np.load(io.BytesIO(made), allow_pickle=False)
        old = np.load(io.BytesIO(kept), allow_pickle=False)
    except (ValueError, OSError, EOFError):
        return False
    return (
        new.shape == old.shape
        and new.dtype == old.dtype
        and bool(np.allclose(new, old, rtol=0.0, atol=VECTOR_TOLERANCE))
    )


def comparable_info(data: bytes) -> object:
    """``index.json`` without what is not the index: the hashes of the other two files (they are
    compared themselves, with tolerance) and the time the Chroma index was built. A file that is not
    JSON gives an object equal to nothing."""
    try:
        info = json.loads(data)
        info = {key: value for key, value in info.items() if key != "files"}
        info["metadata"] = {
            key: value
            for key, value in (info.get("metadata") or {}).items()
            if key not in VOLATILE_METADATA
        }
    except (ValueError, AttributeError):
        return object()
    return info


def stale_files(files: dict[str, bytes], out: Path) -> list[str]:
    """The names of the files in ``out`` that are not what ``files`` (a fresh export) holds."""
    stale = []
    for name, data in files.items():
        path = out / name
        if not path.is_file():
            stale.append(name)
            continue
        kept = path.read_bytes()
        if name == VECTORS:
            current = same_vectors(data, kept)
        elif name == INFO:
            current = comparable_info(data) == comparable_info(kept)
        else:  # CHUNKS: ids, texts and metadata, exactly
            assert name == CHUNKS, name
            current = kept == data
        if not current:
            stale.append(name)
    return stale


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
        stale = stale_files(files, out)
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
