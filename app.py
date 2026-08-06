"""Run a local hotel booking workflow with OpenAI Responses + Playwright MCP."""

import asyncio
import json
import os
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import AsyncOpenAI


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent
DOWNLOAD_DIR = ROOT / "downloads"
SKILL_FILE = ROOT / "skills" / "hotel-booking-workflow" / "SKILL.md"
TRACE_FILE = ROOT / "response-chain.log"
MAX_TOOL_TURNS = 80


def load_skill() -> str:
    """Read the complete skill, including its YAML frontmatter."""
    return SKILL_FILE.read_text(encoding="utf-8").strip()


def show(title: str, content: str) -> None:
    """Write one readable part of the response chain to the log file."""
    entry = f"\n{'=' * 72}\n{title}\n{'=' * 72}\n{content}\n"
    with TRACE_FILE.open("a", encoding="utf-8") as trace:
        trace.write(entry)
        trace.flush()


def summarize_playwright_result(output: str) -> str:
    """Keep the browser facts that explain the model's next decision."""
    important_terms = (
        "### Page",
        "### Result",
        "### Error",
        "### Events",
        "Page URL:",
        "Page Title:",
        "Found ",
        "No matches",
        "selected",
        "Preparing",
        "Downloading",
        "Downloaded",
        "Waited for",
        "Snapshot](",
        "button \"",
        "tab \"",
        "option \"",
        "checkbox \"",
    )
    lines = [
        line for line in output.splitlines()
        if any(term.lower() in line.lower() for term in important_terms)
    ]

    if not lines:
        lines = output.splitlines()[:12]

    summary = "\n".join(lines[:40])
    if len(lines) > 40:
        summary += f"\n[Omitted {len(lines) - 40} additional matching lines]"
    return summary or "Tool completed without a textual result."


# -----------------------------------------------------------------------------
# Playwright MCP connection
# -----------------------------------------------------------------------------

class PlaywrightMCP:
    """Start Playwright MCP and expose its tools to the Responses API."""

    def __init__(self) -> None:
        self.stack = AsyncExitStack()
        self.session: ClientSession | None = None
        self.tools: list[dict[str, Any]] = []

    async def __aenter__(self) -> "PlaywrightMCP":
        server = StdioServerParameters(
            command="npx.cmd",
            args=["@playwright/mcp", "--output-dir", str(DOWNLOAD_DIR)],
            cwd=str(ROOT),
        )

        read, write = await self.stack.enter_async_context(stdio_client(server))
        self.session = await self.stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()

        mcp_tools = (await self.session.list_tools()).tools
        self.tools = [
            {
                "type": "function",
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.inputSchema,
                "strict": False,
            }
            for tool in mcp_tools
        ]

        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.stack.aclose()

    async def call(self, name: str, arguments: dict[str, Any]) -> str:
        if self.session is None:
            raise RuntimeError("Playwright MCP is not connected.")

        result = await self.session.call_tool(name, arguments)
        parts: list[str] = []
        for item in result.content:
            if item.type == "text":
                parts.append(item.text)
            else:
                parts.append(json.dumps(item.model_dump(mode="json"), ensure_ascii=False))

        if result.structuredContent is not None:
            parts.append(
                "Structured result:\n"
                + json.dumps(result.structuredContent, ensure_ascii=False, default=str)
            )

        message = "\n\n".join(parts) or "Tool completed without additional output."
        return f"Tool error:\n{message}" if result.isError else message


# -----------------------------------------------------------------------------
# OpenAI Responses API tool loop
# -----------------------------------------------------------------------------

async def run_task(
    openai: AsyncOpenAI,
    playwright: PlaywrightMCP,
    task: str,
    model: str,
) -> str:
    """Send the skill to OpenAI and execute each requested Playwright tool."""

    tool_names = ", ".join(tool["name"] for tool in playwright.tools)
    show(
        "START - REQUEST SENT TO LLM",
        f"Model: {model}\n\nTask from SKILL.md:\n{task}\n\n"
        f"Playwright tools available ({len(playwright.tools)}):\n{tool_names}",
    )
    response = await openai.responses.create(
        model=model,
        input=task,
        tools=playwright.tools,
        parallel_tool_calls=False,
        store=True,
    )
    for iteration in range(1, MAX_TOOL_TURNS + 1):
        tool_calls = [item for item in response.output if item.type == "function_call"]
        if not tool_calls:
            show("FINAL LLM RESPONSE", response.output_text or "(No text response)")
            return response.output_text

        tool_outputs = []
        for call in tool_calls:
            try:
                arguments = json.loads(call.arguments or "{}")
                show(
                    f"LOOP {iteration} - LLM DECISION",
                    f"type: {call.type}\n"
                    f"call_id: {call.call_id}\n"
                    f"name: {call.name}\n"
                    f"arguments:\n"
                    f"{json.dumps(arguments, indent=2, ensure_ascii=False)}",
                )
                output = await playwright.call(call.name, arguments)
            except Exception as error:
                output = f"Tool execution failed: {type(error).__name__}: {error}"

            show(
                f"LOOP {iteration} - PLAYWRIGHT OUTCOME",
                f"Function: {call.name}\n"
                f"call_id: {call.call_id}\n"
                f"Success: {not output.startswith(('Tool error:', 'Tool execution failed:'))}\n"
                f"Full feedback size: {len(output):,} characters\n\n"
                f"Important browser facts:\n{summarize_playwright_result(output)}",
            )
            tool_outputs.append(
                {
                    "type": "function_call_output",
                    "call_id": call.call_id,
                    "output": output,
                }
            )

        feedback_parts = []
        for call, item in zip(tool_calls, tool_outputs):
            feedback_parts.append(
                f"type: {item['type']}\n"
                f"call_id: {item['call_id']}\n"
                f"linked Playwright function: {call.name}\n"
                f"output sent to LLM: {len(item['output']):,} characters"
            )

        feedback_details = "\n\n---\n\n".join(feedback_parts)
        show(
            f"LOOP {iteration} - FEEDBACK SENT TO LLM",
            f"previous_response_id: {response.id}\n"
            f"\n{feedback_details}\n\n"
            "The complete Playwright result is sent once to the LLM and is not duplicated in this log.",
        )
        response = await openai.responses.create(
            model=model,
            previous_response_id=response.id,
            input=tool_outputs,
            tools=playwright.tools,
            parallel_tool_calls=False,
            store=True,
        )

    raise RuntimeError(f"The tool loop exceeded {MAX_TOOL_TURNS} turns.")


# -----------------------------------------------------------------------------
# Hotel booking workflow
# -----------------------------------------------------------------------------

async def main() -> None:
    load_dotenv(ROOT / ".env")
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("Add OPENAI_API_KEY to your .env file.")

    DOWNLOAD_DIR.mkdir(exist_ok=True)
    TRACE_FILE.write_text("", encoding="utf-8")
    model = os.getenv("OPENAI_MODEL", "gpt-5.6-sol")
    openai = AsyncOpenAI()

    async with PlaywrightMCP() as playwright:
        await run_task(
            openai,
            playwright,
            load_skill(),
            model,
        )

        show("COMPLETE", "Hotel booking workflow completed. Browser remains open.")
        await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
