"""FastAPI application — global state + app factory."""

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from ..config import Config
from ..indexer.code_indexer import CodeIndexer
from ..indexer.repo_fetcher import RepoFetcher
from ..indexer.repo_source import RepoSource
from ..indexer.symbol_table import SymbolTable
from ..qa.engine import QAEngine


class AppState:
    """Singleton holding all heavy objects so they are built once per process."""

    def __init__(self):
        self.config = Config()
        self.indexer: Optional[CodeIndexer] = None
        self.symbol_table: Optional[SymbolTable] = None
        self.qa_engine: Optional[QAEngine] = None
        self.meta: dict = {}
        self._source: Optional[RepoSource] = None

    # ------------------------------------------------------------------

    def load(self) -> bool:
        """Try to restore a previously built index from disk."""
        meta_path = self.config.INDEX_DIR / "meta.json"
        if not meta_path.exists():
            return False
        try:
            self.meta = json.loads(meta_path.read_text())
            source_str = self.meta.get("source", "")
            fetcher = RepoFetcher(github_token=self.config.GITHUB_TOKEN)
            self._source = fetcher.fetch(source_str)
            self.indexer = CodeIndexer(self.config)
            self.symbol_table = SymbolTable()
            # Eagerly rebuild symbol table only for local repos (no network cost)
            if not source_str.startswith("http"):
                self.symbol_table.build(self._source, self.config.CODE_EXTENSIONS)
            self.qa_engine = QAEngine(self.config, self.indexer, self.symbol_table)
            return True
        except Exception:
            return False

    def reload(self):
        self._source = None
        self.load()

    @property
    def repo_source(self) -> Optional[RepoSource]:
        return self._source

    @property
    def is_indexed(self) -> bool:
        return self._source is not None and bool(self.meta)


# Module-level singleton used by all route handlers
state = AppState()


# ------------------------------------------------------------------
# App factory
# ------------------------------------------------------------------

@asynccontextmanager
async def _lifespan(app: FastAPI):
    state.load()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="CodeBrain", version="1.0.0", lifespan=_lifespan)

    from .api.routes import router
    app.include_router(router)

    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    def _root():
        return FileResponse(str(static_dir / "index.html"))

    return app
