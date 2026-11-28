from urllib.parse import urlparse
from State.state import CodeOpsState

def validate_url_node(state: CodeOpsState):

    repo_url = str(state["repo_url"]).strip()
    parsed_url = urlparse(repo_url)

    path = parsed_url.path.strip("/").removesuffix(".git")

    if (
        parsed_url.scheme != "https"
        or parsed_url.netloc.lower() != "github.com"
        or len(path.split("/")) != 2
        or not all(path.split("/"))
    ):
        return {
            "errors": ["Invalid GitHub repository URL"]
        }

    return {
        "errors": []
    }
