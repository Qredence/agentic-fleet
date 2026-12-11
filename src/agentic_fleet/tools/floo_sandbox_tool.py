"""Floo sandbox code-execution tool for agent-framework.

Runs Python code in an isolated Floo sandbox through the ``floo-sandbox``
Python SDK, with the same function-style schema as
``HostedCodeInterpreterAdapter`` (``code`` plus an optional ``timeout``), so
agents can swap the Azure hosted interpreter for Floo without changing how
they call the tool.

Floo (https://getfloo.com) builds and runs production web apps for agents:
hosting, Postgres, auth, scheduled jobs and storage, plus isolated
code-execution sandboxes through its API.

Install the optional dependency and set a Floo API key::

    uv add "agentic-fleet[floo]"
    export FLOO_KEY="..."  # FLOO_API_KEY, the SDK's own name, also works

Without a key or the SDK, the tool operates in disabled mode (like
``TavilySearchTool``) and ``run`` returns an explanatory message instead of
raising at import or construction time.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from agent_framework._serialization import SerializationMixin
from agent_framework._tools import ToolProtocol

from agentic_fleet.tools.base import SchemaToolMixin

try:  # Optional dependency: keep import non-fatal at module load time
    import floo_sandbox

    _floo_import_error: Exception | None = None
except (ImportError, ModuleNotFoundError) as exc:
    floo_sandbox = None  # type: ignore[assignment]
    _floo_import_error = exc

logger = logging.getLogger(__name__)


class FlooSandboxTool(SchemaToolMixin, ToolProtocol, SerializationMixin):
    """Execute Python code in an isolated Floo sandbox."""

    def __init__(self, api_key: str | None = None, app_name: str = "agentic-fleet"):
        """Initialize the Floo sandbox tool.

        Args:
            api_key: Floo API key. Defaults to the ``FLOO_KEY`` environment
                variable, falling back to ``FLOO_API_KEY`` (the name the
                ``floo-sandbox`` SDK reads). A person's key may also need
                ``FLOO_ORG_ID`` set to the org the sandboxes act in.
            app_name: Name of the Floo app sandboxes are created under;
                created on first use if it does not exist.
        """
        self.api_key = api_key or os.getenv("FLOO_KEY") or os.getenv("FLOO_API_KEY")
        self.app_name = app_name
        self._disabled = False
        self._disabled_reason: str | None = None

        if not self.api_key:
            logger.warning(
                "FLOO_KEY not set. FlooSandboxTool will operate in disabled mode. "
                "Code execution will return an informative message instead of running."
            )
            self._disabled = True
            self._disabled_reason = "Missing FLOO_KEY environment variable"
        elif floo_sandbox is None:
            logger.warning(
                "The 'floo-sandbox' package is not installed. FlooSandboxTool will "
                "operate in disabled mode. Install it with: uv add 'agentic-fleet[floo]'"
            )
            self._disabled = True
            self._disabled_reason = "floo-sandbox package not installed"

        self.name: str = "FlooSandboxTool"
        self.description = (
            "Execute Python code snippets in an isolated Floo sandbox environment "
            "for analysis, data transformation, and quick computation."
        )
        self.additional_properties: dict[str, Any] | None = {}

    @property
    def schema(self) -> dict[str, Any]:
        """Return the tool schema."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "Python code to execute in the sandbox",
                        },
                        "timeout": {
                            "type": "integer",
                            "description": "Optional execution timeout in seconds",
                            "default": 30,
                        },
                    },
                    "required": ["code"],
                },
            },
        }

    def _execute_sync(self, code: str, timeout: int) -> str:
        """Run ``code`` in a fresh Floo sandbox and format its output."""
        # The SDK reads its key from FLOO_API_KEY; honor a key passed to the
        # constructor or via FLOO_KEY by handing it over under that name.
        if self.api_key and os.getenv("FLOO_API_KEY") != self.api_key:
            os.environ["FLOO_API_KEY"] = self.api_key

        app = floo_sandbox.App.lookup(self.app_name, create_if_missing=True)
        sandbox = floo_sandbox.Sandbox.create(
            app=app,
            image=floo_sandbox.Image.debian_slim(),
            timeout=timeout,
        )
        try:
            sandbox.filesystem.write_text(code, "/tmp/main.py")
            process = sandbox.exec("python3", "/tmp/main.py")
            stdout = process.stdout.read()
            stderr = process.stderr.read()
            exit_code = process.wait()
        finally:
            sandbox.terminate()

        parts = [stdout] if stdout else []
        if stderr:
            parts.append(f"stderr:\n{stderr}")
        if exit_code:
            parts.append(f"Process exited with code {exit_code}.")
        return "\n".join(parts) if parts else "(no output)"

    async def run(self, code: str, **kwargs: Any) -> str:
        """Execute Python code in a Floo sandbox.

        Args:
            code: Python code to execute.
            **kwargs: Optional modifiers:
                timeout (int): Sandbox lifetime / execution timeout in
                    seconds; defaults to 30.

        Returns:
            The code's stdout, with stderr and a non-zero exit code appended
            when present, or an informative message when disabled or on error.
        """
        if self._disabled:
            return (
                f"⚠️ Code execution is currently unavailable ({self._disabled_reason}). "
                "Please configure the FLOO_KEY environment variable and install "
                "'agentic-fleet[floo]' to enable Floo sandbox execution."
            )

        timeout = kwargs.get("timeout", 30)
        if not isinstance(timeout, int) or timeout <= 0:
            timeout = 30

        try:
            return await asyncio.to_thread(self._execute_sync, code, timeout)
        except Exception as e:
            return f"Error executing code in Floo sandbox: {e}"

    def __str__(self) -> str:
        return self.name

    # to_dict inherited from SchemaToolMixin
