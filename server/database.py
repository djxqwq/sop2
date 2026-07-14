"""
MySQL 数据库：建表与 CRUD。
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional

import pymysql
from pymysql.connections import Connection
from pymysql.cursors import DictCursor

DEFAULT_MYSQL_CONFIG: Dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 3306,
    "user": "sop_app",
    "password": "sop_detection",
    "database": "sop_detection",
    "charset": "utf8mb4",
    "time_zone": "+08:00",
}
DEFAULT_STREAM_SCENARIO_ID = "flavor_sop"

DB_TIMEZONE = timezone(timedelta(hours=8))


def database_now() -> datetime:
    return datetime.now(DB_TIMEZONE).replace(tzinfo=None)


def _round_video_duration(value: Optional[float]) -> Optional[float]:
    return round(value, 1) if value is not None else None


SCHEMA_STATEMENTS = [
    "DROP VIEW IF EXISTS cycles_steps",
    """
    CREATE TABLE IF NOT EXISTS streams (
        id              VARCHAR(64) PRIMARY KEY,
        name            VARCHAR(255) NOT NULL,
        url             TEXT NOT NULL,
        scenario_id     VARCHAR(64) NOT NULL DEFAULT 'flavor_sop',
        process_name    VARCHAR(255) NOT NULL DEFAULT '',
        algorithm_model VARCHAR(255) NOT NULL DEFAULT '',
        location        VARCHAR(255) NOT NULL DEFAULT '',
        enabled         TINYINT(1) NOT NULL DEFAULT 1,
        status          VARCHAR(32) NOT NULL DEFAULT 'stopped',
        fps             DOUBLE,
        width           INT,
        height          INT,
        last_frame_at   DATETIME(6),
        last_error      TEXT,
        created_at      DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
        updated_at      DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS cycles (
        id                  VARCHAR(64) PRIMARY KEY,
        stream_id           VARCHAR(64) NOT NULL,
        status              VARCHAR(32) NOT NULL DEFAULT 'in_progress',
        start_time          DATETIME(6) NOT NULL,
        end_time            DATETIME(6),
        start_offset_sec    DOUBLE,
        end_offset_sec      DOUBLE,
        wash_count          INT DEFAULT 0,
        required_wash_count INT NOT NULL,
        issues              TEXT,
        video_path          TEXT,
        video_status        VARCHAR(32) NOT NULL DEFAULT 'none',
        video_size_bytes    BIGINT,
        video_duration_sec  DOUBLE,
        video_saved_at      DATETIME(6),
        video_error         TEXT,
        feedback_verdict    VARCHAR(32),
        feedback_note       TEXT,
        feedback_submitted_at DATETIME(6),
        created_at          DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
        updated_at          DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    "CREATE INDEX idx_cycles_stream ON cycles(stream_id)",
    "CREATE INDEX idx_cycles_created ON cycles(created_at)",
    """
    CREATE TABLE IF NOT EXISTS cycle_steps (
        id          BIGINT PRIMARY KEY AUTO_INCREMENT,
        cycle_id    VARCHAR(64) NOT NULL,
        step_code   VARCHAR(64) NOT NULL,
        step_name   VARCHAR(255) NOT NULL,
        wash_index  INT,
        timestamp   DOUBLE NOT NULL,
        anomaly     TEXT,
        feedback_content TEXT,
        feedback_submitted_at DATETIME(6),
        created_at  DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    "CREATE INDEX idx_steps_cycle ON cycle_steps(cycle_id)",
    """
    CREATE TABLE IF NOT EXISTS cycle_state_events (
        id               BIGINT PRIMARY KEY AUTO_INCREMENT,
        stream_id        VARCHAR(64) NOT NULL,
        cycle_id         VARCHAR(64),
        event_type       VARCHAR(64) NOT NULL DEFAULT 'state_event',
        event_offset_sec DOUBLE,
        message          TEXT NOT NULL,
        created_at       DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    "CREATE INDEX idx_cycle_state_events_cycle ON cycle_state_events(cycle_id)",
    "CREATE INDEX idx_cycle_state_events_stream_created ON cycle_state_events(stream_id, created_at)",
]


def _quote_identifier(identifier: str) -> str:
    if not identifier or "\x00" in identifier:
        raise ValueError("MySQL database 名称不能为空且不能包含 NUL 字符")
    return "`" + identifier.replace("`", "``") + "`"


def _normalize_config(config: Mapping[str, Any] | str) -> Dict[str, Any]:
    if isinstance(config, str):
        config = {"database": config}

    normalized = dict(DEFAULT_MYSQL_CONFIG)
    normalized.update({k: v for k, v in dict(config).items() if v is not None})
    normalized["port"] = int(normalized["port"])
    normalized["database"] = str(normalized["database"]).strip()
    return normalized


class Database:
    """线程本地 MySQL 数据库访问层。"""

    def __init__(self, config: Mapping[str, Any] | str):
        self.config = _normalize_config(config)
        self.database = self.config["database"]
        self._local = threading.local()

    def _connect(self, with_database: bool = True) -> Connection:
        kwargs = {
            "host": self.config["host"],
            "port": self.config["port"],
            "user": self.config["user"],
            "password": self.config["password"],
            "charset": self.config["charset"],
            "cursorclass": DictCursor,
            "autocommit": True,
        }
        if with_database:
            kwargs["database"] = self.database
        conn = pymysql.connect(**kwargs)
        self._apply_session_settings(conn)
        return conn

    def _apply_session_settings(self, conn: Connection):
        with conn.cursor() as cur:
            cur.execute("SET time_zone=%s", (self.config["time_zone"],))

    def _get_conn(self) -> Connection:
        if not hasattr(self._local, "conn") or self._local.conn is None:
            self._local.conn = self._connect()
        else:
            try:
                self._local.conn.ping(reconnect=True)
            except Exception:
                try:
                    self._local.conn.close()
                except Exception:
                    pass
                self._local.conn = self._connect()
            self._apply_session_settings(self._local.conn)
        return self._local.conn

    def _ensure_database(self):
        conn = self._connect(with_database=False)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS {_quote_identifier(self.database)} "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            conn.commit()
        finally:
            conn.close()

    def _execute(self, sql: str, params: Optional[List[Any] | tuple[Any, ...]] = None) -> int:
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return int(cur.lastrowid or 0)
        except pymysql.err.OperationalError:
            if hasattr(self._local, "conn") and self._local.conn is not None:
                try:
                    self._local.conn.close()
                except Exception:
                    pass
                self._local.conn = None
            conn = self._get_conn()
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return int(cur.lastrowid or 0)

    def _fetchone(self, sql: str, params: Optional[List[Any] | tuple[Any, ...]] = None) -> Optional[Dict]:
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchone()
        except pymysql.err.OperationalError:
            if hasattr(self._local, "conn") and self._local.conn is not None:
                try:
                    self._local.conn.close()
                except Exception:
                    pass
                self._local.conn = None
            conn = self._get_conn()
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchone()

    def _fetchall(self, sql: str, params: Optional[List[Any] | tuple[Any, ...]] = None) -> List[Dict]:
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return list(cur.fetchall())
        except pymysql.err.OperationalError:
            if hasattr(self._local, "conn") and self._local.conn is not None:
                try:
                    self._local.conn.close()
                except Exception:
                    pass
                self._local.conn = None
            conn = self._get_conn()
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return list(cur.fetchall())

    def _index_exists(self, index_name: str, table_name: str) -> bool:
        row = self._fetchone(
            """SELECT COUNT(*) AS cnt
               FROM information_schema.statistics
               WHERE table_schema=%s AND table_name=%s AND index_name=%s""",
            (self.database, table_name, index_name),
        )
        return bool(row and row["cnt"])

    def _column_exists(self, table_name: str, column_name: str) -> bool:
        row = self._fetchone(
            """SELECT COUNT(*) AS cnt
               FROM information_schema.columns
               WHERE table_schema=%s AND table_name=%s AND column_name=%s""",
            (self.database, table_name, column_name),
        )
        return bool(row and row["cnt"])

    def _column_data_type(self, table_name: str, column_name: str) -> Optional[str]:
        row = self._fetchone(
            """SELECT DATA_TYPE AS data_type
               FROM information_schema.columns
               WHERE table_schema=%s AND table_name=%s AND column_name=%s""",
            (self.database, table_name, column_name),
        )
        return str(row["data_type"]).lower() if row else None

    def _ensure_column(self, table_name: str, column_name: str, definition: str):
        if not self._column_exists(table_name, column_name):
            self._execute(f"ALTER TABLE {table_name} ADD COLUMN {definition}")

    def _drop_table_foreign_keys(self, table_names: List[str]):
        if not table_names:
            return

        placeholders = ", ".join(["%s"] * len(table_names))
        rows = self._fetchall(
            f"""SELECT table_name, constraint_name
                FROM information_schema.table_constraints
                WHERE constraint_schema=%s
                  AND table_name IN ({placeholders})
                  AND constraint_type='FOREIGN KEY'""",
            (self.database, *table_names),
        )
        for row in rows:
            table_name = _quote_identifier(str(row["table_name"]))
            constraint_name = _quote_identifier(str(row["constraint_name"]))
            self._execute(f"ALTER TABLE {table_name} DROP FOREIGN KEY {constraint_name}")

    def _migrate_cycle_time_columns(self):
        start_type = self._column_data_type("cycles", "start_time")
        if start_type in {"datetime", "timestamp"}:
            return

        self._ensure_column("cycles", "start_offset_sec", "start_offset_sec DOUBLE")
        self._ensure_column("cycles", "end_offset_sec", "end_offset_sec DOUBLE")

        if self._column_exists("cycles", "start_time_dt"):
            self._execute("ALTER TABLE cycles DROP COLUMN start_time_dt")
        if self._column_exists("cycles", "end_time_dt"):
            self._execute("ALTER TABLE cycles DROP COLUMN end_time_dt")

        self._execute("ALTER TABLE cycles ADD COLUMN start_time_dt DATETIME(6) NULL")
        self._execute("ALTER TABLE cycles ADD COLUMN end_time_dt DATETIME(6) NULL")
        self._execute(
            """UPDATE cycles
               SET start_offset_sec = COALESCE(start_offset_sec, start_time),
                   end_offset_sec = COALESCE(end_offset_sec, end_time),
                   start_time_dt = COALESCE(created_at, CURRENT_TIMESTAMP(6)),
                   end_time_dt = CASE
                       WHEN end_time IS NULL THEN NULL
                       ELSE COALESCE(updated_at, created_at, CURRENT_TIMESTAMP(6))
                   END"""
        )
        self._execute("ALTER TABLE cycles DROP COLUMN start_time")
        self._execute("ALTER TABLE cycles DROP COLUMN end_time")
        self._execute(
            "ALTER TABLE cycles CHANGE COLUMN start_time_dt start_time DATETIME(6) NOT NULL"
        )
        self._execute(
            "ALTER TABLE cycles CHANGE COLUMN end_time_dt end_time DATETIME(6) NULL"
        )

    def init(self):
        self._ensure_database()
        conn = self._get_conn()
        with conn.cursor() as cur:
            for statement in SCHEMA_STATEMENTS:
                try:
                    if statement.startswith("CREATE INDEX"):
                        match = re.search(r"CREATE INDEX\s+(\S+)\s+ON\s+(\S+)", statement)
                        if match and self._index_exists(match.group(1), match.group(2)):
                            continue
                    cur.execute(statement)
                except pymysql.err.OperationalError as exc:
                    if exc.args and exc.args[0] == 1061:
                        continue
                    raise

        self._ensure_column(
            "streams",
            "scenario_id",
            "scenario_id VARCHAR(64) NOT NULL DEFAULT 'flavor_sop'",
        )
        self._ensure_column(
            "streams",
            "process_name",
            "process_name VARCHAR(255) NOT NULL DEFAULT ''",
        )
        self._ensure_column(
            "streams",
            "algorithm_model",
            "algorithm_model VARCHAR(255) NOT NULL DEFAULT ''",
        )
        self._ensure_column(
            "streams",
            "location",
            "location VARCHAR(255) NOT NULL DEFAULT ''",
        )
        self._drop_table_foreign_keys(["cycles", "cycle_steps"])
        self._migrate_cycle_time_columns()
        self._ensure_column("cycles", "start_offset_sec", "start_offset_sec DOUBLE")
        self._ensure_column("cycles", "end_offset_sec", "end_offset_sec DOUBLE")
        self._ensure_column("cycles", "video_path", "video_path TEXT")
        self._ensure_column(
            "cycles",
            "video_status",
            "video_status VARCHAR(32) NOT NULL DEFAULT 'none'",
        )
        self._ensure_column("cycles", "video_size_bytes", "video_size_bytes BIGINT")
        self._ensure_column("cycles", "video_duration_sec", "video_duration_sec DOUBLE")
        self._ensure_column("cycles", "video_saved_at", "video_saved_at DATETIME(6)")
        self._ensure_column("cycles", "video_error", "video_error TEXT")
        self._ensure_column("cycles", "feedback_verdict", "feedback_verdict VARCHAR(32)")
        self._ensure_column("cycles", "feedback_note", "feedback_note TEXT")
        self._ensure_column("cycles", "feedback_submitted_at", "feedback_submitted_at DATETIME(6)")
        self._ensure_column("cycle_steps", "feedback_content", "feedback_content TEXT")
        self._ensure_column(
            "cycle_steps",
            "feedback_submitted_at",
            "feedback_submitted_at DATETIME(6)",
        )
        self._ensure_column("cycle_state_events", "stream_id", "stream_id VARCHAR(64) NOT NULL")
        self._ensure_column("cycle_state_events", "cycle_id", "cycle_id VARCHAR(64)")
        self._ensure_column(
            "cycle_state_events",
            "event_type",
            "event_type VARCHAR(64) NOT NULL DEFAULT 'state_event'",
        )
        self._ensure_column(
            "cycle_state_events",
            "event_offset_sec",
            "event_offset_sec DOUBLE",
        )
        self._ensure_column("cycle_state_events", "message", "message TEXT NOT NULL")
        self._ensure_column(
            "cycle_state_events",
            "created_at",
            "created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)",
        )
        conn.commit()

    # ---- streams ----

    def upsert_stream(
        self,
        stream_id: str,
        name: str,
        url: str,
        scenario_id: str = DEFAULT_STREAM_SCENARIO_ID,
        process_name: str = "",
        algorithm_model: str = "",
        location: str = "",
        enabled: bool = True,
        fps: Optional[float] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ):
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO streams (
                       id, name, url, scenario_id, process_name, algorithm_model, location, enabled, status,
                       fps, width, height, updated_at
                   )
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'stopped', %s, %s, %s, CURRENT_TIMESTAMP(6))
                   ON DUPLICATE KEY UPDATE
                       name=VALUES(name),
                       url=VALUES(url),
                       scenario_id=VALUES(scenario_id),
                       process_name=VALUES(process_name),
                       algorithm_model=VALUES(algorithm_model),
                       location=VALUES(location),
                       enabled=VALUES(enabled),
                       fps=COALESCE(VALUES(fps), fps),
                       width=COALESCE(VALUES(width), width),
                       height=COALESCE(VALUES(height), height),
                       updated_at=CURRENT_TIMESTAMP(6)""",
                (
                    stream_id,
                    name,
                    url,
                    scenario_id or DEFAULT_STREAM_SCENARIO_ID,
                    process_name,
                    algorithm_model,
                    location,
                    int(enabled),
                    fps,
                    width,
                    height,
                ),
            )
        conn.commit()

    def create_stream_if_not_exists(
        self,
        stream_id: str,
        name: str,
        url: str,
        scenario_id: str = DEFAULT_STREAM_SCENARIO_ID,
        enabled: bool = True,
        fps: Optional[float] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ):
        """仅在数据库中不存在该 stream 时创建一条空记录（业务字段保持默认空字符串）。

        启动 yaml 加载时调用，绝不覆盖页面已维护的业务字段。
        """
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT IGNORE INTO streams (
                       id, name, url, scenario_id, process_name, algorithm_model, location, enabled, status,
                       fps, width, height, updated_at
                   )
                   VALUES (%s, %s, %s, %s, '', '', '', %s, 'stopped', %s, %s, %s, CURRENT_TIMESTAMP(6))""",
                (
                    stream_id,
                    name,
                    url,
                    scenario_id or DEFAULT_STREAM_SCENARIO_ID,
                    int(enabled),
                    fps,
                    width,
                    height,
                ),
            )
        conn.commit()

    def migrate_stream_id(self, old_stream_id: str, new_stream_id: str):
        if old_stream_id == new_stream_id:
            return

        conn = self._get_conn()
        old_row = self._fetchone("SELECT * FROM streams WHERE id=%s", (old_stream_id,))
        if old_row is None:
            return

        new_row = self._fetchone("SELECT * FROM streams WHERE id=%s", (new_stream_id,))

        try:
            conn.begin()
            with conn.cursor() as cur:
                if new_row is None:
                    cur.execute(
                        """INSERT INTO streams (
                               id, name, url, scenario_id, process_name, algorithm_model, location, enabled, status,
                               fps, width, height, last_frame_at, last_error, created_at, updated_at
                           )
                           SELECT %s, name, url, scenario_id, process_name, algorithm_model, location, enabled, status,
                               fps, width, height, last_frame_at, last_error, created_at, CURRENT_TIMESTAMP(6)
                           FROM streams WHERE id=%s""",
                        (new_stream_id, old_stream_id),
                    )
                cur.execute(
                    "UPDATE cycles SET stream_id=%s WHERE stream_id=%s",
                    (new_stream_id, old_stream_id),
                )
                cur.execute("DELETE FROM streams WHERE id=%s", (old_stream_id,))
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def update_stream_status(
        self,
        stream_id: str,
        status: str,
        fps: Optional[float] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
        last_error: Optional[str] = None,
    ):
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE streams SET status=%s, fps=COALESCE(%s, fps),
                   width=COALESCE(%s, width), height=COALESCE(%s, height),
                   last_frame_at=CURRENT_TIMESTAMP(6),
                   last_error=%s, updated_at=CURRENT_TIMESTAMP(6)
                   WHERE id=%s""",
                (status, fps, width, height, last_error, stream_id),
            )
        conn.commit()

    def update_stream(
        self,
        stream_id: str,
        name: str,
        url: str,
        scenario_id: str,
        process_name: str,
        algorithm_model: str,
        location: str = "",
        fps: Optional[float] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ):
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE streams SET
                   name=%s,
                   url=%s,
                   scenario_id=%s,
                   process_name=%s,
                   algorithm_model=%s,
                   location=%s,
                   fps=%s,
                   width=%s,
                   height=%s,
                   updated_at=CURRENT_TIMESTAMP(6)
                   WHERE id=%s""",
                (
                    name,
                    url,
                    scenario_id or DEFAULT_STREAM_SCENARIO_ID,
                    process_name,
                    algorithm_model,
                    location,
                    fps,
                    width,
                    height,
                    stream_id,
                ),
            )
        conn.commit()

    def get_stream(self, stream_id: str) -> Optional[Dict]:
        return self._fetchone("SELECT * FROM streams WHERE id=%s", (stream_id,))

    def get_stream_by_source(self, name: str, url: str) -> Optional[Dict]:
        return self._fetchone(
            "SELECT * FROM streams WHERE name=%s AND url=%s ORDER BY created_at LIMIT 1",
            (name, url),
        )

    def get_stream_by_url(self, url: str) -> Optional[Dict]:
        """按 url 精确匹配摄像头记录。用于以 url 作为摄像头唯一性判定的场景。"""
        normalized = str(url or "").strip()
        if not normalized:
            return None
        return self._fetchone(
            "SELECT * FROM streams WHERE url=%s ORDER BY created_at LIMIT 1",
            (normalized,),
        )

    def get_streams(self) -> List[Dict]:
        return self._fetchall("SELECT * FROM streams ORDER BY id")

    def get_enabled_streams(self) -> List[Dict]:
        return self._fetchall("SELECT * FROM streams WHERE enabled=1 ORDER BY id")

    def delete_stream(self, stream_id: str):
        """删除 stream 记录及关联数据"""
        # 删除关联的步骤明细
        self._execute(
            "DELETE FROM cycle_steps WHERE cycle_id IN (SELECT id FROM cycles WHERE stream_id=%s)",
            (stream_id,),
        )
        # 删除关联的状态事件
        self._execute("DELETE FROM cycle_state_events WHERE stream_id=%s", (stream_id,))
        # 删除关联的周期记录
        self._execute("DELETE FROM cycles WHERE stream_id=%s", (stream_id,))
        # 删除 stream 记录
        self._execute("DELETE FROM streams WHERE id=%s", (stream_id,))

    # ---- cycles ----

    def create_cycle(
        self,
        cycle_id: str,
        stream_id: str,
        required_wash_count: int,
        start_time: Optional[datetime] = None,
        start_offset_sec: Optional[float] = None,
        wash_count: int = 0,
        status: str = "in_progress",
        end_time: Optional[datetime] = None,
        end_offset_sec: Optional[float] = None,
        issues: Optional[List[str]] = None,
    ) -> str:
        if start_time is None:
            start_time = database_now()
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO cycles (id, stream_id, status, start_time, end_time,
                   start_offset_sec, end_offset_sec, wash_count, required_wash_count, issues)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    cycle_id,
                    stream_id,
                    status,
                    start_time,
                    end_time,
                    start_offset_sec,
                    end_offset_sec,
                    wash_count,
                    required_wash_count,
                    json.dumps(issues or []),
                ),
            )
        conn.commit()
        return cycle_id

    def complete_cycle(
        self,
        cycle_id: str,
        status: str,
        end_time: Optional[datetime],
        wash_count: int,
        issues: List[str],
        end_offset_sec: Optional[float] = None,
    ):
        if end_time is None:
            end_time = database_now()
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE cycles SET status=%s, end_time=%s, wash_count=%s,
                   issues=%s, end_offset_sec=COALESCE(%s, end_offset_sec), updated_at=CURRENT_TIMESTAMP(6)
                   WHERE id=%s""",
                (status, end_time, wash_count, json.dumps(issues), end_offset_sec, cycle_id),
            )
        conn.commit()

    def update_cycle_video(
        self,
        cycle_id: str,
        video_status: str,
        video_path: Optional[str] = None,
        video_size_bytes: Optional[int] = None,
        video_duration_sec: Optional[float] = None,
        video_error: Optional[str] = None,
    ):
        saved_at = database_now() if video_status == "ready" else None
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE cycles SET
                   video_status=%s,
                   video_path=%s,
                   video_size_bytes=%s,
                   video_duration_sec=%s,
                   video_saved_at=%s,
                   video_error=%s,
                   updated_at=CURRENT_TIMESTAMP(6)
                   WHERE id=%s""",
                (
                    video_status,
                    video_path,
                    video_size_bytes,
                    _round_video_duration(video_duration_sec),
                    saved_at,
                    video_error,
                    cycle_id,
                ),
            )
        conn.commit()

    def update_cycle_feedback(
        self,
        cycle_id: str,
        feedback_verdict: str,
        feedback_note: Optional[str] = None,
    ):
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE cycles SET
                   feedback_verdict=%s,
                   feedback_note=%s,
                   feedback_submitted_at=CURRENT_TIMESTAMP(6),
                   updated_at=CURRENT_TIMESTAMP(6)
                   WHERE id=%s""",
                (
                    feedback_verdict,
                    feedback_note,
                    cycle_id,
                ),
            )
        conn.commit()

    def get_cycle(self, cycle_id: str) -> Optional[Dict]:
        row = self._fetchone("SELECT * FROM cycles WHERE id=%s", (cycle_id,))
        if row is None:
            return None
        row["issues"] = json.loads(row["issues"]) if row["issues"] else []
        return row

    def get_cycles(
        self,
        stream_id: Optional[str] = None,
        status: Optional[str] = None,
        has_feedback: Optional[bool] = None,
        feedback_verdict: Optional[str] = None,
        created_date: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dict]:
        conditions = []
        params: List[Any] = []

        if stream_id:
            conditions.append("stream_id=%s")
            params.append(stream_id)
        if status:
            conditions.append("status=%s")
            params.append(status)
        if has_feedback is not None:
            feedback_condition = (
                "feedback_verdict IS NOT NULL OR EXISTS ("
                "SELECT 1 FROM cycle_steps cs "
                "WHERE cs.cycle_id=cycles.id "
                "AND cs.feedback_content IS NOT NULL "
                "AND cs.feedback_content <> ''"
                ")"
            )
            conditions.append(f"({feedback_condition})" if has_feedback else f"NOT ({feedback_condition})")
        if feedback_verdict:
            conditions.append("feedback_verdict=%s")
            params.append(feedback_verdict)
        if created_date:
            conditions.append("DATE(created_at)=%s")
            params.append(created_date)

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        params.extend([limit, offset])

        rows = self._fetchall(
            f"SELECT * FROM cycles {where} ORDER BY created_at DESC LIMIT %s OFFSET %s",
            params,
        )
        for row in rows:
            row["issues"] = json.loads(row["issues"]) if row["issues"] else []
        return rows

    def get_cycle_count(
        self,
        stream_id: Optional[str] = None,
        status: Optional[str] = None,
        has_feedback: Optional[bool] = None,
        feedback_verdict: Optional[str] = None,
        created_date: Optional[str] = None,
    ) -> int:
        conditions = []
        params: List[Any] = []

        if stream_id:
            conditions.append("stream_id=%s")
            params.append(stream_id)
        if status:
            conditions.append("status=%s")
            params.append(status)
        if has_feedback is not None:
            feedback_condition = (
                "feedback_verdict IS NOT NULL OR EXISTS ("
                "SELECT 1 FROM cycle_steps cs "
                "WHERE cs.cycle_id=cycles.id "
                "AND cs.feedback_content IS NOT NULL "
                "AND cs.feedback_content <> ''"
                ")"
            )
            conditions.append(f"({feedback_condition})" if has_feedback else f"NOT ({feedback_condition})")
        if feedback_verdict:
            conditions.append("feedback_verdict=%s")
            params.append(feedback_verdict)
        if created_date:
            conditions.append("DATE(created_at)=%s")
            params.append(created_date)

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        row = self._fetchone(f"SELECT COUNT(*) as cnt FROM cycles {where}", params)
        return int(row["cnt"]) if row else 0

    def get_cycle_feedback_flags(self, cycle_ids: List[str]) -> Dict[str, bool]:
        if not cycle_ids:
            return {}

        placeholders = ", ".join(["%s"] * len(cycle_ids))
        rows = self._fetchall(
            f"""SELECT c.id,
                       CASE
                           WHEN c.feedback_verdict IS NOT NULL THEN 1
                           WHEN COUNT(cs.id) > 0 THEN 1
                           ELSE 0
                       END AS has_feedback
                FROM cycles c
                LEFT JOIN cycle_steps cs
                  ON cs.cycle_id = c.id
                 AND cs.feedback_content IS NOT NULL
                 AND cs.feedback_content <> ''
                WHERE c.id IN ({placeholders})
                GROUP BY c.id, c.feedback_verdict""",
            tuple(cycle_ids),
        )
        return {str(row["id"]): bool(row["has_feedback"]) for row in rows}

    # ---- cycle_steps ----

    def add_step(
        self,
        cycle_id: str,
        step_code: str,
        step_name: str,
        wash_index: Optional[int],
        timestamp: float,
        anomaly: Optional[str] = None,
    ) -> int:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO cycle_steps (cycle_id, step_code, step_name, wash_index, timestamp, anomaly)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (cycle_id, step_code, step_name, wash_index, timestamp, anomaly),
            )
            step_id = int(cur.lastrowid)
        conn.commit()
        return step_id

    def update_step_anomaly(self, step_id: int, anomaly: Optional[str]):
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE cycle_steps SET anomaly=%s WHERE id=%s",
                (anomaly, step_id),
            )
        conn.commit()

    def get_step(self, cycle_id: str, step_id: int) -> Optional[Dict]:
        return self._fetchone(
            "SELECT * FROM cycle_steps WHERE cycle_id=%s AND id=%s",
            (cycle_id, step_id),
        )

    def update_step_feedback(
        self,
        cycle_id: str,
        step_id: int,
        feedback_content: Optional[str],
    ) -> Optional[Dict]:
        if self.get_step(cycle_id, step_id) is None:
            return None

        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """UPDATE cycle_steps SET
                   feedback_content=%s,
                   feedback_submitted_at=%s
                   WHERE cycle_id=%s AND id=%s""",
                (
                    feedback_content,
                    database_now() if feedback_content else None,
                    cycle_id,
                    step_id,
                ),
            )
        conn.commit()
        return self.get_step(cycle_id, step_id)

    def get_steps(self, cycle_id: str) -> List[Dict]:
        return self._fetchall(
            "SELECT * FROM cycle_steps WHERE cycle_id=%s ORDER BY timestamp",
            (cycle_id,),
        )

    # ---- cycle_state_events ----

    def add_cycle_state_event(
        self,
        stream_id: str,
        cycle_id: Optional[str],
        event_type: str,
        message: str,
        event_offset_sec: Optional[float] = None,
    ) -> int:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO cycle_state_events (
                       stream_id, cycle_id, event_type, event_offset_sec, message
                   )
                   VALUES (%s, %s, %s, %s, %s)""",
                (stream_id, cycle_id, event_type, event_offset_sec, message),
            )
            event_id = int(cur.lastrowid)
        conn.commit()
        return event_id

    def get_cycle_state_events(self, cycle_id: str) -> List[Dict]:
        return self._fetchall(
            """SELECT *
               FROM cycle_state_events
               WHERE cycle_id=%s
               ORDER BY id""",
            (cycle_id,),
        )

    # ---- stats ----

    def get_stats(self) -> Dict:
        today = database_now().strftime("%Y-%m-%d")

        total_cycles = self._fetchone("SELECT COUNT(*) as cnt FROM cycles")["cnt"]
        pass_cycles = self._fetchone(
            "SELECT COUNT(*) as cnt FROM cycles WHERE status='pass'"
        )["cnt"]
        fail_cycles = self._fetchone(
            "SELECT COUNT(*) as cnt FROM cycles WHERE status='fail'"
        )["cnt"]
        in_progress = self._fetchone(
            "SELECT COUNT(*) as cnt FROM cycles WHERE status='in_progress'"
        )["cnt"]

        today_cycles = self._fetchone(
            "SELECT COUNT(*) as cnt FROM cycles WHERE DATE(created_at)=%s",
            (today,),
        )["cnt"]
        today_pass = self._fetchone(
            "SELECT COUNT(*) as cnt FROM cycles WHERE DATE(created_at)=%s AND status='pass'",
            (today,),
        )["cnt"]
        today_fail = self._fetchone(
            "SELECT COUNT(*) as cnt FROM cycles WHERE DATE(created_at)=%s AND status='fail'",
            (today,),
        )["cnt"]

        online_streams = self._fetchone(
            "SELECT COUNT(*) as cnt FROM streams WHERE status='running'"
        )["cnt"]
        total_streams = self._fetchone("SELECT COUNT(*) as cnt FROM streams")["cnt"]
        completed_cycles = pass_cycles + fail_cycles

        return {
            "total_cycles": total_cycles,
            "pass_cycles": pass_cycles,
            "fail_cycles": fail_cycles,
            "in_progress_cycles": in_progress,
            "pass_rate": round(pass_cycles / completed_cycles * 100, 1) if completed_cycles > 0 else 0,
            "today_cycles": today_cycles,
            "today_pass": today_pass,
            "today_fail": today_fail,
            "online_streams": online_streams,
            "total_streams": total_streams,
        }

    def batch_delete_cycles(self, cycle_ids: List[str]) -> int:
        """批量删除 cycles 及其关联的 steps 和 state_events"""
        if not cycle_ids:
            return 0

        conn = self._get_conn()
        try:
            conn.begin()
            with conn.cursor() as cur:
                # 删除关联的 steps
                placeholders = ",".join(["%s"] * len(cycle_ids))
                cur.execute(f"DELETE FROM cycle_steps WHERE cycle_id IN ({placeholders})", tuple(cycle_ids))
                # 删除关联的 state_events
                cur.execute(f"DELETE FROM cycle_state_events WHERE cycle_id IN ({placeholders})", tuple(cycle_ids))
                # 删除 cycles
                cur.execute(f"DELETE FROM cycles WHERE id IN ({placeholders})", tuple(cycle_ids))
                deleted = cur.rowcount
            conn.commit()
            return deleted
        except Exception:
            conn.rollback()
            raise

    def clear_state_events(self, stream_id: Optional[str] = None) -> int:
        """清空 state_events 日志"""
        conn = self._get_conn()
        with conn.cursor() as cur:
            if stream_id:
                cur.execute("DELETE FROM cycle_state_events WHERE stream_id=%s", (stream_id,))
            else:
                cur.execute("DELETE FROM cycle_state_events")
            deleted = cur.rowcount
        conn.commit()
        return deleted

    def clear_cycle_steps(self, stream_id: str) -> int:
        """清空当前流的步骤明细"""
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """DELETE FROM cycle_steps
                   WHERE cycle_id IN (SELECT id FROM cycles WHERE stream_id=%s)""",
                (stream_id,),
            )
            deleted = cur.rowcount
        conn.commit()
        return deleted

    def clear_cycle_steps_by_cycle_id(self, cycle_id: str) -> int:
        """根据cycle_id清空步骤明细"""
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("DELETE FROM cycle_steps WHERE cycle_id=%s", (cycle_id,))
            deleted = cur.rowcount
        conn.commit()
        return deleted

    def close(self):
        if hasattr(self._local, "conn") and self._local.conn is not None:
            self._local.conn.close()
            self._local.conn = None
