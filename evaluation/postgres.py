"""Own only a generated test project; never use an operator's DB credentials."""

from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import subprocess
from uuid import uuid4

from alembic import command
from alembic.config import Config

from app.config import DatabaseSettings
from app.database import create_database_engine


class IsolatedPostgres:
    def __init__(self):
        self.root = Path(__file__).resolve().parents[1]
        self.project = "smartcache-eval-" + uuid4().hex
        self.env = os.environ.copy()
        self.env["DB_PASSWORD"] = secrets.token_urlsafe(32)
        self.env["TEST_DB_PASSWORD"] = secrets.token_urlsafe(32)
        self.compose = ["docker", "compose", "-f", str(self.root / "compose.yaml"),
                        "-p", self.project, "--profile", "test"]
        self.engine = None

    def run(self, *args):
        result = subprocess.run([*self.compose, *args], env=self.env, cwd=self.root,
                                capture_output=True, text=True, timeout=120)
        if result.returncode:
            raise RuntimeError("Isolated evaluation PostgreSQL command failed; check Docker; credentials withheld")
        return result.stdout.strip()

    def __enter__(self):
        try:
            self.run("up", "-d", "--wait", "--wait-timeout", "90", "postgres-test")
            host, port = self.run("port", "postgres-test", "5432").rsplit(":", 1)
            if host != "127.0.0.1":
                raise RuntimeError("Evaluation database must use loopback")
            self.settings = DatabaseSettings(host=host, port=int(port), user="smartcache_test",
                                             name="smartcache_test", password=self.env["TEST_DB_PASSWORD"])
            self.engine = create_database_engine(self.settings)
            config = Config(str(self.root / "alembic.ini"))
            with self.engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    @contextmanager
    def outage(self):
        """Pause only this test server to preserve its tmpfs data during outage."""
        self.run("pause", "postgres-test")
        self.engine.dispose()
        try:
            yield
        finally:
            self.run("unpause", "postgres-test")

    def __exit__(self, *args):
        if self.engine is not None:
            self.engine.dispose()
        self.run("down", "--volumes", "--remove-orphans")
