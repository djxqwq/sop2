"""同时输出控制台和日志文件。"""

from __future__ import annotations

from pathlib import Path


class RunLogger:
    """同时输出控制台和日志文件。"""

    def __init__(self, log_path: Path):
        self.log_path = log_path
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.fp = self.log_path.open("a", encoding="utf-8")

    def __enter__(self) -> "RunLogger":
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def log(self, message: str):
        print(message)
        self.fp.write(message + "\n")
        self.fp.flush()

    def console_only(self, message: str):
        print(message)

    def write_only(self, message: str):
        self.fp.write(message + "\n")
        self.fp.flush()

    def section(self, title: str):
        self.log(f"\n{'=' * 20} {title} {'=' * 20}")

    def section_only(self, title: str):
        self.write_only(f"\n{'=' * 20} {title} {'=' * 20}")

    def close(self):
        self.fp.close()