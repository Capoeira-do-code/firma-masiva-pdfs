"""Prueba del protocolo con un teléfono simulado en la interfaz de bucle local."""

import base64
import json
import time
from http.client import HTTPConnection
from urllib.parse import urlsplit

import pytest
from nacl.secret import SecretBox

from stamper.services.mobile_ink import MAX_BYTES, MAX_POINTS, MobileReceiver, parse_drawing

SAMPLE = {"aspect": 1.8, "strokes": [[[0, .1], [.12, .5]], [[.45, .6], [1, .2]]]}


@pytest.fixture
def receiver():
    session = MobileReceiver("127.0.0.1", {"": (b"example", "text/html")})
    try:
        yield session
    finally:
        session.close()


def _box(session):
    key = base64.urlsafe_b64decode(urlsplit(session.url).fragment)
    return SecretBox(key)


def _request(session, path, body=None, **headers):
    url = urlsplit(session.url)
    connection = HTTPConnection(url.hostname, url.port, timeout=3)
    try:
        method = "GET" if body is None else "POST"
        headers.setdefault("Content-Type", "application/octet-stream")
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("X-Frame-Options") == "DENY"
        return response.status, response.read()
    finally:
        connection.close()


def test_only_session_assets_and_no_cross_origin(receiver):
    path = urlsplit(receiver.url).path
    assert _request(receiver, path) == (200, b"example")
    assert _request(receiver, path, Origin="https://example.org")[0] == 404
    assert _request(receiver, path, Host="example.org")[0] == 404
    for other in ("/", "/ink", path + "../", path + "unknown", path + "?query"):
        assert _request(receiver, other)[0] == 404


def test_only_one_authenticated_drawing_and_no_storage(receiver):
    endpoint = receiver.path + "ink"
    raw = json.dumps(SAMPLE).encode()
    encrypted = bytes(_box(receiver).encrypt(raw))
    assert _request(receiver, endpoint, raw)[0] == 400
    assert _request(receiver, endpoint, encrypted, Origin="null")[0] == 404
    assert _request(receiver, endpoint, encrypted, **{"Content-Type": "text/plain"})[0] == 400
    assert _request(receiver, endpoint, bytes(_box(receiver).encrypt(b"{}")))[0] == 400
    # El servidor rechaza la petición antes de leer el cuerpo. Evitar que
    # el cliente siga enviando datos después del cierre en Windows.
    assert _request(receiver, endpoint, b"", **{"Content-Length": str(MAX_BYTES + 1)})[0] == 413
    assert receiver.active and receiver.take() is None
    assert _request(receiver, endpoint, encrypted) == (204, b"")
    assert not receiver.active
    assert receiver.take() == parse_drawing(raw)
    assert receiver.take() is None
    assert not receiver.accept(parse_drawing(raw))


def test_expiry_and_cancel_do_not_retain_a_drawing():
    expired = MobileReceiver("127.0.0.1", {}, lifetime=.025)
    time.sleep(.04)
    assert expired.remaining == 0 and not expired.active
    assert not expired.accept(parse_drawing(json.dumps(SAMPLE).encode()))
    expired.close()
    session = MobileReceiver("127.0.0.1", {})
    assert session.accept(parse_drawing(json.dumps(SAMPLE).encode()))
    session.close()
    assert session.take() is None
    assert not session._thread.is_alive()


def test_requires_a_local_interface():
    with pytest.raises(ValueError):
        MobileReceiver("0.0.0.0", {})


@pytest.mark.parametrize("changes", [
    {"aspect": 0}, {"aspect": True}, {"aspect": float("nan")}, {"strokes": []},
    {"strokes": [[]]}, {"strokes": [[[.2, float("inf")]]]}, {"strokes": [[[.2, -.1]]]},
    {"strokes": [[[True, .1]]]}, {"strokes": [[[".2", .1]]]}, {"strokes": [[[0, 0, 0]]]},
    {"strokes": [[[.1, .1]]] * 129}, {"strokes": [[[.1, .1]] * (MAX_POINTS + 1)]},
    {"name": "sample.pdf"},
])
def test_bad_input(changes):
    with pytest.raises(ValueError):
        parse_drawing(json.dumps({**SAMPLE, **changes}).encode())
