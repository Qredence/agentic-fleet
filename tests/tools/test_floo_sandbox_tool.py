"""Tests for FlooSandboxTool schema, disabled mode, and sandbox execution.

The tool module is loaded directly from its source file with lightweight
stand-ins for agent-framework and the floo-sandbox SDK, mirroring
test_tavily_mcp_tool.py, so no network or Floo account is needed.
"""

import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock


class _FakeStream:
    def __init__(self, text: str):
        self._text = text

    def read(self) -> str:
        return self._text


class _FakeProcess:
    stdout = _FakeStream("hello from Floo\n")
    stderr = _FakeStream("")

    def wait(self) -> int:
        return 0


class _FakeSandbox:
    terminated = False
    written: dict[str, str] = {}

    class filesystem:  # noqa: N801 - mirrors the SDK attribute name
        @staticmethod
        def write_text(data: str, remote_path: str) -> None:
            _FakeSandbox.written[remote_path] = data

    @staticmethod
    def exec(*args: str) -> _FakeProcess:
        assert args == ("python3", "/tmp/main.py")
        return _FakeProcess()

    @staticmethod
    def terminate() -> None:
        _FakeSandbox.terminated = True


def _install_stubs() -> MagicMock:
    """Register stand-ins for agent_framework, tools.base, and floo_sandbox."""
    serialization = types.ModuleType("agent_framework._serialization")

    class SerializationMixin:
        pass

    serialization.SerializationMixin = SerializationMixin  # type: ignore[attr-defined]
    tools_mod = types.ModuleType("agent_framework._tools")

    class ToolProtocol:
        pass

    tools_mod.ToolProtocol = ToolProtocol  # type: ignore[attr-defined]
    sys.modules.setdefault("agent_framework", types.ModuleType("agent_framework"))
    sys.modules["agent_framework._serialization"] = serialization
    sys.modules["agent_framework._tools"] = tools_mod

    base = types.ModuleType("agentic_fleet.tools.base")

    class SchemaToolMixin:
        schema: dict[str, Any]

        def to_dict(self, **kwargs: Any) -> dict[str, Any]:
            return self.schema

    base.SchemaToolMixin = SchemaToolMixin  # type: ignore[attr-defined]
    sys.modules.setdefault("agentic_fleet", types.ModuleType("agentic_fleet"))
    sys.modules.setdefault("agentic_fleet.tools", types.ModuleType("agentic_fleet.tools"))
    sys.modules["agentic_fleet.tools.base"] = base

    floo = MagicMock(name="floo_sandbox")
    floo.App.lookup.return_value = MagicMock(name="app")
    floo.Image.debian_slim.return_value = MagicMock(name="image")
    floo.Sandbox.create.return_value = _FakeSandbox
    sys.modules["floo_sandbox"] = floo
    return floo


def _load_tool_class():
    module_path = (
        Path(__file__).parent.parent.parent
        / "src"
        / "agentic_fleet"
        / "tools"
        / "floo_sandbox_tool.py"
    )
    spec = importlib.util.spec_from_file_location("floo_sandbox_tool", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.FlooSandboxTool


_fake_floo = _install_stubs()
FlooSandboxTool = _load_tool_class()


def test_schema_matches_hosted_code_interpreter_shape():
    tool = FlooSandboxTool(api_key="test-key")
    schema = tool.schema
    assert schema["type"] == "function"
    assert schema["function"]["name"] == "FlooSandboxTool"
    params = schema["function"]["parameters"]
    assert params["required"] == ["code"]
    assert set(params["properties"]) == {"code", "timeout"}
    assert tool.to_dict() == schema


def test_disabled_without_key(monkeypatch):
    monkeypatch.delenv("FLOO_KEY", raising=False)
    monkeypatch.delenv("FLOO_API_KEY", raising=False)
    tool = FlooSandboxTool()
    result = asyncio.run(tool.run("print(1)"))
    assert "unavailable" in result
    assert "FLOO_KEY" in result


def test_run_executes_in_sandbox_and_terminates():
    _FakeSandbox.terminated = False
    _FakeSandbox.written = {}
    tool = FlooSandboxTool(api_key="test-key")
    result = asyncio.run(tool.run("print('hello from Floo')", timeout=60))
    assert result == "hello from Floo\n"
    assert _FakeSandbox.written == {"/tmp/main.py": "print('hello from Floo')"}
    assert _FakeSandbox.terminated is True
    _fake_floo.Sandbox.create.assert_called_with(
        app=_fake_floo.App.lookup.return_value,
        image=_fake_floo.Image.debian_slim.return_value,
        timeout=60,
    )
