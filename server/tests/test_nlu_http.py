"""OpenAI 연결 다시 쓰기: 로컬 서버에 진짜 소켓으로. 요청이 두 번 나가지 않는지, 스레드끼리 섞이지 않는지 본다."""

import http.client
import json
import select
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from nlu import openai_client
from nlu.openai_client import LLMError, _post

KEY = "test-key-not-real"


class Server:
    """HTTP/1.1 keep-alive 서버. connections는 맺은 연결 수, requests는 (연결 번호, 본문)."""

    def __init__(self):
        outer, self.requests, self.connections, self.sockets = self, [], 0, []
        counting = threading.Lock()  # 연결마다 다른 스레드가 센다: 번호가 겹치면 "연결을 나눠 썼다"로 잘못 보인다
        self.reply = lambda handler, body: handler.ok(body)

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                with counting:
                    outer.connections += 1
                    self.number = outer.connections
                    outer.sockets.append(self.connection)

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append((self.number, body))
                try:
                    outer.reply(self, body)
                except OSError:
                    self.close_connection = True

            def ok(self, body, status=200, **headers):
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.httpd.handle_error = lambda *_args: None
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def hang_up(self):
        for sock in self.sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


@pytest.fixture
def server(monkeypatch):
    state = Server()
    port = state.httpd.server_port
    monkeypatch.setattr(openai_client.http.client, "HTTPSConnection",
                        lambda _host, timeout, context: http.client.HTTPConnection("127.0.0.1", port, timeout=timeout))
    openai_client.close_idle()
    yield state
    openai_client.close_idle()
    state.hang_up()
    state.httpd.shutdown()
    state.httpd.server_close()


def post(body, seconds=10.0):
    """제한은 넉넉히(부하가 큰 컴퓨터에서도 같은 결과). 시간 초과를 보는 시험은 seconds를 직접 준다."""
    return _post(body, KEY, time.monotonic() + seconds)


def wait_until_the_close_reaches_the_idle_connection():
    """서버가 끊은 것(EOF)이 쉬는 연결의 소켓에 닿을 때까지. 정해진 시간만 쉬면 부하가 클 때 아직 닿지 않았을 수 있다."""
    [(connection, _)] = openai_client._IDLE
    until = time.monotonic() + 10
    while not select.select([connection.sock], [], [], 0.01)[0]:
        assert time.monotonic() < until, "끊긴 것이 10초 안에 닿지 않았다"


def chunked(handler, body):
    handler.send_response(200)
    handler.send_header("Transfer-Encoding", "chunked")
    handler.end_headers()
    handler.wfile.write(b"%x\r\n%s\r\n0\r\n\r\n" % (len(body), body))


@pytest.mark.parametrize("reply", [lambda h, b: h.ok(b), chunked])
def test_connection_is_reused(server, reply):
    server.reply = reply
    assert [post(b"%d" % i) for i in range(5)] == [b"0", b"1", b"2", b"3", b"4"]
    assert server.connections == 1 and len(server.requests) == 5


def test_connection_closed_while_idle_is_replaced_before_sending(server):
    assert post(b"a") == b"a"
    server.hang_up()
    wait_until_the_close_reaches_the_idle_connection()
    assert post(b"b") == b"b"
    assert server.requests == [(1, b"a"), (2, b"b")]  # 새 연결로, 한 번만


def test_request_is_not_sent_again_when_the_reused_connection_breaks(server):
    """서버가 요청을 받은 뒤 답 없이 끊으면 이미 처리했을 수 있다. 다시 보내지 않고 실패로 끝낸다."""
    assert post(b"a") == b"a"

    def drop(handler, _body):
        handler.connection.shutdown(socket.SHUT_RDWR)
        handler.close_connection = True

    server.reply = drop
    with pytest.raises(LLMError, match="^network$"):
        post(b"b")
    assert server.requests == [(1, b"a"), (1, b"b")]
    server.reply = lambda h, b: h.ok(b)
    assert post(b"c") == b"c" and server.requests[-1] == (2, b"c")


def test_send_failure_is_not_retried(server, monkeypatch):
    post(b"a")
    sent = []

    def broken(self, *_args, **_kwargs):
        sent.append(1)
        raise ConnectionResetError("x")

    monkeypatch.setattr(http.client.HTTPConnection, "request", broken)
    with pytest.raises(LLMError, match="^network$"):
        post(b"b")
    assert sent == [1] and len(server.requests) == 1 and openai_client._IDLE == []


def test_timed_out_connection_is_not_reused(server):
    """늦게 온 답이 다음 요청의 답으로 읽히면 안 된다."""
    def slow(handler, body):
        if body == b"slow":
            time.sleep(0.4)
        handler.ok(body)

    server.reply = slow
    post(b"a")
    with pytest.raises(LLMError, match="^timeout$"):
        post(b"slow", 0.15)
    assert post(b"next") == b"next" and server.requests[-1] == (2, b"next")


@pytest.mark.parametrize("reply,code", [
    (lambda h, b: h.ok(b, status=500), "http_500"),
    (lambda h, b: h.ok(b, status=302, Location="http://127.0.0.1:1/"), "http_302"),
])
def test_error_responses_are_not_retried_or_reused(server, reply, code):
    server.reply = reply
    with pytest.raises(LLMError, match="^%s$" % code):
        post(b"a")
    assert len(server.requests) == 1 and openai_client._IDLE == []


def test_connection_close_is_respected(server):
    server.reply = lambda h, b: h.ok(b, Connection="close")
    assert post(b"a") == b"a" and openai_client._IDLE == []


def test_truncated_response_is_a_failure(server):
    def short(handler, _body):
        handler.send_response(200)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.write(b"half")
        handler.connection.shutdown(socket.SHUT_RDWR)
        handler.close_connection = True

    server.reply = short
    with pytest.raises(LLMError, match="^network$"):
        post(b"a")
    assert openai_client._IDLE == []


def test_long_idle_connection_is_not_used(server, monkeypatch):
    post(b"a")
    monkeypatch.setattr(openai_client, "MAX_IDLE_S", 0.0)
    assert post(b"b") == b"b" and server.connections == 2


def test_expired_deadline_sends_nothing(server):
    with pytest.raises(LLMError, match="^timeout$"):
        post(b"a", -1)
    assert server.requests == [] and server.connections == 0


def test_threads_never_share_a_connection(server):
    """동시에 불러도 저마다 자기 답을 받고, 연결은 스레드 수를 넘지 않는다."""
    busy, clash = set(), []

    def reply(handler, body):
        if handler.number in busy:
            clash.append(handler.number)
        busy.add(handler.number)
        time.sleep(0.002)
        busy.discard(handler.number)
        handler.ok(body)

    server.reply = reply
    bodies = [json.dumps({"n": i}).encode() for i in range(120)]
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(post, bodies)) == bodies
    assert sorted(b for _, b in server.requests) == sorted(bodies)  # 빠지거나 두 번 간 것이 없다
    assert clash == [] and server.connections <= 4 and len(openai_client._IDLE) <= 4
