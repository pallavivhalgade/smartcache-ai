"""Provision the owned hosted database; write runtime secrets only to ignored files/platform env."""

import argparse
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import subprocess
import ssl
import tempfile
from urllib.parse import unquote, urlsplit
from uuid import uuid4
from sqlalchemy import event

from alembic import command
from alembic.config import Config

from app.config import DatabaseSettings
from app.database import create_database_engine
from app.manage import provision
from app.operations import check_runtime
from app.database import session_scope
from app.models import Tenant
from scripts.deployment_target import linked_target, credential_files


def read_env(path):
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            parts = shlex.split(value, comments=False)
            values[name.strip()] = parts[0] if parts else ""
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configure", choices=["demo", "live", "runtime"])
    parser.add_argument("--provider", choices=["openai", "groq"], default="openai")
    args = parser.parse_args()
    stage, engine, runtime, roots = "read owned resource configuration", None, None, None
    try:
        root = Path(__file__).resolve().parents[1]
        target = linked_target(root)
        cli = shutil.which("vercel.cmd" if os.name == "nt" else "vercel")
        cli_environment = {**os.environ, "NO_UPDATE_NOTIFIER": "1", "CI": "1"}
        stage = "verify linked project access"
        check = subprocess.run([cli, "project", "inspect", target.project_id, "--scope", target.team_id, "--format", "json"],
                               capture_output=True, text=True, env=cli_environment, cwd=root, timeout=120)
        if check.returncode or json.loads(check.stdout).get("id") != target.project_id:
            raise ValueError("Current CLI account cannot access the linked deployment")
        admin_path, runtime_path = credential_files(root, target)
        private = read_env(admin_path)
        previous = read_env(runtime_path)
        address = private.get("DATABASE_URL_UNPOOLED") or private.get("POSTGRES_URL_NON_POOLING") or private.get("DATABASE_URL")
        if not address:
            raise ValueError("Pull the newly created project's production environment first")
        url = urlsplit(address)
        if url.scheme not in ("postgres", "postgresql") or not url.hostname or "-pooler" in url.hostname:
            raise ValueError("Use a direct PostgreSQL endpoint")
        admin = DatabaseSettings(host=url.hostname, port=url.port or 5432, name=unquote(url.path.lstrip("/")),
                                 user=unquote(url.username or ""), password=unquote(url.password or ""),
                                 allow_remote=True, sslmode="verify-full")
        root_path = None
        if os.name == "nt":
            # libpq's OpenSSL does not read Windows' certificate store itself.
            # Export the already trusted public roots; verification remains mandatory.
            roots = tempfile.TemporaryDirectory(prefix="smartcache-trusted-roots-")
            root_path = str(Path(roots.name) / "roots.pem")
            Path(root_path).write_text("".join(ssl.DER_cert_to_PEM_cert(cert)
                for cert in ssl.create_default_context().get_ca_certs(binary_form=True)), encoding="ascii")
        def verified_engine(settings):
            result = create_database_engine(settings)
            if root_path:
                def configure_root(dialect, connection_record, args, parameters):
                    parameters["sslrootcert"] = root_path
                event.listen(result, "do_connect", configure_root)
            return result
        engine = verified_engine(admin)
        stage = "hosted migrations"
        config = Config(str(root / "alembic.ini"))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        stage = "restricted runtime provisioning"
        tenant = previous.get("CACHE_TENANT_ID") or str(uuid4())
        password = previous.get("DB_PASSWORD") or secrets.token_urlsafe(32)
        key = previous.get("SMARTCACHE_API_KEY") or secrets.token_urlsafe(32)
        provision(engine, tenant, "smartcache_app", password)
        runtime = verified_engine(admin.model_copy(update={"user": "smartcache_app", "password": type(admin.password)(password)}))
        stage = "restricted role verification"
        with runtime.connect() as connection:
            check_runtime(connection)
        with session_scope(runtime, tenant) as session:
            if session.get(Tenant, tenant) is None:
                raise ValueError("Hosted tenant binding check failed")
        values = {"DB_HOST": admin.host, "DB_PORT": str(admin.port), "DB_NAME": admin.name,
                  "DB_USER": "smartcache_app", "DB_PASSWORD": password, "DB_ALLOW_REMOTE": "true",
                  "DB_SSLMODE": "verify-full", "CACHE_TENANT_ID": tenant, "SMARTCACHE_API_KEY": key}
        path = runtime_path
        path.write_text("# Private generated runtime credentials; never publish or commit.\n" +
                        "".join(name + "=" + shlex.quote(value) + "\n" for name, value in values.items()), encoding="utf-8")
        if os.name != "nt":
            path.chmod(0o600)
        if args.configure:
            stage = "platform runtime configuration"
            if args.configure == "live":
                check = subprocess.run([cli, "env", "ls", "production", "--scope", target.team_id, "--non-interactive"],
                                       capture_output=True, text=True, env=cli_environment, cwd=root, timeout=120)
                names = check.stdout + check.stderr
                required = ("GROQ_API_KEY", "GROQ_MODEL") if args.provider == "groq" else ("OPENAI_API_KEY", "OPENAI_MODEL")
                if check.returncode or not all(name in names for name in required):
                    raise ValueError("Add the live provider variables privately in Vercel first")
            if args.configure != "runtime":
                values["APP_MODE"] = args.configure
                values["LLM_PROVIDER"] = args.provider
            for name, value in values.items():
                result = subprocess.run([cli, "env", "add", name, "production", "--force", "--sensitive",
                                         "--scope", target.team_id, "--non-interactive"], input=value, text=True,
                                        capture_output=True, cwd=root, timeout=120, env=cli_environment)
                if result.returncode:
                    raise RuntimeError("Platform environment configuration failed")
                print(f"Configured {name}; value withheld.", flush=True)
        print("Hosted migrations, restricted login, tenant binding and verified TLS passed. Secrets withheld.")
    except Exception as error:
        parser.exit(1, f"Hosted preparation failed at {stage} ({type(error).__name__}); credentials withheld.\n")
    finally:
        if runtime is not None:
            runtime.dispose()
        if engine is not None:
            engine.dispose()
        if roots is not None:
            roots.cleanup()


if __name__ == "__main__":
    main()
