from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit, urlunsplit


CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 15
MAX_REDIRECTS = 3
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_EXTRACTED_TEXT = 20_000
MAX_TITLE_CHARS = 200
_ALLOWED_SCHEMES = {"http", "https"}
_ALLOWED_PORTS = {80, 443}
_METADATA_IPS = {"169.254.169.254"}
_LOCALHOST_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}


class NetworkSafetyError(ValueError):
    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


@dataclass(frozen=True)
class SafeUrl:
    url: str
    scheme: str
    host: str
    port: int
    path_and_query: str
    resolved_ip: str
    resolved_ips: tuple[str, ...]


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, *, resolved_ip: str, port: int, timeout: float):
        super().__init__(host, port=port, timeout=timeout)
        self._resolved_ip = resolved_ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._resolved_ip, self.port), self.timeout, self.source_address)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, *, resolved_ip: str, port: int, timeout: float):
        super().__init__(
            host,
            port=port,
            timeout=timeout,
            context=ssl.create_default_context(),
        )
        self._resolved_ip = resolved_ip

    def connect(self) -> None:
        sock = socket.create_connection((self._resolved_ip, self.port), self.timeout, self.source_address)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _HTMLTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in {"script", "style", "noscript"}:
            self._skip_depth += 1
        if lower == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in {"script", "style", "noscript"} and self._skip_depth > 0:
            self._skip_depth -= 1
        if lower == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        value = " ".join(str(data or "").split())
        if not value:
            return
        if self._in_title:
            self.title_parts.append(value)
        if self._skip_depth == 0:
            self.text_parts.append(value)


def _blocked(code: str, reason: str) -> NetworkSafetyError:
    return NetworkSafetyError(code, reason)


def _validate_ip(ip_text: str) -> None:
    if ip_text in _METADATA_IPS:
        raise _blocked("private_network_target", "metadata IP is not allowed")
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError as exc:
        raise _blocked("invalid_resolved_ip", f"invalid resolved IP: {ip_text}") from exc
    if (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
        or ip.is_reserved
    ):
        raise _blocked("private_network_target", f"resolved IP is not public: {ip_text}")


def _resolve_host(
    host: str,
    port: int,
    *,
    resolver: Callable[..., list[tuple[Any, ...]]] | None = None,
) -> tuple[str, ...]:
    resolver_fn = resolver or socket.getaddrinfo
    try:
        records = resolver_fn(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise _blocked("dns_resolution_failed", f"DNS resolution failed for host: {host}") from exc
    ips: list[str] = []
    for record in records:
        sockaddr = record[4]
        if not sockaddr:
            continue
        ip_text = str(sockaddr[0])
        if ip_text not in ips:
            ips.append(ip_text)
    if not ips:
        raise _blocked("dns_resolution_failed", f"DNS returned no addresses for host: {host}")
    for ip_text in ips:
        _validate_ip(ip_text)
    return tuple(ips)


def validate_public_url(
    url: str,
    *,
    resolver: Callable[..., list[tuple[Any, ...]]] | None = None,
) -> SafeUrl:
    raw = str(url or "").strip()
    if not raw:
        raise _blocked("url_required", "url is required")
    try:
        parsed = urlsplit(raw)
    except ValueError as exc:
        raise _blocked("url_invalid", "url is invalid") from exc
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise _blocked("scheme_not_allowed", "only http and https URLs are allowed")
    if not parsed.hostname:
        raise _blocked("host_required", "url host is required")
    if parsed.username or parsed.password:
        raise _blocked("credentials_not_allowed", "URL credentials are not allowed")
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in _LOCALHOST_NAMES or host.endswith(".localhost"):
        raise _blocked("localhost_not_allowed", "localhost names are not allowed")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise _blocked("port_invalid", "url port is invalid") from exc
    if port not in _ALLOWED_PORTS:
        raise _blocked("port_not_allowed", "only ports 80 and 443 are allowed")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        resolved_ips = _resolve_host(host, port, resolver=resolver)
    else:
        _validate_ip(host)
        resolved_ips = (host,)
    path = parsed.path or "/"
    path_and_query = path + (f"?{parsed.query}" if parsed.query else "")
    normalized = urlunsplit((scheme, parsed.netloc, path, parsed.query, ""))
    return SafeUrl(
        url=normalized,
        scheme=scheme,
        host=host,
        port=port,
        path_and_query=path_and_query,
        resolved_ip=resolved_ips[0],
        resolved_ips=resolved_ips,
    )


def _read_limited(response: http.client.HTTPResponse, max_bytes: int) -> tuple[bytes, bool]:
    remaining = max_bytes + 1
    chunks: list[bytes] = []
    while remaining > 0:
        chunk = response.read(min(64 * 1024, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    data = b"".join(chunks)
    truncated = len(data) > max_bytes
    return data[:max_bytes], truncated


def _decode_text(data: bytes, content_type: str) -> str:
    match = re.search(r"charset=([^;]+)", content_type, re.IGNORECASE)
    charset = (match.group(1).strip("\"' ") if match else "utf-8") or "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _extract_html_text(text: str) -> tuple[str, str]:
    parser = _HTMLTextExtractor()
    parser.feed(text)
    title = " ".join(parser.title_parts).strip()[:MAX_TITLE_CHARS]
    body = "\n".join(parser.text_parts).strip()
    body = re.sub(r"\n{3,}", "\n\n", body)
    return title, body[:MAX_EXTRACTED_TEXT]


def _plain_text(text: str) -> str:
    compact = re.sub(r"\n{3,}", "\n\n", text.strip())
    return compact[:MAX_EXTRACTED_TEXT]


def fetch_public_url(
    url: str,
    *,
    resolver: Callable[..., list[tuple[Any, ...]]] | None = None,
    max_redirects: int = MAX_REDIRECTS,
    max_response_bytes: int = MAX_RESPONSE_BYTES,
) -> dict[str, Any]:
    current_url = url
    redirects: list[str] = []
    for _idx in range(max_redirects + 1):
        safe = validate_public_url(current_url, resolver=resolver)
        conn_cls = _PinnedHTTPSConnection if safe.scheme == "https" else _PinnedHTTPConnection
        conn = conn_cls(
            safe.host,
            resolved_ip=safe.resolved_ip,
            port=safe.port,
            timeout=CONNECT_TIMEOUT_SECONDS,
        )
        try:
            host_header = safe.host
            default_port = 443 if safe.scheme == "https" else 80
            if safe.port != default_port:
                host_header = f"{host_header}:{safe.port}"
            conn.request(
                "GET",
                safe.path_and_query,
                headers={
                    "Host": host_header,
                    "User-Agent": "yxdp2-tool-runtime-web-fetch/1.0",
                    "Accept": "text/html,text/plain,application/pdf;q=0.8,*/*;q=0.1",
                },
            )
            response = conn.getresponse()
            status_code = int(response.status)
            location = response.getheader("Location")
            if status_code in {301, 302, 303, 307, 308} and location:
                if len(redirects) >= max_redirects:
                    raise _blocked("too_many_redirects", "too many redirects")
                current_url = urljoin(safe.url, location)
                redirects.append(current_url)
                continue
            content_type = (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
            full_content_type = response.getheader("Content-Type") or content_type
            data, truncated = _read_limited(response, max_response_bytes)
        finally:
            conn.close()

        if content_type in {"text/html", "application/xhtml+xml"} or not content_type:
            raw_text = _decode_text(data, full_content_type)
            title, extracted = _extract_html_text(raw_text)
        elif content_type.startswith("text/"):
            raw_text = _decode_text(data, full_content_type)
            title, extracted = "", _plain_text(raw_text)
        elif content_type == "application/pdf":
            return {
                "ok": True,
                "url": url,
                "final_url": safe.url,
                "status_code": status_code,
                "content_type": content_type,
                "title": "",
                "text": "",
                "truncated": truncated,
                "redirects": redirects,
                "warning": "pdf_full_text_not_supported",
                "bytes_read": len(data),
            }
        else:
            return {
                "ok": False,
                "error": "unsupported_content_type",
                "reason": f"unsupported content type: {content_type or 'unknown'}",
                "url": url,
                "final_url": safe.url,
                "status_code": status_code,
                "content_type": content_type,
            }
        return {
            "ok": True,
            "url": url,
            "final_url": safe.url,
            "status_code": status_code,
            "content_type": content_type or "text/html",
            "title": title,
            "text": extracted,
            "truncated": truncated or len(extracted) >= MAX_EXTRACTED_TEXT,
            "redirects": redirects,
            "bytes_read": len(data),
        }
    raise _blocked("too_many_redirects", "too many redirects")
