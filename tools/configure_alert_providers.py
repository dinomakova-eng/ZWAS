#!/usr/bin/env python3
"""Configure Gmail SMTP and generate browser Web Push VAPID credentials.

Secrets are written atomically to the ignored project .env with owner-only
permissions. Secret values are never printed or placed in shell history.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import os
import re
import smtplib
import ssl
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener


class NoProviderRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = PROJECT_ROOT / ".env"

# Keep the documented `python3 tools/configure_alert_providers.py ...` command
# working after the project environment has been prepared. The host Python on
# macOS does not necessarily include the backend's cryptography dependency.
try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
except ModuleNotFoundError as error:
    virtual_python = PROJECT_ROOT / "backend" / ".venv" / "bin" / "python"
    if (
        error.name == "cryptography"
        and virtual_python.exists()
        and Path(sys.executable) != virtual_python
    ):
        os.execv(str(virtual_python), [str(virtual_python), str(Path(__file__).resolve()), *sys.argv[1:]])
    raise

CONFIG_KEYS = (
    "ALERT_LIVE_SEND_ENABLED",
    "GMAIL_SMTP_USER",
    "GMAIL_SMTP_APP_PASSWORD",
    "VAPID_PRIVATE_KEY",
    "VAPID_PUBLIC_KEY",
    "VAPID_SUBJECT",
    "TEXTBEE_API_KEY",
    "TEXTBEE_BASE_URL",
    "TEXTBEE_DEVICE_ID",
    "TEXTBEE_SIM_SUBSCRIPTION_ID",
)
KEY_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def read_env(path: Path = ENV_PATH) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = KEY_LINE.match(line)
        if match:
            values[match.group(1)] = _unquote(line[match.end() :])
    return values


def write_env(values: dict[str, str], path: Path = ENV_PATH) -> None:
    """Upsert managed values while retaining unrelated dotenv settings."""
    original_lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    output: list[str] = []
    written: set[str] = set()
    for line in original_lines:
        match = KEY_LINE.match(line)
        key = match.group(1) if match else ""
        if key in values:
            if key not in written:
                output.append(f"{key}={values[key]}")
                written.add(key)
            continue
        output.append(line)
    if output and output[-1] != "":
        output.append("")
    for key in CONFIG_KEYS:
        if key in values and key not in written:
            output.append(f"{key}={values[key]}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name = ""
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=".env.", delete=False) as temporary:
            temporary.write("\n".join(output).rstrip() + "\n")
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_name = temporary.name
        os.chmod(temporary_name, 0o600)
        os.replace(temporary_name, path)
        os.chmod(path, 0o600)
    finally:
        if temporary_name and Path(temporary_name).exists():
            Path(temporary_name).unlink()


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def generate_vapid_keys() -> tuple[str, str]:
    private_key = ec.generate_private_key(ec.SECP256R1())
    private_value = private_key.private_numbers().private_value.to_bytes(32, "big")
    public_value = private_key.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return _b64url(private_value), _b64url(public_value)


def validate_vapid_pair(private_value: str, public_value: str) -> bool:
    try:
        raw_private = base64.urlsafe_b64decode(private_value + "=" * (-len(private_value) % 4))
        raw_public = base64.urlsafe_b64decode(public_value + "=" * (-len(public_value) % 4))
        if len(raw_private) != 32 or len(raw_public) != 65:
            return False
        private_key = ec.derive_private_key(int.from_bytes(raw_private, "big"), ec.SECP256R1())
        return private_key.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        ) == raw_public
    except (ValueError, TypeError):
        return False


def setup_push(path: Path = ENV_PATH, subject: str | None = None) -> None:
    current = read_env(path)
    private_value = current.get("VAPID_PRIVATE_KEY", "")
    public_value = current.get("VAPID_PUBLIC_KEY", "")
    if not validate_vapid_pair(private_value, public_value):
        private_value, public_value = generate_vapid_keys()
    contact = (subject or current.get("VAPID_SUBJECT") or "mailto:admin@localhost").strip()
    if not (contact.startswith("mailto:") or contact.startswith("https://")):
        raise ValueError("VAPID subject must be a mailto: or HTTPS contact URI")
    write_env(
        {
            "ALERT_LIVE_SEND_ENABLED": "true",
            "VAPID_PRIVATE_KEY": private_value,
            "VAPID_PUBLIC_KEY": public_value,
            "VAPID_SUBJECT": contact,
        },
        path,
    )
    print(f"Browser Web Push keys are configured in {path} (permissions: 0600).")
    print("Restart the backend, then enable notifications on each browser in Administration → Outage alerts.")


def configure_gmail(path: Path = ENV_PATH) -> None:
    current = read_env(path)
    print("Credentials stay in the local ignored .env file; the password prompt does not echo.")
    gmail_user = input(f"Gmail sender address [{current.get('GMAIL_SMTP_USER', '')}]: ").strip()
    gmail_user = (gmail_user or current.get("GMAIL_SMTP_USER", "")).lower()
    if not EMAIL_PATTERN.fullmatch(gmail_user):
        raise ValueError("Enter a valid Gmail or Google Workspace sender address")
    gmail_password = re.sub(r"\s", "", getpass.getpass("Google app password [Enter keeps stored value]: "))
    gmail_password = gmail_password or current.get("GMAIL_SMTP_APP_PASSWORD", "")
    if not re.fullmatch(r"[A-Za-z0-9]{16,64}", gmail_password):
        raise ValueError("Enter the 16-character Google app password")
    write_env(
        {
            "ALERT_LIVE_SEND_ENABLED": "true",
            "GMAIL_SMTP_USER": gmail_user,
            "GMAIL_SMTP_APP_PASSWORD": gmail_password,
        },
        path,
    )
    print(f"Gmail SMTP is configured in {path} (permissions: 0600). Restart the backend.")


def normalize_textbee_base_url(value: str) -> str:
    url = value.strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("TextBee base URL must be a credential-free HTTPS URL")
    return url if parsed.path.rstrip("/").endswith("/api/v1") else f"{url}/api/v1"


def configure_textbee(path: Path = ENV_PATH) -> None:
    current = read_env(path)
    print("Create a dedicated API key in the TextBee dashboard. The hidden prompt will not echo it.")
    api_key = getpass.getpass("TextBee API key [Enter keeps stored value]: ").strip()
    api_key = api_key or current.get("TEXTBEE_API_KEY", "")
    if not re.fullmatch(r"\S{16,512}", api_key):
        raise ValueError("Enter the complete TextBee API key (at least 16 characters, without spaces)")
    current_url = current.get("TEXTBEE_BASE_URL", "https://api.textbee.dev/api/v1")
    base_url = input(f"TextBee base URL [{current_url}]: ").strip() or current_url
    base_url = normalize_textbee_base_url(base_url)
    current_device = current.get("TEXTBEE_DEVICE_ID", "")
    device_id = input(f"TextBee device ID (optional) [{current_device}]: ").strip() or current_device
    current_sim = current.get("TEXTBEE_SIM_SUBSCRIPTION_ID", "")
    sim_id = input(f"Android SIM subscription ID (optional) [{current_sim}]: ").strip() or current_sim
    if sim_id and not sim_id.isdigit():
        raise ValueError("SIM subscription ID must be an integer")
    write_env(
        {
            "ALERT_LIVE_SEND_ENABLED": "true",
            "TEXTBEE_API_KEY": api_key,
            "TEXTBEE_BASE_URL": base_url,
            "TEXTBEE_DEVICE_ID": device_id,
            "TEXTBEE_SIM_SUBSCRIPTION_ID": sim_id,
        },
        path,
    )
    print(f"TextBee is configured in {path} (permissions: 0600).")
    print("Run the verify command before sending, then restart the backend.")


def configuration_status(values: dict[str, str]) -> tuple[bool, bool, bool]:
    gmail_ready = bool(values.get("GMAIL_SMTP_USER") and values.get("GMAIL_SMTP_APP_PASSWORD"))
    push_ready = bool(
        values.get("VAPID_SUBJECT")
        and validate_vapid_pair(values.get("VAPID_PRIVATE_KEY", ""), values.get("VAPID_PUBLIC_KEY", ""))
    )
    textbee_ready = bool(values.get("TEXTBEE_API_KEY"))
    return gmail_ready, push_ready, textbee_ready


def print_status(path: Path = ENV_PATH) -> int:
    values = read_env(path)
    gmail_ready, push_ready, textbee_ready = configuration_status(values)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0
    print(f"Gmail SMTP: {'configured' if gmail_ready else 'missing credentials'}")
    print(f"Browser Web Push: {'configured' if push_ready else 'missing or invalid VAPID keys'}")
    print(f"TextBee SMS: {'configured' if textbee_ready else 'missing API key'}")
    print(f"Live sending: {'enabled' if values.get('ALERT_LIVE_SEND_ENABLED', '').lower() == 'true' else 'disabled'}")
    print(f"Credential file permissions: {mode:04o}" if path.exists() else "Credential file: missing")
    return 0 if (push_ready or textbee_ready or gmail_ready) and mode == 0o600 else 1


def verify(path: Path = ENV_PATH) -> int:
    values = read_env(path)
    gmail_ready, push_ready, textbee_ready = configuration_status(values)
    if not any((gmail_ready, push_ready, textbee_ready)):
        print("No alert provider is configured.", file=sys.stderr)
        return 1
    if push_ready:
        print("Browser Web Push: VAPID public/private key pair is valid.")
    else:
        print("Browser Web Push: not configured.")
    if gmail_ready:
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15, context=tls_context()) as client:
                client.login(values["GMAIL_SMTP_USER"], values["GMAIL_SMTP_APP_PASSWORD"])
            print("Gmail SMTP: authenticated over certificate-validated TLS (no email sent).")
        except (OSError, smtplib.SMTPException) as error:
            print(f"Gmail SMTP verification failed: {error}", file=sys.stderr)
            return 1
    else:
        print("Gmail SMTP: not configured.")
    if textbee_ready:
        base_url = normalize_textbee_base_url(values.get("TEXTBEE_BASE_URL", "https://api.textbee.dev/api/v1"))
        request = Request(
            f"{base_url}/gateway/devices",
            headers={"x-api-key": values["TEXTBEE_API_KEY"], "User-Agent": "ZETDC-WTMS/1.0"},
            method="GET",
        )
        try:
            with build_opener(HTTPSHandler(context=tls_context()), NoProviderRedirect()).open(request, timeout=15) as response:
                payload = response.read(1_000_001)
                if len(payload) > 1_000_000:
                    raise RuntimeError("device response was too large")
                if response.status >= 300:
                    raise RuntimeError(f"HTTP {response.status}")
            if not payload:
                raise RuntimeError("device response was empty")
            response_payload = json.loads(payload)
            devices = response_payload.get("data") if isinstance(response_payload, dict) else None
            if not isinstance(devices, list):
                raise RuntimeError("device response did not contain a device list")
            enabled_devices = sum(device.get("enabled") is True for device in devices if isinstance(device, dict))
            if not devices:
                raise RuntimeError("API key accepted, but no Android device is paired")
            if not enabled_devices:
                raise RuntimeError(f"{len(devices)} Android device(s) paired, but none are enabled")
            print(
                "TextBee SMS: API key accepted over verified TLS; "
                f"{len(devices)} paired device(s), {enabled_devices} enabled (no SMS sent)."
            )
        except (json.JSONDecodeError, OSError, RuntimeError) as error:
            print(f"TextBee verification failed: {error}", file=sys.stderr)
            return 1
    else:
        print("TextBee SMS: not configured.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=("setup-push", "configure-gmail", "configure-textbee", "status", "verify"),
        nargs="?",
        default="setup-push",
    )
    parser.add_argument("--subject", help="VAPID contact URI, for example mailto:alerts@example.com")
    args = parser.parse_args()
    try:
        if args.command == "setup-push":
            setup_push(subject=args.subject)
            return 0
        if args.command == "configure-gmail":
            configure_gmail()
            return 0
        if args.command == "configure-textbee":
            configure_textbee()
            return 0
        if args.command == "status":
            return print_status()
        return verify()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
