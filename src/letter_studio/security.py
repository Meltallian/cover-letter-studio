from __future__ import annotations

import hmac
import ipaddress
import re
import socket
import unicodedata
from functools import lru_cache
from urllib.parse import urlparse

import jwt
from fastapi import HTTPException, Request, status

from letter_studio.config import EnvSettings

_LETTER_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class UnsafeUrlError(ValueError):
    """Raised when an external URL fails SSRF or scheme validation."""


def validate_letter_id(letter_id: str) -> str:
    if not _LETTER_ID_RE.match(letter_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid letter ID format",
        )
    return letter_id


def sanitize_filename_part(value: str, fallback: str = "letter", max_len: int = 64) -> str:
    normalized = unicodedata.normalize("NFKD", value.strip())
    ascii_only = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    ascii_only = ascii_only.encode("ascii", "ignore").decode("ascii")
    cleaned = _SAFE_FILENAME_RE.sub("_", ascii_only)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_.")
    return cleaned[:max_len].strip("_.") or fallback


def _is_forbidden_ip(ip_str: str) -> bool:
    addr = ipaddress.ip_address(ip_str)
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    )


def validate_external_url(url: str) -> str:
    """Validate HTTP(S) URL and reject private/loopback/link-local targets (SSRF defense)."""
    cleaned = (url or "").strip()
    if not cleaned or len(cleaned) > 2048 or any(ord(ch) < 32 for ch in cleaned):
        raise UnsafeUrlError("Invalid URL format.")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise UnsafeUrlError("Only http:// and https:// URLs are supported.")

    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local") or host.endswith(".internal"):
        raise UnsafeUrlError("Internal hostnames are not allowed.")

    try:
        if _is_forbidden_ip(host):
            raise UnsafeUrlError("Target IP address is not publicly routable.")
        return cleaned
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(
            host,
            parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise UnsafeUrlError(f"Could not resolve hostname: {host}") from exc

    if not infos:
        raise UnsafeUrlError(f"Could not resolve hostname: {host}")

    for info in infos:
        ip_str = info[4][0]
        if _is_forbidden_ip(ip_str):
            raise UnsafeUrlError("Target resolves to a non-public IP address.")

    return cleaned


@lru_cache(maxsize=4)
def _get_cf_jwk_client(certs_url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(certs_url, cache_keys=True)


def verify_cf_access_jwt(token: str, settings: EnvSettings) -> str | None:
    if not settings.cf_access_enabled:
        return None
    team = (settings.cf_access_team_domain or "").strip().rstrip("/")
    issuer = team if team.startswith("https://") else f"https://{team}.cloudflareaccess.com"
    certs_url = f"{issuer}/cdn-cgi/access/certs"
    aud = (settings.cf_access_aud or "").strip()

    try:
        jwk_client = _get_cf_jwk_client(certs_url)
        signing_key = jwk_client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=aud,
            issuer=issuer,
        )
    except Exception:
        return None

    email = str(claims.get("email") or "").strip().lower()
    allowed = (settings.allowed_cf_email or "").strip().lower()
    if allowed and email != allowed:
        return None
    return email or "cf-access-user"


def authenticate_request(request: Request, settings: EnvSettings) -> str:
    """Fail-closed authentication supporting Cloudflare Access JWT or Bearer API_TOKEN."""
    expected = settings.api_token_value
    auth_header = request.headers.get("Authorization", "")
    provided_token = ""
    if auth_header.lower().startswith("bearer "):
        provided_token = auth_header[7:].strip()
    elif request.headers.get("X-API-Token"):
        provided_token = request.headers.get("X-API-Token", "").strip()

    if expected and provided_token and hmac.compare_digest(provided_token, expected):
        return "api-token"

    cf_jwt = request.headers.get("Cf-Access-Jwt-Assertion", "").strip()
    if cf_jwt and settings.cf_access_enabled:
        principal = verify_cf_access_jwt(cf_jwt, settings)
        if principal:
            return principal

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized: valid Bearer API token or Cloudflare Access assertion required.",
    )
