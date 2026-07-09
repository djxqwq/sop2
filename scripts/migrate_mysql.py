"""把 生产车间 SOP 检测系统 的 MySQL 表结构对齐到当前最新定义。

执行一次后，数据库列结构即为最新状态；列已存在且定义一致时跳过，
列缺失则 ADD，列存在但定义不匹配则 MODIFY。日志只输出最终完成状态，
不再展示"动了哪些 DDL"。

Usage:
    python scripts/migrate_mysql.py --config config.local.yaml
    python scripts/migrate_mysql.py --config config.server.yaml
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from core.config import CONFIG_ENV_VAR, DEFAULT_CONFIG_FILENAME  # noqa: E402
from server.database import DEFAULT_MYSQL_CONFIG, Database  # noqa: E402


# 目标列定义：(table, column, 去掉列名后的 DDL 片段)
COLUMN_MIGRATIONS: List[Tuple[str, str, str]] = [
    # cycles - 视频相关
    ("cycles", "video_path", "TEXT"),
    ("cycles", "video_status", "VARCHAR(32) NOT NULL DEFAULT 'none'"),
    ("cycles", "video_size_bytes", "BIGINT"),
    ("cycles", "video_duration_sec", "DOUBLE"),
    ("cycles", "video_saved_at", "DATETIME(6)"),
    ("cycles", "video_error", "TEXT"),
    # cycles - 反馈相关
    ("cycles", "feedback_verdict", "VARCHAR(32)"),
    ("cycles", "feedback_note", "TEXT"),
    ("cycles", "feedback_submitted_at", "DATETIME(6)"),
    # cycle_steps - 反馈相关
    ("cycle_steps", "feedback_content", "TEXT"),
    ("cycle_steps", "feedback_submitted_at", "DATETIME(6)"),
    # cycle_state_events - 状态事件历史
    ("cycle_state_events", "stream_id", "VARCHAR(64) NOT NULL"),
    ("cycle_state_events", "cycle_id", "VARCHAR(64)"),
    ("cycle_state_events", "event_type", "VARCHAR(64) NOT NULL DEFAULT 'state_event'"),
    ("cycle_state_events", "event_offset_sec", "DOUBLE"),
    ("cycle_state_events", "message", "TEXT NOT NULL"),
    # streams - 业务字段（统一 NOT NULL DEFAULT ''，由摄像头页面管理）
    ("streams", "scenario_id", "VARCHAR(64) NOT NULL DEFAULT 'flavor_sop'"),
    ("streams", "process_name", "VARCHAR(255) NOT NULL DEFAULT ''"),
    ("streams", "algorithm_model", "VARCHAR(255) NOT NULL DEFAULT ''"),
    ("streams", "location", "VARCHAR(255) NOT NULL DEFAULT ''"),
]

# 历史遗留、需要清理的列
DROP_COLUMNS: List[Tuple[str, str]] = [
    ("cycles", "feedback_reviewed_video"),
]

# 数据修正（幂等 SQL）
DATA_FIXES: List[str] = [
    "UPDATE cycles SET video_duration_sec=ROUND(video_duration_sec, 1) "
    "WHERE video_duration_sec IS NOT NULL",
]


@dataclass(frozen=True)
class ColumnSpec:
    type: str
    nullable: bool
    default: Any  # None 表示无 DEFAULT 子句；字符串/数字表示字面值

    @classmethod
    def parse(cls, ddl: str) -> "ColumnSpec":
        text = ddl.strip()

        nullable = not bool(re.search(r"\bNOT\s+NULL\b", text, flags=re.IGNORECASE))

        default: Any = None
        m = re.search(
            r"DEFAULT\s+('(?:[^']|'')*'|NULL|-?\d+(?:\.\d+)?)",
            text,
            flags=re.IGNORECASE,
        )
        if m:
            tok = m.group(1)
            if tok == "NULL":
                default = None
            elif tok.startswith("'"):
                default = tok[1:-1].replace("''", "'")
            else:
                try:
                    default = int(tok) if "." not in tok else float(tok)
                except ValueError:
                    default = tok
            text = (text[: m.start()] + text[m.end() :]).strip()

        text = re.sub(r"\bNOT\s+NULL\b", "", text, flags=re.IGNORECASE).strip()

        return cls(type=text.upper(), nullable=nullable, default=default)


def resolve_config_path(value: Optional[str]) -> Path:
    if value:
        return Path(value).expanduser().resolve()
    env_path = os.environ.get(CONFIG_ENV_VAR)
    if env_path:
        return Path(env_path).expanduser().resolve()
    return (PROJECT_ROOT / DEFAULT_CONFIG_FILENAME).resolve()


def load_mysql_config(config_path: Path) -> Dict[str, Any]:
    with config_path.open("r", encoding="utf-8") as fp:
        raw = yaml.safe_load(fp) or {}
    mysql_cfg = raw.get("server", {}).get("mysql", {})
    if not isinstance(mysql_cfg, dict):
        mysql_cfg = {}
    db_config = dict(DEFAULT_MYSQL_CONFIG)
    db_config.update({key: mysql_cfg[key] for key in db_config if key in mysql_cfg})
    return db_config


def _get_column(
    db: Database, database: str, table: str, column: str
) -> Optional[Dict[str, Any]]:
    rows = db._fetchall(
        """
        SELECT COLUMN_TYPE AS type,
               IS_NULLABLE AS nullable,
               COLUMN_DEFAULT AS default_value
        FROM information_schema.columns
        WHERE table_schema=%s AND table_name=%s AND column_name=%s
        """,
        (database, table, column),
    )
    return rows[0] if rows else None


def _matches(row: Optional[Dict[str, Any]], spec: ColumnSpec) -> bool:
    if row is None:
        return False
    info_type = (row.get("type") or "").upper()
    info_nullable = (row.get("nullable") or "").upper() == "YES"
    info_default = row.get("default_value")
    # MySQL COLUMN_DEFAULT 对字符串字面值会带外层单引号，例如 "'none'" / "''"
    if (
        info_default is not None
        and isinstance(info_default, str)
        and len(info_default) >= 2
        and info_default[0] == "'"
        and info_default[-1] == "'"
    ):
        info_default = info_default[1:-1].replace("''", "'")
    return (
        info_type == spec.type
        and info_nullable == spec.nullable
        and info_default == spec.default
    )


def _apply_column(
    db: Database, database: str, table: str, column: str, ddl: str
) -> str:
    spec = ColumnSpec.parse(ddl)
    row = _get_column(db, database, table, column)
    if row is None:
        db._execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        return f"add {table}.{column}"
    if _matches(row, spec):
        return f"skip {table}.{column}"
    db._execute(f"ALTER TABLE {table} MODIFY COLUMN {column} {ddl}")
    return f"modify {table}.{column}"


def migrate(db: Database, database: str) -> None:
    db.init()

    for table, column, ddl in COLUMN_MIGRATIONS:
        _apply_column(db, database, table, column, ddl)

    for table, column in DROP_COLUMNS:
        if _get_column(db, database, table, column) is not None:
            db._execute(f"ALTER TABLE {table} DROP COLUMN {column}")

    for sql in DATA_FIXES:
        db._execute(sql)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="把 生产车间 SOP 检测系统 MySQL 表结构对齐到当前最新定义"
    )
    parser.add_argument("--config", default=None, help="YAML 配置文件路径")
    args = parser.parse_args()

    config_path = resolve_config_path(args.config)
    db_config = load_mysql_config(config_path)
    database = db_config["database"]
    print(f"配置文件: {config_path}")
    print(
        f"数据库: {db_config['user']}@{db_config['host']}:{db_config['port']}/{database}"
    )

    db = Database(db_config)
    try:
        migrate(db, database)
        print("迁移完成")
    finally:
        db.close()


if __name__ == "__main__":
    main()
