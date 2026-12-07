"""GitHub API client and JMeterGitHubRunner implementation."""

from github import Auth, Github, InputGitTreeElement

from api.config import Settings, get_settings
from api.runners.base import (
    RunnerContext,
    RunnerStatusResult,
    RunnerTriggerResult,
    TestRunner,
)


class GitHubRepoClient:
    """Commits run artifacts atomically and triggers GitHub Actions workflow_dispatch."""

    def __init__(self, token: str, repo_name: str, branch: str = "main") -> None:
        self.token = token
        self.repo_name = repo_name
        self.branch = branch
        self._client = Github(auth=Auth.Token(token))

    def commit_run_files(
        self,
        folder: str,
        files: dict[str, str],
        commit_message: str,
    ) -> str:
        """Commit multiple files under `folder/` in one atomic Git tree commit."""
        repo = self._client.get_repo(self.repo_name)
        ref = repo.get_git_ref(f"heads/{self.branch}")
        latest_commit = repo.get_git_commit(ref.object.sha)
        base_tree = latest_commit.tree

        tree_elements = [
            InputGitTreeElement(
                path=f"{folder.rstrip('/')}/{filename}",
                mode="100644",
                type="blob",
                content=content,
            )
            for filename, content in files.items()
        ]
        new_tree = repo.create_git_tree(tree_elements, base_tree)
        new_commit = repo.create_git_commit(commit_message, new_tree, [latest_commit])
        ref.edit(new_commit.sha)
        return new_commit.sha

    def trigger_workflow(
        self,
        workflow_file: str,
        inputs: dict[str, str],
    ) -> str:
        """Dispatch a GitHub Actions workflow and return the workflow page URL."""
        repo = self._client.get_repo(self.repo_name)
        wf = repo.get_workflow(workflow_file)
        dispatched = wf.create_dispatch(ref=self.branch, inputs=inputs)
        if not dispatched:
            raise RuntimeError(
                f"GitHub workflow_dispatch failed for '{workflow_file}' on '{self.repo_name}@{self.branch}'"
            )
        return f"https://github.com/{self.repo_name}/actions/workflows/{workflow_file}"

    def get_workflow_run_status(self, workflow_run_id: str) -> RunnerStatusResult:
        """Fetch status of a GitHub Actions workflow run ID."""
        repo = self._client.get_repo(self.repo_name)
        wf_run = repo.get_workflow_run(int(workflow_run_id))
        if wf_run.status != "completed":
            mapped = "running" if wf_run.status == "in_progress" else "queued"
        elif wf_run.conclusion == "success":
            mapped = "completed"
        else:
            mapped = "failed"
        return RunnerStatusResult(
            external_run_id=workflow_run_id,
            status=mapped,
            detail=f"status={wf_run.status}, conclusion={wf_run.conclusion}",
        )


class JMeterGitHubRunner(TestRunner):
    """Default runner: commits JMX + workload to GitHub and triggers run-load-test.yml."""

    WORKFLOW_FILE = "run-load-test.yml"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def runner_type(self) -> str:
        return "jmeter_gha"

    def is_configured(self) -> bool:
        return bool(self.settings.github_token and self.settings.github_repo)

    def _make_client(self, repo: str | None = None, branch: str | None = None) -> GitHubRepoClient:
        target_repo = repo or self.settings.github_repo
        target_branch = branch or self.settings.github_branch or "main"
        if not self.settings.github_token or not target_repo:
            raise ValueError("GITHUB_TOKEN and GITHUB_REPO must be configured for jmeter_gha runner.")
        return GitHubRepoClient(
            token=self.settings.github_token,
            repo_name=target_repo,
            branch=target_branch,
        )

    def trigger(self, context: RunnerContext) -> RunnerTriggerResult:
        client = self._make_client(context.github_repo, context.github_branch)
        folder = f"runs/{context.run_key}"
        files: dict[str, str] = {
            "test_plan.jmx": context.jmx_xml,
            "workload.yaml": context.workload_yaml,
        }
        if context.csv_content:
            files["testdata.csv"] = context.csv_content
        if context.correlation_json:
            files["correlation_report.json"] = context.correlation_json
        if context.correlation_md:
            files["correlation_report.md"] = context.correlation_md
        if context.standardisation_json:
            files["standardisation_report.json"] = context.standardisation_json

        commit_sha = client.commit_run_files(
            folder=folder,
            files=files,
            commit_message=f"ptlc: stage load test artifacts for {context.run_key}",
        )

        jmx_path = f"{folder}/test_plan.jmx"
        inputs = {
            "run_id": context.run_id,
            "jmx_path": jmx_path,
            "workload_preset": context.workload_preset,
        }
        if context.callback_url:
            inputs["callback_url"] = context.callback_url

        wf_url = client.trigger_workflow(self.WORKFLOW_FILE, inputs=inputs)
        return RunnerTriggerResult(
            runner_type=self.runner_type,
            workflow_url=wf_url,
            github_folder=folder,
            commit_sha=commit_sha,
            message=f"Committed {len(files)} files to {folder} and dispatched {self.WORKFLOW_FILE}",
        )

    def get_status(self, external_run_id: str) -> RunnerStatusResult:
        client = self._make_client()
        return client.get_workflow_run_status(external_run_id)
