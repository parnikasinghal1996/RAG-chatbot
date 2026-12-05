"""Phase 8: fetch the serving model (ONNX export and tokenizer) into serving/model.

    python scripts/fetch_serving_assets.py            # download what is missing or wrong
    python scripts/fetch_serving_assets.py --check    # verify what is there; no network

The files, their sizes, their SHA-256 hashes and the revision of the Hugging Face repository they
come from are pinned in ``serving/assets.json``, so a build gets exactly the bytes that were
tested, or stops. Only the standard library is used: this is the Vercel build command, which runs
before any dependency is relied on. ``SERVING_ASSETS_BASE_URL`` replaces ``https://huggingface.co``
(a mirror, or a test server).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ASSETS = ROOT / "serving" / "assets.json"
DEFAULT_DEST = ROOT / "serving" / "model"
DEFAULT_BASE_URL = "https://huggingface.co"
ATTEMPTS = 3
TIMEOUT_S = 60
BLOCK = 1 << 20


def load_assets(path: Path) -> dict[str, Any]:
    assets = json.loads(path.read_text(encoding="utf-8"))
    for spec in assets["files"]:
        for name in ("remote", "local"):
            parts = Path(spec[name]).parts
            if Path(spec[name]).is_absolute() or ".." in parts:
                raise ValueError(f"{path.name}: {spec[name]!r} must be a relative path inside")
    return assets


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(BLOCK):
            digest.update(block)
    return digest.hexdigest()


def is_good(path: Path, spec: dict[str, Any]) -> bool:
    """Whether ``path`` is exactly the file the assets list pins."""
    return (
        path.is_file() and path.stat().st_size == spec["size"] and sha256_of(path) == spec["sha256"]
    )


def url_for(assets: dict[str, Any], spec: dict[str, Any]) -> str:
    base = os.environ.get("SERVING_ASSETS_BASE_URL") or DEFAULT_BASE_URL
    return f"{base.rstrip('/')}/{assets['repo']}/resolve/{assets['revision']}/{spec['remote']}"


def download(url: str, target: Path, spec: dict[str, Any]) -> None:
    """Fetch ``url`` to ``target``, kept only if it is the pinned size and hash."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    failure: Exception | None = None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "hdfc-mf-faq-build/1 (fetch_serving_assets)"}
            )
            digest, size = hashlib.sha256(), 0
            with (
                urllib.request.urlopen(request, timeout=TIMEOUT_S) as response,
                part.open("wb") as out,
            ):
                while block := response.read(BLOCK):
                    out.write(block)
                    digest.update(block)
                    size += len(block)
            if size != spec["size"] or digest.hexdigest() != spec["sha256"]:
                raise ValueError(
                    f"got {size} bytes with sha256 {digest.hexdigest()[:16]}..., "
                    f"expected {spec['size']} bytes with sha256 {spec['sha256'][:16]}..."
                )
            os.replace(part, target)
            return
        except (urllib.error.URLError, OSError, ValueError) as exc:
            failure = exc
            part.unlink(missing_ok=True)
            if attempt < ATTEMPTS:
                time.sleep(2**attempt)
    raise RuntimeError(f"{spec['remote']}: could not fetch {url}: {failure}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only verify the files; no network")
    parser.add_argument("--assets", type=Path, default=DEFAULT_ASSETS, help="the pinned list")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="where the files go")
    args = parser.parse_args(argv)

    try:
        assets = load_assets(args.assets)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: cannot read {args.assets}: {exc}", file=sys.stderr)
        return 1
    failed = 0
    for spec in assets["files"]:
        target = args.dest / spec["local"]
        if is_good(target, spec):
            print(f"ok       {target} ({spec['size']:,} bytes, sha256 checked)")
            continue
        if args.check:
            print(f"MISSING  {target}: absent or not the pinned file", file=sys.stderr)
            failed += 1
            continue
        try:
            download(url_for(assets, spec), target, spec)
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            failed += 1
            continue
        print(f"fetched  {target} ({spec['size']:,} bytes, sha256 checked)")
    if failed:
        hint = (
            "" if args.check else " Check the network, or set SERVING_ASSETS_BASE_URL to a mirror."
        )
        print(f"{failed} file(s) not available.{hint}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
