"""Bounded HTTP/1.1 reuse, per-client DNS policy and compressed response bytes."""

import base64
from dataclasses import dataclass
import http.client
import socket
import ssl
import time
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, getproxies_environment, proxy_bypass_environment
import zlib

from vie.core.errors import AppError, ExitCode


@dataclass
class Response:
    status: int
    headers: object
    body: bytes


def decode_body(raw: bytes, encoding: str, limit: int) -> bytes:
    encoding = encoding.strip().lower()
    if encoding in {"", "identity"}:
        return raw
    if encoding not in {"gzip", "deflate"}:
        raise AppError("http_encoding", "Content-Encoding API tidak didukung; hanya gzip/deflate/identity.", ExitCode.NETWORK)
    modes = [16 + zlib.MAX_WBITS] if encoding == "gzip" else [zlib.MAX_WBITS, -zlib.MAX_WBITS]
    for mode in modes:
        decoder = zlib.decompressobj(mode)
        try:
            decoded = decoder.decompress(raw, limit + 1)
        except zlib.error:
            continue
        if len(decoded) > limit or decoder.unconsumed_tail:
            raise AppError("response_too_large", "Response API setelah dekompresi melebihi batas ukuran.", ExitCode.NETWORK)
        if decoder.eof and not decoder.unused_data:
            return decoded
    raise AppError("http_compression", "Body kompresi API rusak atau tidak lengkap.", ExitCode.NETWORK)


def header_size(status, reason, headers):
    # Parsed HTTP headers do not preserve original whitespace/framing.
    return len(f"HTTP/1.1 {status} {reason}\r\n".encode("latin-1", "replace")) + sum(
        len(f"{key}: {value}\r\n".encode("latin-1", "replace")) for key, value in headers.items()) + 2


def read_body(response, config, usage, metric, *, clock, stop, set_timeout=None):
    chunks, size = [], 0
    usage.phase(metric, "body")
    started = clock()
    while True:
        remaining = stop - clock()
        if remaining <= 0:
            raise TimeoutError
        if set_timeout is not None:
            set_timeout(remaining)
        reader = getattr(response, "read1", response.read)
        chunk = reader(min(65536, config.max_response_bytes + 1 - size))
        if not chunk:
            if getattr(response, "length", None) not in {None, 0}:
                raise http.client.IncompleteRead(b"", response.length)
            break
        size += len(chunk)
        usage.add(metric, received=len(chunk), encoded=len(chunk))
        if size > config.max_response_bytes:
            raise AppError("response_too_large", "Body API terkompresi melebihi batas ukuran.", ExitCode.NETWORK)
        chunks.append(chunk)
    metric.timings["body"] = clock() - started
    metric.complete = True
    return b"".join(chunks)


class Resolver:
    def __init__(self, config, *, clock=time.monotonic, lookup=socket.getaddrinfo, socket_factory=socket.socket):
        self.config, self.clock, self.lookup, self.socket_factory = config, clock, lookup, socket_factory
        self.cache = {}

    def connect(self, address, timeout, source_address, *, usage, metric, stop):
        host, port = address
        policy = self.config.http_address_family
        families = [socket.AF_INET, socket.AF_INET6] if policy == "auto" else [socket.AF_INET if policy == "ipv4" else socket.AF_INET6]
        last_error = None
        for family in families:
            if self.clock() >= stop:
                break
            key = (host, port, family)
            usage.phase(metric, "dns")
            started = self.clock()
            try:
                cached = self.cache.get(key)
                if cached and cached[0] > self.clock():
                    addresses = cached[1]
                else:
                    values = self.lookup(host, port, family, socket.SOCK_STREAM)
                    addresses = list(dict.fromkeys(value for value in values if value[0] == family))
                    self.cache[key] = (self.clock() + 60, addresses)
            except socket.gaierror as error:
                last_error = error
                continue
            finally:
                metric.timings["dns"] = metric.timings.get("dns", 0.0) + self.clock() - started
            # A successful DNS lookup should not be thrown away merely because
            # the resolver itself was slow. The overall request still bounds it.
            connect_stop = min(stop, self.clock() + self.config.http_connect_timeout)
            for index, (af, kind, protocol, _, sockaddr) in enumerate(addresses):
                remaining = connect_stop - self.clock()
                if remaining <= 0:
                    break
                usage.phase(metric, "tcp")
                started = self.clock()
                sock = None
                try:
                    sock = self.socket_factory(af, kind, protocol)
                    budget = min(remaining, max(0.25, remaining / (len(addresses) - index)))
                    sock.settimeout(budget)
                    if source_address:
                        sock.bind(source_address)
                    sock.connect(sockaddr)
                    sock.settimeout(max(0.001, min(self.config.http_connect_timeout, stop - self.clock())))
                    metric.ip_family = "IPv4" if af == socket.AF_INET else "IPv6"
                    usage.phase(metric, "tls_or_tunnel")
                    return sock
                except OSError as error:
                    last_error = error
                    if sock is not None:
                        sock.close()
                finally:
                    metric.timings["tcp"] = metric.timings.get("tcp", 0.0) + self.clock() - started
            self.cache.pop(key, None)
        if last_error is not None:
            raise last_error
        raise socket.timeout("connect budget exhausted")


class ObservedHTTPSConnection(http.client.HTTPSConnection):
    """Keep stdlib TLS/SNI/CONNECT logic; scope the resolver to this connection."""

    def attach(self, resolver, usage, metric, stop):
        self.resolver, self.usage, self.metric, self.stop = resolver, usage, metric, stop
        self._create_connection = self._connect_socket

    def _connect_socket(self, address, timeout, source_address):
        return self.resolver.connect(address, timeout, source_address,
                                     usage=self.usage, metric=self.metric, stop=self.stop)

    def connect(self):
        started = self.resolver.clock()
        self._connecting = True
        try:
            super().connect()
        finally:
            self._connecting = False
            elapsed = self.resolver.clock() - started
            self.metric.timings["tls_or_tunnel"] = max(0.0, elapsed - self.metric.timings.get("dns", 0) - self.metric.timings.get("tcp", 0))

    def send(self, data):
        if self.sock is None:
            self.connect()
        remaining = self.stop - self.resolver.clock()
        if getattr(self, "_connecting", False):
            remaining = min(remaining, self.resolver.config.http_connect_timeout)
        self.sock.settimeout(max(0.001, remaining))
        self.usage.phase(self.metric, "send")
        super().send(data)
        if isinstance(data, (bytes, bytearray, memoryview)):
            self.usage.add(self.metric, sent=len(data))


class PersistentTransport:
    def __init__(self, origin, config, usage, *, environ=None, clock=time.monotonic,
                 ssl_context=None, resolver=None, connection_factory=ObservedHTTPSConnection):
        self.origin, self.config, self.usage, self.clock = urlsplit(origin), config, usage, clock
        self.environ = environ
        self.ssl_context = ssl_context
        self.resolver = resolver or Resolver(config, clock=clock)
        self.connection_factory = connection_factory
        self.connection = None

    def _proxy(self):
        if self.environ is None:
            proxies = getproxies_environment()
        else:
            # Match urllib's lower-case preference and CGI HTTP_PROXY rule.
            proxies = {}
            for key, value in self.environ.items():
                if key.lower().endswith("_proxy"):
                    proxies[key.lower()[:-6]] = value
            for key, value in self.environ.items():
                if key.endswith("_proxy"):
                    if value:
                        proxies[key[:-6]] = value
                    else:
                        proxies.pop(key[:-6], None)
        if proxy_bypass_environment(self.origin.netloc, proxies):
            return None
        value = proxies.get("https") or proxies.get("all")
        if not value:
            return None
        try:
            parsed = urlsplit(value if "://" in value else "http://" + value)
            if parsed.scheme != "http" or not parsed.hostname or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
                raise ValueError
            port = parsed.port or 80
        except ValueError:
            raise AppError("http_proxy_unsupported", "Transport API memerlukan proxy HTTP CONNECT yang valid; koneksi direct tidak dipakai sebagai fallback.", ExitCode.CONFIGURATION) from None
        headers = {}
        if parsed.username is not None:
            credentials = unquote(parsed.username) + ":" + unquote(parsed.password or "")
            headers["Proxy-Authorization"] = "Basic " + base64.b64encode(credentials.encode()).decode("ascii")
        return parsed.hostname, port, headers

    def close(self):
        connection, self.connection = self.connection, None
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass

    def fetch(self, path, headers, stop, metric):
        return self.request("GET", path, headers, None, stop, metric)

    def request(self, method, path, headers, body, stop, metric):
        proxy = self._proxy()
        metric.proxy = proxy is not None
        metric.method = method
        usage, clock = self.usage, self.clock
        try:
            metric.reused = self.connection is not None and self.connection.sock is not None
            if self.connection is None:
                usage.phase(metric, "tls_init")
                started = clock()
                if self.ssl_context is None:
                    self.ssl_context = ssl.create_default_context()
                    self.ssl_context.set_alpn_protocols(["http/1.1"])
                metric.timings["tls_init"] = clock() - started
                host, port = (proxy[0], proxy[1]) if proxy else (self.origin.hostname, self.origin.port or 443)
                self.connection = self.connection_factory(host, port, context=self.ssl_context, timeout=max(0.001, stop - clock()))
                if proxy:
                    self.connection.set_tunnel(self.origin.hostname, self.origin.port or 443, proxy[2])
            connection = self.connection
            connection.attach(self.resolver, usage, metric, stop)
            connection.timeout = max(0.001, stop - clock())
            if connection.sock is not None:
                connection.sock.settimeout(connection.timeout)
                metric.ip_family = "IPv4" if connection.sock.family == socket.AF_INET else "IPv6"
            connection.request(method, path, body=body, headers=headers)
            usage.phase(metric, "headers")
            started = clock()
            response = connection.getresponse()
            metric.timings["ttfb"] = clock() - started
            metric.status = response.status
            usage.add(metric, received=header_size(response.status, response.reason, response.headers))
            try:
                raw = read_body(response, self.config, usage, metric, clock=clock, stop=stop,
                                set_timeout=lambda timeout: connection.sock.settimeout(timeout) if connection.sock else None)
                status, result_headers = response.status, response.headers
                reusable = not response.will_close and "close" not in response.headers.get("Connection", "").lower()
            finally:
                response.close()
            if not reusable:
                self.close()
            usage.phase(metric, "decode")
            started = clock()
            body = decode_body(raw, result_headers.get("Content-Encoding", ""), self.config.max_response_bytes) if 200 <= status < 300 else raw
            metric.decoded_body_bytes = len(body) if 200 <= status < 300 else 0
            metric.timings["decode"] = clock() - started
            return Response(status, result_headers, body)
        except BaseException:
            self.close()
            raise


class OpenerTransport:
    """Compatibility seam for injected urllib-style test transports."""

    def __init__(self, origin, config, usage, opener, *, clock=time.monotonic):
        self.origin, self.config, self.usage, self.opener, self.clock = origin, config, usage, opener, clock

    def close(self):
        pass

    def fetch(self, path, headers, stop, metric):
        return self.request("GET", path, headers, None, stop, metric)

    def request(self, method, path, headers, body, stop, metric):
        metric.method = method
        request = Request(self.origin + path, data=body, headers=headers, method=method)
        sent = len(f"{method} {path} HTTP/1.1\r\nHost: {urlsplit(self.origin).netloc}\r\n".encode())
        sent += len(body or b"")
        self.usage.add(metric, sent=sent)
        self.usage.phase(metric, "headers")
        try:
            response = self.opener.open(request, timeout=max(0.001, stop - self.clock()))
        except HTTPError as error:
            response = error
        try:
            metric.status = getattr(response, "status", None) or getattr(response, "code", 200)
            result_headers = getattr(response, "headers", None) or {}
            self.usage.add(metric, received=header_size(metric.status, "", result_headers))
            closed = getattr(getattr(response, "fp", None), "closed", False)
            raw = b"" if closed else read_body(response, self.config, self.usage, metric, clock=self.clock, stop=stop)
            metric.complete = True
            body = decode_body(raw, result_headers.get("Content-Encoding", ""), self.config.max_response_bytes) if 200 <= metric.status < 300 else raw
            metric.decoded_body_bytes = len(body) if 200 <= metric.status < 300 else 0
            return Response(metric.status, result_headers, body)
        finally:
            response.close()
