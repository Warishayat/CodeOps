import os
from langchain_mcp_adapters.client import MultiServerMCPClient
from dotenv import load_dotenv


load_dotenv()


# Naya Classic PAT (repo scope ke saath) env ya Colab userdata/secret se load karein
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

github_tools = await client.get_tools()

print("========== GITHUB MCP TOOLS ==========")
for tool in github_tools:
    print(tool.name)