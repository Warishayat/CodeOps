from typing import TypedDict

class CodeOpsState(TypedDict):
    job_id: str
    dependency_file_contents: dict
    current_status: str
    repo_url: str
    fork_owner: str
    fix_branch: str
    fixed_files: dict
    validated_files: dict
    fix_summary: dict
    repo_owner: str
    repo_name: str
    bugs: list
    classified_bugs: list
    repo_tools: dict
    repo_tree: list
    repo_analysis: dict
    diff_summary: str
    test_results: dict
    tests_passed: bool
    retry_count: int
    max_retries: int
    approval_status: str
    pr_url: str
    report_summary: str
    error: list