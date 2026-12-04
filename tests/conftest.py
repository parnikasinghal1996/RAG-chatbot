"""Shared pytest configuration: tests needing the network are skipped unless asked for."""

from __future__ import annotations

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
