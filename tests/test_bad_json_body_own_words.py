"""A hand-made POST whose body is not JSON got the JSON reader's own message back ("Expecting
value: line 1 column 1 (char 0)"), on the answers page and the steps page. It now gets
judgekeeper's own words, as an empty body or a list already did."""

import http.client
import json

import pytest

from tests.test_label_server import _items, serve  # noqa: F401  (serve: a fixture)
from tests.test_steps_page import serve as serve_steps  # noqa: F401


def _post(server, body: bytes) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    try:
        conn.request("POST", f"/label?token={server.token}", body=body,
                     headers={"Host": f"127.0.0.1:{server.port}",
                              "Origin": f"http://127.0.0.1:{server.port}",
                              "Content-Type": "application/json"})
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read())
    finally:
        conn.close()


BAD = [b"not json", b'{"id":', b"\xff\xfe{}", b"{'id': 'x'}"]


@pytest.mark.parametrize("body", BAD)
def test_the_answers_page_says_its_own_words_for_a_body_that_is_not_json(
        tmp_path, serve, body):  # noqa: F811
    client = serve(_items(tmp_path), tmp_path / "labels.csv")
    assert _post(client.server, body) == (400, {"error": "expected a JSON object"})


@pytest.mark.parametrize("body", BAD)
def test_the_steps_page_says_its_own_words_for_a_body_that_is_not_json(
        tmp_path, serve_steps, body):  # noqa: F811
    client = serve_steps()
    assert _post(client.server, body) == (400, {"error": "expected a JSON object"})
