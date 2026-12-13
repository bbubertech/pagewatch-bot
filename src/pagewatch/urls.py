from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit, urlunsplit


class BadUrl(ValueError):
    pass


def clean_url(raw: str) -> str:
    """A public http(s) URL, or BadUrl with a reason a user can act on.

    Hostnames are checked as written, without resolving DNS: this keeps people from
    pointing the bot at localhost or the cloud metadata address by mistake.
    """
    text = raw.strip().strip("<>")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme not in {"http", "https"}:
        raise BadUrl("Only http and https addresses can be watched.")
    host = (parts.hostname or "").lower()
    if not host or "." not in host:
        raise BadUrl("That does not look like a web address.")
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        raise BadUrl("Local addresses cannot be watched.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip and (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved):
        raise BadUrl("Private network addresses cannot be watched.")
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", parts.query, ""))
