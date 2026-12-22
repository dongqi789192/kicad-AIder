import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from kicad_ai.config import AppConfig, ProviderConfig
from kicad_ai.llm.client import LLMClient, LLMError, ToolCall, create_client, should_strip_thinking


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _sse(self, chunks):
        body = "".join(chunks).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def do_GET(self):
        if self.path == "/api/v0/models":
            self._json(
                {
                    "data": [
                        {"id": "local-model", "type": "vlm", "max_context_length": 8192},
                        {"id": "text-only", "type": "llm"},
                    ]
                }
            )
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        body = self._read_body()
        if self.path == "/api/show":
            model = body.get("model", "")
            caps = ["vision", "tools"] if "vl" in model else ["completion"]
            self._json({"capabilities": caps})
            return
        if self.path == "/v1/chat/completions":
            self._handle_openai(body)
            return
        if self.path == "/v1/messages":
            self._handle_anthropic(body)
            return
        if self.path == "/v1/error404":
            self._json({"error": "nope"}, 404)
            return
        if self.path == "/v1/error500":
            self._json({"error": "boom"}, 500)
            return
        self._json({"error": "not found"}, 404)

    @staticmethod
    def _wants_tool(body):
        if not body.get("tools"):
            return False
        messages = body.get("messages") or []
        last = messages[-1] if messages else {}
        content = last.get("content")
        if isinstance(content, list):
            content = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
        return "call tool" in str(content)

    def _handle_openai(self, body):
        wants_tool = self._wants_tool(body)
        if not body.get("stream"):
            if wants_tool:
                msg = {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "add", "arguments": '{"a": 2, "b": 3}'},
                        }
                    ],
                }
                self._json({"choices": [{"message": msg, "finish_reason": "tool_calls"}]})
            else:
                self._json({"choices": [{"message": {"role": "assistant", "content": "pong"}, "finish_reason": "stop"}]})
            return
        chunks = []
        if wants_tool:
            chunks.append('data: {"choices":[{"delta":{"role":"assistant","content":null}}]}\n\n')
            chunks.append(
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1",'
                '"function":{"name":"add","arguments":"{\\"a\\":"}}]}}]}\n\n'
            )
            chunks.append(
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
                '"function":{"arguments":"2,\\"b\\":3}"}}]}}]}\n\n'
            )
            chunks.append('data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n')
        else:
            chunks.append('data: {"choices":[{"delta":{"reasoning_content":"thinking..."}}]}\n\n')
            chunks.append('data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n')
            chunks.append('data: {"choices":[{"delta":{"content":"lo"}}]}\n\n')
            chunks.append('data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
        chunks.append("data: [DONE]\n\n")
        self._sse(chunks)

    def _handle_anthropic(self, body):
        wants_tool = self._wants_tool(body)
        if not body.get("stream"):
            content = [{"type": "text", "text": "pong"}]
            if wants_tool:
                content.append(
                    {"type": "tool_use", "id": "tu1", "name": "add", "input": {"a": 1}}
                )
            self._json({"content": content, "stop_reason": "tool_use" if wants_tool else "end_turn"})
            return
        events = [
            'event: message_start\ndata: {"type":"message_start"}\n\n',
            'event: content_block_start\ndata: {"type":"content_block_start","index":0,'
            '"content_block":{"type":"text","text":""}}\n\n',
            'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,'
            '"delta":{"type":"text_delta","text":"Hello"}}\n\n',
            'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n',
        ]
        if wants_tool:
            events.extend(
                [
                    'event: content_block_start\ndata: {"type":"content_block_start","index":1,'
                    '"content_block":{"type":"tool_use","id":"tu1","name":"add","input":{}}}\n\n',
                    'event: content_block_delta\ndata: {"type":"content_block_delta","index":1,'
                    '"delta":{"type":"input_json_delta","partial_json":"{\\"a\\": 1}"}}\n\n',
                    'event: content_block_stop\ndata: {"type":"content_block_stop","index":1}\n\n',
                    'event: message_delta\ndata: {"type":"message_delta",'
                    '"delta":{"stop_reason":"tool_use"}}\n\n',
                ]
            )
        else:
            events.append(
                'event: message_delta\ndata: {"type":"message_delta",'
                '"delta":{"stop_reason":"end_turn"}}\n\n'
            )
        events.append('event: message_stop\ndata: {"type":"message_stop"}\n\n')
        self._sse(events)


@pytest.fixture(scope="module")
def mock_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    yield {"root": f"http://127.0.0.1:{port}", "base": f"http://127.0.0.1:{port}/v1"}
    server.shutdown()
    server.server_close()


def _client(base, provider="ollama", model="test-model", **kw):
    return LLMClient(
        provider_name=provider,
        base_url=base,
        api_key=kw.pop("api_key", ""),
        model=model,
        max_tokens=kw.pop("max_tokens", 256),
        **kw,
    )


def test_openai_send(mock_server):
    client = _client(mock_server["base"])
    assert client.send([{"role": "user", "content": "ping"}], system="sys") == "pong"


def test_openai_stream_text(mock_server):
    client = _client(mock_server["base"])
    events = list(client.stream_with_tools([{"role": "user", "content": "hi"}], system="sys"))
    text = "".join(e.text for e in events if e.type == "text_delta")
    thinking = "".join(e.text for e in events if e.type == "thinking_delta")
    assert text == "Hello"
    assert thinking == "thinking..."
    assert events[-1].type == "done"


def test_openai_stream_tool_calls(mock_server):
    client = _client(mock_server["base"])
    events = list(
        client.stream_with_tools(
            [{"role": "user", "content": "call tool"}],
            tools=[{"type": "function", "function": {"name": "add", "parameters": {}}}],
        )
    )
    started = [e for e in events if e.type == "tool_call_start"]
    ended = [e for e in events if e.type == "tool_call_end"]
    assert started and started[0].tool_call.name == "add"
    assert len(ended) == 1
    assert ended[0].tool_call.id == "call_1"
    assert ended[0].tool_call.arguments == {"a": 2, "b": 3}


def test_openai_non_stream_tools(mock_server):
    client = _client(mock_server["base"])
    resp = client.send_with_tools(
        [{"role": "user", "content": "call tool"}],
        tools=[{"type": "function", "function": {"name": "add", "parameters": {}}}],
    )
    assert resp.stop_reason == "tool_use"
    assert resp.tool_calls == [ToolCall(id="call_1", name="add", arguments={"a": 2, "b": 3})]


def test_anthropic_send_and_stream(mock_server):
    client = _client(mock_server["base"], provider="anthropic", model="claude-x")
    assert client.send([{"role": "user", "content": "ping"}], system="sys") == "pong"

    events = list(client.stream_with_tools([{"role": "user", "content": "hi"}], system="sys"))
    assert "".join(e.text for e in events if e.type == "text_delta") == "Hello"
    assert events[-1].type == "done"

    events = list(
        client.stream_with_tools(
            [{"role": "user", "content": "call tool"}],
            tools=[{"name": "add", "description": "add", "input_schema": {"type": "object"}}],
        )
    )
    ended = [e for e in events if e.type == "tool_call_end"]
    assert ended and ended[0].tool_call.name == "add"
    assert ended[0].tool_call.arguments == {"a": 1}


def test_anthropic_non_stream_tools(mock_server):
    client = _client(mock_server["base"], provider="anthropic", model="claude-x")
    resp = client.send_with_tools(
        [{"role": "user", "content": "call tool"}],
        tools=[{"name": "add", "description": "add", "input_schema": {"type": "object"}}],
    )
    assert resp.tool_calls[0].name == "add"
    assert resp.tool_calls[0].arguments == {"a": 1}


def test_detect_capabilities_ollama(mock_server):
    client = _client(mock_server["base"], model="qwen2.5vl:7b")
    caps = client.detect_capabilities()
    assert caps == {"vision": True, "tools": True, "context": None}
    text_client = _client(mock_server["base"], model="llama3:8b")
    caps = text_client.detect_capabilities()
    assert caps["vision"] is False
    assert caps["tools"] is False


def test_detect_capabilities_lmstudio(mock_server):
    client = _client(mock_server["base"], provider="lmstudio", model="local-model")
    caps = client.detect_capabilities()
    assert caps["vision"] is True
    assert caps["context"] == 8192


def test_error_classification(mock_server):
    client = _client(mock_server["base"])
    with pytest.raises(LLMError) as excinfo:
        client._http_post(mock_server["base"] + "/error404", {"Content-Type": "application/json"}, {})
    assert excinfo.value.kind == "config"
    assert excinfo.value.status == 404
    with pytest.raises(LLMError) as excinfo:
        client._http_post(mock_server["base"] + "/error500", {"Content-Type": "application/json"}, {})
    assert excinfo.value.kind == "unreachable"
    dead = _client("http://127.0.0.1:1/v1")
    with pytest.raises(LLMError) as excinfo:
        dead.send([{"role": "user", "content": "hi"}])
    assert excinfo.value.kind == "unreachable"


def test_create_client_and_helpers(mock_server):
    cfg = AppConfig()
    cfg.profiles["local"] = ProviderConfig(
        name="ollama", base_url=mock_server["base"], model="qwen2.5vl:7b"
    )
    cfg.active_profile = "local"
    cfg.max_tokens = 123
    cfg.temperature = 0.4
    client = create_client(cfg)
    assert client.model == "qwen2.5vl:7b"
    assert client.max_tokens == 123
    assert client.temperature == 0.4
    assert should_strip_thinking("gemma-3") is True
    assert should_strip_thinking("gemma-3", False) is False
    assert should_strip_thinking("qwen") is False
