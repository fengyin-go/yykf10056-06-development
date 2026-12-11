"""HTTP 契约测试：不依赖 httpx，直接用 FastAPI 路由函数的载荷模型。

重点覆盖前端实际调用的固定路径，以及它们没有被 /api/{module} 动态路由抢走。
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

DATABASE = Path(tempfile.mkstemp(prefix="workbench-api-", suffix=".sqlite3")[1])
os.environ["WORKBENCH_DB"] = str(DATABASE)

from app.main import app  # noqa: E402
from app.routers.sampling import (  # noqa: E402
    HandoverImport,
    TodoActionPayload,
    handover_import,
    list_todos,
    start_todo,
)
from app.seed import SEED_ROWS  # noqa: E402
from app.store import store  # noqa: E402


def reset_store() -> None:
    with closing(store.connect()) as db, db:
        for name, rows in SEED_ROWS.items():
            db.execute(
                "INSERT INTO modules (name, records) VALUES (?,?) "
                "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                (name, json.dumps(rows, ensure_ascii=False)),
            )


class RouteOrderTest(unittest.TestCase):
    @staticmethod
    def _paths(routes):
        """新版本 FastAPI 会把 include_router 的结果嵌套保存，这里递归展开。"""
        for route in routes:
            path = getattr(route, "path", None)
            if path:
                yield path
            nested = getattr(route, "routes", None) or getattr(
                getattr(route, "original_router", None), "routes", None)
            if nested:
                yield from RouteOrderTest._paths(nested)

    def test_sampling_routes_registered_before_dynamic_module(self):
        paths = list(self._paths(app.routes))
        self.assertIn("/api/sampling/bags/{bag}", paths)
        self.assertIn("/api/quality/sampling/bags/{bag}", paths)
        sampling_index = paths.index("/api/sampling/bags/{bag}")
        dynamic_index = paths.index("/api/{module}")
        self.assertLess(sampling_index, dynamic_index)

    def test_internal_ledgers_not_listed_as_modules(self):
        names = store.module_names()
        self.assertTrue(all(not name.startswith("_") for name in names))
        self.assertIn("pesticide", names)
        self.assertIn("quality", names)


class ImportApiTest(unittest.TestCase):
    def setUp(self):
        reset_store()

    def test_import_returns_bag_summary(self):
        csv_text = (
            "文件编号,版本,原文件编号,核对模式,续办人,施药记录,药剂批号,施药田块,"
            "样袋编号,样别,标签状态,检测项目\n"
            "SH-PEST-0001,V2,SH-PEST-0001,独立续办,另一岗,1,BATCH-2026-002,"
            "FIEL-0001,BAG-2026-0001,甲样,已贴标,R、S\n"
            "SH-PEST-0001,V2,SH-PEST-0001,独立续办,另一岗,1,BATCH-2026-002,"
            "FIEL-0001,BAG-2026-0002,乙样,缺标签,S\n"
        )
        result = handover_import(HandoverImport(content=csv_text, actor="另一岗"))
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["bags"]), 2)
        self.assertFalse(result["bags"][0]["本次入账"])
        self.assertEqual(result["bags"][0]["凭证编号"], "RC-2026-0001")

    def test_bad_csv_returns_action_failure(self):
        result = handover_import(HandoverImport(content="文件编号,样袋编号\nX,1\n"))
        self.assertFalse(result["ok"])
        self.assertIn("缺少列", result["message"])

    def test_start_conflict_returns_action_failure(self):
        csv_text = (
            "文件编号,版本,原文件编号,核对模式,施药记录,药剂批号,施药田块,"
            "样袋编号,样别,标签状态,检测项目\n"
            "SH-PEST-0001,V2,SH-PEST-0001,合并核对,1,BATCH-2026-002,"
            "FIEL-0001,BAG-2026-0001,甲样,已贴标,R、S\n"
        )
        handover_import(HandoverImport(content=csv_text))
        todos = list_todos(bag="BAG-2026-0001", status=None, effective_only=False)
        row = next(item for item in todos["items"] if item["检测项目"] == "R")
        result = start_todo(row["id"], TodoActionPayload(values={"经办人": "检测员"}))
        self.assertFalse(result["ok"])
        self.assertTrue(result.get("blocked"))


if __name__ == "__main__":
    unittest.main()
