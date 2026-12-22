from kicad_ai.tools.registry import (
    ToolDefinition,
    ToolParam,
    ToolRegistry,
    ToolResult,
)


def _demo_registry():
    reg = ToolRegistry()

    def add(a, b=1):
        return ToolResult(success=True, output=str(a + b), data={"sum": a + b})

    def boom():
        raise RuntimeError("boom")

    reg.register(
        ToolDefinition(
            name="add",
            description="Add two numbers",
            parameters=[
                ToolParam("a", "integer", "first"),
                ToolParam("b", "integer", "second", required=False, default=1),
                ToolParam("mode", "string", "mode", required=False, enum=["x", "y"]),
            ],
            handler=add,
        )
    )
    reg.register(
        ToolDefinition(name="boom", description="always fails", parameters=[], handler=boom)
    )
    return reg


def test_schema_generation():
    reg = _demo_registry()
    oai = reg.to_openai_schema()
    assert oai[0]["type"] == "function"
    fn = oai[0]["function"]
    assert fn["name"] == "add"
    assert fn["parameters"]["required"] == ["a"]
    assert fn["parameters"]["properties"]["b"]["default"] == 1
    assert fn["parameters"]["properties"]["mode"]["enum"] == ["x", "y"]

    anth = reg.to_anthropic_schema({"add"})
    assert len(anth) == 1
    assert anth[0]["input_schema"]["type"] == "object"

    mcp = reg.to_mcp_schema()
    assert mcp[0]["inputSchema"]["properties"]["a"]["type"] == "integer"


def test_execute_and_errors():
    reg = _demo_registry()
    ok = reg.execute("add", {"a": 2, "b": 3})
    assert ok.success and ok.output == "5" and ok.data == {"sum": 5}
    missing = reg.execute("nope", {})
    assert not missing.success and "未知工具" in missing.error
    wrong_args = reg.execute("add", {"bad": 1})
    assert not wrong_args.success and "参数错误" in wrong_args.error
    failed = reg.execute("boom", {})
    assert not failed.success and "boom" in failed.error


def test_search_and_filter():
    reg = _demo_registry()
    assert [t.name for t in reg.search_tools("number")] == ["add"]
    assert len(reg.to_openai_schema({"boom"})) == 1
    assert reg.get("add") is not None
    assert reg.list_name_description_pairs()[0][0] == "add"


def test_default_registry_has_expected_tools():
    from kicad_ai.tools.setup import create_default_registry

    reg = create_default_registry()
    names = {t.name for t in reg.list_tools()}
    expected = {
        "get_board_info", "list_footprints", "place_footprint", "move_footprint",
        "add_track", "add_via", "add_zone", "run_drc", "export_board",
        "capture_viewport", "execute_code", "get_schematic_info",
        "add_schematic_component", "add_schematic_wire", "run_erc", "use_skill",
    }
    assert expected.issubset(names)
    assert len(names) == len(reg.list_tools())  # 无重复
