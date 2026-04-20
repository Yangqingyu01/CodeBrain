"""Parse Python (via AST) and other languages (via regex) to extract symbols."""

import ast
import re
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple


@dataclass
class Symbol:
    name: str
    kind: str          # "function" | "method" | "class" | "type"
    file: str
    line: int
    end_line: int
    signature: Optional[str]
    docstring: Optional[str]
    parent: Optional[str] = None   # class name for methods


@dataclass
class FileSymbols:
    file: str
    language: str
    symbols: List[Symbol] = field(default_factory=list)
    imports: List[str] = field(default_factory=list)


class SymbolTable:
    def __init__(self):
        # name → list of Symbol (same name can appear in multiple files)
        self.symbols: Dict[str, List[Symbol]] = {}
        # rel_path → FileSymbols
        self.by_file: Dict[str, FileSymbols] = {}

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(self, source, extensions: dict) -> None:
        for rel_path, content, lang in source.iter_files(extensions):
            try:
                if lang == "python":
                    file_syms = self._parse_python_content(content, rel_path)
                else:
                    file_syms = self._parse_generic_content(content, rel_path, lang)
                self.by_file[rel_path] = file_syms
                for sym in file_syms.symbols:
                    self.symbols.setdefault(sym.name, []).append(sym)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Python AST parser
    # ------------------------------------------------------------------

    def _parse_python_content(self, content: str, rel_path: str) -> FileSymbols:
        tree = ast.parse(content)
        file_syms = FileSymbols(file=rel_path, language="python")

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    file_syms.imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                file_syms.imports.append(node.module or "")

        self._visit(tree, file_syms, rel_path, parent=None)
        return file_syms

    def _visit(
        self,
        node: ast.AST,
        file_syms: FileSymbols,
        rel_path: str,
        parent: Optional[str],
    ) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                sym = Symbol(
                    name=child.name,
                    kind="method" if parent else "function",
                    file=rel_path,
                    line=child.lineno,
                    end_line=child.end_lineno or child.lineno,
                    signature=self._func_sig(child),
                    docstring=ast.get_docstring(child),
                    parent=parent,
                )
                file_syms.symbols.append(sym)
                self._visit(child, file_syms, rel_path, parent=parent)

            elif isinstance(child, ast.ClassDef):
                sym = Symbol(
                    name=child.name,
                    kind="class",
                    file=rel_path,
                    line=child.lineno,
                    end_line=child.end_lineno or child.lineno,
                    signature=f"class {child.name}",
                    docstring=ast.get_docstring(child),
                    parent=parent,
                )
                file_syms.symbols.append(sym)
                self._visit(child, file_syms, rel_path, parent=child.name)

    @staticmethod
    def _func_sig(node) -> str:
        args = [a.arg for a in node.args.args]
        if node.args.vararg:
            args.append(f"*{node.args.vararg.arg}")
        if node.args.kwarg:
            args.append(f"**{node.args.kwarg.arg}")
        prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
        return f"{prefix} {node.name}({', '.join(args)})"

    # ------------------------------------------------------------------
    # Generic regex parser (JS/TS/Java/Go …)
    # ------------------------------------------------------------------

    _GENERIC_PATTERNS: Dict[str, List[Tuple[str, str]]] = {
        "javascript": [
            (r"(?:function\s+(\w+)|(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s+)?(?:function|\([^)]*\)\s*=>))", "function"),
            (r"\bclass\s+(\w+)", "class"),
        ],
        "typescript": [
            (r"(?:function\s+(\w+)|(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s+)?(?:function|\([^)]*\)\s*=>))", "function"),
            (r"\bclass\s+(\w+)", "class"),
            (r"\b(?:interface|type)\s+(\w+)", "type"),
        ],
        "java": [
            (r"(?:public|private|protected|static|\s)+[\w<>\[\]]+\s+(\w+)\s*\(", "function"),
            (r"(?:public|private|protected)?\s*(?:abstract\s+)?class\s+(\w+)", "class"),
        ],
        "go": [
            (r"\bfunc\s+(?:\(\w+\s+\*?\w+\)\s+)?(\w+)\s*\(", "function"),
            (r"\btype\s+(\w+)\s+struct\b", "class"),
        ],
        "rust": [
            (r"\bfn\s+(\w+)\s*[<(]", "function"),
            (r"\bstruct\s+(\w+)\b", "class"),
        ],
    }

    def _parse_generic_content(self, content: str, rel_path: str, lang: str) -> FileSymbols:
        file_syms = FileSymbols(file=rel_path, language=lang)
        patterns = self._GENERIC_PATTERNS.get(lang, [])

        for lineno, line in enumerate(content.splitlines(), 1):
            for pattern, kind in patterns:
                m = re.search(pattern, line)
                if m:
                    name = next((g for g in m.groups() if g), None)
                    if name:
                        file_syms.symbols.append(Symbol(
                            name=name,
                            kind=kind,
                            file=rel_path,
                            line=lineno,
                            end_line=lineno,
                            signature=line.strip()[:120],
                            docstring=None,
                        ))
        return file_syms

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    def lookup(self, name: str) -> List[Symbol]:
        return self.symbols.get(name, [])

    def search(self, query: str, limit: int = 20) -> List[Symbol]:
        q = query.lower()
        results = []
        for name, syms in self.symbols.items():
            if q in name.lower():
                results.extend(syms)
        return results[:limit]
