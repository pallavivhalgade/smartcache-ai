"""Check provider configuration without storing or using real credentials."""

from app.config import load_settings


def test_settings_do_not_require_provider_credentials(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    settings = load_settings()
    assert settings.openai_api_key is None
    assert settings.openai_model is None


def test_settings_read_environment_and_mask_secret(monkeypatch):
    # This is a clearly fake test value, not an API credential.
    fake_secret = "fictional-test-value-not-a-real-key"
    monkeypatch.setenv("OPENAI_API_KEY", fake_secret)
    monkeypatch.setenv("OPENAI_MODEL", "fictional-test-model")
    settings = load_settings()
    assert settings.openai_model == "fictional-test-model"
    assert settings.openai_api_key.get_secret_value() == fake_secret
    assert fake_secret not in repr(settings)
    assert fake_secret not in settings.model_dump_json()


def test_provider_limits_are_configurable(monkeypatch):
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "15.5")
    monkeypatch.setenv("OPENAI_MAX_OUTPUT_TOKENS", "2048")
    settings = load_settings()
    assert settings.openai_timeout_seconds == 15.5
    assert settings.openai_max_output_tokens == 2048


def test_vercel_runtime_always_uses_cloud_mode(monkeypatch):
    from app.config import load_deployment_settings
    monkeypatch.setenv("SMARTCACHE_CLOUD_DEPLOYMENT","false")
    monkeypatch.setenv("VERCEL","1")
    assert load_deployment_settings().cloud is True
