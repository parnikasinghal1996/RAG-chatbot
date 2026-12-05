"""Phase 0: typed, env-driven settings (ARCHITECTURE section 7).

This is the only module that reads the environment. Everything else calls ``get_settings()``.
Relative paths are resolved against the project root so the app behaves the same from any
working directory.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # "GROQ_API_KEY=" in .env.example must mean "not set", not an empty secret.
        env_ignore_empty=True,
    )

    # --- LLM (Groq) ---
    groq_api_key: SecretStr | None = None
    groq_model: str = "qwen/qwen3.8-27b"
    llm_extra_params: dict[str, Any] = Field(default_factory=dict)
    llm_timeout_s: float = Field(default=15, gt=0)
    allow_no_llm: bool = False
    llm_router: bool = False  # optional LLM intent classifier; not implemented in v0.1

    # --- Embeddings and vector store ---
    embed_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embed_model_path: Path = PROJECT_ROOT / "models" / "all-MiniLM-L6-v2"
    chroma_path: Path = PROJECT_ROOT / "data" / "chroma"
    # ChromaDB wants 3-512 characters from [a-zA-Z0-9._-], starting and ending alphanumeric. The
    # builder adds a 9-character staging suffix, so the name itself is limited to 500.
    collection: str = Field(
        default="hdfc_mf_faq", pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,498}[a-zA-Z0-9]$"
    )
    # Phase 8: where the retriever finds its vectors and its embedding model. "chroma" is the index
    # that is built and verified (needs torch and Chroma); "files" is the export of it that the
    # serving path reads with onnxruntime and numpy alone (serving/index, serving/model).
    vector_backend: Literal["chroma", "files"] = "chroma"
    serving_dir: Path = PROJECT_ROOT / "serving"

    # --- Retrieval ---
    top_k: int = Field(default=4, ge=1)
    # Tuned in Phase 4 on eval/retrieval_golden.jsonl: answerable questions score 0.41 and up,
    # unrelated ones 0.31 and below; this is the middle of that gap (docs/PROGRESS.md).
    min_sim: float = Field(default=0.36, ge=0, le=1)

    # --- API ---
    max_query_chars: int = Field(default=300, ge=1)
    rate_limit_per_min: int = Field(default=20, ge=1)
    # The request header that holds the visitor's address, for hosts whose own proxy sets it and
    # cannot be bypassed (Vercel: x-vercel-forwarded-for). Unset, no header is believed: a client
    # could write anything in one, so the rate limit would be its own to set.
    client_ip_header: str | None = None

    # --- Diagnostics ---
    debug: bool = False
    log_queries: bool = False

    @field_validator("embed_model_path", "chroma_path", "serving_dir")
    @classmethod
    def _anchor_to_project_root(cls, value: Path) -> Path:
        return value if value.is_absolute() else PROJECT_ROOT / value

    # Derived data locations shared by the offline phases.
    @property
    def data_dir(self) -> Path:
        return PROJECT_ROOT / "data"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def processed_dir(self) -> Path:
        return self.data_dir / "processed"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def chunks_path(self) -> Path:
        return self.data_dir / "chunks.jsonl"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
