import io
import json

from kicad_ai.mcp.server import MCPServer
from kicad_ai.tools.registry import ToolDefinition, ToolParam, ToolRegistry, ToolResult


def _registry():
    reg = ToolRegistry()

    def echo(text):
        return ToolResult(success=True, output=f"echo:{text}")

    def fail():
        return ToolResult(success=False, error="nope")

    reg.register(
        ToolDefinition(
            name="echo",
            description="Echo text",
            parameters=[ToolParam("text", "string", "text")],
            handler=echo,
        )
    )
    reg.register(ToolDefinition(name="fail", description="fail", parameters=[], handler=fail))
    return reg


def test_initialize_ping_and_list():
    server = MCPServer(registry=_registry())
    init = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
    )
    assert init["result"]["serverInfo"]["name"] == "kicad-ai"
    assert "tools" in init["result"]["capabilities"]
    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}
    listed = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tools = listed["result"]["tools"]
    assert [t["name"] for t in tools] == ["echo", "fail"]
    assert tools[0]["inputSchema"]["required"] == ["text"]


def test_tools_call_success_error_and_unknown_method():
    server = MCPServer(registry=_registry())
    ok = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "echo", "arguments": {"text": "hi"}}}
    )
    assert ok["result"]["isError"] is False
    assert ok["result"]["content"] == [{"type": "text", "text": "echo:hi"}]

    bad = server.handle_message(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "fail", "arguments": {}}}
    )
    assert bad["result"]["isError"] is True
    assert bad["result"]["content"][0]["text"] == "nope"

    missing = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "unknown"})
    assert missing["error"]["code"] == -32601


def test_parse_error_and_stdio_loop():
    inp = io.StringIO(
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                "{not json",
            ]
        )
        + "\n"
    )
    out = io.StringIO()
    server = MCPServer(registry=_registry(), stdin=inp, stdout=out)
    server.serve_forever()
    lines = [json.loads(l) for l in out.getvalue().splitlines() if l.strip()]
    assert lines[0]["id"] == 1
    assert lines[1]["id"] == 2
    assert lines[2]["error"]["code"] == -32700


def test_content_length_framing():
    body = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"})
    inp = io.StringIO(f"Content-Length: {len(body)}\r\n\r\n{body}")
    out = io.StringIO()
    server = MCPServer(registry=_registry(), stdin=inp, stdout=out)
    server.serve_forever()
    response = json.loads(out.getvalue().strip())
    assert response["id"] == 9 and response["result"] == {}
