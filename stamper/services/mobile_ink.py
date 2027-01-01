"""Una página efímera para recibir trazos del teléfono en la red local.

El servidor no conoce el documento, la biblioteca ni el sistema de archivos.
Solo sirve los recursos suministrados en memoria y acepta un dibujo por sesión.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import math
import secrets
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox

LIFETIME = 180
MAX_BYTES = 256 * 1024
MAX_POINTS = 8192
MAX_STROKES = 128
_LOCAL = tuple(ipaddress.ip_network(net) for net in
               ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12", "169.254.0.0/16"))


def local_address(host: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return any(addr in net for net in _LOCAL)


@dataclass(frozen=True)
class Drawing:
    strokes: list[list[tuple[float, float]]]
    aspect: float


def parse_drawing(payload: bytes) -> Drawing:
    """Validar la geometría antes de construir caminos en el hilo de interfaz."""
    value = json.loads(payload.decode("utf-8"))
    if not isinstance(value, dict) or set(value) != {"aspect", "strokes"}:
        raise ValueError
    aspect, strokes = value["aspect"], value["strokes"]
    if type(aspect) not in (int, float) or not .25 <= aspect <= 6:
        raise ValueError
    if not isinstance(strokes, list) or not 1 <= len(strokes) <= MAX_STROKES:
        raise ValueError
    result = []
    remaining = MAX_POINTS
    for stroke in strokes:
        if not isinstance(stroke, list) or not 1 <= len(stroke) <= remaining:
            raise ValueError
        remaining -= len(stroke)
        points = []
        for point in stroke:
            if (not isinstance(point, list) or len(point) != 2 or
                    any(type(n) not in (int, float) or not 0 <= n <= 1 for n in point)):
                raise ValueError
            points.append((float(point[0]), float(point[1])))
        result.append(points)
    return Drawing(result, float(aspect))


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False
    request_queue_size = 6

    def __init__(self, receiver: MobileReceiver, host: str):
        self.receiver = receiver
        self._slots = threading.BoundedSemaphore(6)
        super().__init__((host, 0), _Request)

    def verify_request(self, request, client_address):
        return local_address(client_address[0]) or client_address[0] == "127.0.0.1"

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        request.settimeout(4)
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):
        # Ni la URL de sesión ni la petición deben quedar en los registros.
        pass


class _Request(BaseHTTPRequestHandler):
    server_version = "Firma"
    sys_version = ""

    def log_message(self, format, *args):
        pass

    def _reply(self, status: int, data: bytes = b"", mime: str = "text/plain") -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                         "form-action 'none'")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _allowed(self, session: MobileReceiver) -> bool:
        return (self.headers.get("Host") == session.authority and
                self.headers.get("Origin", session.origin) == session.origin and
                session.active)

    def do_GET(self) -> None:  # noqa: N802
        session = self.server.receiver
        asset = session.assets.get(self.path)
        if not self._allowed(session) or asset is None:
            self._reply(404)
            return
        self._reply(200, *asset)

    def do_POST(self) -> None:  # noqa: N802
        session = self.server.receiver
        if not self._allowed(session) or self.path != session.path + "ink":
            self._reply(404)
            return
        if (self.headers.get_content_type() != "application/octet-stream" or
                "Transfer-Encoding" in self.headers or
                len(self.headers.get_all("Content-Length", [])) != 1):
            self._reply(400)
            return
        try:
            length = int(self.headers["Content-Length"])
            if not 40 < length <= MAX_BYTES:
                self._reply(413)
                return
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError
            drawing = parse_drawing(session.box.decrypt(body))
        except (CryptoError, ValueError, RecursionError, OverflowError):
            self._reply(400)
            return
        self._reply(204 if session.accept(drawing) else 410)


class MobileReceiver:
    """Sesión de un solo uso, ligada a una interfaz y con caducidad propia."""

    def __init__(self, host: str, assets: dict[str, tuple[bytes, str]], *,
                 lifetime: float = LIFETIME):
        if host != "127.0.0.1" and not local_address(host):
            raise ValueError("Se necesita una dirección de red local")
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._drawing: Drawing | None = None
        self._deadline = time.monotonic() + lifetime
        key = secrets.token_bytes(SecretBox.KEY_SIZE)
        self.box = SecretBox(key)
        self.path = "/" + secrets.token_urlsafe(16) + "/"
        self.assets = {self.path + name: asset for name, asset in assets.items()}
        self._server = _Server(self, host)
        self._server.timeout = .1
        self.authority = f"{host}:{self._server.server_port}"
        self.origin = "http://" + self.authority
        # El fragmento se lee en el navegador, no se envía en la petición HTTP.
        self.url = self.origin + self.path + "#" + base64.urlsafe_b64encode(key).decode("ascii")
        self._thread = threading.Thread(target=self._serve, daemon=True, name="Firma móvil")
        self._thread.start()

    @property
    def remaining(self) -> int:
        return max(0, math.ceil(self._deadline - time.monotonic()))

    @property
    def active(self) -> bool:
        return not self._done.is_set() and self.remaining > 0

    def _serve(self) -> None:
        with self._server:
            while self.active:
                self._server.handle_request()

    def accept(self, drawing: Drawing) -> bool:
        with self._lock:
            if not self.active:
                return False
            self._drawing = drawing
            self._done.set()
            return True

    def take(self) -> Drawing | None:
        with self._lock:
            drawing, self._drawing = self._drawing, None
            return drawing

    def close(self) -> None:
        with self._lock:
            self._done.set()
            self._drawing = None
        self._thread.join(.25)
