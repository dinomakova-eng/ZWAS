from urllib.request import Request

import pytest

from app import secure_http


def test_external_requests_require_approved_https_host(monkeypatch):
    calls = []

    class Opener:
        def open(self, request, timeout):
            calls.append((request.full_url, timeout))
            return object()

    monkeypatch.setattr(secure_http, "build_opener", lambda *handlers: Opener())
    with pytest.raises(ValueError):
        secure_http.open_https(Request("http://api.open-meteo.com/v1/forecast"), 20, "api.open-meteo.com")
    with pytest.raises(ValueError):
        secure_http.open_https(Request("https://evil.example/data"), 20, "api.open-meteo.com")
    secure_http.open_https(Request("https://api.open-meteo.com/v1/forecast"), 20, "api.open-meteo.com")
    assert calls == [("https://api.open-meteo.com/v1/forecast", 20)]
    assert secure_http.NoRedirect().redirect_request(None, None, 302, "redirect", {}, "http://evil.example") is None


def test_provider_json_response_has_size_limit(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, size):
            return b"x" * size

    monkeypatch.setattr(secure_http, "open_https", lambda *_args, **_kwargs: Response())
    with pytest.raises(ValueError, match="exceeds"):
        secure_http.read_https_json(Request("https://api.open-meteo.com/data"), 20, "api.open-meteo.com", max_bytes=10)
