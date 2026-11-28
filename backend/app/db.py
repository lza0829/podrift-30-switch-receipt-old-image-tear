from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def connect(uri: bool | None = None) -> sqlite3.Connection:
    # file: 前缀走 SQLite URI（内存共享库等），普通路径维持默认打开方式
    use_uri = str(DB_PATH).startswith("file:") if uri is None else uri
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=10, uri=use_uri)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS images (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          tag TEXT NOT NULL,
          pull_state TEXT NOT NULL,
          layers_done INTEGER NOT NULL DEFAULT 0,
          layers_total INTEGER NOT NULL DEFAULT 4,
          ready_at TEXT
        );
        CREATE TABLE IF NOT EXISTS pods (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          image_id INTEGER,
          run_state TEXT NOT NULL,
          sidecar TEXT,
          cpu_quota REAL NOT NULL DEFAULT 1.0,
          mem_quota_mb INTEGER NOT NULL DEFAULT 512,
          FOREIGN KEY(image_id) REFERENCES images(id)
        );
        CREATE TABLE IF NOT EXISTS start_orders (
          id INTEGER PRIMARY KEY,
          pod_id INTEGER NOT NULL,
          action TEXT NOT NULL,
          target_image_id INTEGER,
          status TEXT NOT NULL,
          note TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(pod_id) REFERENCES pods(id)
        );
        CREATE TABLE IF NOT EXISTS probes (
          id INTEGER PRIMARY KEY,
          pod_id INTEGER NOT NULL UNIQUE,
          color TEXT NOT NULL,
          fail_streak INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT,
          FOREIGN KEY(pod_id) REFERENCES pods(id)
        );
        CREATE TABLE IF NOT EXISTS quotas (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          cpu_used REAL NOT NULL,
          cpu_limit REAL NOT NULL,
          mem_used_mb INTEGER NOT NULL,
          mem_limit_mb INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS restart_policy (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          mode TEXT NOT NULL,
          backoff_sec INTEGER NOT NULL DEFAULT 5
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref TEXT,
          detail TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        -- 角色升格口径（落臂后不得再切换）：严格升新 / 保旧挂缺口
        CREATE TABLE IF NOT EXISTS switch_policy (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          mode TEXT NOT NULL,
          locked_at TEXT NOT NULL
        );
        -- 舱体镜像角色：现运行镜像唯一，其余镜像一律降旧
        CREATE TABLE IF NOT EXISTS pod_image_role (
          pod_id INTEGER NOT NULL,
          image_id INTEGER NOT NULL,
          role TEXT NOT NULL,           -- 现运行 | 降旧
          since_at TEXT NOT NULL,
          PRIMARY KEY (pod_id, image_id),
          FOREIGN KEY(pod_id) REFERENCES pods(id),
          FOREIGN KEY(image_id) REFERENCES images(id)
        );
        -- 切镜像写口日志：每次切换一笔，成败与角色升格同笔
        CREATE TABLE IF NOT EXISTS image_switch_orders (
          id INTEGER PRIMARY KEY,
          pod_id INTEGER NOT NULL,
          from_image_id INTEGER,
          target_image_id INTEGER NOT NULL,
          status TEXT NOT NULL,         -- 已完成 | 失败回滚
          promotion TEXT NOT NULL,      -- 升新 | 保旧挂缺口
          note TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(pod_id) REFERENCES pods(id)
        );
        -- 未升格缺口：保旧口径下切而未升的可核记录，禁止假装已升格
        CREATE TABLE IF NOT EXISTS promotion_gaps (
          id INTEGER PRIMARY KEY,
          pod_id INTEGER NOT NULL,
          switched_image_id INTEGER NOT NULL,
          running_image_id INTEGER NOT NULL,
          switch_order_id INTEGER NOT NULL,
          state TEXT NOT NULL,          -- 未升格 | 已补升 | 已关闭
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          FOREIGN KEY(pod_id) REFERENCES pods(id),
          FOREIGN KEY(switch_order_id) REFERENCES image_switch_orders(id)
        );
        CREATE TABLE IF NOT EXISTS schema_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        """
    )
    _migrate_v2(conn)
    _migrate_v3_purge_veil(conn)


def _migrate_v2(conn: sqlite3.Connection) -> None:
    """已有库补建切镜像升格域，并把存量舱体登记为现运行角色。"""
    row = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
    if row and row["value"] >= "2":
        return
    # 存量舱体：pods.image_id 即现运行，登记角色，保证读侧可重放
    for pod in conn.execute("SELECT id, image_id FROM pods WHERE image_id IS NOT NULL").fetchall():
        exists = conn.execute(
            "SELECT 1 FROM pod_image_role WHERE pod_id=? AND role='现运行'", (pod["id"],)
        ).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO pod_image_role(pod_id, image_id, role, since_at) VALUES (?,?,?,?)",
                (pod["id"], pod["image_id"], "现运行", now_iso_migrate()),
            )
    # 落臂：固定严格升新口径
    locked = conn.execute("SELECT 1 FROM switch_policy WHERE id=1").fetchone()
    if not locked:
        conn.execute(
            "INSERT INTO switch_policy(id, mode, locked_at) VALUES (1,?,?)",
            ("严格升新", now_iso_migrate()),
        )
    conn.execute(
        "INSERT INTO schema_meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        ("schema_version", "2"),
    )
    conn.commit()


def now_iso_migrate() -> str:
    from app.services.common import now_iso
    return now_iso()


def _migrate_v3_purge_veil(conn: sqlite3.Connection) -> None:
    """收口迁移：拆除假面机关后，清掉旧库 settings 内残留的 veil 快照键。

    严格升新臂下对读/回执只读库内真实状态；旧版本写入的
    veil_/mask_/facade_/panel_*_switch30 快照若留存，会成为旧镜像残留的旁证噪声，
    统一物理删除，并留一条审计事件说明清除动作。
    """
    row = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
    if row and row["value"] >= "3":
        return
    stale = [
        r["key"] for r in conn.execute(
            "SELECT key FROM settings WHERE key LIKE '%switch30'"
        ).fetchall()
    ]
    if stale:
        conn.executemany("DELETE FROM settings WHERE key=?", [(k,) for k in stale])
        from app.services.common import now_iso
        conn.execute(
            "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
            ("收口迁移", "schema_v3", f"清除假面残留设置键 {len(stale)} 个：{','.join(stale)}", now_iso()),
        )
    conn.execute(
        "INSERT INTO schema_meta(key, value) VALUES (?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        ("schema_version", "3"),
    )
    conn.commit()
