"""Tests for lanclip. Run: python3 -m unittest -v

Every request comes from 127.0.0.1 here; a non-localhost Host header makes the
server treat it as a remote device (as it does for DNS-rebinding attempts).
"""
import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

import lanclip

LOCAL = "localhost"
REMOTE = "192.168.1.50"


class LanclipTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), lanclip.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        lanclip._joins = {}

    def request(self, method, path, host, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port)
        all_headers = {"Host": f"{host}:{self.port}", **(headers or {})}
        conn.request(method, path, body=body, headers=all_headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def ask_to_join(self):
        resp, page = self.request("GET", "/", REMOTE)
        self.assertEqual(resp.status, 200)
        self.assertIn(b"Waiting for approval", page)
        cookie = resp.getheader("Set-Cookie").split(";")[0]
        return cookie

    def decide(self, join_id, accept, headers=None):
        body = json.dumps({"id": join_id, "accept": accept})
        return self.request("POST", "/api/joins", LOCAL, body, headers)

    def pending(self):
        return json.loads(self.request("GET", "/api/joins", LOCAL)[1])

    # --- localhost needs no token ---

    def test_localhost_page_without_token(self):
        resp, page = self.request("GET", "/", LOCAL)
        self.assertEqual(resp.status, 200)
        self.assertIn(b"const LOCAL=true", page)

    def test_localhost_api_without_token(self):
        resp, _ = self.request("POST", "/api/text", LOCAL, b"hello")
        self.assertEqual(resp.status, 204)
        resp, data = self.request("GET", "/api/items", LOCAL)
        self.assertEqual(json.loads(data)[0]["text"], "hello")

    def test_remote_with_token_is_not_local(self):
        resp, page = self.request("GET", f"/?token={lanclip.TOKEN}", REMOTE)
        self.assertEqual(resp.status, 200)
        self.assertIn(b"const LOCAL=false", page)

    def test_remote_api_without_token_forbidden(self):
        resp, _ = self.request("GET", "/api/items", REMOTE)
        self.assertEqual(resp.status, 403)

    # --- other websites cannot use the localhost exemption ---

    def test_dns_rebinding_host_gets_no_token(self):
        resp, page = self.request("GET", "/", "evil.example")
        self.assertNotIn(lanclip.TOKEN.encode(), page)
        self.assertIn(b"Waiting for approval", page)

    def test_cross_origin_post_forbidden(self):
        evil = {"Origin": "http://evil.example"}
        resp, _ = self.request("POST", "/api/text", LOCAL, b"x", evil)
        self.assertEqual(resp.status, 403)

    def test_cross_origin_cannot_accept(self):
        self.ask_to_join()
        join_id = self.pending()[0]["id"]
        resp, _ = self.decide(join_id, True, {"Origin": "http://evil.example"})
        self.assertEqual(resp.status, 403)

    def test_remote_cannot_list_or_accept(self):
        cookie = self.ask_to_join()
        join_id = self.pending()[0]["id"]
        resp, _ = self.request("GET", "/api/joins", REMOTE)
        self.assertEqual(resp.status, 403)
        body = json.dumps({"id": join_id, "accept": True})
        resp, _ = self.request("POST", "/api/joins", REMOTE, body, {"Cookie": cookie})
        self.assertEqual(resp.status, 403)

    # --- join flow ---

    def test_accept_hands_out_token_once(self):
        cookie = self.ask_to_join()
        joins = self.pending()
        self.assertEqual(len(joins), 1)
        self.assertRegex(joins[0]["code"], r"^\d{3}$")

        status = json.loads(self.request("GET", "/api/join", REMOTE, headers={"Cookie": cookie})[1])
        self.assertEqual(status, {"status": "pending"})

        resp, _ = self.decide(joins[0]["id"], True)
        self.assertEqual(resp.status, 204)
        self.assertEqual(self.pending(), [])

        status = json.loads(self.request("GET", "/api/join", REMOTE, headers={"Cookie": cookie})[1])
        self.assertEqual(status, {"status": "accepted", "token": lanclip.TOKEN})
        again = json.loads(self.request("GET", "/api/join", REMOTE, headers={"Cookie": cookie})[1])
        self.assertEqual(again, {"status": "expired"})

    def test_deny(self):
        cookie = self.ask_to_join()
        self.decide(self.pending()[0]["id"], False)
        status = json.loads(self.request("GET", "/api/join", REMOTE, headers={"Cookie": cookie})[1])
        self.assertEqual(status, {"status": "denied"})

    def test_reload_reuses_request(self):
        cookie = self.ask_to_join()
        self.request("GET", "/", REMOTE, headers={"Cookie": cookie})
        self.assertEqual(len(self.pending()), 1)

    def test_status_without_cookie_reveals_nothing(self):
        self.ask_to_join()
        self.decide(self.pending()[0]["id"], True)
        status = json.loads(self.request("GET", "/api/join", REMOTE)[1])
        self.assertEqual(status, {"status": "expired"})

    def test_expired_request_is_dropped(self):
        cookie = self.ask_to_join()
        lanclip._joins = {k: {**j, "created": j["created"] - lanclip.JOIN_TTL}
                          for k, j in lanclip._joins.items()}
        self.assertEqual(self.pending(), [])
        status = json.loads(self.request("GET", "/api/join", REMOTE, headers={"Cookie": cookie})[1])
        self.assertEqual(status, {"status": "expired"})

    def test_too_many_pending(self):
        for _ in range(lanclip.MAX_PENDING):
            self.ask_to_join()
        resp, _ = self.request("GET", "/", REMOTE)
        self.assertEqual(resp.status, 429)

    def test_decide_bad_input(self):
        resp, _ = self.request("POST", "/api/joins", LOCAL, b"not json")
        self.assertEqual(resp.status, 400)
        resp, _ = self.decide("nope", True)
        self.assertEqual(resp.status, 404)


if __name__ == "__main__":
    unittest.main()
