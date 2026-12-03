import base64
import json
import ssl

import app.notifications as notifications
from app.notifications import (
    AlertService,
    AlertStore,
    normalize_gmail,
    normalize_zimbabwe_mobile,
    secure_tls_context,
    textbee_api_root,
    validate_push_subscription,
)


ASSET = {"id": 3, "name": "Dickson Wind Point", "district": "Gweru", "province": "Midlands", "status": "operational"}


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def recipient():
    return {"name": "Tariro Moyo", "email": "tariro@gmail.com", "email_enabled": True, "active": True}


def push_subscription():
    return {
        "endpoint": "https://fcm.googleapis.com/fcm/send/test-subscription-id",
        "keys": {"p256dh": _b64(b"\x04" + b"p" * 64), "auth": _b64(b"a" * 16)},
    }


def test_gmail_normalization_and_push_validation():
    assert normalize_gmail(" Tariro@GMAIL.com ") == "tariro@gmail.com"
    assert normalize_zimbabwe_mobile("077 200 0182") == "+263772000182"
    assert validate_push_subscription(push_subscription())["endpoint"].startswith("https://fcm.googleapis.com/")
    try:
        validate_push_subscription({**push_subscription(), "endpoint": "http://127.0.0.1/internal"})
        assert False, "private or non-HTTPS endpoint should be rejected"
    except ValueError as error:
        assert "supported browser push service" in str(error)


def test_registries_are_durable_redact_push_secrets_and_reject_duplicates(tmp_path):
    store = AlertStore(tmp_path / "alerts.json")
    created = store.create_recipient(recipient())
    device = store.create_push_subscription("Operations laptop", push_subscription())
    reopened = AlertStore(tmp_path / "alerts.json")
    assert reopened.recipients()[0]["id"] == created["id"]
    assert reopened.push_subscriptions()[0] == device
    assert "endpoint" not in device and "keys" not in device
    assert "endpoint" in reopened.push_subscriptions(include_secrets=True)[0]
    try:
        store.create_recipient({**recipient(), "name": "Duplicate"})
        assert False, "duplicate contact should have been rejected"
    except ValueError as error:
        assert "already registered" in str(error)


def test_workgroups_are_durable_and_drop_deleted_recipients(tmp_path):
    store = AlertStore(tmp_path / "alerts.json")
    first = store.create_recipient(recipient())
    second = store.create_recipient({**recipient(), "name": "Rudo Ncube", "email": "rudo@gmail.com"})
    group = store.create_workgroup({"name": "Mast response team", "recipient_ids": [first["id"], second["id"]]})

    reopened = AlertStore(tmp_path / "alerts.json")
    assert reopened.workgroups()[0] == group

    reopened.delete_recipient(first["id"])
    assert reopened.workgroups()[0]["recipient_ids"] == [second["id"]]


def test_simulation_can_target_one_recipient_or_a_workgroup(tmp_path):
    store = AlertStore(tmp_path / "alerts.json")
    first = store.create_recipient(recipient())
    second = store.create_recipient({**recipient(), "name": "Rudo Ncube", "email": "rudo@gmail.com"})
    group = store.create_workgroup({"name": "Southern masts", "recipient_ids": [second["id"]]})
    store.create_push_subscription("Control room", push_subscription())
    service = AlertService(store)

    individual = service.notify_offline(
        ASSET,
        "Damaged poles",
        simulate=True,
        channels=["email", "push"],
        audience="recipient",
        audience_id=first["id"],
    )
    grouped = service.notify_offline(
        ASSET,
        "Guy wire failure",
        simulate=True,
        channels=["email", "push"],
        audience="workgroup",
        audience_id=group["id"],
    )

    assert [(item["recipient_id"], item["channel"]) for item in individual["deliveries"]] == [(first["id"], "email")]
    assert [(item["recipient_id"], item["channel"]) for item in grouped["deliveries"]] == [(second["id"], "email")]
    assert individual["audience"] == "recipient"
    assert grouped["audience"] == "workgroup"


def test_simulation_builds_local_time_previews_without_calling_providers(tmp_path):
    store = AlertStore(tmp_path / "alerts.json")
    store.create_recipient(recipient())
    store.create_push_subscription("Control room", push_subscription())
    service = AlertService(store)
    service._send_email = lambda *_args: (_ for _ in ()).throw(AssertionError("email contacted"))
    service._send_push = lambda *_args: (_ for _ in ()).throw(AssertionError("push contacted"))
    result = service.notify_offline(ASSET, "Logger communications link unavailable", "2026-10-27T14:30:00+02:00", simulate=True)
    assert result["mode"] == "simulation"
    assert result["summary"] == {"total": 2, "simulated": 2, "sent": 0, "failed": 0}
    assert "Tuesday, 27 October 2026 at 14:30 CAT" in result["email_preview"]
    assert "Reason for downtime: Logger communications link unavailable" in result["email_preview"]
    assert "OFFLINE / UNAVAILABLE" in result["push_preview"]
    assert result["sms_preview"].startswith("Wind Resource Assessment System ALERT:")
    assert all("ZETDC" not in result[field] for field in ("subject", "email_preview", "push_preview", "sms_preview"))
    assert all(item["status"] == "simulated" for item in result["deliveries"])


def test_offline_transition_sends_once_until_asset_recovers(tmp_path, monkeypatch):
    monkeypatch.setenv("ALERT_LIVE_SEND_ENABLED", "true")
    store = AlertStore(tmp_path / "alerts.json")
    store.create_recipient(recipient())
    store.create_push_subscription("Control room", push_subscription())
    service = AlertService(store)
    sent = []
    service._send_email = lambda destination, subject, body: sent.append(("email", destination, subject, body))
    service._send_push = lambda subscription, payload: sent.append(("push", subscription["name"], payload))
    first = service.transition_asset(ASSET, "offline", "Planned mast maintenance", "2026-10-27T09:00:00")
    repeated = service.transition_asset(ASSET, "offline", "Planned mast maintenance", "2026-10-27T09:05:00")
    service.transition_asset(ASSET, "operational", "", "2026-10-27T10:00:00")
    second = service.transition_asset(ASSET, "offline", "Logger power loss", "2026-10-27T11:00:00")
    assert first["notification"]["summary"]["sent"] == 2
    assert repeated["notification"] is None
    assert second["notification"]["summary"]["sent"] == 2
    assert [item[0] for item in sent] == ["email", "push", "email", "push"]


def test_simulation_requires_at_least_one_channel(tmp_path):
    service = AlertService(AlertStore(tmp_path / "alerts.json"))
    try:
        service.notify_offline(ASSET, "Test", simulate=True, channels=[])
        assert False, "empty channel selection should have been rejected"
    except ValueError as error:
        assert "Channels" in str(error)


def test_offline_transition_requires_reason_before_changing_state(tmp_path):
    store = AlertStore(tmp_path / "alerts.json")
    service = AlertService(store)
    try:
        service.transition_asset(ASSET, "offline", "")
        assert False, "offline transition without a reason should have been rejected"
    except ValueError as error:
        assert "reason" in str(error)
    assert store.asset_state(ASSET["id"]) is None


def test_provider_connections_require_verified_tls_12_or_newer():
    context = secure_tls_context()
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED


def test_webpush_send_uses_vapid_and_encrypted_push_library(monkeypatch):
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "private-vapid-key")
    monkeypatch.setenv("VAPID_PUBLIC_KEY", "public-vapid-key")
    monkeypatch.setenv("VAPID_SUBJECT", "mailto:alerts@example.com")
    calls = []
    monkeypatch.setattr(notifications, "webpush", lambda **kwargs: calls.append(kwargs))
    AlertService._send_push({"name": "Laptop", **push_subscription()}, {"title": "Alert", "body": "Offline"})
    assert calls[0]["subscription_info"] == push_subscription()
    assert json.loads(calls[0]["data"])["body"] == "Offline"
    assert calls[0]["vapid_private_key"] == "private-vapid-key"
    assert calls[0]["vapid_claims"] == {"sub": "mailto:alerts@example.com"}
    assert calls[0]["ttl"] == 600


def test_textbee_send_uses_server_side_api_key_and_e164_number(monkeypatch):
    monkeypatch.setenv("TEXTBEE_API_KEY", "textbee-secret-api-key")
    monkeypatch.setenv("TEXTBEE_BASE_URL", "https://api.textbee.dev")
    monkeypatch.setenv("TEXTBEE_DEVICE_ID", "device-123")
    requests = []

    class Response:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    def fake_open_https(request, **kwargs):
        requests.append((request, kwargs))
        return Response()

    monkeypatch.setattr(notifications, "open_https", fake_open_https)
    AlertService._send_sms("+263772000182", "Wind asset offline")

    request, kwargs = requests[0]
    payload = json.loads(request.data.decode())
    assert request.full_url == "https://api.textbee.dev/api/v1/gateway/send-sms"
    assert request.get_header("X-api-key") == "textbee-secret-api-key"
    assert payload == {
        "recipients": ["+263772000182"],
        "message": "Wind asset offline",
        "deviceId": "device-123",
    }
    assert kwargs["allowed_host"] == "api.textbee.dev"
    assert textbee_api_root() == "https://api.textbee.dev/api/v1"
