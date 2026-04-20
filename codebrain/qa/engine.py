"""RAG + symbol-search Q&A engine."""

import re
from typing import Dict, List

from openai import OpenAI

from ..config import Config
from ..indexer.code_indexer import CodeIndexer
from ..indexer.symbol_table import SymbolTable

_SYSTEM = """\
You are CodeBrain, an expert code-analysis assistant. Answer questions about the \
repository using the code context and symbol information provided. Be precise: cite \
file paths and line numbers. If unsure, say so.\
"""

_PROMPT = """\
## Symbol matches
{symbols}

## Relevant code chunks
{chunks}

## Question
{question}
"""


class QAEngine:
    def __init__(self, config: Config, indexer: CodeIndexer, symbol_table: SymbolTable):
        self.config = config
        self.indexer = indexer
        self.symbol_table = symbol_table
        self.client = OpenAI(api_key=config.API_KEY, base_url=config.BASE_URL)
        self._history: List[Dict[str, str]] = []

    def ask(self, question: str, stream: bool = False) -> str:
        symbol_info = self._symbol_context(question)
        chunk_info = self._rag_context(question)

        user_content = _PROMPT.format(
            symbols=symbol_info,
            chunks=chunk_info,
            question=question,
        )

        messages = [{"role": "system", "content": _SYSTEM}]
        messages += self._history[-6:]   # last 3 exchanges
        messages.append({"role": "user", "content": user_content})

        if stream:
            return self._stream(messages, question)

        resp = self.client.chat.completions.create(
            model=self.config.LLM_MODEL,
            messages=messages,
            temperature=0.1,
        )
        answer = resp.choices[0].message.content
        self._history += [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ]
        return answer

    def clear_history(self) -> None:
        self._history.clear()

    # ------------------------------------------------------------------
    # Context builders
    # ------------------------------------------------------------------

    def _symbol_context(self, query: str) -> str:
        tokens = set(re.findall(r"\b([A-Za-z_]\w*)\b", query))
        lines = []
        for tok in tokens:
            for sym in self.symbol_table.lookup(tok)[:2]:
                lines.append(
                    f"- `{sym.name}` ({sym.kind}) @ {sym.file}:{sym.line}  "
                    f"sig: `{sym.signature}`  doc: {sym.docstring or '—'}"
                )
        return "\n".join(lines) if lines else "_No direct symbol matches._"

    def _rag_context(self, query: str) -> str:
        hits = self.indexer.search(query, n=6)
        parts = []
        for h in hits:
            m = h["meta"]
            parts.append(
                f"### {m.get('file')} lines {m.get('start_line')}–{m.get('end_line')}\n"
                f"{h['content']}"
            )
        return "\n\n".join(parts) if parts else "_No relevant chunks found._"

    def _stream(self, messages: List[Dict], question: str) -> str:
        resp = self.client.chat.completions.create(
            model=self.config.LLM_MODEL,
            messages=messages,
            temperature=0.1,
            stream=True,
        )
        answer_parts = []
        for chunk in resp:
            delta = chunk.choices[0].delta.content or ""
            print(delta, end="", flush=True)
            answer_parts.append(delta)
        print()
        answer = "".join(answer_parts)
        self._history += [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ]
        return answer
