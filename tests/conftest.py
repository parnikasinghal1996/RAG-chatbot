"""Shared pytest configuration: tests needing the network are skipped unless asked for."""

from __future__ import annotations

from pathlib import Path

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-network",
        action="store_true",
        default=False,
        help="also run tests marked 'network' (groww.in, Hugging Face, Groq)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-network"):
        return
    skip = pytest.mark.skip(reason="needs network; use --run-network (make test-network)")
    for item in items:
        if "network" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def tiny_retriever(tmp_path_factory):
    """A real retriever over the synthetic fixture chunks (real model, real temporary index)."""
    from common.chroma import get_client, get_collection
    from config.aliases import load_aliases
    from config.settings import Settings
    from ingest import embed
    from ingest.chunk import config_hash, read_chunks
    from rag.retrieve import Retriever

    path = tmp_path_factory.mktemp("pipeline-index") / "chroma"
    model = embed.load_model()
    chunks = read_chunks(Path(__file__).parent / "fixtures" / "chunks_golden.jsonl")
    embed.build_index(
        chunks, chunk_cfg_hash=config_hash(load_aliases()), chroma_path=path, model=model
    )
    settings = Settings(_env_file=None, chroma_path=path)
    return Retriever(model, get_collection(get_client(path), settings.collection), settings)
