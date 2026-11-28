from Graph.graph import app


initial_state = {
    "job_id": "codeops-waris_013",

    "repo_url": "https://github.com/Warishayat/Ecommerce-Backend-with-Node-Express.git",

    "repo_owner": "",
    "repo_name": "",

    "repo_tree": [],
    "repo_tools": {},
    "dependency_file_contents": {},

    "current_status": "started",

    "fork_owner": "",
    "fix_branch": "codeops/bug-fixes",

    "bugs": [],
    "classified_bugs": [],

    "fixed_files": {},
    "validated_files": {},
    "fix_summary": {},

    "repo_analysis": {},
    "diff_summary": "",

    "test_results": {},
    "tests_passed": False,

    "retry_count": 0,
    "max_retries": 2,

    "approval_status": "pending",
    "pr_url": "",
    "report_summary": "",

    "error": []
}




config = {
    "configurable": {
        "thread_id": initial_state["job_id"]
    }
}

result = await app.ainvoke(
    initial_state,
    config=config
)


