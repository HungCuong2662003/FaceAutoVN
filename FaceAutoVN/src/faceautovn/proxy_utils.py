# -*- coding: utf-8 -*-
"""Shared proxy parsing, formatting, and rotating-provider resolution helpers."""

from __future__ import annotations

import re
import secrets
from urllib.parse import urlparse
import requests

_PROVIDER_PREFIXES = ("kiot", "kiot-socks5", "ww", "tm", "tm-socks5", "shoplike")


def mask_secret(text: str, secret: str) -> str:
    """Replace sensitive key substrings in log/error strings."""
    if not text or not secret:
        return text
    return str(text).replace(secret, "***")


def parse_proxy_endpoint(raw: str) -> dict | None:
    """Parse HTTP/SOCKS5 proxy strings into {scheme, host, port, user, pwd} or None for API keys."""
    if not raw:
        return None
    s = raw.strip()
    if not s:
        return None

    lower = s.lower()
    if any(lower.startswith(f"{p}:") for p in _PROVIDER_PREFIXES):
        return None

    scheme = "http"
    body = s
    if lower.startswith("socks5://"):
        scheme = "socks5"
        body = s[9:]
    elif lower.startswith("socks5:"):
        scheme = "socks5"
        body = s[7:]
    elif lower.startswith("https://"):
        scheme = "http"
        body = s[8:]
    elif lower.startswith("http://"):
        scheme = "http"
        body = s[7:]
    elif lower.startswith("http:"):
        scheme = "http"
        body = s[5:]

    body = body.strip().rstrip("/")
    if not body:
        return None

    if "@" in body:
        parsed_url = urlparse(f"{scheme}://{body}")
        host = parsed_url.hostname or ""
        port = str(parsed_url.port or "")
        user = parsed_url.username or ""
        pwd = parsed_url.password or ""
        if host and port.isdigit() and 1 <= int(port) <= 65535:
            return {"scheme": scheme, "host": host, "port": port, "user": user, "pwd": pwd}
        return None

    parts = [p.strip() for p in body.split(":")]
    if len(parts) >= 2 and parts[0] and parts[1].isdigit() and 1 <= int(parts[1]) <= 65535:
        host = parts[0]
        port = parts[1]
        user = parts[2] if len(parts) >= 4 else ""
        pwd = ":".join(parts[3:]) if len(parts) >= 4 else ""
        return {"scheme": scheme, "host": host, "port": port, "user": user, "pwd": pwd}

    return None


def format_proxy_endpoint(parsed: dict) -> str:
    """Format parsed proxy endpoint back to string compatible with Postern setup."""
    if not parsed:
        return ""
    host = parsed.get("host", "")
    port = parsed.get("port", "")
    user = parsed.get("user", "")
    pwd = parsed.get("pwd", "")
    base = f"{host}:{port}:{user}:{pwd}" if user else f"{host}:{port}"
    if parsed.get("scheme") == "socks5":
        return f"socks5://{base}"
    return base


def _detect_provider(entry: str) -> tuple[str, str, str]:
    """Return (provider, scheme_pref, key) for a rotating proxy key entry."""
    s = entry.strip()
    lower = s.lower()
    if lower.startswith("kiot-socks5:"):
        return "kiot", "socks5", s.split(":", 1)[1].strip()
    if lower.startswith("kiot:"):
        return "kiot", "http", s.split(":", 1)[1].strip()
    if lower.startswith("tm-socks5:"):
        return "tm", "socks5", s.split(":", 1)[1].strip()
    if lower.startswith("tm:"):
        return "tm", "http", s.split(":", 1)[1].strip()
    if lower.startswith("ww:"):
        return "ww", "http", s.split(":", 1)[1].strip()
    if lower.startswith("shoplike:"):
        return "shoplike", "http", s.split(":", 1)[1].strip()
    if s.startswith("UK-"):
        return "ww", "http", s
    return "kiot", "http", s


def resolve_proxy_entry(entry: str, timeout: int = 8) -> str:
    """Resolve a direct proxy endpoint or rotating provider API key into host:port[:user:pass]."""
    if not entry or not entry.strip():
        return ""

    parsed = parse_proxy_endpoint(entry)
    if parsed:
        user = parsed.get("user", "")
        host_l = (parsed.get("host") or "").lower()
        port_s = str(parsed.get("port") or "")
        sid = f"fvn{secrets.token_hex(4)}"

        if re.search(r"sessid\.auto\b", user, flags=re.IGNORECASE):
            updated = dict(parsed)
            updated["user"] = re.sub(r"sessid\.auto\b", f"sessid.{sid}", user, flags=re.IGNORECASE)
            return format_proxy_endpoint(updated)

        if "dataimpulse.com" in host_l and user and "sessid." not in user.lower() and port_s in ("823", "824"):
            updated = dict(parsed)
            updated["user"] = f"{user};sessid.{sid}" if "__" in user else f"{user}__sessid.{sid}"
            return format_proxy_endpoint(updated)

        if user.lower().endswith("-auto"):
            updated = dict(parsed)
            updated["user"] = f"{user[:-5]}-{secrets.randbelow(90000) + 10000}"
            return format_proxy_endpoint(updated)
        return format_proxy_endpoint(parsed)

    provider, scheme_pref, key = _detect_provider(entry)
    if not key:
        return ""

    try:
        if provider == "kiot":
            res = requests.get(f"https://api.kiotproxy.com/api/v1/proxies/new?key={key}", timeout=timeout).json()
            code = res.get("code")
            msg = str(res.get("message", ""))
            if code == 40001031 or "hết hạn" in msg.lower():
                print("⚠️ [LỖI KIOTPROXY] Key Proxy đã hết hạn!")
                return ""
            data = res.get("data") or {}
            px = data.get("socks5") if scheme_pref == "socks5" else data.get("http")
            if not px:
                r2 = requests.get(f"https://api.kiotproxy.com/api/v1/proxies/current?key={key}", timeout=timeout).json()
                data2 = r2.get("data") or {}
                px = data2.get("socks5") if scheme_pref == "socks5" else data2.get("http")
            if px and scheme_pref == "socks5" and not str(px).lower().startswith("socks5://"):
                return f"socks5://{px}"
            return px or ""

        if provider == "tm":
            res = requests.post("https://tmproxy.com/api/proxy/get-new-proxy", json={"api_key": key}, timeout=timeout).json()
            data = res.get("data") or {}
            px = data.get("socks5") if scheme_pref == "socks5" else data.get("https")
            if not px:
                r2 = requests.post("https://tmproxy.com/api/proxy/get-current-proxy", json={"api_key": key}, timeout=timeout).json()
                data2 = r2.get("data") or {}
                px = data2.get("socks5") if scheme_pref == "socks5" else data2.get("https")
            if px and scheme_pref == "socks5" and not str(px).lower().startswith("socks5://"):
                return f"socks5://{px}"
            return px or ""

        if provider == "ww":
            res = requests.get(f"https://wwproxy.com/api/client/proxy/available?key={key}&provinceId=-1", timeout=timeout).json()
            px = (res.get("data") or {}).get("proxy")
            if not px:
                r2 = requests.get(f"https://wwproxy.com/api/client/proxy/current?key={key}", timeout=timeout).json()
                px = (r2.get("data") or {}).get("proxy")
            return px or ""

        if provider == "shoplike":
            res = requests.get(f"http://proxy.shoplike.vn/Api/getNewProxy?access_token={key}", timeout=timeout).json()
            px = (res.get("data") or {}).get("proxy")
            if not px:
                r2 = requests.get(f"http://proxy.shoplike.vn/Api/getCurrentProxy?access_token={key}", timeout=timeout).json()
                px = (r2.get("data") or {}).get("proxy")
            return px or ""
    except Exception as exc:
        print(f"⚠️ Lỗi gọi API Proxy ({provider}): {mask_secret(str(exc), key)}")

    return ""


def redact_proxy_for_log(proxy_str: str) -> str:
    """Return a log-safe representation of a proxy endpoint without exposing passwords."""
    if not proxy_str:
        return ""
    parsed = parse_proxy_endpoint(proxy_str)
    if not parsed:
        return "***"
    if parsed.get("pwd"):
        user = parsed.get("user", "")
        user_info = f" (user={user})" if user else ""
        return f"{parsed['scheme']}://{parsed['host']}:{parsed['port']}{user_info}"
    return format_proxy_endpoint(parsed)
