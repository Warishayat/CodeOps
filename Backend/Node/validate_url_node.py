from urllib.parse import urlparse
from State.state import CodeOpsState


def validate_url_node(state: CodeOpsState):
    repo_url = str(state.get("repo_url") or "").strip()
    parsed_url = urlparse(repo_url)

    path = parsed_url.path.strip("/").removesuffix(".git")

    if (
        parsed_url.scheme != "https"
        or parsed_url.netloc.lower() != "github.com"
        or len(path.split("/")) != 2
        or not all(path.split("/"))
    ):
        msg = "Invalid GitHub repository URL"
        return {
            "current_status": "invalid_url",
            "error": [msg],
            "errors": [msg],
        }

    return {
        "current_status": "url_validated",
        "error": [],
        "errors": [],
    }
