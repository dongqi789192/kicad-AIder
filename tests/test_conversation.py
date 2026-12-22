import os

from kicad_ai.core.conversation import Conversation


def _image_block(data="AAAA"):
    return {"type": "image", "source": "base64", "media_type": "image/png", "data": data}


def test_user_message_with_images_conversion():
    conv = Conversation()
    conv.add_user_message("看图", images=[_image_block()])
    oai = conv.get_messages_for_api(api_style="openai")
    assert oai[0]["role"] == "user"
    kinds = [b["type"] for b in oai[0]["content"]]
    assert kinds == ["text", "image_url"]
    assert oai[0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")

    anth = conv.get_messages_for_api(api_style="anthropic")
    assert anth[0]["content"][1]["type"] == "image"
    assert anth[0]["content"][1]["source"]["media_type"] == "image/png"


def test_tool_call_and_result_conversion():
    conv = Conversation()
    conv.add_user_message("hi")
    conv.add_assistant_message(
        "calling",
        tool_calls=[{"id": "c1", "name": "get_board_info", "arguments": {"a": 1}}],
        reasoning_content="think",
    )
    conv.add_tool_result("c1", "result1")
    conv.add_tool_result("c2", "result2")

    oai = conv.get_messages_for_api(api_style="openai")
    assert oai[1]["tool_calls"][0]["function"]["name"] == "get_board_info"
    assert oai[1]["reasoning_content"] == "think"
    assert oai[2]["role"] == "tool" and oai[2]["tool_call_id"] == "c1"
    assert oai[3]["role"] == "tool" and oai[3]["content"] == "result2"

    anth = conv.get_messages_for_api(api_style="anthropic")
    assert anth[1]["role"] == "assistant"
    assert anth[1]["content"][1]["type"] == "tool_use"
    assert anth[1]["content"][1]["input"] == {"a": 1}
    # 两个 tool_result 合并到同一个 user 消息
    assert anth[2]["role"] == "user"
    assert len(anth[2]["content"]) == 2
    assert anth[2]["content"][0]["tool_use_id"] == "c1"


def test_strip_images_and_thinking():
    conv = Conversation()
    conv.add_user_message("x", images=[_image_block()])
    conv.add_assistant_message("y", reasoning_content="secret")
    stripped = conv.get_messages_for_api(api_style="openai", strip_images=True, strip_thinking=True)
    assert all(
        block.get("type") != "image_url" for block in stripped[0]["content"]
    )
    assert "reasoning_content" not in stripped[1]
    kept = conv.get_messages_for_api(api_style="openai", strip_images=False, strip_thinking=False)
    assert kept[1]["reasoning_content"] == "secret"


def test_window_start_keeps_tool_groups():
    conv = Conversation()
    for i in range(3):
        conv.add_user_message("u" * 100)
        conv.add_assistant_message(
            "a", tool_calls=[{"id": f"c{i}", "name": "t", "arguments": {}}]
        )
        conv.add_tool_result(f"c{i}", "r" * 100)
    start = conv.window_start(max_chars=350)
    assert conv.messages[start]["role"] == "user"
    # 窗口内不应出现孤立的 tool_result
    window = conv.messages[start:]
    for idx, msg in enumerate(window):
        if msg["role"] == "tool_result":
            assert idx > 0
            assert window[idx - 1]["role"] in ("assistant", "tool_result")


def test_compact_and_estimation():
    conv = Conversation()
    for i in range(8):
        conv.add_user_message(f"message {i} " + "x" * 100)
        conv.add_assistant_message("answer " + "y" * 100)
    assert conv.estimated_tokens() > 100
    assert conv.needs_compaction(threshold_tokens=10)
    conv.compact("summary text", keep_recent=4)
    assert conv.messages[0]["role"] == "user"
    assert "summary text" in conv.messages[0]["content"]
    assert len(conv.messages) <= 6


def test_save_load_list_and_fork():
    conv = Conversation()
    conv.add_user_message("hello")
    conv.add_assistant_message("world")
    conv.save()
    assert conv.conversation_id in Conversation.list_saved()
    loaded = Conversation.load(conv.conversation_id)
    assert loaded.messages == conv.messages
    fork = conv.fork_for_turn()
    fork.add_user_message("extra")
    assert len(fork.messages) == 3
    assert len(conv.messages) == 2


def test_system_message_with_images():
    conv = Conversation()
    conv.add_system_message("截图", images=[_image_block("BBBB")])
    assert conv.has_images()
    assert conv.messages[0]["content"][0]["text"].startswith("[System]")
    assert conv.messages[0]["content"][1]["type"] == "image"
