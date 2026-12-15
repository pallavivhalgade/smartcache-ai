"""Provision the second public sample company; keep its login private."""

import argparse
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import subprocess
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

from sqlalchemy import update

from app.config import DatabaseSettings
from app.database import create_database_engine
from app.manage import provision
from app.models import Tenant
from app.tenant_isolation import inspect_isolation
from scripts.configure_hosted import read_env
from scripts.deployment_target import credential_files, linked_target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configure-platform", action="store_true")
    args = parser.parse_args()
    stage = "verify linked project"
    engines = []
    try:
        root = Path(__file__).resolve().parents[1]
        target = linked_target(root)
        cli = shutil.which("vercel.cmd" if os.name == "nt" else "vercel")
        environment = {**os.environ, "CI": "1", "NO_UPDATE_NOTIFIER": "1"}
        access = subprocess.run([cli, "project", "inspect", target.project_id, "--scope", target.team_id, "--format", "json"],
                                cwd=root, env=environment, capture_output=True, text=True, timeout=120)
        if access.returncode or json.loads(access.stdout).get("id") != target.project_id:
            raise ValueError("Current CLI account cannot access the linked project")
        admin_path, runtime_path = credential_files(root, target)
        private_path = root / f".env.{target.project_id}.isolation"
        admin_values, runtime, previous = read_env(admin_path), read_env(runtime_path), read_env(private_path)
        address = admin_values.get("DATABASE_URL_UNPOOLED") or admin_values.get("POSTGRES_URL_NON_POOLING") or admin_values.get("DATABASE_URL")
        parsed = urlsplit(address or "")
        if parsed.scheme not in ("postgres", "postgresql") or not parsed.hostname or "-pooler" in parsed.hostname:
            raise ValueError("A direct owned PostgreSQL endpoint is required")
        admin = DatabaseSettings(host=parsed.hostname, port=parsed.port or 5432,
            name=unquote(parsed.path.lstrip("/")), user=unquote(parsed.username or ""),
            password=unquote(parsed.password or ""), allow_remote=True, sslmode="verify-full", cloud_runtime=True)
        first_tenant = UUID(runtime["CACHE_TENANT_ID"])
        second_tenant = UUID(previous.get("ISOLATION_DEMO_TENANT_ID") or str(uuid4()))
        role = previous.get("ISOLATION_DEMO_DB_USER") or "smartcache_demo_harbor"
        password = previous.get("ISOLATION_DEMO_DB_PASSWORD") or secrets.token_urlsafe(32)
        if first_tenant == second_tenant or role == runtime["DB_USER"]:
            raise ValueError("Public samples require separate company bindings")
        stage = "provision second fictional company"
        bootstrap = create_database_engine(admin)
        engines.append(bootstrap)
        provision(bootstrap, second_tenant, role, password)
        with bootstrap.begin() as connection:
            connection.execute(update(Tenant).where(Tenant.id == second_tenant).values(name="Fictional Harbor Outfitters"))
        stage = "verify both restricted company logins"
        first_settings = DatabaseSettings(host=runtime["DB_HOST"],port=runtime["DB_PORT"],name=runtime["DB_NAME"],
            user=runtime["DB_USER"],password=runtime["DB_PASSWORD"],allow_remote=True,sslmode="verify-full",cloud_runtime=True)
        first = create_database_engine(first_settings)
        second = create_database_engine(first_settings.model_copy(update={"user":role,"password":type(first_settings.password)(password)}))
        engines.extend([first, second])
        inspect_isolation(first, first_tenant)
        inspect_isolation(second, second_tenant)
        values = {"ISOLATION_DEMO_TENANT_ID":str(second_tenant),"ISOLATION_DEMO_DB_USER":role,
                  "ISOLATION_DEMO_DB_PASSWORD":password,"ISOLATION_DEMO_ENABLED":"true"}
        private_path.write_text("# Private second-company demo login; never publish or commit.\n"+
            "".join(name+"="+shlex.quote(value)+"\n" for name,value in values.items()),encoding="utf-8")
        if os.name != "nt":
            private_path.chmod(0o600)
        if args.configure_platform:
            stage = "configure private production variables"
            # Enable last, after all private credentials have been configured.
            for name,value in values.items():
                result = subprocess.run([cli,"env","add",name,"production","--force","--sensitive",
                    "--scope",target.team_id,"--non-interactive"],input=value,text=True,capture_output=True,
                    env=environment,cwd=root,timeout=120)
                if result.returncode:
                    raise RuntimeError("Production environment configuration failed")
                print(f"Configured {name}; value withheld.",flush=True)
        print("Two separate tenant-bound restricted logins verified. No AI requests or new cloud resources. Credentials withheld.")
    except Exception as error:
        parser.exit(1,f"Company setup failed at {stage} ({type(error).__name__}); credentials withheld.\n")
    finally:
        for engine in reversed(engines):
            engine.dispose()


if __name__ == "__main__":
    main()
