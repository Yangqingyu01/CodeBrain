"""Build and query a bidirectional function call-graph using Python AST."""

import ast
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple


@dataclass
class CallNode:
    name: str
    file: str
    line: int


class CallChainAnalyzer:
    def __init__(self):
        # forward: caller → [callee nodes]
        self.call_graph: Dict[str, List[CallNode]] = defaultdict(list)
        # reverse: callee name → [caller nodes]
        self.reverse_graph: Dict[str, List[CallNode]] = defaultdict(list)
        # definitions: func name → [CallNode]
        self.definitions: Dict[str, List[CallNode]] = defaultdict(list)

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def build(self, source) -> None:
        """Walk all *.py files from *source* and build the call graph."""
        for rel, content, _ in source.iter_files({".py": "python"}):
            try:
                tree = ast.parse(content)
                self._index_file(tree, rel)
            except Exception:
                pass

    def _index_file(self, tree: ast.AST, filepath: str) -> None:
        visitor = _Visitor(filepath)
        visitor.visit(tree)

        for func_name, lineno in visitor.definitions:
            self.definitions[func_name].append(CallNode(func_name, filepath, lineno))

        for caller, callee, lineno in visitor.edges:
            callee_node = CallNode(callee, filepath, lineno)
            caller_node = CallNode(caller, filepath, lineno)
            # Deduplicate edges within a file
            existing = {(c.name, c.line) for c in self.call_graph[caller]}
            if (callee, lineno) not in existing:
                self.call_graph[caller].append(callee_node)
                self.reverse_graph[callee].append(caller_node)

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def callees(self, func: str, depth: int = 2) -> dict:
        """Return a tree of functions called by *func*, up to *depth* levels."""
        return self._bfs(func, depth, direction="calls")

    def callers(self, func: str, depth: int = 2) -> dict:
        """Return a tree of functions that call *func*, up to *depth* levels."""
        return self._bfs(func, depth, direction="called_by")

    def _bfs(self, root: str, depth: int, direction: str) -> dict:
        graph = self.call_graph if direction == "calls" else self.reverse_graph
        node = {"name": root, direction: []}
        if depth <= 0:
            return node

        visited: Set[str] = set()
        queue: deque = deque([(root, node, 0)])

        while queue:
            name, parent_node, d = queue.popleft()
            if name in visited or d >= depth:
                continue
            visited.add(name)
            for child in graph.get(name, []):
                child_node = {
                    "name": child.name,
                    "file": child.file,
                    "line": child.line,
                    direction: [],
                }
                parent_node[direction].append(child_node)
                if d + 1 < depth:
                    queue.append((child.name, child_node, d + 1))

        return node

    # ------------------------------------------------------------------
    # Formatting
    # ------------------------------------------------------------------

    def format_tree(self, node: dict, indent: int = 0, direction: str = "calls") -> str:
        prefix = "  " * indent + ("└─ " if indent else "")
        file_tag = f" [{node.get('file', '')}:{node.get('line', '')}]" if node.get("file") else ""
        lines = [f"{prefix}{node['name']}{file_tag}"]
        for child in node.get(direction, []):
            lines.append(self.format_tree(child, indent + 1, direction))
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    def stats(self) -> dict:
        total_edges = sum(len(v) for v in self.call_graph.values())
        most_called = sorted(
            ((k, len(v)) for k, v in self.reverse_graph.items()),
            key=lambda x: -x[1],
        )[:10]
        most_calling = sorted(
            ((k, len(v)) for k, v in self.call_graph.items()),
            key=lambda x: -x[1],
        )[:10]
        return {
            "total_functions": len(self.definitions),
            "functions_with_calls": len(self.call_graph),
            "total_edges": total_edges,
            "most_called": most_called,
            "most_calling": most_calling,
        }


# ------------------------------------------------------------------
# AST visitor
# ------------------------------------------------------------------

class _Visitor(ast.NodeVisitor):
    def __init__(self, filepath: str):
        self.filepath = filepath
        self.definitions: List[Tuple[str, int]] = []   # (name, lineno)
        self.edges: List[Tuple[str, str, int]] = []    # (caller, callee, lineno)
        self._stack: List[str] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.definitions.append((node.name, node.lineno))
        self._stack.append(node.name)
        self.generic_visit(node)
        self._stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node: ast.Call) -> None:
        if self._stack:
            caller = self._stack[-1]
            callee = self._extract_name(node)
            if callee and callee != caller:
                self.edges.append((caller, callee, node.lineno))
        self.generic_visit(node)

    @staticmethod
    def _extract_name(node: ast.Call) -> Optional[str]:
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
        return None
