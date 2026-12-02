from typing import Any, TypedDict


class CodeOpsState(TypedDict, total=False):
    job_id: str
    dependency_file_contents: dict
    current_status: str
    repo_url: str
    base_branch: str
    fork_owner: str
    fork_repo: str
    fix_branch: str
    fixed_files: dict
    validated_files: dict
    rejected_files: dict
    fix_summary: dict
    fix_summaries: list
    fix_errors: list
    github_push_result: Any
    repo_owner: str
    repo_name: str
    bugs: list
    classified_bugs: list
    repo_tools: dict
    repo_tree: list
    repo_analysis: dict
    diff_summary: str
    test_files: dict
    test_results: Any
    tests_passed: bool
    test_push_result: Any
    retry_count: int
    max_retries: int
    approval_status: str
    pr_result: Any
    pr_url: str
    pr_errors: list
    report_summary: str
    report_url: str
    report_email_sent: bool
    report_recipient: str
    user_email: str
    recipient_email: str
    error: list
    errors: list