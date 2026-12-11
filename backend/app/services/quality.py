"""品质检测领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class QualityService(BaseModuleService):
    MODULE = "quality"
    ENTITY = "品质检测"
    OPERATION_TERM = "确认检测"
    ACTION_HOLD = None
    LIST_FIELDS = ["检测日期", "样本编号", "样袋编号", "检测项目", "检测结果", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["检测日期", "样本编号", "检测项目"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认检测": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def sample_context(self, bag: str) -> dict:
        """品质检测按样袋编号回接同一份施药记录与实收情况。"""
        from app.services.sampling import DomainError, sampling_service
        try:
            view = sampling_service.bag_view(bag)
        except DomainError as error:
            return {"ok": False, "error": str(error)}
        return {
            "ok": True,
            "sample_bag": view["样袋编号"],
            "pesticide": view["施药记录"],
            "received": bool(view["实收"]),
            "receipt_count": view["入账次数"],
            "effective_todos": [
                {
                    "检测项目": todo.get("检测项目"),
                    "状态": todo.get("状态"),
                    "决定": todo.get("决定"),
                }
                for todo in view["有效待办"]
            ],
        }
