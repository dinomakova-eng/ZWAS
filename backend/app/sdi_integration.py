"""Disabled-by-default boundary for a future, server-verified SDI identity provider.

An implementation must validate the SDI session with SDI itself over verified TLS,
derive roles from the authoritative SDI response, and honor SDI revocation. Nothing
in this module accepts browser-supplied identity or role headers as proof.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from fastapi import Request, Response


@dataclass(frozen=True)
class VerifiedSdiProfile:
    subject: str
    username: str
    name: str
    role: Literal["admin", "user"]
    active: bool
    email: str = ""
    mfa_verified: bool = False

    def __post_init__(self) -> None:
        if (not isinstance(self.subject, str) or not 1 <= len(self.subject) <= 200
                or any(ord(char) < 32 for char in self.subject)):
            raise ValueError("SDI profile needs a stable subject")
        if (not isinstance(self.username, str) or not 1 <= len(self.username.strip()) <= 128
                or not isinstance(self.name, str) or not 1 <= len(self.name.strip()) <= 120
                or not isinstance(self.email, str) or len(self.email) > 200):
            raise ValueError("SDI profile has invalid display fields")
        if (self.role not in ("admin", "user") or not isinstance(self.active, bool)
                or not isinstance(self.mfa_verified, bool)):
            raise ValueError("SDI profile has invalid access fields")


class SdiIdentityProvider(Protocol):
    def verify_request(self, request: Request) -> VerifiedSdiProfile | None:
        """Return a profile only after server-side SDI session validation."""

    def logout(self, request: Request, response: Response) -> None:
        """End the verified SDI session or direct the client to SDI logout."""


class DisabledSdiIdentityProvider:
    def verify_request(self, request: Request) -> None:
        return None

    def logout(self, request: Request, response: Response) -> None:
        return None
