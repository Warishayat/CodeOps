import asyncio
import json
import os
import re
import traceback
from urllib.parse import urlparse
from Mcp.github_mcp import get_github_tools
from State.state import CodeOpsState


# --------------------------------------------------
# 2. Repository Configuration & Noise Filter
# --------------------------------------------------

IGNORED_DIRS = {
    "__pycache__",
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "dist",
    "build",
    ".next",
    ".pytest_cache",
    ".mypy_cache",
}

IGNORED_FILE_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".pyd",
    ".so",
    ".dll",
    ".dylib",
    ".lock",
    ".log",
    ".sqlite",
    ".sqlite3",
    ".db",
)


def is_clean_source_entry(entry: dict) -> bool:
    if not isinstance(entry, dict):
        return False
    path = (entry.get("path") or "").replace("\\", "/").strip()
    if not path or entry.get("type") != "blob":
        return False
    parts = set(path.split("/"))
    if parts & IGNORED_DIRS:
        return False
    if path.lower().endswith(IGNORED_FILE_SUFFIXES):
        return False
    return True


DEPENDENCY_FILES = {
    "requirements.txt",
    "pyproject.toml",
    "pipfile",
    "poetry.lock",
    "uv.lock",
    "package.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "composer.json",
    "gemfile",
    "dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    ".env.example",
}

LANGUAGE_EXTENSIONS = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".java": "Java",
    ".kt": "Kotlin",
    ".go": "Go",
    ".rs": "Rust",
    ".cpp": "C++",
    ".c": "C",
    ".cs": "C#",
    ".php": "PHP",
    ".rb": "Ruby",
    ".swift": "Swift",
    ".dart": "Dart",
    ".html": "HTML",
    ".css": "CSS",
    ".sql": "SQL",
    ".sh": "Shell",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".json": "JSON",
}


# --------------------------------------------------
# 3. Technology & Database Detection Mappings
# --------------------------------------------------

TECHNOLOGY_MAP = {
    "frameworks": {
        "FastAPI": ["fastapi"],
        "Django": ["django"],
        "Flask": ["flask"],
        "React": ["react", "react-dom"],
        "Next.js": ["next"],
        "Vue": ["vue"],
        "Angular": ["@angular/core"],
        "Express": ["express"],
        "NestJS": ["@nestjs/core"],
        "Spring Boot": ["spring-boot"],
        "Laravel": ["laravel/framework"],
        "Streamlit": ["streamlit"],
        "Gradio": ["gradio"],
    },
    "libraries": {
        "LangChain": ["langchain", "langchain-core", "langchain-community", "langchain-groq"],
        "LangGraph": ["langgraph"],
        "TensorFlow": ["tensorflow"],
        "Keras": ["keras"],
        "PyTorch": ["torch", "torchvision"],
        "Transformers": ["transformers"],
        "NumPy": ["numpy"],
        "Pandas": ["pandas"],
        "Scikit-Learn": ["scikit-learn", "sklearn"],
        "OpenCV": ["opencv-python", "opencv-python-headless", "cv2"],
        "Pillow": ["pillow", "pil"],
        "Pydantic": ["pydantic"],
        "SQLAlchemy": ["sqlalchemy"],
        "HTTPX": ["httpx"],
        "Requests": ["requests"],
        "OpenAI": ["openai"],
        "Google GenAI / Gemini": ["google-generativeai", "google-genai"],
        "Groq": ["groq", "langchain-groq"],
        "Celery": ["celery"],
    },
    "databases": {
        "PostgreSQL": ["psycopg", "psycopg2", "asyncpg", "postgresql", "postgres"],
        "MySQL": ["mysql", "pymysql", "mysqlclient", "aiomysql"],
        "MongoDB": ["pymongo", "motor", "mongoose", "mongodb"],
        "Redis": ["redis", "aioredis", "upstash-redis"],
        "SQLite": ["sqlite3", "aiosqlite", "sqlite"],
        "Supabase": ["supabase"],
        "Pinecone": ["pinecone", "pinecone-client"],
        "Chroma": ["chromadb"],
        "Qdrant": ["qdrant-client"],
        "Elasticsearch": ["elasticsearch"],
        "DuckDB": ["duckdb"],
    },
    "tools": {
        "Docker": ["dockerfile", "docker-compose"],
        "GitHub Actions": ["github/workflows"],
        "Make": ["makefile"],
        "Pytest": ["pytest"],
        "Tox": ["tox"],
        "Poetry": ["poetry.lock"],
        "uv": ["uv.lock"],
        "npm": ["package-lock.json", "npm-shrinkwrap.json"],
        "Yarn": ["yarn.lock"],
        "pnpm": ["pnpm-lock.yaml"],
        "Cargo": ["cargo.toml"],
        "Go Modules": ["go.mod"],
    },
}


# --------------------------------------------------
# 4. Parse GitHub Repository Tree Response
# --------------------------------------------------

def parse_tree_response(result):
    if isinstance(result, list):
        tree_text = next(
            (
                item["text"]
                for item in result
                if isinstance(item, dict)
                and item.get("type") == "text"
            ),
            None,
        )

        if tree_text is None:
            raise ValueError(
                "No text content found in repository tree response."
            )

        result = json.loads(tree_text)

    elif isinstance(result, str):
        result = json.loads(result)

    elif hasattr(result, "content"):
        text_blocks = [
            item.text
            for item in result.content
            if getattr(item, "type", None) == "text"
        ]

        if not text_blocks:
            raise ValueError("No text block in tree response.")

        result = json.loads(text_blocks[0])

    if not isinstance(result, dict):
        raise ValueError("Invalid repository tree response.")

    tree = result.get("tree")

    if not isinstance(tree, list):
        raise ValueError("Repository tree not found in response.")

    return tree


# --------------------------------------------------
# 5. Detect Repository Technologies & Databases
# --------------------------------------------------

def detect_technologies(clean_tree, file_contents):
    technologies = {
        "languages": set(),
        "frameworks": set(),
        "libraries": set(),
        "databases": set(),
        "tools": set(),
    }

    # 1. Detect programming languages from clean files
    for item in clean_tree:
        path = item.get("path", "")
        if not path:
            continue
        extension = os.path.splitext(path)[1].lower()
        language = LANGUAGE_EXTENSIONS.get(extension)
        if language:
            technologies["languages"].add(language)

    # 2. Combine dependency/config contents + README as fallback signal
    dep_text = "\n".join(
        content.lower()
        for path, content in file_contents.items()
        if not os.path.basename(path).lower().startswith("readme")
    )
    readme_text = "\n".join(
        content.lower()
        for path, content in file_contents.items()
        if os.path.basename(path).lower().startswith("readme")
    )
    all_paths_lower = [
        (item.get("path") or "").lower()
        for item in clean_tree
    ]
    paths_joined = "\n".join(all_paths_lower)

    # 3. Match frameworks, libraries, databases, and tools
    for category, mapping in TECHNOLOGY_MAP.items():
        for tech_name, tokens in mapping.items():
            matched = False
            for token in tokens:
                tok_low = token.lower()
                pattern = (
                    r"(?<![a-z0-9_.-])"
                    + re.escape(tok_low)
                    + r"(?![a-z0-9_.-])"
                )
                if (
                    re.search(pattern, dep_text)
                    or tok_low in paths_joined
                    or (category == "databases" and re.search(pattern, readme_text))
                ):
                    matched = True
                    break
            if matched:
                technologies[category].add(tech_name)

    # 4. Path-based database / structure hints (e.g. `database/` or `.sql` files)
    if any("/database" in p or p.startswith("database") or p.endswith(".sql") for p in all_paths_lower):
        if not technologies["databases"]:
            technologies["databases"].add("SQL / Database Layer")

    return {
        category: sorted(values)
        for category, values in technologies.items()
    }


async def _fetch_tree_skipping_ignored(tree_tool, owner: str, repo: str) -> list[dict]:
    """Walk repository tree non-recursively while skipping ignored directories."""
    collected: list[dict] = []

    async def _walk(tree_sha: str | None, prefix: str):
        args = {"owner": owner, "repo": repo, "recursive": False}
        if tree_sha:
            args["tree_sha"] = tree_sha
        res = await asyncio.wait_for(tree_tool.ainvoke(args), timeout=20.0)
        entries = parse_tree_response(res)
        subdirs = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = (entry.get("path") or "").strip("/")
            if not name:
                continue
            full_path = f"{prefix}/{name}" if prefix else name
            entry_type = entry.get("type")
            if entry_type == "tree":
                if name in IGNORED_DIRS or name.lower() in IGNORED_DIRS:
                    continue
                if entry.get("sha"):
                    subdirs.append((entry["sha"], full_path))
            elif entry_type == "blob":
                collected.append({**entry, "path": full_path})

        for sub_sha, sub_prefix in subdirs:
            await _walk(sub_sha, sub_prefix)

    await _walk(None, "")
    return collected


# --------------------------------------------------
# 6. Main Explore Repository Node
# --------------------------------------------------

async def explore_repository_node(state: CodeOpsState) -> dict:
    try:
        # STEP 1: Extract repository owner and name
        parsed = urlparse(str(state["repo_url"]))

        if parsed.scheme not in ("http", "https"):
            raise ValueError("Invalid GitHub repository URL.")

        if parsed.netloc.lower() != "github.com":
            raise ValueError("URL must point to github.com.")

        parts = parsed.path.strip("/").split("/")

        if len(parts) < 2:
            raise ValueError("Invalid GitHub repository URL.")

        owner = parts[0]
        repo = parts[1].removesuffix(".git")

        if not owner or not repo:
            raise ValueError("Repository owner or name is missing.")

        print(f"Exploring repository: {owner}/{repo}")

        github_tools = await get_github_tools()
        tree_tool = next(
            tool for tool in github_tools
            if tool.name == "get_repository_tree"
        )
        file_tool = next(
            tool for tool in github_tools
            if tool.name == "get_file_contents"
        )

        # STEP 2: Retrieve repository tree using MCP (fallback to non-recursive walk on timeout)
        try:
            tree_result = await asyncio.wait_for(
                tree_tool.ainvoke({
                    "owner": owner,
                    "repo": repo,
                    "recursive": True,
                }),
                timeout=20.0,
            )
            raw_tree = parse_tree_response(tree_result)
        except TimeoutError:
            print("Recursive tree timed out; walking tree non-recursively while skipping ignored dirs...")
            raw_tree = await _fetch_tree_skipping_ignored(tree_tool, owner, repo)

        if not raw_tree:
            raise ValueError("Repository tree is empty.")

        clean_tree = [
            item for item in raw_tree
            if is_clean_source_entry(item)
        ]

        print(
            f"Total repository entries: {len(raw_tree)} "
            f"(Clean files: {len(clean_tree)})"
        )

        # STEP 3: Select README and dependency files from clean entries
        file_paths = [item["path"] for item in clean_tree]

        readme_files = [
            path for path in file_paths
            if os.path.basename(path).lower().startswith("readme")
        ]

        dependency_files = [
            path for path in file_paths
            if os.path.basename(path).lower() in DEPENDENCY_FILES
        ]

        selected_files = list(dict.fromkeys(
            readme_files[:1] + dependency_files
        ))

        print(f"Selected files: {len(selected_files)}")

        # STEP 4: Retrieve file contents using GitHub MCP
        dependency_file_contents = {}

        for path in selected_files:
            result = await file_tool.ainvoke({
                "owner": owner,
                "repo": repo,
                "path": path,
            })

            if isinstance(result, list):
                content_blocks = [
                    item["text"]
                    for item in result
                    if isinstance(item, dict)
                    and item.get("type") == "text"
                    and "successfully downloaded" not in item.get("text", "")
                ]

                if not content_blocks:
                    raise ValueError(f"File content not found: {path}")

                content = "\n".join(content_blocks)
            else:
                raise ValueError(f"Unexpected MCP response for: {path}")

            dependency_file_contents[path] = content
            print(f"Fetched using GitHub MCP: {path}")

        # STEP 5: Detect technologies & databases
        repo_tools = detect_technologies(
            clean_tree,
            dependency_file_contents,
        )

        print("\nDetected technologies:")
        for category, items in repo_tools.items():
            print(f"{category}: {items}")

        # STEP 6: Return updated state
        return {
            "repo_owner": owner,
            "repo_name": repo,
            "repo_tree": clean_tree,
            "dependency_file_contents": dependency_file_contents,
            "repo_tools": repo_tools,
            "current_status": "exploration_completed",
            "error": [],
        }

    except Exception as e:
        traceback.print_exc()

        return {
            "current_status": "exploration_failed",
            "error": [repr(e)],
        }