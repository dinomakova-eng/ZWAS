import importlib.util
import ssl
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[2] / "tools" / "configure_alert_providers.py"
SPEC = importlib.util.spec_from_file_location("configure_alert_providers", SCRIPT_PATH)
configure_alert_providers = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(configure_alert_providers)


def test_secure_env_upsert_preserves_unmanaged_settings(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "# existing settings\nJWT_SECRET=keep-this-value\nALERT_LIVE_SEND_ENABLED=false\n",
        encoding="utf-8",
    )

    private_key, public_key = configure_alert_providers.generate_vapid_keys()
    configure_alert_providers.write_env(
        {
            "ALERT_LIVE_SEND_ENABLED": "true",
            "GMAIL_SMTP_USER": "sender@gmail.com",
            "GMAIL_SMTP_APP_PASSWORD": "abcdefghijklmnop",
            "VAPID_PRIVATE_KEY": private_key,
            "VAPID_PUBLIC_KEY": public_key,
            "VAPID_SUBJECT": "mailto:alerts@example.com",
        },
        env_path,
    )

    content = env_path.read_text(encoding="utf-8")
    assert "JWT_SECRET=keep-this-value" in content
    assert content.count("ALERT_LIVE_SEND_ENABLED=true") == 1
    assert env_path.stat().st_mode & 0o777 == 0o600


def test_configuration_status_supports_push_without_gmail():
    private_key, public_key = configure_alert_providers.generate_vapid_keys()
    gmail, push, textbee = configure_alert_providers.configuration_status(
        {"VAPID_PRIVATE_KEY": private_key, "VAPID_PUBLIC_KEY": public_key, "VAPID_SUBJECT": "mailto:alerts@example.com"}
    )
    assert gmail is False
    assert push is True
    assert textbee is False


def test_configuration_status_detects_missing_push():
    gmail, push, textbee = configure_alert_providers.configuration_status(
        {"GMAIL_SMTP_USER": "sender@gmail.com", "GMAIL_SMTP_APP_PASSWORD": "secret"}
    )
    assert gmail is True
    assert push is False
    assert textbee is False


def test_configuration_status_and_url_support_textbee():
    gmail, push, textbee = configure_alert_providers.configuration_status({"TEXTBEE_API_KEY": "secret"})
    assert (gmail, push, textbee) == (False, False, True)
    assert configure_alert_providers.normalize_textbee_base_url("https://api.textbee.dev") == "https://api.textbee.dev/api/v1"


def test_setup_push_writes_valid_keys_and_enables_live_delivery(tmp_path):
    env_path = tmp_path / ".env"
    configure_alert_providers.setup_push(env_path, "mailto:alerts@example.com")
    values = configure_alert_providers.read_env(env_path)
    assert values["ALERT_LIVE_SEND_ENABLED"] == "true"
    assert configure_alert_providers.validate_vapid_pair(values["VAPID_PRIVATE_KEY"], values["VAPID_PUBLIC_KEY"])
    assert env_path.stat().st_mode & 0o777 == 0o600


def test_verification_tls_requires_certificates_and_tls_12():
    context = configure_alert_providers.tls_context()
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
