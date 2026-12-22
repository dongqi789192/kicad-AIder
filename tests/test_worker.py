from kicad_ai.core.conversation import Conversation
from kicad_ai.core.loop_control import resolve_turn_outcome, should_continue_loop
from kicad_ai.llm.client import LLMError, LLMStreamEvent, ToolCall
from kicad_ai.ui import worker as worker_module
from kicad_ai.ui.worker import ChatWorker


class FakeClient:
    api_style = "openai"
    model = "fake-model"
    response_truncated = False

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def stream_with_tools(self, messages, system="", tools=None):
        self.calls.append({"messages": messages, "system": system, "tools": tools})
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        yield from step


class FakeRegistry:
    def __init__(self):
        self.called = []

    def to_openai_schema(self, filter_names=None):
        return [{"type": "function", "function": {"name": "demo", "parameters": {}}}]

    def to_anthropic_schema(self, filter_names=None):
        return [{"name": "demo", "input_schema": {}}]


def _text_events(text, thinking=""):
    events = []
    if thinking:
        events.append(LLMStreamEvent(type="thinking_delta", text=thinking))
    for ch in text:
        events.append(LLMStreamEvent(type="text_delta", text=ch))
    events.append(LLMStreamEvent(type="done"))
    return events


def _run_worker(monkeypatch, fake_client, **kwargs):
    monkeypatch.setattr(worker_module, "create_client", lambda cfg: fake_client)
    conv = kwargs.pop("conversation", None) or Conversation()
    tokens, finish, errors, tool_events = [], [], [], []
    w = ChatWorker(
        conv,
        "system prompt",
        on_token=tokens.append,
        on_finished=lambda text, rounds, truncated: finish.append((text, rounds, truncated)),
        on_error=errors.append,
        on_tool_start=lambda name, cid: tool_events.append(("start", name)),
        on_tool_end=lambda name, cid, ok, text, elapsed: tool_events.append(("end", name, ok, text)),
        **kwargs,
    )
    w.run()
    return w, tokens, finish, errors, tool_events


def test_simple_stream(monkeypatch):
    conv = Conversation()
    conv.add_user_message("hello")
    fake = FakeClient([_text_events("Hi!", thinking="hmm")])
    w, tokens, finish, errors, _ = _run_worker(monkeypatch, fake, conversation=conv)
    assert tokens == list("Hi!")
    assert len(finish) == 1
    text, rounds, truncated = finish[0]
    assert text == "Hi!" and rounds == [] and truncated is False
    assert errors == []
    # 原始会话未被直接修改（由面板合并）
    assert len(conv.messages) == 1
    assert fake.calls[0]["system"] == "system prompt"


def test_tool_loop_and_images(monkeypatch):
    conv = Conversation()
    conv.add_user_message("check board")
    tool_step = [
        LLMStreamEvent(type="text_delta", text="Let me check."),
        LLMStreamEvent(
            type="tool_call_start", tool_call=ToolCall(id="c1", name="demo", arguments={})
        ),
        LLMStreamEvent(
            type="tool_call_end",
            tool_call=ToolCall(id="c1", name="demo", arguments={"x": 1}),
        ),
        LLMStreamEvent(type="done"),
    ]
    final_step = _text_events("All good.")
    fake = FakeClient([tool_step, final_step])
    registry = FakeRegistry()
    executed = []

    def execute_tool(name, args):
        executed.append((name, args))
        return {
            "success": True,
            "output": "ok",
            "error": "",
            "images": [{"mimeType": "image/png", "data": "QUJD"}],
        }

    w, tokens, finish, errors, tool_events = _run_worker(
        monkeypatch,
        fake,
        conversation=conv,
        registry=registry,
        execute_tool=execute_tool,
    )
    assert errors == []
    assert executed == [("demo", {"x": 1})]
    assert ("start", "demo") in tool_events
    assert any(e[0] == "end" and e[1] == "demo" and e[2] for e in tool_events)
    assert len(finish) == 1
    text, rounds, truncated = finish[0]
    assert "Let me check." in text and "All good." in text
    assert len(rounds) == 2
    assert rounds[0]["tool_calls"][0]["name"] == "demo"
    assert rounds[0]["results"][0]["content"] == "ok"
    assert rounds[0]["images"][0]["images"][0]["data"] == "QUJD"
    assert rounds[1]["assistant_text"] == "All good."
    # 第二轮请求应包含工具结果
    second_messages = fake.calls[1]["messages"]
    assert any(m["role"] == "tool" for m in second_messages)
    # 工具图片作为 user 图片消息加入
    assert any(
        isinstance(m.get("content"), list)
        and any(b.get("type") == "image_url" for b in m["content"])
        for m in second_messages
    )


def test_error_callback(monkeypatch):
    fake = FakeClient([LLMError("connection failed", kind="unreachable")])
    _, _, finish, errors, _ = _run_worker(monkeypatch, fake)
    assert errors == ["connection failed"]
    assert finish == []


def test_cancel_stops_stream(monkeypatch):
    holder = {}

    def on_token(chunk):
        holder["w"].cancel()

    monkeypatch.setattr(worker_module, "create_client", lambda cfg: FakeClient([_text_events("abcdef")]))
    conv = Conversation()
    conv.add_user_message("hi")
    finished = []
    w = ChatWorker(
        conv,
        "sys",
        on_token=on_token,
        on_finished=lambda text, rounds, truncated: finished.append(text),
    )
    holder["w"] = w
    w.run()
    assert finished and "停止" in finished[0]


def test_loop_control_helpers():
    assert should_continue_loop(3, 0, False)
    assert should_continue_loop(0, 99, False)
    assert not should_continue_loop(3, 3, False)
    assert not should_continue_loop(0, 0, True)
    assert resolve_turn_outcome(False, [], True) == "stopped"
    assert resolve_turn_outcome(True, [], False) == "truncated"
    assert resolve_turn_outcome(False, [], False) == "done"
    assert resolve_turn_outcome(False, [1], False) == "tools"
