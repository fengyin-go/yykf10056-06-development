"""植保记录领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class PesticideService(BaseModuleService):
    MODULE = "pesticide"
    ENTITY = "植保记录"
    OPERATION_TERM = "确认植保"
    ACTION_HOLD = None
    LIST_FIELDS = ["施药日期", "药剂名称", "用量毫升", "防治对象", "药剂批号", "施药田块", "样袋编号", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["施药日期", "药剂名称", "用量毫升"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认植保": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def suggest_residue_check(self, pesticide_id: int) -> dict:
        """农药喷洒 → 质检生成：喷药后建议生成药残检测项。

        现场移交实物需要一份可打印、可回传的抽样交割文件；建议结果里同时给出
        样袋编号、原施药田块和交割文件的导出/导入入口，品质检测再按样袋编号回接
        同一份施药记录。
        """
        from app.store import store
        pest = store.find(self.MODULE, pesticide_id)
        if not pest:
            return {"ok": False, "error": f"植保记录 {pesticide_id} 不存在"}
        qualities = store.rows("quality")
        sample_bag = str(pest.get("样袋编号") or "").strip()
        existing = [
            q for q in qualities
            if sample_bag and sample_bag.casefold() in (
                str(q.get("样袋编号") or q.get("样本编号") or "").casefold())
        ]
        return {
            "ok": True,
            "spray_date": pest.get("施药日期"),
            "pesticide_name": pest.get("药剂名称"),
            "pesticide_batch": pest.get("药剂批号"),
            "target": pest.get("防治对象"),
            "sample_bag": sample_bag,
            "field": pest.get("施药田块") or pest.get("田块编号"),
            "pesticide_reg": pest.get("登记编号"),
            "check_items": ["农药残留安全检测", "施药量合规检测"],
            "existing_quality_count": len(existing),
            "sampling_handover": {
                "required": True,
                "export_url": f"/api/sampling/handover/export?pesticide_id={pesticide_id}",
                "import_url": "/api/sampling/handover/import",
                "message": "现场移交实物须附抽样交割文件；未导入交割文件时品质检测无法核对实收样袋。",
            },
        }
