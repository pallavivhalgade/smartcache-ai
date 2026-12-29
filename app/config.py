"""Read provider settings without requiring credentials for health checks."""

import os
from ipaddress import ip_address
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator


class DeploymentSettings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    cloud: bool = False


def load_deployment_settings() -> DeploymentSettings:
    settings = DeploymentSettings(cloud=os.getenv("SMARTCACHE_CLOUD_DEPLOYMENT", "false"))
    if os.getenv("VERCEL") == "1":
        settings.cloud = True
    return settings


class Settings(BaseModel):
    app_mode: Literal["live", "demo"] = "live"
    llm_provider: Literal["openai", "groq"] = "openai"
    groq_api_key: SecretStr | None = Field(default=None, repr=False)
    groq_model: str | None = None
    groq_timeout_seconds: float = Field(default=30.0, gt=0, le=120, allow_inf_nan=False)
    groq_max_output_tokens: int = Field(default=1024, ge=16, le=4096)
    # SecretStr masks the value if the settings object is accidentally printed.
    openai_api_key: SecretStr | None = Field(default=None, repr=False)
    openai_model: str | None = None
    openai_timeout_seconds: float = Field(default=30.0, gt=0, le=120, allow_inf_nan=False)
    openai_max_output_tokens: int = Field(default=1024, ge=16, le=4096)

    @property
    def generation_provider(self):
        return "demo" if self.app_mode == "demo" else self.llm_provider

    @property
    def generation_model(self):
        if self.app_mode == "demo":
            return "offline-demo"
        return self.groq_model if self.llm_provider == "groq" else self.openai_model

    @property
    def generation_timeout_seconds(self):
        return self.groq_timeout_seconds if self.llm_provider == "groq" else self.openai_timeout_seconds

    @property
    def generation_max_output_tokens(self):
        return self.groq_max_output_tokens if self.llm_provider == "groq" else self.openai_max_output_tokens

    @property
    def generation_configured(self):
        key = self.groq_api_key if self.llm_provider == "groq" else self.openai_api_key
        return self.app_mode == "demo" or bool(key and self.generation_model)


def load_settings() -> Settings:
    """Read environment variables only when explicitly requested."""
    mode = os.getenv("APP_MODE", "live")
    return Settings(
        app_mode=mode,
        llm_provider=os.getenv("LLM_PROVIDER", "openai"),
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip() or None,
        groq_model=os.getenv("GROQ_MODEL", "").strip() or None,
        groq_timeout_seconds=os.getenv("GROQ_TIMEOUT_SECONDS", "30"),
        groq_max_output_tokens=os.getenv("GROQ_MAX_OUTPUT_TOKENS", "1024"),
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip() or None,
        openai_model="offline-demo" if mode == "demo" else os.getenv("OPENAI_MODEL", "").strip() or None,
        openai_timeout_seconds=os.getenv("OPENAI_TIMEOUT_SECONDS", "30"),
        openai_max_output_tokens=os.getenv("OPENAI_MAX_OUTPUT_TOKENS", "1024"),
    )


class DatabaseSettings(BaseModel):
    """Local development or explicitly verified remote database settings."""

    model_config = ConfigDict(hide_input_in_errors=True)
    host: str = Field(default="127.0.0.1", min_length=1, max_length=253, pattern=r"^[A-Za-z0-9.-]+$")
    allow_remote: bool = False
    sslmode: Literal["disable", "verify-full"] = "disable"
    port: int = Field(default=5433, ge=1, le=65535)
    name: str = Field(default="smartcache", min_length=1)
    user: str = Field(default="smartcache", min_length=1)
    password: SecretStr = Field(min_length=1, repr=False)
    cloud_runtime: bool = False

    @model_validator(mode="after")
    def require_verified_remote_connection(self):
        if self.cloud_runtime:
            host = self.host.lower().rstrip(".")
            local_address = host == "localhost" or host.endswith((".localhost", ".local"))
            try:
                local_address = local_address or not ip_address(host).is_global
            except ValueError:
                pass
            if local_address or not self.allow_remote or self.sslmode != "verify-full":
                raise ValueError("Cloud hosting requires a remote PostgreSQL database with verified TLS")
        if self.host not in ("127.0.0.1", "localhost") and (not self.allow_remote or self.sslmode != "verify-full"):
            raise ValueError("Remote PostgreSQL requires explicit opt-in and verified TLS")
        return self


def load_database_settings() -> DatabaseSettings:
    """Read credentials only when a database operation is explicitly requested."""
    return DatabaseSettings(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=os.getenv("DB_PORT", "5433"),
        name=os.getenv("DB_NAME", "smartcache"),
        user=os.getenv("DB_USER", "smartcache"),
        password=os.getenv("DB_PASSWORD", ""),
        allow_remote=os.getenv("DB_ALLOW_REMOTE", "false"),
        sslmode=os.getenv("DB_SSLMODE", "disable"),
        cloud_runtime=load_deployment_settings().cloud,
    )


class CacheSettings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    tenant_id: UUID | None = None
    ttl_seconds: int = Field(default=3600, ge=1, le=86400)
    max_entries: int = Field(default=1000, ge=3, le=10000)


def load_cache_settings() -> CacheSettings:
    return CacheSettings(
        tenant_id=os.getenv("CACHE_TENANT_ID", "").strip() or None,
        ttl_seconds=os.getenv("CACHE_TTL_SECONDS", "3600"),
        max_entries=os.getenv("CACHE_MAX_ENTRIES", "1000"),
    )


class SemanticSettings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    enabled: bool = True
    embedding_provider: Literal["openai", "local_minilm"] = "openai"
    embedding_model: Literal["text-embedding-3-small", "all-MiniLM-L6-v2-onnx-avx2"] = "text-embedding-3-small"
    local_model_dir: str | None = None
    dimensions: int = Field(default=1536, ge=1, le=1536)
    threshold: float = Field(default=0.95, ge=-1, le=1, allow_inf_nan=False)
    timeout_seconds: float = Field(default=10, gt=0, le=60, allow_inf_nan=False)


    @model_validator(mode="after")
    def compatible_embedding_provider(self):
        if self.embedding_provider == "local_minilm":
            if self.embedding_model != "all-MiniLM-L6-v2-onnx-avx2" or self.dimensions != 384:
                raise ValueError("Local MiniLM requires its pinned model and 384 dimensions")
        elif self.embedding_model != "text-embedding-3-small":
            raise ValueError("OpenAI embedding model must be compatible")
        return self


def load_semantic_settings() -> SemanticSettings:
    provider = os.getenv("SEMANTIC_EMBEDDING_PROVIDER", "openai")
    local = provider == "local_minilm"
    return SemanticSettings(
        embedding_provider=provider,
        local_model_dir=os.getenv("LOCAL_MINILM_MODEL_DIR", "").strip() or None,
        enabled=os.getenv("SEMANTIC_CACHE_ENABLED", "false" if os.getenv("LLM_PROVIDER") == "groq" else "true"),
        embedding_model="all-MiniLM-L6-v2-onnx-avx2" if local else os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"),
        dimensions=384 if local else os.getenv("OPENAI_EMBEDDING_DIMENSIONS", "1536"),
        threshold=os.getenv("SEMANTIC_SIMILARITY_THRESHOLD", "0.95"),
        timeout_seconds=os.getenv("EMBEDDING_TIMEOUT_SECONDS", "10"),
    )


class PublicDemoSettings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    enabled: bool = False
    requests_per_minute: int = Field(default=30, ge=1, le=120)
    generations_per_minute: int = Field(default=2, ge=1, le=2)
    generations_per_day: int = Field(default=10, ge=1, le=50)


def load_public_demo_settings() -> PublicDemoSettings:
    return PublicDemoSettings(
        enabled=os.getenv("PUBLIC_DEMO_ENABLED", "false"),
        requests_per_minute=os.getenv("PUBLIC_DEMO_REQUESTS_PER_MINUTE", "30"),
        generations_per_minute=os.getenv("PUBLIC_DEMO_GENERATIONS_PER_MINUTE", "2"),
        generations_per_day=os.getenv("PUBLIC_DEMO_GENERATIONS_PER_DAY", "10"),
    )


class CompanyComparisonSettings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    enabled: bool = False
    tenant_id: UUID | None = None
    user: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{2,62}$")
    password: SecretStr | None = Field(default=None, min_length=32, repr=False)

    @model_validator(mode="after")
    def require_separate_company_credentials(self):
        if self.enabled and not (self.tenant_id and self.user and self.password):
            raise ValueError("Company comparison configuration is incomplete")
        return self


def load_company_comparison_settings() -> CompanyComparisonSettings:
    return CompanyComparisonSettings(
        enabled=os.getenv("ISOLATION_DEMO_ENABLED", "false"),
        tenant_id=os.getenv("ISOLATION_DEMO_TENANT_ID", "").strip() or None,
        user=os.getenv("ISOLATION_DEMO_DB_USER", "").strip() or None,
        password=os.getenv("ISOLATION_DEMO_DB_PASSWORD", "").strip() or None,
    )
