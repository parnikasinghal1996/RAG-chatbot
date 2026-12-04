"""Phase 0: cache all-MiniLM-L6-v2 under models/ (one-time; needs huggingface.co).

After this, nothing in the project needs the network to load the embedding model.

    python scripts/fetch_model.py            # download if missing, then verify
    python scripts/fetch_model.py --force    # re-download
    python scripts/fetch_model.py --verify   # verify only, never download
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The model is only ~90 MB, so use the plain HTTPS download path. The Xet transfer protocol
# needs extra hosts (cas-server.xethub.hf.co and others) that restricted networks often block.
# Must be set before huggingface_hub is imported; the imports below happen inside functions.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

from config.settings import get_settings  # noqa: E402

EXPECTED_DIM = 384
EXPECTED_MAX_SEQ = 256


def is_cached(path: Path) -> bool:
    return (path / "modules.json").is_file() and (path / "config.json").is_file()


def verify(path: Path) -> None:
    """Load from the local folder and check dimension, sequence limit and tokenizer."""
    from sentence_transformers import SentenceTransformer
    from transformers import AutoTokenizer

    model = SentenceTransformer(str(path), device="cpu")
    dim = int(model.encode("expense ratio").shape[0])
    if dim != EXPECTED_DIM:
        raise SystemExit(f"unexpected embedding dimension {dim}, expected {EXPECTED_DIM}")
    if model.max_seq_length != EXPECTED_MAX_SEQ:
        raise SystemExit(
            f"unexpected max_seq_length {model.max_seq_length}, expected {EXPECTED_MAX_SEQ}"
        )
    # Tokenizer files are saved in the folder root, so this must work from the same path.
    AutoTokenizer.from_pretrained(str(path))
    print(f"verified {path}: dim={dim}, max_seq_length={model.max_seq_length}, tokenizer ok")


def download(model_name: str, path: Path) -> None:
    from sentence_transformers import SentenceTransformer

    print(f"downloading {model_name} ...")
    model = SentenceTransformer(model_name, device="cpu")
    path.parent.mkdir(parents=True, exist_ok=True)
    model.save(str(path))
    print(f"saved to {path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="re-download even if cached")
    parser.add_argument("--verify", action="store_true", help="verify only, never download")
    args = parser.parse_args(argv)

    settings = get_settings()
    dest = settings.embed_model_path

    if args.verify or (is_cached(dest) and not args.force):
        if not is_cached(dest):
            print(f"model not cached at {dest}; run without --verify to download", file=sys.stderr)
            return 2
        verify(dest)
        return 0

    try:
        download(settings.embed_model, dest)
    except Exception as exc:  # network, DNS, proxy refusal, disk
        cause = exc.__cause__ or exc.__context__
        detail = f"{type(exc).__name__}: {str(exc)[:160]}"
        if cause is not None:
            detail += f"\n  caused by {type(cause).__name__}: {str(cause)[:160]}"
        print(
            f"\ncould not download {settings.embed_model}: {detail}\n"
            "Hosts needed: huggingface.co and the CDN it redirects to (e.g. us.aws.cdn.hf.co).\n"
            "Allow them in the environment's network settings, or copy a cached model folder to\n"
            f"{dest} (implementation/README.md section 7).",
            file=sys.stderr,
        )
        return 2
    verify(dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
