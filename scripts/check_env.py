"""Phase 0: preflight. Which required hosts are reachable, and is a Groq key configured?

Informational by default (always exits 0). With ``--strict --phase N`` it exits 1 if a host
required by phase N is unreachable. The key itself is never printed.

    python scripts/check_env.py
    python scripts/check_env.py --strict --phase 1
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from config.settings import get_settings  # noqa: E402


@dataclass(frozen=True)
class Host:
    name: str
    url: str
    needed_by: str
    optional: bool = False


HOSTS: list[Host] = [
    Host("pypi.org", "https://pypi.org/simple/pip/", "Phase 0"),
    Host(
        "huggingface.co",
        "https://huggingface.co/api/models/sentence-transformers/all-MiniLM-L6-v2",
        "Phase 0 (model cache)",
    ),
    Host(
        "download.pytorch.org",
        "https://download.pytorch.org/whl/cpu/",
        "Phase 0 (CPU torch wheel)",
        optional=True,
    ),
    Host("groww.in", "https://groww.in/robots.txt", "Phase 1"),
    Host("api.groq.com", "https://api.groq.com/openai/v1/models", "Phase 5, 7"),
]

# Hosts that must be reachable before starting a given phase.
PHASE_REQUIRES: dict[int, list[str]] = {
    0: ["pypi.org", "huggingface.co"],
    1: ["groww.in"],
    5: ["api.groq.com"],
    7: ["api.groq.com"],
}


@dataclass(frozen=True)
class Probe:
    reachable: bool
    detail: str


def probe(host: Host, client: httpx.Client) -> Probe:
    """Any HTTP response means reachable (even 401/403/404). A transport error means blocked."""
    try:
        response = client.get(host.url)
    except httpx.HTTPError as exc:
        return Probe(False, f"{type(exc).__name__}: {str(exc)[:70]}")
    return Probe(True, f"HTTP {response.status_code}")


def run(client: httpx.Client, phase: int = 0, strict: bool = False) -> int:
    results = {host.name: probe(host, client) for host in HOSTS}

    print(f"{'host':<22}{'status':<13}{'needed by':<40}detail")
    for host in HOSTS:
        result = results[host.name]
        status = "reachable" if result.reachable else "BLOCKED"
        needed = host.needed_by + (" [optional]" if host.optional else "")
        print(f"{host.name:<22}{status:<13}{needed:<40}{result.detail}")

    settings = get_settings()
    print()
    print(f"GROQ_API_KEY: {'set' if settings.groq_api_key else 'not set'}")
    print(f"GROQ_MODEL:   {settings.groq_model}")

    if not strict:
        return 0
    missing = [name for name in PHASE_REQUIRES.get(phase, []) if not results[name].reachable]
    if missing:
        print(f"\nPhase {phase} needs unreachable host(s): {', '.join(missing)} (README section 7)")
        return 1
    print(f"\nAll hosts required by phase {phase} are reachable.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--strict", action="store_true", help="exit 1 if a required host is blocked"
    )
    parser.add_argument("--phase", type=int, default=0, help="phase whose hosts are required")
    args = parser.parse_args(argv)
    headers = {"User-Agent": "mf-faq-preflight/0.1"}
    with httpx.Client(timeout=10, follow_redirects=False, headers=headers) as client:
        return run(client, phase=args.phase, strict=args.strict)


if __name__ == "__main__":
    raise SystemExit(main())
