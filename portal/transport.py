"""HTTPS transport. Sandbox startup supplies no approved network destinations."""

import http.client
import ipaddress
import re
import socket
import ssl
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from core.engine import need

APPROVED = {}  # provision out of band as tenant -> frozen set of exact URLs


def retry_seconds(header):
    if not header:
        return 0
    try:
        return max(
            0,
            min(
                86400 * 30,
                int(header)
                if header.isdecimal()
                else int(parsedate_to_datetime(header).timestamp() - time.time()) + 1,
            ),
        )
    except (TypeError, ValueError, OverflowError):
        return 0


def resolve(host):
    answers = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(x[4][0]) for x in answers]
    need(
        addresses
        and all(
            a.is_global
            and not a.is_multicast
            and not a.is_reserved
            and not getattr(a, "ipv4_mapped", None)
            for a in addresses
        ),
        "invalid_endpoint",
    )
    return str(addresses[0])


def send(tenant, url, body, headers):
    need(
        url in APPROVED.get(tenant, ())
        and re.fullmatch(r"https://[a-z0-9.-]+/[a-zA-Z0-9/_.-]*", url)
        and ".." not in url,
        "invalid_endpoint",
    )
    parsed = urlsplit(url)
    host = parsed.hostname
    address = resolve(host)
    conn = http.client.HTTPSConnection(host, 443, timeout=4)
    # Connect only to the checked numeric address. TLS validates the original hostname.
    try:
        with socket.create_connection((address, 443), timeout=4) as sock:
            conn.sock = ssl.create_default_context().wrap_socket(
                sock, server_hostname=host
            )
            conn.request(
                "POST",
                parsed.path,
                body=body,
                headers={"Content-Type": "application/json", **headers},
            )
            r = conn.getresponse()
            return (
                r.status,
                retry_seconds(r.getheader("Retry-After")),
                r.getheader("X-Jampa-Challenge", ""),
            )
    finally:
        conn.close()
