"""Application settings loaded from environment variables or .env."""
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"


class Settings(BaseSettings):
    app_name: str = "Indian Judicial Crime Analytics API"
    app_version: str = "1.0.0"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,"
        "http://localhost:5174,http://127.0.0.1:5174,http://localhost:3000"
    )

    database_url: str = f"sqlite:///{(DATA_DIR / 'legal_cases.db').as_posix()}"
    auto_seed_sample: bool = True

    # Public upload limits & threshold-triggered ML re-clustering
    recluster_threshold: int = 50
    max_batch_upload_files: int = 20
    max_pdf_size_mb: int = 10
    admin_api_key: str = ""

    ollama_enabled: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2"
    ollama_timeout_seconds: float = 12.0

    places_path: Path = DATA_DIR / "india_places.json"
    geojson_path: Path = DATA_DIR / "india_states.geojson"
    court_map_path: Path = DATA_DIR / "court_to_state.json"
    seed_map_path: Path = DATA_DIR / "seed_map.json"
    seed_blacklist_path: Path = DATA_DIR / "seed_blacklist.json"
    sample_cases_path: Path = DATA_DIR / "sample_cases.jsonl"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def normalized_database_url(self) -> str:
        """Auto-normalize Neon/Render postgres:// or postgresql:// URLs to SQLAlchemy psycopg v3 driver."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url[len("postgres://") :]
        if url.startswith("postgresql://") and "+psycopg" not in url and "+asyncpg" not in url:
            return "postgresql+psycopg://" + url[len("postgresql://") :]
        return url


settings = Settings()
