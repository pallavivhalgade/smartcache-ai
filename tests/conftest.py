"""Make real provider calls impossible in the automated suite."""

from unittest.mock import Mock
from pathlib import Path
import os
import secrets
import subprocess
from uuid import uuid4

import pytest


@pytest.fixture(autouse=True)
def block_live_openai(monkeypatch):
    for name in (
        "APP_MODE", "SMARTCACHE_API_KEY", "REQUESTS_PER_MINUTE", "CACHE_MAX_ENTRIES", "SMARTCACHE_CLOUD_DEPLOYMENT", "VERCEL",
        "LLM_PROVIDER", "GROQ_API_KEY", "GROQ_MODEL", "GROQ_TIMEOUT_SECONDS", "GROQ_MAX_OUTPUT_TOKENS",
        "PUBLIC_DEMO_ENABLED", "PUBLIC_DEMO_REQUESTS_PER_MINUTE", "PUBLIC_DEMO_GENERATIONS_PER_MINUTE", "PUBLIC_DEMO_GENERATIONS_PER_DAY",
        "ISOLATION_DEMO_ENABLED", "ISOLATION_DEMO_TENANT_ID", "ISOLATION_DEMO_DB_USER", "ISOLATION_DEMO_DB_PASSWORD",
        "DB_ALLOW_REMOTE", "DB_SSLMODE",
        "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_TIMEOUT_SECONDS",
        "OPENAI_MAX_OUTPUT_TOKENS",
        "CACHE_TENANT_ID", "CACHE_TTL_SECONDS",
        "SEMANTIC_CACHE_ENABLED", "OPENAI_EMBEDDING_MODEL", "OPENAI_EMBEDDING_DIMENSIONS",
        "SEMANTIC_SIMILARITY_THRESHOLD", "EMBEDDING_TIMEOUT_SECONDS",
        "SEMANTIC_EMBEDDING_PROVIDER", "LOCAL_MINILM_MODEL_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    # Provider tests replace this guard with a mocked SDK context manager.
    monkeypatch.setattr(
        "app.llm.AsyncOpenAI",
        Mock(side_effect=AssertionError("A test attempted to create a live OpenAI client")),
    )
    monkeypatch.setattr(
        "app.embeddings.AsyncOpenAI",
        Mock(side_effect=AssertionError("A test attempted a live embedding client")),
    )
    # Existing focused route tests exercise cache/provider behavior after auth.
    # test_security.py removes this override and tests the actual HTTP credential boundary.
    from app.main import app
    from app.security import authorize, reset_limiter
    reset_limiter()
    app.dependency_overrides[authorize] = lambda: None
    yield
    app.dependency_overrides.pop(authorize, None)
    reset_limiter()


def pytest_addoption(parser):
    parser.addoption("--run-postgres", action="store_true", help="Run isolated real PostgreSQL tests using Docker Compose")


@pytest.fixture(scope="session")
def database_engine(request):
    if not request.config.getoption("--run-postgres"):
        pytest.skip("Use --run-postgres to run the real PostgreSQL integration tests")
    from alembic import command
    from alembic.config import Config
    from app.config import DatabaseSettings
    from app.database import create_database_engine

    root = Path(__file__).resolve().parents[1]
    project = "smartcache-test-" + uuid4().hex
    env = os.environ.copy()
    # Override inherited credentials: tests cannot target the development DB.
    password = secrets.token_urlsafe(32)
    env["DB_PASSWORD"] = secrets.token_urlsafe(32)
    env["TEST_DB_PASSWORD"] = password
    compose = ["docker", "compose", "-f", str(root / "compose.yaml"), "-p", project, "--profile", "test"]

    def run(*args):
        result = subprocess.run(
            [*compose, *args], env=env, cwd=root, capture_output=True, text=True, timeout=120
        )
        if result.returncode:
            # Do not dump container configuration, inherited env, or credentials.
            raise RuntimeError("Isolated PostgreSQL Compose operation failed; check Docker availability")
        return result.stdout.strip()

    engine = None
    try:
        run("up", "-d", "--wait", "--wait-timeout", "90", "postgres-test")
        address = run("port", "postgres-test", "5432")
        host, port = address.rsplit(":", 1)
        if host != "127.0.0.1":
            raise RuntimeError("Test PostgreSQL must bind only to loopback")
        engine = create_database_engine(DatabaseSettings(
            host=host, port=int(port), name="smartcache_test", user="smartcache_test", password=password
        ))
        config = Config(str(root / "alembic.ini"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        # This generated project owns only its own ephemeral test resources.
        run("down", "--volumes", "--remove-orphans")


@pytest.fixture
def database_session(database_engine):
    from sqlalchemy.orm import Session

    with database_engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            try:
                yield session
            finally:
                session.close()
                transaction.rollback()
