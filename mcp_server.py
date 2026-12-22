#!/usr/bin/env python3
"""KiCad AI 的 MCP stdio 服务器入口。

用法：
    python3 mcp_server.py

在 MCP 客户端（Claude Desktop / Cherry Studio 等）中配置为 stdio 服务器即可。
板级操作需要 KiCad 运行环境；独立运行时原理图与 kicad-cli 工具可用。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kicad_ai.mcp.server import MCPServer


def main():
    server = MCPServer()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
