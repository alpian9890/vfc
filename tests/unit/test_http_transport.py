"""HTTP integration uses only loopback TLS with an ephemeral test certificate."""

from dataclasses import replace
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import zlib

from tests.support import SESSION, IsolatedTest, ScriptedOpener, http_error
from vie.adapters.api.client import VieApiClient
from vie.adapters.api.transport import PersistentTransport, Resolver, decode_body
from vie.adapters.storage.config import Config, parse_config, DEFAULT_TOML
from vie.core.errors import AppError
from vie.core.models import CommandName, CommandRequest, OutputFormat
from vie.core.telemetry import NetworkUsage
from vie.presentation.progress import HttpProgress
from vie.services.commands import dispatch


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.server.connections += 1

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.paths.append(self.path)
        if self.path == "/api/redirect":
            self.send_response(302)
            self.send_header("Location", "/api/user/me?opaque=synthetic-query-secret")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/api/foreign":
            self.send_response(302)
            self.send_header("Location", "https://foreign.invalid/api/private?token=must-not-send")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"id": "fixture-id", "username": "fixture", "balance": "65", "currency": "FIX",
                           "padding": "x" * 5000, "reward": 1, "totalUsers": 3}).encode()
        encoding = "gzip" if "gzip" in self.headers.get("Accept-Encoding", "") else "identity"
        raw = gzip.compress(body) if encoding == "gzip" else body
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Encoding", encoding)
        self.send_header("Content-Length", str(len(raw) + (100 if self.path == "/api/truncated" else 0)))
        if self.path == "/api/close":
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)
        self.wfile.flush()
        if self.path in {"/api/stale", "/api/truncated", "/api/close"}:
            self.close_connection = True


class NativeHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("openssl"):
            raise unittest.SkipTest("openssl unavailable for ephemeral loopback TLS fixture")
        cls.temporary = tempfile.TemporaryDirectory(prefix="vie-local-tls-")
        folder = Path(cls.temporary.name)
        cls.cert, cls.key = folder / "cert.pem", folder / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
                        "-keyout", str(cls.key), "-out", str(cls.cert)], check=True, capture_output=True, timeout=20)
        cls.client_context = ssl.create_default_context(cafile=str(cls.cert))
        cls.server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.server_context.load_cert_chain(cls.cert, cls.key)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.connections, self.server.paths = 0, []
        self.server.socket = self.server_context.wrap_socket(self.server.socket, server_side=True)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def client(self, config=None, trust=True):
        config = config or Config()
        usage = NetworkUsage()
        origin = f"https://127.0.0.1:{self.server.server_port}"
        transport = PersistentTransport(origin, config, usage, environ={}, ssl_context=self.client_context if trust else None)
        client = VieApiClient(config, origin=origin, transport=transport, usage=usage, sleep=lambda value: None)
        self.clients.append(client)
        return client

    def test_dashboard_reuses_one_verified_tls_connection_and_counts_gzip(self):
        client = self.client()
        data, warnings = client.dashboard(SESSION)
        stats = client.usage.snapshot()
        self.assertEqual(data["balance"], "65")
        self.assertEqual(warnings, ())
        self.assertEqual(self.server.connections, 1)
        self.assertEqual(stats["attempts"], 4)
        self.assertEqual(sum(row["connection_reused"] for row in stats["requests"]), 3)
        self.assertTrue(all(row["ip_family"] == "IPv4" for row in stats["requests"]))
        self.assertGreater(stats["decoded_body_bytes"], stats["encoded_body_bytes"] * 5)
        self.assertGreater(stats["bytes_received"], stats["encoded_body_bytes"])
        self.assertGreater(stats["bytes_sent"], 0)
        self.assertNotIn(SESSION.access_token, json.dumps(stats))

    def test_server_connection_close_opens_a_new_connection(self):
        client = self.client()
        client.get("/api/close", SESSION)
        client.get("/api/user/me", SESSION)
        self.assertEqual(self.server.connections, 2)
        self.assertFalse(client.usage.records[-1].reused)

    def test_stale_reconnect_is_counted_in_retry_budget(self):
        client = self.client()
        client.get("/api/stale", SESSION)
        client.get("/api/user/me", SESSION)
        rows = client.usage.snapshot()["requests"]
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[1]["connection_reused"])
        self.assertIsNotNone(rows[1]["error"])
        self.assertEqual(rows[2]["attempt"], 2)

    def test_same_origin_redirect_query_is_not_exposed_in_metrics(self):
        client = self.client()
        client.get("/api/redirect", SESSION)
        stats = client.usage.snapshot()
        self.assertEqual(stats["attempts"], 2)
        self.assertNotIn("synthetic-query-secret", json.dumps(stats))

    def test_foreign_redirect_is_rejected_before_next_transmission(self):
        client = self.client()
        with self.assertRaises(AppError) as error:
            client.get("/api/foreign", SESSION)
        self.assertEqual(error.exception.code, "foreign_redirect")
        self.assertEqual(client.usage.snapshot()["attempts"], 1)

    def test_tls_validation_is_enforced(self):
        client = self.client(trust=False)
        with self.assertRaises(AppError) as error:
            client.get("/api/user/me", SESSION)
        self.assertEqual(error.exception.code, "tls_verification_failed")
        self.assertEqual(client.usage.snapshot()["attempts"], 1)

    def test_truncated_response_counts_partial_bytes_and_fails(self):
        client = self.client()
        with self.assertRaises(AppError) as error:
            client.get("/api/truncated", SESSION)
        self.assertEqual(error.exception.code, "network_protocol")
        rows = client.usage.snapshot()["requests"]
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row["encoded_body_bytes"] > 0 and not row["complete"] for row in rows))

    def test_decompression_limit_stops_bomb_and_drops_connection(self):
        client = self.client(replace(Config(), max_response_bytes=1024))
        with self.assertRaises(AppError) as error:
            client.get("/api/user/me", SESSION)
        self.assertEqual(error.exception.code, "response_too_large")
        self.assertIsNone(client.transport.connection)


class HttpUnitTests(IsolatedTest):
    def test_decoder_handles_zlib_and_raw_deflate(self):
        raw = b'{"payload":"fixture"}'
        self.assertEqual(decode_body(zlib.compress(raw), "deflate", 1024), raw)
        compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        self.assertEqual(decode_body(compressor.compress(raw) + compressor.flush(), "deflate", 1024), raw)
        for encoding, body in (("gzip", b"bad"), ("br", b"bad")):
            with self.assertRaises(AppError):
                decode_body(body, encoding, 1024)

    def test_proxy_is_used_or_rejected_without_direct_fallback(self):
        usage = NetworkUsage()
        client = PersistentTransport("https://viefaucet.com", Config(), usage,
                                     environ={"https_proxy": "http://user:synthetic-proxy-secret@proxy.invalid:8080"})
        host, port, headers = client._proxy()
        self.assertEqual((host, port), ("proxy.invalid", 8080))
        self.assertIn("Proxy-Authorization", headers)
        client.environ = {"https_proxy": "https://proxy.invalid"}
        with self.assertRaises(AppError) as error:
            client._proxy()
        self.assertEqual(error.exception.code, "http_proxy_unsupported")
        self.assertNotIn("synthetic-proxy-secret", error.exception.message)
        client.environ = {"https_proxy": "http://proxy.invalid:8080", "no_proxy": "viefaucet.com"}
        self.assertIsNone(client._proxy())

    def test_auto_dns_tries_ipv4_then_ipv6_after_connect_failure(self):
        lookup = Mock(return_value=[(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 443, 0, 0)),
                                    (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))])
        families = []
        def factory(family, *args):
            families.append(family)
            sock = Mock()
            if family == socket.AF_INET:
                sock.connect.side_effect = OSError("fixture address unreachable")
            return sock
        resolver = Resolver(Config(), lookup=lookup, socket_factory=factory)
        usage = NetworkUsage()
        metric = usage.begin("/api/user/me", 1)
        sock = resolver.connect(("fixture.invalid", 443), 5, None, usage=usage, metric=metric, stop=time.monotonic()+10)
        self.assertEqual(families, [socket.AF_INET, socket.AF_INET6])
        self.assertEqual(metric.ip_family, "IPv6")
        sock.close()
        resolver.connect(("fixture.invalid", 443), 5, None, usage=usage, metric=metric, stop=time.monotonic()+10).close()
        self.assertEqual(lookup.call_count,3)  # failed IPv4 lookup cache is invalidated

    def test_explicit_address_family_is_scoped_to_resolver(self):
        for policy, expected in (("ipv4", socket.AF_INET), ("ipv6", socket.AF_INET6)):
            lookup = Mock(return_value=[(expected, socket.SOCK_STREAM, 6, "", ("fixture", 443))])
            resolver = Resolver(replace(Config(), http_address_family=policy), lookup=lookup, socket_factory=Mock(return_value=Mock()))
            usage = NetworkUsage()
            resolver.connect(("fixture",443), 1, None, usage=usage, metric=usage.begin("/api/user/me",1), stop=time.monotonic()+5).close()
            self.assertEqual(lookup.call_args.args[2], expected)

    def test_usage_counts_error_attempts_and_retry_delays(self):
        clock = [1000.0]
        usage = NetworkUsage(clock=lambda: clock[0])
        def sleep(delay): clock[0] += delay
        opener = ScriptedOpener({"/api/user/me": [http_error(503), {"id":"fixture-id"}]})
        client = VieApiClient(Config(), opener=opener, usage=usage, clock=lambda: clock[0], sleep=sleep)
        client.get("/api/user/me", SESSION)
        stats = usage.snapshot()
        self.assertEqual(stats["attempts"], 2)
        self.assertGreater(stats["retry_wait_s"], 0)
        self.assertEqual(stats["requests"][0]["status"],503)
        self.assertNotIn(SESSION.access_token, json.dumps(stats))

    def test_progress_static_and_json_outputs_are_separate(self):
        usage = NetworkUsage()
        stream = StringIO()
        progress = HttpProgress(usage, animate=False, stream=stream)
        usage.observer = progress.event
        metric = usage.begin("/api/user/me",1)
        metric.status, metric.complete = 200, True
        usage.add(metric, sent=350, received=1500)
        usage.finish(metric)
        progress.close()
        self.assertNotIn("GET /api/user/me",stream.getvalue())
        self.assertEqual(stream.getvalue().count('[net]'), 1)
        self.assertIn("IN ~",stream.getvalue())
        self.assertNotIn("\x1b",stream.getvalue())

    def test_runtime_json_includes_metrics_and_no_progress(self):
        self.initialize()
        self.runtime.sessions.save(SESSION)
        routes={path:[{"id":"fixture-id","balance":"65"}] for path in ("/api/user/me","/api/user/stats","/api/faucet/info","/api/home")}
        opener=ScriptedOpener(routes)
        original = VieApiClient.__init__
        def initialize(client, config, **kwargs): original(client,config,opener=opener,**kwargs)
        with patch.object(VieApiClient,"__init__",initialize), patch("sys.stderr",StringIO()) as errors:
            result=dispatch(CommandRequest(CommandName.DASHBOARD,output_format=OutputFormat.JSON),self.runtime)
        self.assertEqual(result.data["network"]["attempts"],4)
        self.assertEqual(errors.getvalue(),"")
        self.assertEqual(self.runtime._api_clients,[])

    def test_runtime_quiet_suppresses_http_lines_without_changing_data(self):
        self.initialize()
        self.runtime.sessions.save(SESSION)
        routes={path:[{"id":"fixture-id","balance":"65"}] for path in ("/api/user/me","/api/user/stats","/api/faucet/info","/api/home")}
        opener=ScriptedOpener(routes)
        original=VieApiClient.__init__
        def initialize(client,config,**kwargs): original(client,config,opener=opener,**kwargs)
        with patch.object(VieApiClient,"__init__",initialize),patch("sys.stderr",StringIO()) as errors:
            result=dispatch(CommandRequest(CommandName.DASHBOARD,options={"quiet":True,"ipv6":True}),self.runtime)
        self.assertEqual(result.data["balance"],"65")
        self.assertEqual(result.data["network"]["attempts"],4)
        self.assertEqual(errors.getvalue(),"")

    def test_retry_preserves_failure_phase_in_saved_metrics(self):
        usage=NetworkUsage()
        metric=usage.begin("/api/user/me",1)
        usage.phase(metric,"dns")
        usage.finish(metric,"network_dns")
        usage.retry(metric,0,lambda delay:None)
        self.assertEqual(usage.snapshot()["requests"][0]["phase"],"dns")

    def test_keyboard_interrupt_records_one_attempt_without_retry(self):
        opener=ScriptedOpener({"/api/user/me":[KeyboardInterrupt()]})
        opener.open=Mock(side_effect=KeyboardInterrupt)
        client=VieApiClient(Config(),opener=opener)
        with self.assertRaises(KeyboardInterrupt):
            client.get("/api/user/me",SESSION)
        self.assertEqual(opener.open.call_count,1)
        self.assertEqual(client.usage.snapshot()["requests"][0]["error"],"interrupted")

    def test_dashboard_budget_skips_remaining_endpoints(self):
        clock=[1000.0]
        opener=ScriptedOpener({"/api/user/me":[{"id":"fixture-id"}],"/api/user/stats":[{"completed":1}]})
        opened=opener.open
        def open_request(request,timeout):
            response=opened(request,timeout)
            if request.full_url.endswith("/stats"): clock[0]+=10
            return response
        opener.open=open_request
        client=VieApiClient(replace(Config(),dashboard_timeout=2),opener=opener,clock=lambda:clock[0],sleep=lambda value:None)
        data,warnings=client.dashboard(SESSION)
        self.assertEqual(len(opener.requests),2)
        self.assertEqual(len(warnings),3)
        self.assertEqual(data["user"]["id"],"fixture-id")

    def test_config_network_defaults_and_validation(self):
        config=parse_config(DEFAULT_TOML)
        self.assertEqual(config.http_address_family,"auto")
        self.assertEqual(config.dashboard_timeout,30)
        with self.assertRaises(AppError):
            parse_config(DEFAULT_TOML.replace('address_family = "auto"','address_family = "bogus"'))
