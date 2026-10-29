import base64

from fastapi import HTTPException

from app import main


def _payload(confirm=True):
    return main.AlertTestSend(
        turbine_id=1,
        reason="Secure provider delivery test",
        occurred_at="2026-10-27T16:15:00+02:00",
        channels=["email", "push", "sms"],
        confirm_delivery=confirm,
    )


def test_live_test_send_requires_explicit_confirmation(monkeypatch):
    monkeypatch.setenv("ALERT_LIVE_SEND_ENABLED", "true")
    try:
        main.send_test_alert(_payload(False), current={"sub": "test-admin"})
        assert False, "unconfirmed live delivery should have been rejected"
    except HTTPException as error:
        assert error.status_code == 400


def test_live_test_send_uses_registered_channels_and_records_results(tmp_path, monkeypatch):
    monkeypatch.setenv("ALERT_LIVE_SEND_ENABLED", "true")
    monkeypatch.setattr(main.alert_store, "path", tmp_path / "alerts.json")
    main.last_alert_test_send.clear()
    main.alert_store.create_recipient({
        "name": "Secure Test Recipient",
        "email": "secure.delivery@gmail.com",
        "phone": "077 200 0182",
        "email_enabled": True,
        "sms_enabled": True,
        "active": True,
    })
    encode = lambda value: base64.urlsafe_b64encode(value).rstrip(b"=").decode()
    main.alert_store.create_push_subscription("Secure Test Browser", {
        "endpoint": "https://fcm.googleapis.com/fcm/send/test-browser",
        "keys": {"p256dh": encode(b"\x04" + b"k" * 64), "auth": encode(b"a" * 16)},
    })
    sent = []
    monkeypatch.setattr(main.alert_service, "_send_email", lambda *args: sent.append(("email", *args)))
    monkeypatch.setattr(main.alert_service, "_send_push", lambda *args: sent.append(("push", *args)))
    monkeypatch.setattr(main.alert_service, "_send_sms", lambda *args: sent.append(("sms", *args)))

    result = main.send_test_alert(_payload(), current={"sub": "test-admin"})

    assert result["mode"] == "live"
    assert result["summary"] == {"total": 3, "simulated": 0, "sent": 3, "failed": 0}
    assert [item[0] for item in sent] == ["email", "push", "sms"]
    assert all(item["status"] == "sent" for item in main.alert_store.deliveries())
    main.last_alert_test_send.clear()
