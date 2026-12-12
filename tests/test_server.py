import http.client
import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402


class Stream:
    """Minimal SSE reader for tests."""

    def __init__(self, port, cid, nick):
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.conn.request("GET", f"/events?id={cid}&nick={nick}")
        self.resp = self.conn.getresponse()

    def next(self):
        while True:
            line = self.resp.readline().decode()
            if line.startswith("data: "):
                return json.loads(line[6:])

    def until(self, kind, **match):
        while True:
            ev = self.next()
            if ev["t"] == kind and all(ev.get(k) == v for k, v in match.items()):
                return ev


class ChatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.Server(("127.0.0.1", 0))
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def post(self, cid, text):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/send", json.dumps({"id": cid, "text": text}), {"Content-Type": "application/json"})
        r = c.getresponse()
        r.read()
        return r.status

    def test_index_has_csp(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/")
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))

    def test_two_users_chat(self):
        a, b = "a" * 16, "b" * 16
        sa = Stream(self.port, a, "alice")
        self.assertEqual(sa.next()["nick"], "alice")
        sb = Stream(self.port, b, "bob")
        sb.next()
        sa.until("sys", text="bob joined")
        self.assertEqual(self.post(b, "hi <b>there</b>"), 204)
        ev = sa.until("msg")
        self.assertEqual((ev["nick"], ev["text"]), ("bob", "hi <b>there</b>"))  # stored raw, the client renders text only
        self.assertEqual(self.post(a, "/nick carol"), 204)
        sb.until("sys", text="alice is now known as carol")

    def test_rejects_bad_input(self):
        c = "c" * 16
        s = Stream(self.port, c, "dave")
        s.next()
        self.assertEqual(Stream(self.port, "d" * 16, "DAVE").resp.status, 409)  # nick clash ignores case
        self.assertEqual(Stream(self.port, "e" * 16, "x").resp.status, 400)
        self.assertEqual(self.post("f" * 16, "hello"), 403)
        self.assertEqual(self.post(c, "x" * (server.MAX_MSG + 1)), 400)
        self.assertEqual(self.post(c, "   "), 400)


if __name__ == "__main__":
    unittest.main()
