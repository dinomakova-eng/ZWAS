"""Bounded, certificate-verified HTTPS for external data and SMS providers."""

from __future__ import annotations

import json
import ssl
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener


MAX_JSON_BYTES = 24 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        # A provider redirect could downgrade TLS or send credentials to a new host.
        return None


def open_https(request: Request, timeout: int, allowed_host: str):
    address = urlsplit(request.full_url)
    if (address.scheme != "https" or address.hostname != allowed_host
            or address.username or address.password or address.fragment):
        raise ValueError("Outbound request must use the approved HTTPS provider")
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return build_opener(HTTPSHandler(context=context), NoRedirect()).open(request, timeout=timeout)


def read_https_json(request: Request, timeout: int, allowed_host: str, max_bytes: int = MAX_JSON_BYTES):
    with open_https(request, timeout, allowed_host) as response:
        raw = response.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("Provider response exceeds the allowed size")
    return json.loads(raw.decode("utf-8"))
