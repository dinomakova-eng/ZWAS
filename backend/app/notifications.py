"""Wind-asset outage notifications and durable alert configuration."""

from __future__ import annotations

import base64
import json
import os
import re
import smtplib
import ssl
import threading
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse
from urllib.request import Request
from uuid import uuid4
from zoneinfo import ZoneInfo

from pywebpush import WebPushException, webpush

from .secure_http import open_https


HARARE = ZoneInfo("Africa/Harare")
ALERT_BRAND = "Wind Resource Assessment System"
DEFAULT_STORE = Path(
    "/tmp/zetdc-wtms/alert_settings.json"
    if os.getenv("VERCEL")
    else Path(__file__).resolve().parents[1] / "data" / "alert_settings.json"
)
GMAIL_PATTERN = re.compile(r"^[^@\s]+@gmail\.com$", re.IGNORECASE)
ZIMBABWE_MOBILE_PATTERN = re.compile(r"^\+2637\d{8}$")
VALID_CHANNELS = {"email", "push", "sms"}
PUSH_HOSTS = {"fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com"}
PUSH_HOST_SUFFIXES = (".push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")


def now_harare() -> datetime:
    return datetime.now(HARARE)


def secure_tls_context() -> ssl.SSLContext:
    """CA-verified outbound TLS with no inbound callback or listening socket."""
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def normalize_gmail(value: str) -> str:
    email = value.strip().lower()
    if len(email) > 254 or not GMAIL_PATTERN.fullmatch(email):
        raise ValueError("Email must be a valid @gmail.com address")
    return email


def normalize_zimbabwe_mobile(value: str) -> str:
    compact = re.sub(r"[\s()\-.]", "", value.strip())
    if compact.startswith("00263"):
        compact = "+263" + compact[5:]
    elif compact.startswith("263"):
        compact = "+" + compact
    elif compact.startswith("0"):
        compact = "+263" + compact[1:]
    if not ZIMBABWE_MOBILE_PATTERN.fullmatch(compact):
        raise ValueError("Phone must be a Zimbabwe mobile number such as +263 77 200 0182")
    return compact


def textbee_api_root() -> str:
    value = os.getenv("TEXTBEE_BASE_URL", "https://api.textbee.dev/api/v1").strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RuntimeError("TextBee base URL must be a credential-free HTTPS URL")
    if not parsed.path.rstrip("/").endswith("/api/v1"):
        value = f"{value}/api/v1"
    return value


def local_datetime(value: str | datetime | None) -> datetime:
    if value is None or value == "":
        return now_harare()
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=HARARE)
    return parsed.astimezone(HARARE)


def _decode_base64url(value: str, label: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError) as error:
        raise ValueError(f"Push {label} is not valid base64url") from error


def validate_push_subscription(payload: dict) -> dict:
    endpoint = str(payload.get("endpoint", "")).strip()
    parsed = urlparse(endpoint)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username
        or parsed.password
        or (host not in PUSH_HOSTS and not any(host.endswith(suffix) for suffix in PUSH_HOST_SUFFIXES))
    ):
        raise ValueError("Push endpoint must be an HTTPS URL from a supported browser push service")
    keys = payload.get("keys") if isinstance(payload.get("keys"), dict) else {}
    p256dh = str(keys.get("p256dh", "")).strip()
    auth = str(keys.get("auth", "")).strip()
    decoded_key = _decode_base64url(p256dh, "p256dh key")
    decoded_auth = _decode_base64url(auth, "auth key")
    if len(decoded_key) != 65 or not decoded_key.startswith(b"\x04"):
        raise ValueError("Push p256dh key is invalid")
    if len(decoded_auth) != 16:
        raise ValueError("Push auth key is invalid")
    return {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}


class AlertStore:
    """Thread-safe JSON storage used until the runtime is connected to PostgreSQL."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or os.getenv("ALERT_STORE_PATH", DEFAULT_STORE))
        self._lock = threading.RLock()

    @staticmethod
    def _empty() -> dict:
        return {"recipients": [], "workgroups": [], "push_subscriptions": [], "deliveries": [], "asset_states": {}}

    def _read(self) -> dict:
        if not self.path.exists():
            return self._empty()
        try:
            with self.path.open(encoding="utf-8") as source:
                data = json.load(source)
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError("Alert configuration could not be read") from error
        return {**self._empty(), **data}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(f"{self.path.suffix}.tmp")
        with temporary.open("w", encoding="utf-8") as destination:
            json.dump(data, destination, indent=2)
            destination.write("\n")
        temporary.replace(self.path)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def recipients(self) -> list[dict]:
        with self._lock:
            return list(self._read()["recipients"])

    def create_recipient(self, payload: dict) -> dict:
        with self._lock:
            data = self._read()
            item = self._validated_recipient(payload)
            if any(
                (item.get("email") and existing.get("email") == item["email"])
                or (item.get("phone") and existing.get("phone") == item["phone"])
                for existing in data["recipients"]
            ):
                raise ValueError("That Gmail address or phone number is already registered")
            timestamp = now_harare().isoformat()
            item.update({"id": uuid4().hex, "created_at": timestamp, "updated_at": timestamp})
            data["recipients"].append(item)
            self._write(data)
            return item

    def update_recipient(self, recipient_id: str, payload: dict) -> dict:
        with self._lock:
            data = self._read()
            existing = next((item for item in data["recipients"] if item["id"] == recipient_id), None)
            if not existing:
                raise KeyError(recipient_id)
            candidate = self._validated_recipient({**existing, **payload})
            if any(
                item["id"] != recipient_id
                and (
                    (candidate.get("email") and item.get("email") == candidate["email"])
                    or (candidate.get("phone") and item.get("phone") == candidate["phone"])
                )
                for item in data["recipients"]
            ):
                raise ValueError("That Gmail address or phone number is already registered")
            existing.update(candidate)
            existing["updated_at"] = now_harare().isoformat()
            self._write(data)
            return dict(existing)

    def delete_recipient(self, recipient_id: str) -> None:
        with self._lock:
            data = self._read()
            retained = [item for item in data["recipients"] if item["id"] != recipient_id]
            if len(retained) == len(data["recipients"]):
                raise KeyError(recipient_id)
            data["recipients"] = retained
            for workgroup in data["workgroups"]:
                workgroup["recipient_ids"] = [item for item in workgroup.get("recipient_ids", []) if item != recipient_id]
            self._write(data)

    def workgroups(self) -> list[dict]:
        with self._lock:
            return list(self._read()["workgroups"])

    def create_workgroup(self, payload: dict) -> dict:
        with self._lock:
            data = self._read()
            item = self._validated_workgroup(payload, data["recipients"])
            if any(existing.get("name", "").casefold() == item["name"].casefold() for existing in data["workgroups"]):
                raise ValueError("A workgroup with that name already exists")
            timestamp = now_harare().isoformat()
            item.update({"id": uuid4().hex, "created_at": timestamp, "updated_at": timestamp})
            data["workgroups"].append(item)
            self._write(data)
            return item

    def delete_workgroup(self, workgroup_id: str) -> None:
        with self._lock:
            data = self._read()
            retained = [item for item in data["workgroups"] if item["id"] != workgroup_id]
            if len(retained) == len(data["workgroups"]):
                raise KeyError(workgroup_id)
            data["workgroups"] = retained
            self._write(data)

    def push_subscriptions(self, *, include_secrets: bool = False) -> list[dict]:
        with self._lock:
            subscriptions = list(self._read()["push_subscriptions"])
        if include_secrets:
            return subscriptions
        return [self._public_subscription(item) for item in subscriptions]

    def create_push_subscription(self, name: str, subscription: dict) -> dict:
        clean_name = name.strip()
        if not clean_name or len(clean_name) > 120:
            raise ValueError("A device name of 1 to 120 characters is required")
        validated = validate_push_subscription(subscription)
        with self._lock:
            data = self._read()
            timestamp = now_harare().isoformat()
            item = next(
                (row for row in data["push_subscriptions"] if row.get("endpoint") == validated["endpoint"]), None
            )
            if item:
                item.update({**validated, "name": clean_name, "active": True, "updated_at": timestamp})
            else:
                item = {
                    "id": uuid4().hex,
                    "name": clean_name,
                    **validated,
                    "active": True,
                    "created_at": timestamp,
                    "updated_at": timestamp,
                }
                data["push_subscriptions"].append(item)
            self._write(data)
            return self._public_subscription(item)

    def update_push_subscription(self, subscription_id: str, *, name: str | None = None, active: bool | None = None) -> dict:
        with self._lock:
            data = self._read()
            item = next((row for row in data["push_subscriptions"] if row["id"] == subscription_id), None)
            if not item:
                raise KeyError(subscription_id)
            if name is not None:
                clean_name = name.strip()
                if not clean_name or len(clean_name) > 120:
                    raise ValueError("A device name of 1 to 120 characters is required")
                item["name"] = clean_name
            if active is not None:
                item["active"] = active
            item["updated_at"] = now_harare().isoformat()
            self._write(data)
            return self._public_subscription(item)

    def delete_push_subscription(self, subscription_id: str) -> None:
        with self._lock:
            data = self._read()
            retained = [item for item in data["push_subscriptions"] if item["id"] != subscription_id]
            if len(retained) == len(data["push_subscriptions"]):
                raise KeyError(subscription_id)
            data["push_subscriptions"] = retained
            self._write(data)

    @staticmethod
    def _public_subscription(item: dict) -> dict:
        result = {key: item.get(key) for key in ("id", "name", "active", "created_at", "updated_at")}
        result["service"] = urlparse(str(item.get("endpoint", ""))).hostname or "browser push"
        return result

    def record_deliveries(self, deliveries: list[dict]) -> None:
        with self._lock:
            data = self._read()
            data["deliveries"] = (deliveries + data["deliveries"])[:500]
            self._write(data)

    def deliveries(self, limit: int = 30) -> list[dict]:
        with self._lock:
            return list(self._read()["deliveries"][: max(1, min(limit, 100))])

    def set_asset_state(self, asset_id: int, status: str) -> str | None:
        with self._lock:
            data = self._read()
            previous = data["asset_states"].get(str(asset_id))
            data["asset_states"][str(asset_id)] = status
            self._write(data)
            return previous

    def asset_state(self, asset_id: int) -> str | None:
        with self._lock:
            return self._read()["asset_states"].get(str(asset_id))

    @staticmethod
    def _validated_recipient(payload: dict) -> dict:
        name = str(payload.get("name", "")).strip()
        if not name or len(name) > 120:
            raise ValueError("A recipient name of 1 to 120 characters is required")
        email_enabled = bool(payload.get("email_enabled"))
        sms_enabled = bool(payload.get("sms_enabled"))
        if not email_enabled and not sms_enabled:
            raise ValueError("Enable email, SMS, or both for a contact")
        raw_email = str(payload.get("email", "")).strip()
        raw_phone = str(payload.get("phone", "")).strip()
        email = normalize_gmail(raw_email) if raw_email else ""
        phone = normalize_zimbabwe_mobile(raw_phone) if raw_phone else ""
        if email_enabled and not email:
            raise ValueError("A Gmail address is required when email alerts are enabled")
        if sms_enabled and not phone:
            raise ValueError("A Zimbabwe mobile number is required when SMS alerts are enabled")
        return {
            "name": name,
            "email": email,
            "phone": phone,
            "email_enabled": email_enabled,
            "sms_enabled": sms_enabled,
            "active": bool(payload.get("active", True)),
        }

    @staticmethod
    def _validated_workgroup(payload: dict, recipients: list[dict]) -> dict:
        name = str(payload.get("name", "")).strip()
        if not name or len(name) > 120:
            raise ValueError("A workgroup name of 1 to 120 characters is required")
        raw_recipient_ids = payload.get("recipient_ids", [])
        if not isinstance(raw_recipient_ids, list):
            raise ValueError("Workgroup recipients must be a list")
        recipient_ids = list(dict.fromkeys(str(item).strip() for item in raw_recipient_ids if str(item).strip()))
        if not recipient_ids:
            raise ValueError("Add at least one recipient to the workgroup")
        known_ids = {item["id"] for item in recipients}
        if not set(recipient_ids).issubset(known_ids):
            raise ValueError("One or more workgroup recipients no longer exist")
        return {"name": name, "recipient_ids": recipient_ids}


class AlertService:
    def __init__(self, store: AlertStore):
        self.store = store

    @staticmethod
    def live_send_enabled() -> bool:
        return os.getenv("ALERT_LIVE_SEND_ENABLED", "").strip().lower() == "true"

    def provider_status(self) -> dict:
        gmail_ready = bool(os.getenv("GMAIL_SMTP_USER") and os.getenv("GMAIL_SMTP_APP_PASSWORD"))
        public_key = os.getenv("VAPID_PUBLIC_KEY", "").strip()
        push_ready = bool(public_key and os.getenv("VAPID_PRIVATE_KEY") and os.getenv("VAPID_SUBJECT"))
        textbee_ready = bool(os.getenv("TEXTBEE_API_KEY", "").strip())
        active_subscriptions = sum(bool(item.get("active", True)) for item in self.store.push_subscriptions())
        return {
            "email": {"provider": "Gmail SMTP", "configured": gmail_ready},
            "push": {
                "provider": "Browser Web Push",
                "configured": push_ready,
                "public_key": public_key,
                "subscribers": active_subscriptions,
                "encryption": "RFC 8291 payload encryption + VAPID authentication",
            },
            "sms": {
                "provider": "TextBee Android SMS Gateway",
                "configured": textbee_ready,
                "gateway": urlparse(textbee_api_root()).hostname,
                "device_selected": bool(os.getenv("TEXTBEE_DEVICE_ID", "").strip()),
            },
            "timezone": "Africa/Harare",
            "live_send_enabled": self.live_send_enabled(),
            "transport": {
                "direction": "outbound-only",
                "minimum_tls": "TLS 1.2",
                "certificate_validation": True,
                "inbound_callback": False,
            },
        }

    def notify_offline(
        self,
        asset: dict,
        reason: str,
        occurred_at: str | datetime | None = None,
        *,
        simulate: bool = False,
        channels: Iterable[str] | None = None,
        audience: str = "all",
        audience_id: str | None = None,
    ) -> dict:
        clean_reason = reason.strip()
        if not clean_reason:
            raise ValueError("A reason for the downtime is required")
        if len(clean_reason) > 500:
            raise ValueError("The downtime reason must be 500 characters or fewer")
        if not simulate and not self.live_send_enabled():
            raise ValueError("Live alert delivery is disabled; set ALERT_LIVE_SEND_ENABLED=true")
        selected = set(VALID_CHANNELS if channels is None else channels)
        if not selected or not selected.issubset(VALID_CHANNELS):
            raise ValueError("Channels must contain email, push, SMS, or a combination")
        recipients = self.store.recipients()
        subscriptions = self.store.push_subscriptions(include_secrets=True)
        if audience == "recipient":
            recipients = [item for item in recipients if item.get("id") == audience_id]
            subscriptions = []
            if not recipients:
                raise ValueError("The selected alert recipient no longer exists")
        elif audience == "workgroup":
            workgroup = next((item for item in self.store.workgroups() if item.get("id") == audience_id), None)
            if not workgroup:
                raise ValueError("The selected alert workgroup no longer exists")
            member_ids = set(workgroup.get("recipient_ids", []))
            recipients = [item for item in recipients if item.get("id") in member_ids]
            subscriptions = []
        elif audience != "all":
            raise ValueError("Audience must be all recipients, one recipient, or a workgroup")
        event_time = local_datetime(occurred_at)
        event_id = uuid4().hex
        message = self._message(asset, clean_reason, event_time, event_id)
        deliveries = []
        if "email" in selected:
            for recipient in recipients:
                if recipient.get("active", True) and recipient.get("email_enabled", True):
                    deliveries.append(self._deliver_email(event_id, recipient, message, simulate))
        if "push" in selected:
            for subscription in subscriptions:
                if subscription.get("active", True):
                    deliveries.append(self._deliver_push(event_id, subscription, message, simulate))
        if "sms" in selected:
            for recipient in recipients:
                if recipient.get("active", True) and recipient.get("sms_enabled"):
                    deliveries.append(self._deliver_sms(event_id, recipient, message, simulate))
        for delivery in deliveries:
            delivery.update({
                "asset_id": asset["id"],
                "asset_name": asset["name"],
                "reason": clean_reason,
                "outage_at": event_time.isoformat(),
            })
        self.store.record_deliveries(deliveries)
        return {
            "event_id": event_id,
            "mode": "simulation" if simulate else "live",
            "asset": {"id": asset["id"], "name": asset["name"]},
            "reason": clean_reason,
            "audience": audience,
            "audience_id": audience_id,
            "occurred_at": event_time.isoformat(),
            "display_time": message["display_time"],
            "subject": message["subject"],
            "email_preview": message["email_body"],
            "push_preview": message["push_body"],
            "sms_preview": message["sms_body"],
            "deliveries": deliveries,
            "summary": {
                "total": len(deliveries),
                "simulated": sum(item["status"] == "simulated" for item in deliveries),
                "sent": sum(item["status"] == "sent" for item in deliveries),
                "failed": sum(item["status"] == "failed" for item in deliveries),
            },
        }

    def transition_asset(self, asset: dict, status: str, reason: str, occurred_at=None) -> dict:
        normalized_status = status.strip().lower()
        if normalized_status not in {"operational", "offline", "maintenance"}:
            raise ValueError("Status must be operational, offline, or maintenance")
        if normalized_status == "offline" and not reason.strip():
            raise ValueError("A reason for the downtime is required")
        if normalized_status == "offline" and not self.live_send_enabled():
            raise ValueError("Live alert delivery is disabled; set ALERT_LIVE_SEND_ENABLED=true")
        previous = self.store.set_asset_state(asset["id"], normalized_status) or asset.get("status", "operational")
        result = {
            "asset": {"id": asset["id"], "name": asset["name"]},
            "previous_status": previous,
            "status": normalized_status,
            "notification": None,
        }
        if normalized_status == "offline" and previous != "offline":
            result["notification"] = self.notify_offline(asset, reason, occurred_at)
        return result

    @staticmethod
    def _message(asset: dict, reason: str, event_time: datetime, event_id: str) -> dict:
        display_time = event_time.strftime("%A, %d %B %Y at %H:%M CAT")
        location = ", ".join(
            str(asset.get(key, "")).strip()
            for key in ("district", "province")
            if str(asset.get(key, "")).strip()
        )
        subject = f"{ALERT_BRAND} wind asset offline: {asset['name']}"
        push_body = f"{asset['name']} is OFFLINE / UNAVAILABLE. {display_time}. Reason: {reason}"
        sms_body = f"{ALERT_BRAND} ALERT: {asset['name']} is OFFLINE / UNAVAILABLE. {display_time}. Reason: {reason}"
        email_body = (
            f"{ALERT_BRAND} Wind Asset Unavailability Alert\n\n"
            f"Asset: {asset['name']}\n"
            "Status: OFFLINE / UNAVAILABLE\n"
            f"Date and time: {display_time}\n"
            f"Location: {location or 'Not recorded'}\n"
            f"Reason for downtime: {reason}\n\n"
            "This operational alert was generated by the Wind Turbine Monitoring System."
        )
        return {
            "display_time": display_time,
            "subject": subject,
            "email_body": email_body,
            "push_body": push_body,
            "sms_body": sms_body,
            "push_payload": {
                "title": subject,
                "body": push_body,
                "icon": "/zesa-logo.png",
                "badge": "/zesa-logo.png",
                "tag": f"wind-outage-{asset['id']}-{event_id}",
                "url": "/admin",
            },
        }

    def _deliver_email(self, event_id: str, recipient: dict, message: dict, simulate: bool) -> dict:
        item = self._delivery_item(event_id, recipient["id"], recipient["name"], "email", recipient["email"], simulate)
        if not simulate:
            try:
                self._send_email(recipient["email"], message["subject"], message["email_body"])
                item["status"] = "sent"
            except Exception as error:
                item.update({"status": "failed", "error": str(error)[:240]})
        return item

    def _deliver_push(self, event_id: str, subscription: dict, message: dict, simulate: bool) -> dict:
        item = self._delivery_item(event_id, subscription["id"], subscription["name"], "push", subscription["name"], simulate)
        if not simulate:
            try:
                self._send_push(subscription, message["push_payload"])
                item["status"] = "sent"
            except Exception as error:
                item.update({"status": "failed", "error": str(error)[:240]})
                if isinstance(error, WebPushException) and getattr(error, "response", None) is not None:
                    if error.response.status_code in {404, 410}:
                        self.store.update_push_subscription(subscription["id"], active=False)
        return item

    def _deliver_sms(self, event_id: str, recipient: dict, message: dict, simulate: bool) -> dict:
        item = self._delivery_item(event_id, recipient["id"], recipient["name"], "sms", recipient["phone"], simulate)
        if not simulate:
            try:
                self._send_sms(recipient["phone"], message["sms_body"])
                item["status"] = "sent"
            except Exception as error:
                item.update({"status": "failed", "error": str(error)[:240]})
        return item

    @staticmethod
    def _delivery_item(event_id: str, target_id: str, name: str, channel: str, destination: str, simulate: bool) -> dict:
        return {
            "id": uuid4().hex,
            "event_id": event_id,
            "recipient_id": target_id,
            "recipient_name": name,
            "channel": channel,
            "destination": destination,
            "status": "simulated" if simulate else "pending",
            "created_at": now_harare().isoformat(),
            "error": "",
        }

    @staticmethod
    def _send_email(destination: str, subject: str, body: str) -> None:
        sender = os.getenv("GMAIL_SMTP_USER", "").strip()
        password = os.getenv("GMAIL_SMTP_APP_PASSWORD", "").strip()
        if not sender or not password:
            raise RuntimeError("Gmail SMTP is not configured")
        message = EmailMessage()
        message["From"] = sender
        message["To"] = destination
        message["Subject"] = subject
        message.set_content(body)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15, context=secure_tls_context()) as client:
            client.login(sender, password)
            client.send_message(message)

    @staticmethod
    def _send_push(subscription: dict, payload: dict) -> None:
        private_key = os.getenv("VAPID_PRIVATE_KEY", "").strip()
        subject = os.getenv("VAPID_SUBJECT", "").strip()
        if not private_key or not os.getenv("VAPID_PUBLIC_KEY", "").strip() or not subject:
            raise RuntimeError("Browser Web Push is not configured")
        webpush(
            subscription_info={"endpoint": subscription["endpoint"], "keys": subscription["keys"]},
            data=json.dumps(payload, separators=(",", ":")),
            vapid_private_key=private_key,
            vapid_claims={"sub": subject},
            ttl=600,
            timeout=15,
        )

    @staticmethod
    def _send_sms(destination: str, body: str) -> None:
        api_key = os.getenv("TEXTBEE_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("TextBee is not configured")
        payload: dict[str, object] = {"recipients": [destination], "message": body}
        device_id = os.getenv("TEXTBEE_DEVICE_ID", "").strip()
        if device_id:
            payload["deviceId"] = device_id
        sim_id = os.getenv("TEXTBEE_SIM_SUBSCRIPTION_ID", "").strip()
        if sim_id:
            try:
                payload["simSubscriptionId"] = int(sim_id)
            except ValueError as error:
                raise RuntimeError("TEXTBEE_SIM_SUBSCRIPTION_ID must be an integer") from error
        request = Request(
            f"{textbee_api_root()}/gateway/send-sms",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "x-api-key": api_key,
                "Content-Type": "application/json",
                "User-Agent": "ZETDC-WTMS/1.0",
            },
            method="POST",
        )
        with open_https(request, timeout=15, allowed_host=urlparse(textbee_api_root()).hostname) as response:
            if response.status >= 300:
                raise RuntimeError(f"TextBee returned HTTP {response.status}")


alert_store = AlertStore()
alert_service = AlertService(alert_store)
