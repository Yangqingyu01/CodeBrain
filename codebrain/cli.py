"""CodeBrain CLI — entry point for all 6 modules."""

import argparse
import json
import sys
from pathlib import Path

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

from .config import Config
from .indexer.code_indexer import CodeIndexer
from .indexer.repo_fetcher import RepoFetcher
from .indexer.symbol_table import SymbolTable

console = Console()


# ──────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────

def _load_config() -> Config:
    cfg = Config()
    cfg.validate()
    return cfg


def _load_meta(config: Config) -> dict:
    meta_path = config.INDEX_DIR / "meta.json"
    if not meta_path.exists():
        console.print("[red]No indexed repository found. Run `codebrain index <source>` first.[/red]")
        sys.exit(1)
    return json.loads(meta_path.read_text())


def _build_symbol_table(repo_path: Path, config: Config) -> SymbolTable:
    st = SymbolTable()
    with console.status("Loading symbol table…"):
        st.build(repo_path, config.CODE_EXTENSIONS)
    return st


def _spinner(msg: str):
    return Progress(SpinnerColumn(), TextColumn(f"[cyan]{msg}[/cyan]"), transient=True)


# ──────────────────────────────────────────────────────────────────────
# Module 1 — Index
# ──────────────────────────────────────────────────────────────────────

def cmd_index(args: argparse.Namespace, config: Config) -> None:
    console.print(Panel("[bold cyan]CodeBrain · Repository Indexer[/bold cyan]"))

    config.INDEX_DIR.mkdir(parents=True, exist_ok=True)
    fetcher = RepoFetcher(github_token=config.GITHUB_TOKEN)

    with _spinner("Fetching repository…") as p:
        p.add_task("")
        repo_path = fetcher.fetch(args.source, config.INDEX_DIR)
    console.print(f"[green]✓[/green] Repository ready: [bold]{repo_path}[/bold]")

    if "github.com" in args.source:
        info = fetcher.get_repo_info(args.source)
        if info:
            console.print(
                f"  [dim]{info.get('name')} — {info.get('description', 'no description')} "
                f"({info.get('stars', '?')} ★)[/dim]"
            )

    # Symbol table
    st = SymbolTable()
    with _spinner("Building symbol table…") as p:
        p.add_task("")
        st.build(repo_path, config.CODE_EXTENSIONS)
    total_syms = sum(len(v) for v in st.symbols.values())
    console.print(f"[green]✓[/green] {total_syms} symbols across {len(st.by_file)} files")

    # Vector index
    indexer = CodeIndexer(config)
    if args.clear:
        indexer.clear()
    with _spinner("Indexing code into ChromaDB…") as p:
        p.add_task("")
        n_chunks = indexer.index_repo(repo_path)
    console.print(f"[green]✓[/green] {n_chunks} chunks indexed")

    # Persist metadata
    meta = {
        "source": args.source,
        "repo_path": str(repo_path),
        "total_symbols": total_syms,
        "total_chunks": n_chunks,
    }
    (config.INDEX_DIR / "meta.json").write_text(json.dumps(meta, indent=2))
    console.print(f"\n[bold green]Indexing complete.[/bold green] Use `codebrain ask` to query.")


# ──────────────────────────────────────────────────────────────────────
# Module 2 — Ask (RAG + Symbol Q&A)
# ──────────────────────────────────────────────────────────────────────

def cmd_ask(args: argparse.Namespace, config: Config) -> None:
    from .qa.engine import QAEngine

    meta = _load_meta(config)
    repo_path = Path(meta["repo_path"])

    console.print(Panel(
        f"[bold cyan]CodeBrain · Q&A[/bold cyan]\n"
        f"[dim]Repository:[/dim] {meta.get('source', repo_path)}\n"
        f"[dim]Type [bold]exit[/bold] to quit · [bold]clear[/bold] to reset history[/dim]"
    ))

    st = _build_symbol_table(repo_path, config)
    indexer = CodeIndexer(config)
    engine = QAEngine(config, indexer, st)

    if args.question:
        with console.status("Thinking…"):
            answer = engine.ask(args.question, stream=False)
        console.print(Markdown(answer))
        return

    # Interactive REPL
    while True:
        try:
            question = console.input("\n[bold green]You:[/bold green] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Goodbye![/dim]")
            break

        if question.lower() in ("exit", "quit", "q"):
            break
        if question.lower() == "clear":
            engine.clear_history()
            console.print("[dim]History cleared.[/dim]")
            continue
        if not question:
            continue

        console.print("\n[bold blue]CodeBrain:[/bold blue]")
        engine.ask(question, stream=True)


# ──────────────────────────────────────────────────────────────────────
# Module 3 — DocGen
# ──────────────────────────────────────────────────────────────────────

def cmd_docgen(args: argparse.Namespace, config: Config) -> None:
    from .docgen.generator import DocGenerator

    target = Path(args.target)
    if not target.exists():
        console.print(f"[red]Target not found: {target}[/red]")
        sys.exit(1)

    console.print(Panel(
        f"[bold cyan]CodeBrain · DocGen[/bold cyan]\n"
        f"Target: {target}  |  {'DRY RUN' if args.dry_run else 'WRITE MODE'}"
    ))

    gen = DocGenerator(config)
    files = list(target.rglob("*.py")) if target.is_dir() else [target]
    total = 0

    for f in files:
        if f.name.startswith("test_"):
            continue
        console.print(f"\n[bold]{f.name}[/bold]")
        content = f.read_text(encoding='utf-8', errors='ignore')
        results = gen.generate_for_file(str(f), content, dry_run=args.dry_run)
        for r in results:
            if "error" in r:
                console.print(f"  [red]✗[/red] {r.get('name', '?')}: {r['error']}")
            else:
                tag = "[dim](preview)[/dim]" if args.dry_run else "[green]✓[/green]"
                console.print(f"  {tag} {r['name']} (line {r['line']})")
                if args.show:
                    console.print(Panel(r["docstring"], title=r["name"], border_style="dim"))
                total += 1

    mode = " (dry run — files unchanged)" if args.dry_run else ""
    console.print(f"\n[bold green]Generated {total} docstrings{mode}.[/bold green]")


# ──────────────────────────────────────────────────────────────────────
# Module 4 — Security Scan
# ──────────────────────────────────────────────────────────────────────

def cmd_scan(args: argparse.Namespace, config: Config) -> None:
    from .security.scanner import SecurityScanner, Severity
    from .security.dep_checker import DependencyChecker

    target = Path(args.target) if args.target else Path(_load_meta(config)["repo_path"])
    if not target.exists():
        console.print(f"[red]Path not found: {target}[/red]")
        sys.exit(1)

    console.print(Panel(f"[bold cyan]CodeBrain · Security Scanner[/bold cyan]\nTarget: {target}"))

    scanner = SecurityScanner()
    dep_checker = DependencyChecker()

    # --- Code scan ---
    with _spinner("Scanning source code…") as p:
        p.add_task("")
        findings = scanner.scan_repo(target, config.CODE_EXTENSIONS)

    _SEV_COLORS = {
        "CRITICAL": "red", "HIGH": "orange3",
        "MEDIUM": "yellow", "LOW": "blue", "INFO": "dim",
    }

    if findings:
        tbl = Table(title=f"{len(findings)} code finding(s)", show_lines=True)
        tbl.add_column("Severity", no_wrap=True)
        tbl.add_column("Rule")
        tbl.add_column("Title")
        tbl.add_column("Location")
        for f in findings:
            color = _SEV_COLORS.get(f.severity, "white")
            tbl.add_row(
                f"[{color}]{f.severity}[/{color}]",
                f.rule_id,
                f.title,
                f"{f.file}:{f.line}",
            )
        console.print(tbl)

        if args.verbose:
            for f in findings:
                console.print(f"\n[bold]{f.title}[/bold] · {f.rule_id}")
                console.print(f"  [dim]{f.file}:{f.line}[/dim]  {f.description}")
                console.print(f"  [dim]>{f.code_snippet}[/dim]")
                console.print(f"  [green]Fix:[/green] {f.recommendation}")
    else:
        console.print("[green]✓ No code security issues found.[/green]")

    # --- Dependency scan ---
    console.print()
    with _spinner("Checking dependencies via OSV…") as p:
        p.add_task("")
        dep_vulns = dep_checker.check_repo(target)

    if dep_vulns:
        dt = Table(title=f"{len(dep_vulns)} vulnerable dependency(ies)", show_lines=True)
        dt.add_column("Package")
        dt.add_column("Version")
        dt.add_column("Severity")
        dt.add_column("ID")
        dt.add_column("Summary")
        dt.add_column("Fixed In")
        for v in dep_vulns:
            color = _SEV_COLORS.get(v.severity, "white")
            fixed = ", ".join(v.fixed_in[:2]) or "—"
            dt.add_row(
                v.package, v.installed_version,
                f"[{color}]{v.severity}[/{color}]",
                v.vuln_id, v.title[:60], fixed,
            )
        console.print(dt)
    else:
        console.print("[green]✓ No known vulnerable dependencies found.[/green]")

    if args.output:
        report = scanner.generate_report(findings)
        Path(args.output).write_text(report)
        console.print(f"\nReport saved → [bold]{args.output}[/bold]")


# ──────────────────────────────────────────────────────────────────────
# Module 5 — TestGen
# ──────────────────────────────────────────────────────────────────────

def cmd_testgen(args: argparse.Namespace, config: Config) -> None:
    from .testgen.generator import TestGenerator

    target = Path(args.target)
    if not target.exists():
        console.print(f"[red]Target not found: {target}[/red]")
        sys.exit(1)

    meta = _load_meta(config)
    repo_path = Path(meta["repo_path"])
    st = _build_symbol_table(repo_path, config)
    gen = TestGenerator(config)
    out_dir = Path(args.output_dir) if args.output_dir else target.parent / "tests"

    console.print(Panel(f"[bold cyan]CodeBrain · TestGen[/bold cyan]\nTarget: {target}  →  {out_dir}"))

    files = list(target.rglob("*.py")) if target.is_dir() else [target]
    for f in files:
        if f.name.startswith("test_"):
            continue
        console.print(f"Generating tests for [bold]{f.name}[/bold]…")
        with console.status("Calling LLM…"):
            code = gen.generate_for_file(f, st, max_funcs=args.max_funcs)
        out = gen.save(code, f, out_dir)
        console.print(f"  [green]✓[/green] {out}")
        if args.show:
            console.print(Panel(code, title=f"test_{f.stem}.py"))


# ──────────────────────────────────────────────────────────────────────
# Module 6 — Call Chain
# ──────────────────────────────────────────────────────────────────────

def cmd_callchain(args: argparse.Namespace, config: Config) -> None:
    from .callchain.analyzer import CallChainAnalyzer

    meta = _load_meta(config)
    repo_path = Path(meta["repo_path"])

    console.print(Panel(
        f"[bold cyan]CodeBrain · Call Chain Analyzer[/bold cyan]\n"
        f"Function: [bold]{args.function}[/bold]  depth={args.depth}"
    ))

    analyzer = CallChainAnalyzer()
    with _spinner("Building call graph…") as p:
        p.add_task("")
        analyzer.build(repo_path)

    st = analyzer.stats()
    console.print(
        f"[dim]Graph: {st['total_functions']} functions · {st['total_edges']} edges[/dim]"
    )

    # Definition locations
    defs = analyzer.definitions.get(args.function, [])
    if defs:
        console.print(f"\n[bold]Definition(s) of `{args.function}`:[/bold]")
        for d in defs:
            console.print(f"  {d.file}:{d.line}")
    else:
        console.print(f"\n[yellow]`{args.function}` not found in definitions — showing graph anyway.[/yellow]")

    # Forward (what it calls)
    console.print(f"\n[bold]► {args.function} calls:[/bold]")
    callees = analyzer.callees(args.function, depth=args.depth)
    if callees.get("calls"):
        console.print(analyzer.format_tree(callees, direction="calls"))
    else:
        console.print("  [dim](no tracked callees — may call only builtins or external code)[/dim]")

    # Reverse (who calls it)
    console.print(f"\n[bold]◄ {args.function} is called by:[/bold]")
    callers = analyzer.callers(args.function, depth=args.depth)
    if callers.get("called_by"):
        console.print(analyzer.format_tree(callers, direction="called_by"))
    else:
        console.print("  [dim](no callers found — may be an entry point or externally invoked)[/dim]")

    if args.stats:
        console.print("\n[bold]Top called functions:[/bold]")
        t = Table()
        t.add_column("Function")
        t.add_column("Callers", justify="right")
        for name, cnt in st["most_called"][:8]:
            t.add_row(name, str(cnt))
        console.print(t)

        console.print("\n[bold]Functions with most outgoing calls:[/bold]")
        t2 = Table()
        t2.add_column("Function")
        t2.add_column("Callees", justify="right")
        for name, cnt in st["most_calling"][:8]:
            t2.add_row(name, str(cnt))
        console.print(t2)


# ──────────────────────────────────────────────────────────────────────
# Argument parser
# ──────────────────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="codebrain",
        description="CodeBrain — Intelligent GitHub Repository Agent",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  codebrain index https://github.com/owner/repo\n"
            "  codebrain ask 'How does authentication work?'\n"
            "  codebrain docgen ./src --dry-run\n"
            "  codebrain scan --verbose -o report.md\n"
            "  codebrain testgen ./src/utils.py\n"
            "  codebrain callchain authenticate --depth 3 --stats\n"
        ),
    )
    sub = p.add_subparsers(dest="command", required=True)

    # index
    pi = sub.add_parser("index", help="Clone/fetch a repo and build the search index")
    pi.add_argument("source", help="GitHub URL or local directory path")
    pi.add_argument("--clear", action="store_true", help="Wipe existing vector index before re-indexing")

    # ask
    pa = sub.add_parser("ask", help="Ask a question about the codebase (RAG + symbol search)")
    pa.add_argument("question", nargs="?", help="Question string (omit for interactive REPL)")

    # docgen
    pd = sub.add_parser("docgen", help="Generate missing docstrings for Python files")
    pd.add_argument("target", help="Python file or directory")
    pd.add_argument("--dry-run", action="store_true", help="Preview without modifying files")
    pd.add_argument("--show", action="store_true", help="Print generated docstrings to terminal")

    # scan
    ps = sub.add_parser("scan", help="Scan for security vulnerabilities + CVE dependencies")
    ps.add_argument("target", nargs="?", help="Path to scan (default: indexed repo)")
    ps.add_argument("-v", "--verbose", action="store_true", help="Print full finding details")
    ps.add_argument("-o", "--output", metavar="FILE", help="Save Markdown report to FILE")

    # testgen
    pt = sub.add_parser("testgen", help="Generate pytest test cases for Python code")
    pt.add_argument("target", help="Python file or directory")
    pt.add_argument("--output-dir", metavar="DIR", help="Directory for generated test files")
    pt.add_argument("--max-funcs", type=int, default=5, help="Max functions per file (default 5)")
    pt.add_argument("--show", action="store_true", help="Print generated tests to terminal")

    # callchain
    pc = sub.add_parser("callchain", help="Trace function call chains (forward + reverse)")
    pc.add_argument("function", help="Function name to analyse")
    pc.add_argument("--depth", type=int, default=2, help="Traversal depth (default 2)")
    pc.add_argument("--stats", action="store_true", help="Show global call-graph statistics")

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    try:
        config = _load_config()
    except ValueError as exc:
        console.print(f"[red]Configuration error:[/red] {exc}")
        sys.exit(1)

    dispatch = {
        "index": cmd_index,
        "ask": cmd_ask,
        "docgen": cmd_docgen,
        "scan": cmd_scan,
        "testgen": cmd_testgen,
        "callchain": cmd_callchain,
    }
    dispatch[args.command](args, config)


if __name__ == "__main__":
    main()
