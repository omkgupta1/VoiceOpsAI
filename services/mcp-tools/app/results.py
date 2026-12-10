"""
The uniform result of a tool, and how it travels over MCP.

Failures are values, not exceptions: a tool that *returns* a failure lets the
model explain the problem to the customer. Over MCP a result becomes
`structuredContent` — `{"ok": true, "data": ...}` or `{"ok": false, "error_code",
"message", "retryable"}` — with `isError` set on failure. `retryable` must
survive the hop: the AI service's queue decides on it whether a confirmed change
that failed is retried in the background.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from mcp_types import CallToolResult, TextContent


@dataclass(slots=True)
class ToolResult:
    ok: bool
    data: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    retryable: bool = False
    duration_ms: int = 0

    @classmethod
    def success(cls, data: dict[str, Any], duration_ms: int = 0) -> ToolResult:
        return cls(ok=True, data=data, duration_ms=duration_ms)

    @classmethod
    def failure(
        cls, code: str, message: str, *, retryable: bool = False, duration_ms: int = 0
    ) -> ToolResult:
        return cls(ok=False, error_code=code, error_message=message,
                   retryable=retryable, duration_ms=duration_ms)

    def to_mcp(self) -> CallToolResult:
        if self.ok:
            structured: dict[str, Any] = {
                "ok": True, "data": self.data or {}, "duration_ms": self.duration_ms,
            }
        else:
            structured = {
                "ok": False, "error_code": self.error_code, "message": self.error_message,
                "retryable": self.retryable, "duration_ms": self.duration_ms,
            }
        # The text block is for clients that only read text; ours reads the
        # structured form.
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(structured, default=str))],
            structured_content=structured,
            is_error=not self.ok,
        )
