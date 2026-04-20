"""All REST + SSE routes for CodeBrain web UI."""

import asyncio
import functools
import json
import queue as _queue
import threading
from collections import deque
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ...config import Config
from ...indexer.repo_fetcher import RepoFetcher
from ...indexer.code_indexer import CodeIndexer
from ...indexer.symbol_table import SymbolTable
from ...qa.engine import QAEngine, _SYSTEM, _PROMPT
from ...docgen.generator import DocGenerator
from ...security.scanner import SecurityScanner
from ...security.dep_checker import DependencyChecker
from ...testgen.generator import TestGenerator
from ...callchain.analyzer import CallChainAnalyzer
from ..app import state

router = APIRouter(prefix="/api")


async def _in_thread(fn, *args, **kwargs):
    """asyncio.to_thread back-port for Python < 3.9."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, functools.partial(fn, *args, **kwargs))


# ──────────────────────────────────────────────────────────────────────
# Pydantic models
# ──────────────────────────────────────────────────────────────────────

class IndexReq(BaseModel):
    source: str
    clear: bool = False


class AskReq(BaseModel):
    question: str


class DocGenReq(BaseModel):
    target: str        # relative path or "." for whole repo
    dry_run: bool = True


class ScanReq(BaseModel):
    target: Optional[str] = None


class TestGenReq(BaseModel):
    target: str        # relative path to .py file
    max_funcs: int = 5


class CallChainReq(BaseModel):
    function: str
    depth: int = 2


# ──────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────

def _sse(event: str, data: str) -> str:
    return f"event: {event}\ndata: {data}\n\n"


# ──────────────────────────────────────────────────────────────────────
# Status
# ──────────────────────────────────────────────────────────────────────

@router.get("/status")
def get_status():
    if state.is_indexed:
        src = state.repo_source
        return {
            "indexed": True,
            "source": state.meta.get("source", ""),
            "repo_name": src.name if src else "",
            "total_symbols": state.meta.get("total_symbols", 0),
            "total_chunks": state.meta.get("total_chunks", 0),
        }
    return {"indexed": False}


# ──────────────────────────────────────────────────────────────────────
# Module 1 — Index  (SSE streaming progress)
# ──────────────────────────────────────────────────────────────────────

@router.post("/index")
async def index_repo(req: IndexReq):
    async def generate():
        cfg = state.config
        cfg.INDEX_DIR.mkdir(parents=True, exist_ok=True)

        yield _sse("log", f"正在连接仓库: {req.source}")
        # Reuse existing source object to preserve content cache across retries
        if state._source and state._source.source_url == req.source:
            source = state._source
        else:
            fetcher = RepoFetcher(github_token=cfg.GITHUB_TOKEN)
            try:
                source = await _in_thread(fetcher.fetch, req.source)
            except Exception as exc:
                yield _sse("error", str(exc))
                return

        yield _sse("log", f"仓库就绪: {source.name}")

        # GitHub: fetch repo metadata
        from ...indexer.repo_source import GitHubRepoSource
        if isinstance(source, GitHubRepoSource):
            info = await _in_thread(source.get_info)
            if info.get("description"):
                yield _sse("log", f"描述: {info['description']}")
            if info.get("stars") is not None:
                yield _sse("log", f"⭐ {info['stars']} stars")

        yield _sse("log", "正在构建符号表…")
        # Only parse languages with actual symbol extractors (skip JSON/YAML/MD etc.)
        SYMBOL_LANGS = {"python", "javascript", "typescript", "java", "go", "rust"}
        sym_exts = {k: v for k, v in cfg.CODE_EXTENSIONS.items() if v in SYMBOL_LANGS}
        st = SymbolTable()
        await _in_thread(st.build, source, sym_exts)
        total_syms = sum(len(v) for v in st.symbols.values())
        yield _sse("log", f"发现 {total_syms} 个符号，覆盖 {len(st.by_file)} 个文件")

        # Step A: fetch all code files via GitHub API (runs in executor, same as symbol table)
        yield _sse("log", "正在获取代码文件…")
        file_triples = await _in_thread(
            lambda: list(source.iter_files(cfg.CODE_EXTENSIONS))
        )
        yield _sse("log", f"获取 {len(file_triples)} 个文件，开始向量化…")

        # Step B: embed in a background thread — fully isolated from GitHub I/O
        prog_q: _queue.Queue = _queue.Queue()
        result_holder: dict = {}
        do_clear = req.clear

        def _do_embed():
            import traceback as _tb
            try:
                # Diagnostic: verify config & connectivity before full run
                print(f"[embed] API_KEY={'OK' if cfg.API_KEY else 'MISSING'} BASE_URL={cfg.BASE_URL}")
                idx = CodeIndexer(cfg)
                test = idx._embed_texts(["ping"])
                print(f"[embed] ping OK, dim={len(test[0])}")
                if do_clear:
                    idx.clear()
                n = idx.index_files(file_triples, progress_cb=lambda msg: prog_q.put(msg))
                result_holder["idx"] = idx
                result_holder["n"] = n
            except Exception as exc:
                cause = getattr(exc, "__cause__", None)
                detail = f" << {type(cause).__name__}: {cause}" if cause else ""
                result_holder["error"] = f"{type(exc).__name__}: {exc}{detail}"
                print(f"[embed] FAIL:\n{_tb.format_exc()}")
            prog_q.put(None)

        threading.Thread(target=_do_embed, daemon=True).start()

        while True:
            try:
                msg = prog_q.get_nowait()
            except _queue.Empty:
                await asyncio.sleep(0.2)
                continue
            if msg is None:
                break
            yield _sse("log", msg)

        if "error" in result_holder:
            yield _sse("error", result_holder["error"])
            return
        n_chunks = result_holder.get("n", 0)
        indexer = result_holder.get("idx")
        yield _sse("log", f"已完成向量化，共索引 {n_chunks} 个代码块")

        meta = {
            "source": req.source,
            "repo_name": source.name,
            "total_symbols": total_syms,
            "total_chunks": n_chunks,
        }
        (cfg.INDEX_DIR / "meta.json").write_text(json.dumps(meta, indent=2))

        # Update in-memory state
        state.meta = meta
        state._source = source
        state.indexer = indexer
        state.symbol_table = st
        state.qa_engine = QAEngine(cfg, indexer, st)

        yield _sse("done", json.dumps(meta))

    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ──────────────────────────────────────────────────────────────────────
# Module 2 — Q&A  (SSE token streaming)
# ──────────────────────────────────────────────────────────────────────

@router.post("/qa/ask")
async def qa_ask(req: AskReq):
    if not state.is_indexed:
        raise HTTPException(400, "请先索引一个仓库")

    async def generate():
        symbol_info = await _in_thread(state.qa_engine._symbol_context, req.question)
        rag_ctx     = await _in_thread(state.qa_engine._rag_context, req.question)

        messages = [{"role": "system", "content": _SYSTEM}]
        messages += state.qa_engine._history[-6:]
        messages.append({"role": "user", "content": _PROMPT.format(
            symbols=symbol_info, chunks=rag_ctx, question=req.question
        )})

        # Stream LLM via requests in a thread (avoids httpx/asyncio issues on Windows)
        import requests as _r
        token_q: _queue.Queue = _queue.Queue()

        def _stream():
            url = state.config.BASE_URL.rstrip("/") + "/chat/completions"
            hdrs = {
                "Authorization": f"Bearer {state.config.API_KEY}",
                "Content-Type": "application/json",
            }
            try:
                resp = _r.post(url, headers=hdrs, json={
                    "model": state.config.LLM_MODEL,
                    "messages": messages,
                    "temperature": 0.1,
                    "stream": True,
                }, stream=True, timeout=120)
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line:
                        continue
                    line = line.decode("utf-8") if isinstance(line, bytes) else line
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        tok = json.loads(data)["choices"][0]["delta"].get("content") or ""
                        if tok:
                            token_q.put(tok)
                    except Exception:
                        pass
            except Exception as exc:
                token_q.put({"error": f"{type(exc).__name__}: {exc}"})
            token_q.put(None)

        threading.Thread(target=_stream, daemon=True).start()

        tokens = []
        while True:
            try:
                item = token_q.get_nowait()
            except _queue.Empty:
                await asyncio.sleep(0.05)
                continue
            if item is None:
                break
            if isinstance(item, dict):
                yield f"data: {json.dumps({'error': item['error']})}\n\n"
                return
            tokens.append(item)
            yield f"data: {json.dumps({'token': item})}\n\n"

        answer = "".join(tokens)
        state.qa_engine._history += [
            {"role": "user", "content": req.question},
            {"role": "assistant", "content": answer},
        ]
        yield f"data: {json.dumps({'done': True})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.delete("/qa/history")
def qa_clear_history():
    if state.qa_engine:
        state.qa_engine.clear_history()
    return {"ok": True}


# ──────────────────────────────────────────────────────────────────────
# Module 3 — DocGen
# ──────────────────────────────────────────────────────────────────────

@router.post("/docgen")
async def docgen(req: DocGenReq):
    if not state.is_indexed:
        raise HTTPException(400, "请先索引一个仓库")

    source = state.repo_source
    gen = DocGenerator(state.config)
    target = req.target.strip("/\\").replace("\\", "/")

    def _run():
        out = []
        for rel, content, _ in source.iter_files({".py": "python"}):
            rel_norm = rel.replace("\\", "/")
            # Filter by target prefix (or "." / "" means all)
            if target and target != ".":
                if rel_norm != target and not rel_norm.startswith(target + "/"):
                    continue
            if rel_norm.split("/")[-1].startswith("test_"):
                continue
            for r in gen.generate_for_file(rel, content, req.dry_run):
                r["file"] = rel
                out.append(r)
        return out

    results = await _in_thread(_run)
    return {"results": results}


# ──────────────────────────────────────────────────────────────────────
# Module 4 — Security Scan
# ──────────────────────────────────────────────────────────────────────

@router.post("/scan")
async def scan(req: ScanReq):
    source = state.repo_source
    if source is None:
        raise HTTPException(400, "没有可扫描的目标，请先索引仓库")

    scanner = SecurityScanner()
    dep_checker = DependencyChecker()

    findings, dep_vulns = await asyncio.gather(
        _in_thread(scanner.scan_repo, source, state.config.CODE_EXTENSIONS),
        _in_thread(dep_checker.check_repo, source),
    )

    return {
        "findings": [
            {
                "rule_id": f.rule_id,
                "title": f.title,
                "severity": f.severity,
                "file": f.file,
                "line": f.line,
                "description": f.description,
                "snippet": f.code_snippet,
                "recommendation": f.recommendation,
            }
            for f in findings
        ],
        "dependencies": [
            {
                "package": v.package,
                "version": v.version,
                "severity": v.severity,
                "vuln_id": v.vuln_id,
                "title": v.title,
                "fixed_in": v.fixed_in[:2],
            }
            for v in dep_vulns
        ],
    }


# ──────────────────────────────────────────────────────────────────────
# Module 5 — TestGen
# ──────────────────────────────────────────────────────────────────────

@router.post("/testgen")
async def testgen(req: TestGenReq):
    if not state.is_indexed:
        raise HTTPException(400, "请先索引一个仓库")

    source = state.repo_source
    rel_path = req.target.replace("\\", "/")
    content = await _in_thread(source.get_file, rel_path)
    if content is None:
        raise HTTPException(404, f"文件不存在: {req.target}")

    gen = TestGenerator(state.config)
    code = await _in_thread(
        gen.generate_for_file, rel_path, content, state.symbol_table, req.max_funcs
    )
    fname = rel_path.split("/")[-1]
    return {"code": code, "filename": f"test_{fname}"}


# ──────────────────────────────────────────────────────────────────────
# Module 6 — Call Chain
# ──────────────────────────────────────────────────────────────────────

@router.post("/callchain")
async def callchain(req: CallChainReq):
    if not state.is_indexed:
        raise HTTPException(400, "请先索引一个仓库")

    source = state.repo_source
    analyzer = CallChainAnalyzer()
    await _in_thread(analyzer.build, source)

    defs = [{"file": d.file, "line": d.line}
            for d in analyzer.definitions.get(req.function, [])]
    callees_tree = analyzer.callees(req.function, depth=req.depth)
    callers_tree = analyzer.callers(req.function, depth=req.depth)
    graph = _build_graph(req.function, analyzer, req.depth)
    st = analyzer.stats()

    return {
        "function": req.function,
        "definitions": defs,
        "callees_tree": callees_tree,
        "callers_tree": callers_tree,
        "graph": graph,
        "stats": {
            "total_functions": st["total_functions"],
            "total_edges": st["total_edges"],
            "most_called": st["most_called"][:8],
            "most_calling": st["most_calling"][:8],
        },
    }


def _build_graph(root: str, analyzer: CallChainAnalyzer, depth: int) -> dict:
    nodes: dict = {}
    edges: list = []

    def add_node(name: str, role: str):
        if name not in nodes:
            defs = analyzer.definitions.get(name, [])
            nodes[name] = {
                "id": name,
                "role": role,
                "file": defs[0].file if defs else "",
                "line": defs[0].line if defs else 0,
            }

    add_node(root, "root")

    q: deque = deque([(root, 0)])
    seen: set = set()
    while q:
        name, d = q.popleft()
        if name in seen or d >= depth:
            continue
        seen.add(name)
        for callee in analyzer.call_graph.get(name, []):
            add_node(callee.name, "callee" if callee.name != root else "root")
            edges.append({"source": name, "target": callee.name})
            q.append((callee.name, d + 1))

    q = deque([(root, 0)])
    seen_bwd: set = set()
    while q:
        name, d = q.popleft()
        if name in seen_bwd or d >= depth:
            continue
        seen_bwd.add(name)
        for caller in analyzer.reverse_graph.get(name, []):
            add_node(caller.name, "caller" if caller.name != root else "root")
            edges.append({"source": caller.name, "target": name})
            q.append((caller.name, d + 1))

    return {"nodes": list(nodes.values()), "edges": edges}
