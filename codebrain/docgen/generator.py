"""LLM-powered docstring generator for Python files."""

import ast
from pathlib import Path
from typing import Dict, List, Optional

import json

import requests as _req

from ..config import Config

_SYSTEM = """\
You are a technical documentation expert. Generate concise, accurate Google-style \
Python docstrings. Include: one-line summary, Args (if any), Returns (if non-void), \
Raises (if applicable). Return ONLY the docstring body — no triple quotes, no code block.\
"""

_PROMPT = """\
Generate a Google-style docstring for this Python code:

```python
{code}
```
"""


class DocGenerator:
    def __init__(self, config: Config):
        self.config = config
        self._url = config.BASE_URL.rstrip("/") + "/chat/completions"
        self._headers = {
            "Authorization": f"Bearer {config.API_KEY}",
            "Content-Type": "application/json",
        }

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def generate_for_file(
        self, rel_path: str, content: str, dry_run: bool = False
    ) -> List[Dict]:
        """Generate docstrings for all undocumented functions/classes.

        Returns a list of dicts with keys: name, line, docstring, applied.
        dry_run=True means generate but do not write back to disk.
        """
        try:
            tree = ast.parse(content)
        except SyntaxError as exc:
            return [{"error": str(exc)}]

        source = content
        results = []
        for node, snippet in self._undocumented(tree, source):
            name = getattr(node, "name", "?")
            try:
                docstring = self._call_llm(snippet)
                if not dry_run:
                    source = self._insert(source, node, docstring)
                results.append({
                    "name": name,
                    "line": node.lineno,
                    "docstring": docstring,
                    "applied": not dry_run,
                })
            except Exception as exc:
                results.append({"name": name, "line": node.lineno, "error": str(exc)})

        return results

    def generate_for_symbol(self, code_snippet: str) -> str:
        """Generate a docstring for a single code snippet string."""
        return self._call_llm(code_snippet)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _undocumented(self, tree: ast.AST, source: str):
        lines = source.splitlines()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if not ast.get_docstring(node):
                    start = node.lineno - 1
                    end = min((node.end_lineno or start + 30), start + 40)
                    yield node, "\n".join(lines[start:end])

    def _call_llm(self, code: str) -> str:
        resp = _req.post(
            self._url,
            headers=self._headers,
            json={
                "model": self.config.LLM_MODEL,
                "messages": [
                    {"role": "system", "content": _SYSTEM},
                    {"role": "user", "content": _PROMPT.format(code=code)},
                ],
                "temperature": 0.2,
            },
            timeout=60,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()

    def _insert(self, source: str, node: ast.AST, docstring: str) -> str:
        """Insert a docstring into *source* right after the function/class header."""
        lines = source.splitlines(keepends=True)

        # Find the line ending with ':' (handles multi-line signatures)
        insert_after = node.lineno - 1
        for i in range(node.lineno - 1, min(node.lineno + 15, len(lines))):
            if lines[i].rstrip().endswith(":"):
                insert_after = i
                break

        # Determine body indentation from the next non-empty line
        indent = "    "
        for j in range(insert_after + 1, min(insert_after + 5, len(lines))):
            stripped = lines[j].lstrip()
            if stripped:
                indent = " " * (len(lines[j]) - len(stripped))
                break

        doc_lines = docstring.splitlines()
        if len(doc_lines) == 1:
            block = f'{indent}"""{docstring}"""\n'
        else:
            block = f'{indent}"""{doc_lines[0]}\n'
            for dl in doc_lines[1:]:
                block += f"{indent}{dl}\n"
            block += f'{indent}"""\n'

        lines.insert(insert_after + 1, block)
        return "".join(lines)
