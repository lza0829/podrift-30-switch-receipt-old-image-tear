"""切镜像升格域夹具。

使用 /tmp 下的 WAL 文件库（原生文件系统，无 drvfs 卡顿），具备与生产一致的
库级锁 + busy_timeout 并发语义；用例间 DROP 重建，毫秒级重置。
必须在任何 app.* 模块导入前设置 PODRIFT_DB。
"""
from __future__ import annotations
import os
import tempfile

_TMPDIR = tempfile.mkdtemp(prefix="podrift-test-")
os.environ["PODRIFT_DB"] = os.path.join(_TMPDIR, "test.db")

import pytest  # noqa: E402
import app.db as _db_mod  # noqa: E402
from app.db import init_schema  # noqa: E402
from app.seed import seed_if_empty  # noqa: E402
from app.services import switch as switch_mod  # noqa: E402

_orig_connect = _db_mod.connect


def _patched_connect(uri=None):
    # 测试库：WAL + 放宽同步，兼顾并发锁语义与速度，仅夹具生效
    c = _orig_connect(uri)
    c.execute("PRAGMA journal_mode = WAL")
    c.execute("PRAGMA synchronous = NORMAL")
    c.execute("PRAGMA busy_timeout = 30000")
    return c


_db_mod.connect = _patched_connect
# 让已用 from app.db import connect 引入连接工厂的模块共享补丁
import app.seed as _seed_mod  # noqa: E402
_seed_mod.connect = _patched_connect

_TABLES = (
    "schema_meta", "promotion_gaps", "image_switch_orders", "pod_image_role",
    "switch_policy", "events", "settings", "restart_policy", "quotas",
    "probes", "start_orders", "pods", "images",
)


def _reset() -> None:
    conn = _patched_connect()
    conn.executescript("".join(f"DROP TABLE IF EXISTS {t};" for t in _TABLES))
    conn.commit()
    conn.close()
    conn = _patched_connect()
    init_schema(conn)
    conn.close()
    seed_if_empty()
    switch_mod._FAULT_AFTER_POD_UPDATE.clear()


@pytest.fixture()
def fresh_db():
    """每个用例一份干净种子库，返回 switch 服务模块。"""
    _reset()
    return switch_mod
