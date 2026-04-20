"""Split code files into chunks and store them in a sklearn-based vector store.

Replaces ChromaDB with numpy + scikit-learn cosine similarity so the indexer
works on systems where sqlite3 < 3.35.0 (e.g. Anaconda on Windows).

Embedding calls use `requests` (not openai SDK / httpx) to avoid asyncio
event-loop conflicts when called from background threads on Windows.
"""

import hashlib
import pickle
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np
import requests as _req
from sklearn.metrics.pairwise import cosine_similarity

from ..config import Config


class CodeIndexer:
    _STORE_FILE = "store.pkl"

    def __init__(self, config: Config):
        self.config = config
        self._store_path = Path(config.CHROMA_DIR) / self._STORE_FILE
        Path(config.CHROMA_DIR).mkdir(parents=True, exist_ok=True)

        self._embed_url = config.BASE_URL.rstrip("/") + "/embeddings"
        self._headers = {
            "Authorization": f"Bearer {config.API_KEY}",
            "Content-Type": "application/json",
        }
        self._docs:   List[str]         = []
        self._metas:  List[Dict]        = []
        self._ids:    List[str]         = []
        self._embeds: List[List[float]] = []
        self._load()

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _load(self) -> None:
        if self._store_path.exists():
            try:
                with open(self._store_path, "rb") as f:
                    data = pickle.load(f)
                self._docs   = data.get("docs", [])
                self._metas  = data.get("metas", [])
                self._ids    = data.get("ids", [])
                self._embeds = data.get("embeds", [])
            except Exception:
                pass

    def _save(self) -> None:
        with open(self._store_path, "wb") as f:
            pickle.dump({
                "docs":   self._docs,
                "metas":  self._metas,
                "ids":    self._ids,
                "embeds": self._embeds,
            }, f)

    # ------------------------------------------------------------------
    # Embedding  (uses requests, not httpx/openai SDK)
    # ------------------------------------------------------------------

    def _embed_texts(self, texts: List[str]) -> List[List[float]]:
        result: List[List[float]] = []
        for i in range(0, len(texts), 20):
            resp = _req.post(
                self._embed_url,
                headers=self._headers,
                json={"model": self.config.EMBEDDING_MODEL, "input": texts[i : i + 20]},
                timeout=60,
            )
            resp.raise_for_status()
            result.extend([item["embedding"] for item in resp.json()["data"]])
        return result

    # ------------------------------------------------------------------
    # Indexing
    # ------------------------------------------------------------------

    def index_files(
        self,
        file_triples,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> int:
        """Embed pre-fetched (rel, content, lang) triples and store them."""
        new_docs, new_metas, new_ids = [], [], []
        existing_ids = set(self._ids)

        for rel, content, lang in file_triples:
            for chunk in self._chunk(content, rel, lang):
                if chunk["id"] not in existing_ids:
                    new_docs.append(chunk["text"])
                    new_metas.append(chunk["meta"])
                    new_ids.append(chunk["id"])

        if new_docs:
            total = len(new_docs)
            new_embeds: List[List[float]] = []
            for i in range(0, total, 20):
                end = min(i + 20, total)
                batch_embeds = self._embed_texts(new_docs[i:end])
                new_embeds.extend(batch_embeds)
                if progress_cb:
                    progress_cb(f"向量化 {end}/{total} 个代码块…")
            self._docs   += new_docs
            self._metas  += new_metas
            self._ids    += new_ids
            self._embeds += new_embeds
            self._save()

        return len(self._docs)

    def index_repo(self, source, progress_cb=None) -> int:
        """Convenience: fetch files from *source* then call index_files."""
        file_triples = list(source.iter_files(self.config.CODE_EXTENSIONS))
        return self.index_files(file_triples, progress_cb=progress_cb)

    def _chunk(self, content: str, filepath: str, lang: str) -> List[Dict]:
        lines   = content.splitlines()
        size    = self.config.CHUNK_SIZE
        overlap = self.config.CHUNK_OVERLAP
        chunks, i, idx = [], 0, 0

        while i < len(lines):
            end  = min(i + size, len(lines))
            text = "\n".join(lines[i:end])
            if text.strip():
                uid = hashlib.md5(f"{filepath}:{idx}".encode()).hexdigest()
                chunks.append({
                    "text": f"# {filepath}\n```{lang}\n{text}\n```",
                    "meta": {"file": filepath, "language": lang,
                              "start_line": i + 1, "end_line": end},
                    "id": uid,
                })
                idx += 1
            i = end - overlap if end < len(lines) else end

        return chunks

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search(self, query: str, n: int = 6) -> List[Dict]:
        if not self._embeds:
            return []

        q_emb  = np.array(self._embed_texts([query]))
        corpus = np.array(self._embeds)
        sims   = cosine_similarity(q_emb, corpus)[0]
        top_n  = int(min(n, len(sims)))
        indices = np.argsort(sims)[::-1][:top_n]

        return [
            {"content": self._docs[i], "meta": self._metas[i], "score": float(sims[i])}
            for i in indices
        ]

    def clear(self) -> None:
        self._docs, self._metas, self._ids, self._embeds = [], [], [], []
        if self._store_path.exists():
            self._store_path.unlink()
