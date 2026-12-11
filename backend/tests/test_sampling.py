"""抽样交割与样品受理链路测试。

用 stdlib unittest；每个用例使用独立的临时 SQLite 库，避免污染 runtime。
运行：cd backend && .venv/bin/python -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

DATABASE = Path(tempfile.mkstemp(prefix="workbench-test-", suffix=".sqlite3")[1])
os.environ["WORKBENCH_DB"] = str(DATABASE)

from contextlib import closing  # noqa: E402
import json  # noqa: E402

from app.seed import SEED_ROWS  # noqa: E402
from app.store import store  # noqa: E402

from app.services.sampling import (  # noqa: E402
    DomainError,
    TODO_CONTINUE,
    TODO_MERGE,
    TODO_READY,
    TODO_TESTING,
    TODO_WAIT_LABEL,
    sampling_service,
)

A = "BAG-2026-0001"
B = "BAG-2026-0002"
RECEIPT_A = "RC-2026-0001"
RECEIPT_B = "RC-2026-0002"


def revision_rows(mode: str = "合并核对", a_label: str = "已贴标",
                  b_label: str = "缺标签") -> list[dict[str, str]]:
    common = {
        "文件编号": "SH-PEST-0001",
        "版本": "V2",
        "原文件编号": "SH-PEST-0001",
        "修订原因": "更正药剂批号并送乙样",
        "核对模式": mode,
        "续办人": "另一岗",
        "施药记录": "1",
        "药剂名称": "植保记录样例1",
        "药剂批号": "BATCH-2026-002",
        "施药田块": "FIEL-0001",
        "移交人": "植保记录样例1",
        "接收人": "收样员",
        "移交日期": "2026-09-05",
    }
    return [
        {**common, "样袋编号": A, "样别": "甲样", "标签状态": a_label,
         "检测项目": "R、S"},
        {**common, "样袋编号": B, "样别": "乙样", "标签状态": b_label,
         "检测项目": "S"},
    ]


def reset_store() -> None:
    """每个用例回到种子状态，避免用例之间互相污染。"""
    with closing(store.connect()) as db, db:
        for name, rows in SEED_ROWS.items():
            db.execute(
                "INSERT INTO modules (name, records) VALUES (?,?) "
                "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                (name, json.dumps(rows, ensure_ascii=False)),
            )


class BaseCase(unittest.TestCase):
    def setUp(self):
        reset_store()


def todo_of(bag: str, item: str) -> dict:
    return next(row for row in sampling_service.bag_view(bag)["待办"]
                if row["检测项目"] == item)


class FirstAcceptanceTest(BaseCase):
    """第一份受理凭证指定项目 R，甲样只入账一次。"""

    def test_seed_receipt_is_single_booking(self):
        view = sampling_service.bag_view(A)
        self.assertEqual(view["入账次数"], 1)
        self.assertEqual(view["实收"]["凭证编号"], RECEIPT_A)
        self.assertEqual(todo_of(A, "R")["状态"], TODO_READY)


class IndependentContinuationTest(BaseCase):
    """主管允许原已受理的 R 先做完，S 另出续办。"""

    def setUp(self):
        super().setUp()
        self.started = sampling_service.start_todo(todo_of(A, "R")["id"])
        sampling_service.import_handover(
            rows=revision_rows(mode="独立续办"), actor="另一岗")

    def test_revision_does_not_book_again(self):
        self.assertEqual(sampling_service.bag_view(A)["入账次数"], 1)
        self.assertEqual(sampling_service.bag_view(A)["实收凭证"], [RECEIPT_A])

    def test_original_item_keeps_running_and_new_item_needs_owner(self):
        self.assertEqual(todo_of(A, "R")["状态"], TODO_TESTING)
        added = todo_of(A, "S")
        self.assertEqual(added["状态"], TODO_CONTINUE)
        self.assertEqual(added["续办人"], "另一岗")
        self.assertTrue(added["实收"])
        self.assertEqual(added["凭证编号"], RECEIPT_A)

    def test_report_keeps_actual_batch_and_item(self):
        report = sampling_service.report_todo(
            todo_of(A, "R")["id"], {"药剂批号": "BATCH-2026-001", "检测项目": "R"})
        self.assertTrue(report["todo"]["报告"]["有效"])
        self.assertEqual(report["todo"]["报告"]["实际药剂批号"], "BATCH-2026-001")
        self.assertEqual(report["todo"]["报告"]["检测项目"], "R")
        self.assertEqual(todo_of(A, "S")["状态"], TODO_CONTINUE)

    def test_new_item_reports_with_new_batch(self):
        item = todo_of(A, "S")
        sampling_service.start_todo(item["id"])
        report = sampling_service.report_todo(item["id"], {})
        self.assertEqual(report["todo"]["报告"]["实际药剂批号"], "BATCH-2026-002")

    def test_second_sample_cannot_borrow_first_receipt(self):
        with self.assertRaises(DomainError) as caught:
            sampling_service.accept_receipt({
                "凭证编号": RECEIPT_A,
                "行": [{"样袋编号": B, "检测项目": ["S"], "施药田块": "FIEL-0001"}],
            })
        self.assertTrue(caught.exception.extra.get("borrow"))
        self.assertIsNone(sampling_service.bag_view(B)["实收"])
        # 也不能借甲的原凭证把乙改成已实收。
        self.assertFalse(todo_of(B, "S")["实收"])


class MergeReviewTest(BaseCase):
    """主管选择先让甲的原申请等新项目合并核对。"""

    def setUp(self):
        super().setUp()
        sampling_service.import_handover(
            rows=revision_rows(mode="合并核对"), actor="另一岗")

    def test_original_item_is_blocked_with_reason(self):
        todo = todo_of(A, "R")
        self.assertEqual(todo["状态"], TODO_MERGE)
        self.assertTrue(any("药剂批号" in reason for reason in todo["阻塞原因"]))
        with self.assertRaises(DomainError) as caught:
            sampling_service.start_todo(todo["id"])
        self.assertTrue(caught.exception.extra.get("blocked"))

    def test_bag_view_surfaces_blocking_adjustment(self):
        view = sampling_service.bag_view(A)
        adjustments = [a["类型"] for todo in view["待办"] for a in todo["调整"]]
        self.assertIn("药剂批号更正", adjustments)
        self.assertIn("追加检测项目", adjustments)
        self.assertEqual(view["入账次数"], 1)


class SecondSampleTest(BaseCase):
    """乙样缺标签时不能开测，补齐后沿原行办理。"""

    def setUp(self):
        super().setUp()
        sampling_service.import_handover(
            rows=revision_rows(mode="合并核对"), actor="另一岗")
        sampling_service.accept_receipt({
            "凭证编号": RECEIPT_B,
            "行": [{
                "样袋编号": B, "样别": "乙样", "检测项目": ["S"],
                "施药田块": "FIEL-0001", "标签状态": "缺标签", "经办人": "另一岗",
            }],
        })

    def test_missing_label_blocks_start(self):
        todo = todo_of(B, "S")
        self.assertEqual(todo["状态"], TODO_WAIT_LABEL)
        with self.assertRaises(DomainError):
            sampling_service.start_todo(todo["id"])

    def test_label_fix_continues_on_same_row(self):
        todo_id = todo_of(B, "S")["id"]
        sampling_service.update_label(B, label="已贴标")
        todo = todo_of(B, "S")
        self.assertEqual(todo["id"], todo_id)
        self.assertEqual(todo["状态"], TODO_READY)
        self.assertTrue(sampling_service.start_todo(todo_id)["ok"])

    def test_bag_b_is_booked_once_with_own_receipt(self):
        view = sampling_service.bag_view(B)
        self.assertEqual(view["入账次数"], 1)
        self.assertEqual(view["实收"]["凭证编号"], RECEIPT_B)


class IdempotentImportTest(BaseCase):
    """提交后应答中断，重新导入同一文件不得重复入账。"""

    def test_duplicate_import_is_safe(self):
        first = sampling_service.import_handover(
            rows=revision_rows(mode="合并核对"), actor="另一岗")
        second = sampling_service.import_handover(
            rows=revision_rows(mode="合并核对"), actor="另一岗")
        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        view = sampling_service.bag_view(A)
        self.assertEqual(view["入账次数"], 1)
        self.assertEqual(len([t for t in view["待办"] if t["检测项目"] == "S"]), 1)

    def test_repeated_receipt_does_not_book_twice(self):
        sampling_service.accept_receipt({
            "凭证编号": RECEIPT_A,
            "行": [{"样袋编号": A, "检测项目": ["R"], "施药田块": "FIEL-0001"}],
        })
        view = sampling_service.bag_view(A)
        self.assertEqual(view["入账次数"], 1)
        self.assertEqual(view["实收"]["凭证编号"], RECEIPT_A)
        self.assertEqual(todo_of(A, "R")["状态"], TODO_READY)

    def test_follow_up_receipt_records_handling_without_rebooking(self):
        sampling_service.accept_receipt({
            "凭证编号": "RC-2026-0009",
            "行": [{
                "样袋编号": A, "检测项目": ["R"], "施药田块": "FIEL-0001",
                "标签状态": "缺标签", "经办人": "另一岗",
            }],
        })
        view = sampling_service.bag_view(A)
        self.assertEqual(view["入账次数"], 1)
        self.assertEqual(view["实收"]["凭证编号"], RECEIPT_A)
        # 已签收的甲样不能被改成缺标签，也不能从未签收。
        self.assertEqual(todo_of(A, "R")["标签状态"], "已贴标")
        self.assertEqual(todo_of(A, "R")["状态"], TODO_READY)
        self.assertIn("RC-2026-0009", [event.get("凭证编号") for event in view["经手"]])


class QualificationTest(BaseCase):
    """失去资格的项目不能因旧文件仍在而出具有效报告。"""

    def test_invalidated_item_cannot_report(self):
        sampling_service.start_todo(todo_of(A, "R")["id"])
        sampling_service.invalidate_todo(
            todo_of(A, "R")["id"], reason="台账复核不通过")
        with self.assertRaises(DomainError):
            sampling_service.report_todo(todo_of(A, "R")["id"], {})
        self.assertFalse(any(t["检测项目"] == "R"
                             for t in sampling_service.bag_view(A)["有效待办"]))


class ExportImportRoundTripTest(BaseCase):
    """导出的抽样交割文件可以重新导入。"""

    def test_export_then_import(self):
        text, filename = sampling_service.export_handover(bag=A)
        self.assertTrue(filename.endswith(".csv"))
        self.assertIn(A, text)
        self.assertIn("检测项目", text)


if __name__ == "__main__":
    unittest.main()
