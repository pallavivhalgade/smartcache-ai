"""No database needed to verify safe, independent connection configuration."""

import pytest
from pydantic import ValidationError

from app.config import DatabaseSettings, load_database_settings
from app.database import create_database_engine


def test_database_password_is_required_and_errors_hide_input(monkeypatch):
    for name in ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError):
        load_database_settings()


def test_connection_url_handles_special_characters_without_exposing_password():
    fake_password = "fictional@:password/with#punctuation"
    settings = DatabaseSettings(password=fake_password)
    engine = create_database_engine(settings)
    try:
        assert engine.url.password == fake_password
        assert fake_password not in repr(settings)
        assert fake_password not in str(engine.url)
        assert engine.dialect.name == "postgresql"
    finally:
        engine.dispose()


def test_database_settings_load_environment(monkeypatch):
    monkeypatch.setenv("DB_HOST", "127.0.0.1")
    monkeypatch.setenv("DB_PORT", "5544")
    monkeypatch.setenv("DB_NAME", "fictional_db")
    monkeypatch.setenv("DB_USER", "fictional_user")
    monkeypatch.setenv("DB_PASSWORD", "fictional-test-password")
    settings = load_database_settings()
    assert settings.port == 5544
    assert settings.name == "fictional_db"
    assert settings.user == "fictional_user"
    assert "fictional-test-password" not in settings.model_dump_json()


def test_nonlocal_database_is_rejected():
    with pytest.raises(ValidationError):
        DatabaseSettings(host="external.example.invalid", password="fictional-test-password")


@pytest.mark.parametrize("remote,tls", [(False, "verify-full"), (True, "disable")])
def test_remote_configuration_cannot_disable_opt_in_or_certificate_verification(remote, tls):
    with pytest.raises(ValidationError):
        DatabaseSettings(host="database.example.invalid", allow_remote=remote, sslmode=tls, password="fictional")


def test_remote_engine_requires_trusted_certificate_verification(monkeypatch):
    from unittest.mock import Mock
    factory = Mock()
    monkeypatch.setattr("app.database.create_engine", factory)
    settings = DatabaseSettings(host="database.example.invalid", allow_remote=True,
                                sslmode="verify-full", password="fictional")
    create_database_engine(settings)
    options = factory.call_args.kwargs["connect_args"]
    assert options["sslmode"] == "verify-full"
    from pathlib import Path
    assert "BEGIN CERTIFICATE" in Path(options["sslrootcert"]).read_text()


@pytest.mark.parametrize("host", ["localhost","LOCALHOST","127.0.0.1","127.0.0.2","0.0.0.0","192.168.1.42","10.0.0.1","development.local"])
def test_cloud_runtime_rejects_local_database_addresses_even_with_tls(host):
    with pytest.raises(ValidationError,match="Cloud hosting"):
        DatabaseSettings(host=host,allow_remote=True,sslmode="verify-full",cloud_runtime=True,password="fictional-test-password")


def test_cloud_runtime_accepts_verified_hosted_database():
    settings = DatabaseSettings(host="database.example.invalid",allow_remote=True,sslmode="verify-full",cloud_runtime=True,password="fictional")
    assert settings.cloud_runtime is True


@pytest.mark.parametrize("flag", ["SMARTCACHE_CLOUD_DEPLOYMENT","VERCEL"])
def test_deployed_environment_cannot_fall_back_to_local_database(monkeypatch,flag):
    monkeypatch.setenv(flag,"1")
    monkeypatch.setenv("DB_PASSWORD","fictional-test-password")
    monkeypatch.delenv("DB_HOST",raising=False)
    with pytest.raises(ValidationError,match="Cloud hosting"):
        load_database_settings()


def test_public_pool_is_bounded_separate_and_rotates(monkeypatch):
    from unittest.mock import Mock
    from app.database import public_pool, close_public_pools
    a,b,c=Mock(),Mock(),Mock()
    create=Mock(side_effect=[a,b,c])
    monkeypatch.setattr("app.database.create_database_engine",create)
    close_public_pools()
    try:
        settings=DatabaseSettings(password="fictional-test")
        other=settings.model_copy(update={"user":"fictional_other"})
        assert public_pool(settings,"northstar") is a
        assert public_pool(settings.model_copy(),"northstar") is a
        assert public_pool(other,"harbor") is b
        assert create.call_count==2
        rotated=settings.model_copy(update={"password":type(settings.password)("rotated-test")})
        assert public_pool(rotated,"northstar") is c
        a.dispose.assert_called_once()
        b.dispose.assert_not_called()
        assert all(call.kwargs=={"bounded_pool":True} for call in create.call_args_list)
        with pytest.raises(ValueError):
            public_pool(settings,"untrusted-slot")
    finally:
        close_public_pools()
    c.dispose.assert_called_once()
    b.dispose.assert_called_once()


def test_bounded_pool_connection_limits():
    engine=create_database_engine(DatabaseSettings(password="fictional-test"),bounded_pool=True)
    try:
        assert engine.pool.size()==2
        assert engine.pool.timeout()==3
    finally:
        engine.dispose()
