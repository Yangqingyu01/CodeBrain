import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


class Config:
    # LLM — reuse existing ZhipuAI/GLM environment variables
    API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    BASE_URL: str = os.getenv("OPENAI_BASE_URL", "https://open.bigmodel.cn/api/paas/v4/")
    LLM_MODEL: str = os.getenv("OPENAI_MODEL", "glm-4-flash")
    EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "embedding-3")

    # Optional GitHub token for higher API rate limits and private repos
    GITHUB_TOKEN: str = os.getenv("GITHUB_TOKEN", "")

    # Storage directories
    INDEX_DIR: Path = Path(os.getenv("CODEBRAIN_INDEX_DIR", "./data/codebrain_index"))
    CHROMA_DIR: Path = Path(os.getenv("CODEBRAIN_CHROMA_DIR", "./data/codebrain_chroma"))

    # Code chunking
    CHUNK_SIZE: int = int(os.getenv("CHUNK_SIZE", "80"))   # lines per chunk
    CHUNK_OVERLAP: int = int(os.getenv("CHUNK_OVERLAP", "10"))

    # File extensions → language name
    CODE_EXTENSIONS: dict = {
        ".py": "python",
        ".js": "javascript",
        ".ts": "typescript",
        ".jsx": "javascript",
        ".tsx": "typescript",
        ".java": "java",
        ".go": "go",
        ".rs": "rust",
        ".cpp": "cpp",
        ".c": "c",
        ".h": "c",
        ".cs": "csharp",
        ".rb": "ruby",
        ".php": "php",
        ".swift": "swift",
        ".kt": "kotlin",
        ".sh": "bash",
        ".yaml": "yaml",
        ".yml": "yaml",
        ".json": "json",
        ".toml": "toml",
        ".md": "markdown",
    }

    IGNORE_DIRS: set = {
        ".git", "__pycache__", "node_modules", ".venv", "venv",
        "env", ".env", "dist", "build", ".idea", ".vscode",
        ".pytest_cache", ".mypy_cache",
    }

    def validate(self) -> None:
        if not self.API_KEY:
            raise ValueError(
                "OPENAI_API_KEY not set. Copy .env.example → .env and fill in your API key."
            )
