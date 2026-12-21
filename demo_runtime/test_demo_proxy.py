"""Run with unittest discovery in demo_runtime. No external services."""
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from travel.team_demo import Handler


class ProxyTest(unittest.TestCase):
    def setUp(self):
        factory = patch("travel.team_demo.KakaoLocal.from_env")
        self.addCleanup(factory.stop)
        self.local = factory.start().return_value
        place = SimpleNamespace(name="시연 공원", location=SimpleNamespace(lat=35.5, lng=129.1))
        self.match = (place, {"address": "공원로", "phone": "000-0000", "extra": "unused"})
        self.local.keyword.return_value = [self.match]

    def post(self, path, data, origin="http://localhost:5512"):
        raw = json.dumps(data).encode()
        req = SimpleNamespace(
            server=SimpleNamespace(server_port=5512), path=path, rfile=io.BytesIO(raw),
            headers={"Origin": origin, "Content-Length": str(len(raw))},
            reply=json.loads, send_error=lambda status: status)
        return Handler.do_POST(req)

    def test_local_addresses_and_public_fields(self):
        for host in ("localhost", "127.0.0.1"):
            result = self.post("/geocode", {"q": "시연 공원"}, f"http://{host}:5512")
            self.assertEqual(result, [{"name": "시연 공원", "lat": 35.5, "lng": 129.1, "address": "공원로"}])

    def test_other_origin_and_unknown_route(self):
        self.assertEqual(self.post("/place", {}, "http://localhost:1234"), 403)
        self.assertEqual(self.post("/other", {}), 403)
        self.local.keyword.assert_not_called()

    def test_contact_requires_a_unique_match(self):
        body = {"name": "시연공원", "lat": 35.5, "lng": 129.1}
        self.assertEqual(self.post("/place", body)["phone"], "000-0000")
        self.local.keyword.return_value = [self.match, self.match]
        self.assertIsNone(self.post("/place", body)["phone"])
        self.local.keyword.return_value = [self.match]
        self.assertIsNone(self.post("/place", {**body, "name": "시연"})["phone"])

    def test_invalid_input_does_not_call_provider(self):
        self.assertIsNone(self.post("/geocode", {"q": " "}))
        self.assertIsNone(self.post("/place", {"name": "공원", "lat": True, "lng": 129}))
        self.local.keyword.assert_not_called()

    def test_unknown_on_provider_failure(self):
        self.local.keyword.side_effect = TimeoutError
        self.assertIsNone(self.post("/geocode", {"q": "공원"}))
        with patch("travel.team_demo.KakaoRoutes.from_env", return_value=None):
            self.assertIsNone(self.post("/road", [[129, 35], [129, 36]], "http://127.0.0.1:5512"))
