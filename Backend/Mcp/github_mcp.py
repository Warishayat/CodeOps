import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from dotenv import load_dotenv
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools


load_dotenv(Path(__file__).resolve().parent.parent / ".env")

GITHUB_PERSONAL_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()

if not GITHUB_PERSONAL_TOKEN:
    raise ValueError("GITHUB_TOKEN missing hai. Pehle naya classic token set karein.")

client = MultiServerMCPClient(
    {
        "github": {
            "transport": "streamable_http",
            "url": "https://api.githubcopilot.com/mcp/",
            "headers": {
                "Authorization": f"Bearer {GITHUB_PERSONAL_TOKEN}",
                "X-MCP-Toolsets": "all",
            },
        }
    }
)

github_tools: list = []
_tools_lock: asyncio.Lock | None = None


@asynccontextmanager
async def github_mcp_session():
    """Keep a single persistent GitHub MCP session open across the pipeline run."""
    global github_tools
    async with client.session("github") as session:
        tools = await load_mcp_tools(session)
        github_tools = tools
        print("========== GITHUB MCP TOOLS ==========")
        for tool in github_tools:
            print(tool.name)
        try:
            yield github_tools
        finally:
            github_tools = []


async def get_github_tools() -> list:
    """Return active session tools if available, otherwise load via client."""
    global github_tools, _tools_lock
    if github_tools:
        return github_tools

    if _tools_lock is None:
        _tools_lock = asyncio.Lock()

    async with _tools_lock:
        if not github_tools:
            tools = await client.get_tools()
            github_tools = tools
            print("========== GITHUB MCP TOOLS ==========")
            for tool in github_tools:
                print(tool.name)

    return github_tools
