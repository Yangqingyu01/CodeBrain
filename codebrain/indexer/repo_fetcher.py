"""Return a RepoSource for a GitHub URL or a local path — no git clone."""

from pathlib import Path

from .repo_source import GitHubRepoSource, LocalRepoSource, RepoSource


class RepoFetcher:
    def __init__(self, github_token: str = ""):
        self._token = github_token

    def fetch(self, source: str) -> RepoSource:
        if "github.com" in source or source.startswith("git@github"):
            return GitHubRepoSource(source, self._token)
        local = Path(source)
        if local.exists():
            return LocalRepoSource(local.resolve())
        raise ValueError(f"'{source}' is neither a GitHub URL nor an existing local path.")
