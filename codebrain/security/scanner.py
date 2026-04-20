"""Static security scanner: AST-based rules for Python, regex rules for all languages."""

import ast
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, List, Optional, Tuple


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


_SEV_ORDER = ["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]


@dataclass
class Finding:
    rule_id: str
    title: str
    description: str
    severity: Severity
    file: str
    line: int
    code_snippet: str
    recommendation: str


# Type alias for Python AST rules
PythonRule = Callable[[ast.AST, List[str], str], Optional[Finding]]


class SecurityScanner:
    def __init__(self):
        self._py_rules: List[PythonRule] = _build_python_rules()
        self._gen_rules: List[Tuple] = _build_generic_rules()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def scan_repo(self, source, extensions: dict) -> List[Finding]:
        findings: List[Finding] = []

        for rel, content, lang in source.iter_files(extensions):
            try:
                if lang == "python":
                    findings += self._scan_python(content, rel)
                findings += self._scan_generic(content, rel)
            except Exception:
                pass

        return sorted(findings, key=lambda f: _SEV_ORDER.index(f.severity.value))

    def generate_report(self, findings: List[Finding]) -> str:
        lines = ["# CodeBrain Security Scan Report\n"]

        counts: dict = {}
        for f in findings:
            counts[f.severity] = counts.get(f.severity, 0) + 1

        lines.append("## Summary")
        for s in _SEV_ORDER:
            if counts.get(s):
                lines.append(f"- **{s}**: {counts[s]}")
        lines.append("")

        if not findings:
            lines.append("No issues found.")
            return "\n".join(lines)

        lines.append("## Findings\n")
        for f in findings:
            lines += [
                f"### [{f.severity}] {f.title} `{f.rule_id}`",
                f"**File**: `{f.file}:{f.line}`",
                f"**Description**: {f.description}",
                f"```\n{f.code_snippet}\n```",
                f"**Recommendation**: {f.recommendation}",
                "",
            ]
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _scan_python(self, source: str, filepath: str) -> List[Finding]:
        findings: List[Finding] = []
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return findings
        lines = source.splitlines()
        for node in ast.walk(tree):
            for rule in self._py_rules:
                result = rule(node, lines, filepath)
                if result:
                    findings.append(result)
        return findings

    def _scan_generic(self, source: str, filepath: str) -> List[Finding]:
        findings: List[Finding] = []
        for lineno, line in enumerate(source.splitlines(), 1):
            for rule_id, pattern, title, desc, severity, rec in self._gen_rules:
                if re.search(pattern, line, re.IGNORECASE):
                    findings.append(Finding(
                        rule_id=rule_id,
                        title=title,
                        description=desc,
                        severity=severity,
                        file=filepath,
                        line=lineno,
                        code_snippet=line.strip()[:120],
                        recommendation=rec,
                    ))
        return findings


# ------------------------------------------------------------------
# Rule factories
# ------------------------------------------------------------------

def _snippet(lines: List[str], lineno: int) -> str:
    return lines[lineno - 1].strip()[:120] if 0 < lineno <= len(lines) else ""


def _build_python_rules() -> List[PythonRule]:
    rules: List[PythonRule] = []

    def eval_exec(node, lines, filepath):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in ("eval", "exec"):
                if node.args and not isinstance(node.args[0], ast.Constant):
                    return Finding(
                        rule_id="PY001",
                        title="Dynamic eval/exec",
                        description=f"`{func.id}()` with a non-literal argument enables arbitrary code execution.",
                        severity=Severity.CRITICAL,
                        file=filepath,
                        line=node.lineno,
                        code_snippet=_snippet(lines, node.lineno),
                        recommendation="Avoid eval/exec. Use ast.literal_eval() for safe value parsing.",
                    )
    rules.append(eval_exec)

    def subprocess_shell(node, lines, filepath):
        if isinstance(node, ast.Call):
            name = (
                node.func.attr
                if isinstance(node.func, ast.Attribute)
                else (node.func.id if isinstance(node.func, ast.Name) else "")
            )
            if name in ("run", "call", "Popen", "check_output", "check_call"):
                for kw in node.keywords:
                    if (
                        kw.arg == "shell"
                        and isinstance(kw.value, ast.Constant)
                        and kw.value.value is True
                    ):
                        return Finding(
                            rule_id="PY002",
                            title="subprocess with shell=True",
                            description="shell=True passes the command through the shell, enabling injection attacks.",
                            severity=Severity.HIGH,
                            file=filepath,
                            line=node.lineno,
                            code_snippet=_snippet(lines, node.lineno),
                            recommendation="Use shell=False and pass the command as a list.",
                        )
    rules.append(subprocess_shell)

    def pickle_load(node, lines, filepath):
        if isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr in ("loads", "load", "Unpickler")
                and isinstance(func.value, ast.Name)
                and func.value.id in ("pickle", "cPickle")
            ):
                return Finding(
                    rule_id="PY003",
                    title="Unsafe deserialization (pickle)",
                    description="Deserializing untrusted data with pickle can execute arbitrary code.",
                    severity=Severity.HIGH,
                    file=filepath,
                    line=node.lineno,
                    code_snippet=_snippet(lines, node.lineno),
                    recommendation="Use JSON or another safe format for untrusted data.",
                )
    rules.append(pickle_load)

    def hardcoded_secret(node, lines, filepath):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    tl = target.id.lower()
                    if any(k in tl for k in ("password", "passwd", "secret", "token", "api_key", "apikey", "private_key")):
                        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                            val = node.value.value
                            if len(val) > 4 and val not in ("", "placeholder", "your_key_here", "changeme"):
                                return Finding(
                                    rule_id="PY004",
                                    title="Hardcoded credential",
                                    description=f"Variable `{target.id}` appears to contain a hardcoded secret.",
                                    severity=Severity.CRITICAL,
                                    file=filepath,
                                    line=node.lineno,
                                    code_snippet=_snippet(lines, node.lineno),
                                    recommendation="Use environment variables or a secrets manager.",
                                )
    rules.append(hardcoded_secret)

    def weak_hash(node, lines, filepath):
        if isinstance(node, ast.Call):
            name = (
                node.func.attr
                if isinstance(node.func, ast.Attribute)
                else (node.func.id if isinstance(node.func, ast.Name) else "")
            )
            if name in ("md5", "sha1"):
                return Finding(
                    rule_id="PY005",
                    title=f"Weak cryptographic hash ({name})",
                    description=f"{name} is cryptographically broken for security use cases.",
                    severity=Severity.MEDIUM,
                    file=filepath,
                    line=node.lineno,
                    code_snippet=_snippet(lines, node.lineno),
                    recommendation="Use SHA-256 for integrity; bcrypt/argon2 for passwords.",
                )
    rules.append(weak_hash)

    def sql_injection(node, lines, filepath):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "execute":
                if node.args and isinstance(node.args[0], (ast.JoinedStr, ast.BinOp)):
                    return Finding(
                        rule_id="PY006",
                        title="Potential SQL injection",
                        description="SQL query built with string formatting is vulnerable to injection.",
                        severity=Severity.CRITICAL,
                        file=filepath,
                        line=node.lineno,
                        code_snippet=_snippet(lines, node.lineno),
                        recommendation="Use parameterized queries: cursor.execute(sql, params).",
                    )
    rules.append(sql_injection)

    def insecure_random(node, lines, filepath):
        if isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)
                and func.value.id == "random"
                and func.attr in ("random", "randint", "choice", "shuffle", "sample", "randbytes")
            ):
                raw = _snippet(lines, node.lineno).lower()
                if any(w in raw for w in ("token", "password", "secret", "key", "nonce", "salt", "csrf")):
                    return Finding(
                        rule_id="PY007",
                        title="Insecure PRNG for security purpose",
                        description="`random` is not cryptographically secure.",
                        severity=Severity.HIGH,
                        file=filepath,
                        line=node.lineno,
                        code_snippet=_snippet(lines, node.lineno),
                        recommendation="Use the `secrets` module: secrets.token_hex(), secrets.token_urlsafe().",
                    )
    rules.append(insecure_random)

    def path_traversal(node, lines, filepath):
        if isinstance(node, ast.Call):
            func = node.func
            # open() with a variable argument
            if isinstance(func, ast.Name) and func.id == "open":
                if node.args and not isinstance(node.args[0], ast.Constant):
                    raw = _snippet(lines, node.lineno).lower()
                    if any(w in raw for w in ("request", "input", "param", "user", "form", "argv")):
                        return Finding(
                            rule_id="PY008",
                            title="Potential path traversal",
                            description="open() called with a user-controlled path may allow directory traversal.",
                            severity=Severity.HIGH,
                            file=filepath,
                            line=node.lineno,
                            code_snippet=_snippet(lines, node.lineno),
                            recommendation="Validate and sanitize paths; use pathlib.Path.resolve() and check the prefix.",
                        )
    rules.append(path_traversal)

    return rules


def _build_generic_rules() -> List[Tuple]:
    return [
        (
            "GEN001",
            r"""(?:password|passwd|secret|api_key|apikey)\s*=\s*['"][^'"]{4,}['"]""",
            "Hardcoded credential (generic)",
            "A potential hardcoded secret was found in source code.",
            Severity.CRITICAL,
            "Store secrets in environment variables or a vault.",
        ),
        (
            "GEN002",
            r"https?://[^\s'\"]+[?&](?:password|token|api_key|secret)=[^\s'\"&]+",
            "Credential in URL query string",
            "Secrets in URLs are logged by servers, proxies, and browser history.",
            Severity.HIGH,
            "Pass credentials via headers or request body, not URL parameters.",
        ),
        (
            "GEN003",
            r"(?:TODO|FIXME|HACK|XXX)\s*:.*(?:security|auth|injection|vuln|xss|csrf|unsafe)",
            "Unresolved security TODO",
            "A TODO/FIXME comment flags an unresolved security concern.",
            Severity.MEDIUM,
            "Resolve this security issue before shipping to production.",
        ),
        (
            "GEN004",
            r"\bverify\s*=\s*False\b",
            "SSL verification disabled",
            "Disabling SSL certificate verification exposes the connection to MITM attacks.",
            Severity.HIGH,
            "Remove verify=False; use proper CA certificates.",
        ),
        (
            "GEN005",
            r"\bdebug\s*=\s*True\b",
            "Debug mode enabled",
            "Debug mode may expose stack traces, configuration, or interactive consoles.",
            Severity.LOW,
            "Ensure debug=False in production configuration.",
        ),
    ]
