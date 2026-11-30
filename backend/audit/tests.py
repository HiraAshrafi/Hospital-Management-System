from django.test import RequestFactory, SimpleTestCase, override_settings

from .services import client_ip


class ClientIpTests(SimpleTestCase):
    def setUp(self):
        self.rf = RequestFactory()

    def test_forwarded_header_ignored_without_trusted_proxy(self):
        req = self.rf.get("/", HTTP_X_FORWARDED_FOR="10.0.0.1", REMOTE_ADDR="203.0.113.9")
        self.assertEqual(client_ip(req), "203.0.113.9")

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_one_trusted_proxy_uses_last_forwarded_hop(self):
        # Client spoofs "10.0.0.1"; nginx appends the real client 198.51.100.7.
        req = self.rf.get("/", HTTP_X_FORWARDED_FOR="10.0.0.1, 198.51.100.7", REMOTE_ADDR="127.0.0.1")
        self.assertEqual(client_ip(req), "198.51.100.7")
