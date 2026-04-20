"""Unified file-content abstraction — local path or live GitHub API (no clone)."""

import base64
import fnmatch
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

import requests


class RepoSource:
    """Yields (rel_path, content, lang) without requiring a local clone."""

    @property
    def name(self) -> str:
        raise NotImplementedError

    @property
    def source_url(self) -> str:
        raise NotImplementedError

    def iter_files(self, extensions: dict) -> Iterator[Tuple[str, str, str]]:
        raise NotImplementedError

    def get_file(self, rel_path: str) -> Optional[str]:
        raise NotImplementedError

    def find_by_name(self, glob_pattern: str) -> Iterator[Tuple[str, str]]:
        """Yield (rel_path, content) for files whose filename matches *glob_pattern*."""
        raise NotImplementedError


class LocalRepoSource(RepoSource):
    _SKIP = {".git", "__pycache__", "node_modules", ".venv", "venv", "env"}

    def __init__(self, path: Path):
        self._path = path

    @property
    def name(self) -> str:
        return self._path.name

    @property
    def source_url(self) -> str:
        return str(self._path)

    def iter_files(self, extensions: dict) -> Iterator[Tuple[str, str, str]]:
        for filepath in sorted(self._path.rglob("*")):
            if not filepath.is_file():
                continue
            if any(p in filepath.parts for p in self._SKIP):
                continue
            if filepath.suffix not in extensions:
                continue
            rel = str(filepath.relative_to(self._path))
            try:
                content = filepath.read_text(encoding="utf-8", errors="ignore")
                yield rel, content, extensions[filepath.suffix]
            except Exception:
                pass

    def get_file(self, rel_path: str) -> Optional[str]:
        p = self._path / rel_path
        try:
            return p.read_text(encoding="utf-8", errors="ignore") if p.exists() else None
        except Exception:
            return None

    def find_by_name(self, glob_pattern: str) -> Iterator[Tuple[str, str]]:
        for p in self._path.rglob(glob_pattern):
            if any(part in p.parts for part in self._SKIP):
                continue
            try:
                yield str(p.relative_to(self._path)), p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                pass


class GitHubRepoSource(RepoSource):
    _API = "https://api.github.com"
    _RAW = "https://raw.githubusercontent.com"
    _SKIP = {"__pycache__", "node_modules", ".venv", "venv", "env", ".git"}

    def __init__(self, url: str, token: str = ""):
        self._url = url
        self._headers: dict = {"Authorization": f"token {token}"} if token else {}
        self._owner, self._repo_name = self._parse(url)
        self._branch: Optional[str] = None
        self._tree: Optional[Dict[str, dict]] = None
        self._cache: Dict[str, str] = {}

    @property
    def name(self) -> str:
        return self._repo_name

    @property
    def source_url(self) -> str:
        return self._url

    # ------------------------------------------------------------------ tree

    def _ensure_tree(self) -> None:
        if self._tree is not None:
            return
        if not self._branch:
            r = requests.get(
                f"{self._API}/repos/{self._owner}/{self._repo_name}",
                headers=self._headers, timeout=10,
            )
            if r.status_code == 403:
                raise RuntimeError(
                    "GitHub API 速率限制 (60次/小时)。请在 .env 中设置 GITHUB_TOKEN 以提升至 5000次/小时。"
                )
            r.raise_for_status()
            self._branch = r.json().get("default_branch", "main")
        r = requests.get(
            f"{self._API}/repos/{self._owner}/{self._repo_name}"
            f"/git/trees/{self._branch}?recursive=1",
            headers=self._headers, timeout=30,
        )
        if r.status_code == 403:
            raise RuntimeError(
                "GitHub API 速率限制 (60次/小时)。请在 .env 中设置 GITHUB_TOKEN 以提升至 5000次/小时。"
            )
        r.raise_for_status()
        self._tree = {
            item["path"]: item
            for item in r.json().get("tree", [])
            if item["type"] == "blob"
        }

    # ------------------------------------------------------------------ content

    def _fetch_content(self, rel_path: str) -> Optional[str]:
        if rel_path in self._cache:
            return self._cache[rel_path]
        # Contents API (handles up to 1 MB, returns base64)
        try:
            r = requests.get(
                f"{self._API}/repos/{self._owner}/{self._repo_name}/contents/{rel_path}",
                headers=self._headers,
                params={"ref": self._branch},
                timeout=15,
            )
            if r.status_code == 200:
                data = r.json()
                if data.get("encoding") == "base64":
                    content = base64.b64decode(data["content"]).decode("utf-8", errors="ignore")
                    self._cache[rel_path] = content
                    return content
        except Exception:
            pass
        # Fallback: raw URL
        try:
            r = requests.get(
                f"{self._RAW}/{self._owner}/{self._repo_name}/{self._branch}/{rel_path}",
                headers=self._headers, timeout=15,
            )
            if r.status_code == 200:
                self._cache[rel_path] = r.text
                return r.text
        except Exception:
            pass
        return None

    # ------------------------------------------------------------------ public

    def iter_files(self, extensions: dict) -> Iterator[Tuple[str, str, str]]:
        self._ensure_tree()
        # Collect eligible paths (without fetching content yet)
        eligible: List[Tuple[str, str]] = []  # (rel_path, lang)
        for rel_path in sorted(self._tree):
            parts = set(rel_path.replace("\\", "/").split("/")[:-1])
            if parts & self._SKIP:
                continue
            dot = rel_path.rfind(".")
            suffix = rel_path[dot:] if dot != -1 else ""
            if suffix not in extensions:
                continue
            eligible.append((rel_path, extensions[suffix]))

        if not eligible:
            return

        # Fetch all files in parallel (max 8 concurrent requests)
        fetched: Dict[str, str] = {}
        already_cached = {p for p, _ in eligible if p in self._cache}
        to_fetch = [(p, l) for p, l in eligible if p not in self._cache]

        if to_fetch:
            with ThreadPoolExecutor(max_workers=8) as pool:
                future_map = {pool.submit(self._fetch_content, p): p for p, _ in to_fetch}
                for fut in as_completed(future_map):
                    p = future_map[fut]
                    content = fut.result()
                    if content is not None:
                        fetched[p] = content

        for rel_path, lang in eligible:
            content = self._cache.get(rel_path) or fetched.get(rel_path)
            if content is not None:
                yield rel_path, content, lang

    def get_file(self, rel_path: str) -> Optional[str]:
        self._ensure_tree()
        return self._fetch_content(rel_path)

    def find_by_name(self, glob_pattern: str) -> Iterator[Tuple[str, str]]:
        self._ensure_tree()
        for rel_path in sorted(self._tree):
            filename = rel_path.split("/")[-1]
            if fnmatch.fnmatch(filename, glob_pattern):
                parts = set(rel_path.replace("\\", "/").split("/")[:-1])
                if parts & self._SKIP:
                    continue
                content = self._fetch_content(rel_path)
                if content is not None:
                    yield rel_path, content

    def get_info(self) -> dict:
        try:
            r = requests.get(
                f"{self._API}/repos/{self._owner}/{self._repo_name}",
                headers=self._headers, timeout=10,
            )
            if r.status_code == 200:
                d = r.json()
                return {
                    "name": d.get("name"),
                    "description": d.get("description"),
                    "language": d.get("language"),
                    "stars": d.get("stargazers_count"),
                    "topics": d.get("topics", []),
                }
        except Exception:
            pass
        return {}

    @staticmethod
    def _parse(url: str) -> Tuple[str, str]:
        m = re.search(r"github\.com[:/]([^/]+)/([^/\.#?]+)", url)
        if m:
            return m.group(1), m.group(2)
        raise ValueError(f"Cannot parse GitHub owner/repo from: {url}")
