"""Explicit connection and transaction boundaries, independent of HTTP routes."""

from contextlib import contextmanager
import atexit
import ssl
import tempfile
from pathlib import Path
from threading import Lock

from sqlalchemy import URL, Engine, create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from app.config import DatabaseSettings, load_database_settings


_root_lock = Lock()
_root_directory = None


def trusted_database_roots():
    """Give libpq Python's already-trusted OS roots across runtime distributions."""
    global _root_directory
    with _root_lock:
        if _root_directory is None:
            certificates = ssl.create_default_context().get_ca_certs(binary_form=True)
            if not certificates:
                raise SQLAlchemyError("Trusted database certificates are unavailable")
            directory = tempfile.TemporaryDirectory(prefix="smartcache-public-roots-")
            try:
                Path(directory.name, "roots.pem").write_text(
                    "".join(ssl.DER_cert_to_PEM_cert(cert) for cert in certificates), encoding="ascii")
            except BaseException:
                directory.cleanup()
                raise
            _root_directory = directory
            atexit.register(directory.cleanup)
        return str(Path(_root_directory.name, "roots.pem"))


def create_database_engine(settings: DatabaseSettings | None = None) -> Engine:
    settings = settings if settings is not None else load_database_settings()
    # URL.create handles punctuation in passwords without manual URL escaping.
    url = URL.create(
        "postgresql+psycopg", username=settings.user,
        password=settings.password.get_secret_value(), host=settings.host,
        port=settings.port, database=settings.name,
    )
    connection_options = {"connect_timeout": 5, "options": "-c statement_timeout=5000 -c lock_timeout=2000"}
    if settings.sslmode == "verify-full":
        connection_options.update(sslmode="verify-full", sslrootcert=trusted_database_roots())
    return create_engine(
        url, pool_pre_ping=True, hide_parameters=True,
        connect_args=connection_options,
    )


@contextmanager
def session_scope(engine: Engine, tenant_id=None):
    """Commit a complete unit of work; rollback on failure and always close."""
    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            if tenant_id is not None:
                set_tenant(session, tenant_id)
            yield session


def set_tenant(session, tenant_id):
    """Transaction-local context: it cannot leak into the next pooled request."""
    from uuid import UUID
    value = str(UUID(str(tenant_id)))
    session.execute(text("SELECT set_config('smartcache.tenant_id', :tenant, true)"), {"tenant": value})
