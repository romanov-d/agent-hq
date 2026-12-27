from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch

from agenthq import server


class BrowserLaunch(unittest.TestCase):
    def listener(self, handler):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(httpd.server_close)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(httpd.shutdown)
        return httpd.server_port

    def test_existing_dashboard_reopens_without_loading_private_data(self):
        port = self.listener(server.Handler)
        with patch.object(server.core,"connect",side_effect=AssertionError("unexpected storage access")), \
                patch.object(server.webbrowser,"open") as browser:
            self.assertTrue(server.running(port))
            server.serve(port)
            browser.assert_called_once_with(f"http://127.0.0.1:{port}")

    def test_another_local_service_is_never_opened(self):
        class Other(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.end_headers()
                self.wfile.write(b'{"service":"different"}')
        port = self.listener(Other)
        self.assertFalse(server.running(port))
        with patch.object(server.webbrowser,"open") as browser:
            with self.assertRaisesRegex(SystemExit,"another port"):
                server.serve(port)
            browser.assert_not_called()
