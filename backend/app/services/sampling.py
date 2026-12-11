"""抽样交割与样品受理领域服务。

一条药残检测链路横跨三份实物凭证：

* 抽样交割文件：现场移交实物时随样袋交出，按版本修订，可导入导出；
* 样品受理凭证：实验室核对实际收到的样袋、检测项目和原施药田块后才入账；
* 实验室待办：原项目能否独立开测、追加项目由谁续办、报告是否仍然有效。

三者以“样袋编号”作为唯一实物键。实收只按实物记一次：修订文件、重复导入和
后续凭证都只能追加经手记录，不能把同一只样袋再次入账，也不能把已经签收的
样袋改成从未收到。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import date, datetime
from typing import Any, Iterable

from app.store import store

DOCS = "_sampling_docs"
RECEIPTS = "_sample_receipts"
EVENTS = "_sampling_events"
TODOS = "_lab_todos"

TODO_PENDING = "待实收"
TODO_WAIT_LABEL = "待补标签"
TODO_READY = "可独立开测"
TODO_MERGE = "待合并核对"
TODO_CONTINUE = "须续办"
TODO_TESTING = "检测中"
TODO_DONE = "已完成"
TODO_INVALID = "不可开测"

MODE_INDEPENDENT = "独立续办"
MODE_MERGE = "合并核对"
MODES = (MODE_INDEPENDENT, MODE_MERGE)

DOC_COLUMNS = [
    "文件编号", "版本", "原文件编号", "修订原因", "核对模式", "续办人",
    "施药记录", "药剂名称", "药剂批号", "施药田块",
    "移交人", "接收人", "移交日期",
    "样袋编号", "样别", "标签状态", "检测项目",
    "凭证编号", "实收", "经办人",
]

REQUIRED_COLUMNS = ["文件编号", "样袋编号", "样别", "检测项目", "施药田块"]

MISSING_LABELS = {"", "未贴标", "缺标签", "标签缺失", "无标签", "未贴"}


class DomainError(Exception):
    """业务校验失败；事务整体回滚，由路由转成 ok=false 回执。"""

    def __init__(self, message: str, **extra: Any):
        super().__init__(message)
        self.extra = extra


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _pick(source: dict[str, Any], *keys: str, default: Any = "") -> Any:
    for key in keys:
        if key in source and source[key] not in (None, ""):
            return source[key]
    return default


def _split_items(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw: Iterable[Any] = value
    else:
        text = str(value)
        for separator in ("\n", "；", ";", "、", "，", ",", "|"):
            text = text.replace(separator, "/")
        raw = text.split("/")
    items: list[str] = []
    for item in raw:
        label = _text(item)
        if label and label not in items:
            items.append(label)
    return items


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _version_number(value: Any) -> int:
    text = _text(value).upper().lstrip("V")
    try:
        return int(text)
    except ValueError:
        return 0


def _truthy(value: Any) -> bool:
    return _text(value).casefold() in {"1", "true", "yes", "y", "是", "已收", "实收"}


def _label_missing(value: Any) -> bool:
    return _text(value) in MISSING_LABELS


def _fingerprint(rows: list[dict[str, str]]) -> str:
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _base_of(document: dict[str, Any]) -> str:
    return _text(document.get("原文件编号")) or _text(document.get("文件编号"))


def _latest_docs() -> list[dict[str, Any]]:
    """每条版本链只取最高版本。"""
    latest: dict[str, dict[str, Any]] = {}
    for document in store.rows(DOCS):
        base = _base_of(document)
        if not base:
            continue
        current = latest.get(base)
        if current is None or _version_number(document.get("版本")) >= _version_number(
            current.get("版本")
        ):
            latest[base] = document
    return sorted(latest.values(), key=lambda row: (row.get("导入时间", ""), row.get("id", 0)))


def _receipt_ledger() -> dict[str, dict[str, Any]]:
    """已实收台账：样袋编号 -> 首次实收凭证。同一只样袋只入账一次。"""
    ledger: dict[str, dict[str, Any]] = {}
    for receipt in store.rows(RECEIPTS):
        for line in receipt.get("行", []):
            bag = _text(line.get("样袋编号"))
            if bag and line.get("实收") and bag not in ledger:
                ledger[bag] = {
                    "样袋编号": bag,
                    "凭证编号": receipt.get("凭证编号"),
                    "文件编号": receipt.get("文件编号"),
                    "版本": receipt.get("版本"),
                    "经办人": line.get("经办人") or receipt.get("经办人"),
                    "接收时间": receipt.get("接收时间"),
                    "样别": line.get("样别"),
                    "检测项目": list(line.get("检测项目") or []),
                    "施药田块": line.get("施药田块"),
                    "标签状态": line.get("标签状态"),
                    "药剂批号": line.get("药剂批号"),
                }
    return ledger


def _add_event(records: dict[str, list[dict[str, Any]]], **payload: Any) -> dict[str, Any]:
    events = records[EVENTS]
    event = {"id": _next_id(events), "时间": _now(), **payload}
    events.append(event)
    return event


def _pesticide_for_line(line: dict[str, Any]) -> dict[str, Any] | None:
    """按施药记录 id、登记编号或样袋编号回接植保记录。"""
    reference = _text(line.get("施药记录"))
    bag = _text(line.get("样袋编号"))
    for row in store.rows("pesticide"):
        identifiers = {
            _text(row.get("id")), _text(row.get("登记编号")), _text(row.get("样袋编号")),
        }
        if reference and reference in identifiers:
            return row
        if bag and _text(row.get("样袋编号")) == bag:
            return row
    return None


def _field_of(pest: dict[str, Any] | None) -> str:
    if not pest:
        return ""
    return _text(_pick(pest, "施药田块", "田块编号"))


def _batch_of(pest: dict[str, Any] | None) -> str:
    if not pest:
        return ""
    return _text(_pick(pest, "药剂批号", "批次号"))


def _parse_csv(text: str) -> list[dict[str, str]]:
    text = (text or "").lstrip("﻿")
    if not text.strip():
        raise DomainError("抽样交割文件为空，无法识别表头")
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise DomainError("抽样交割文件缺少表头")
    headers = [_text(name) for name in reader.fieldnames]
    missing = [name for name in REQUIRED_COLUMNS if name not in headers]
    if missing:
        raise DomainError(f"抽样交割文件缺少列：{'、'.join(missing)}")
    rows: list[dict[str, str]] = []
    for raw in reader:
        row = {_text(key): _text(value) for key, value in raw.items() if key}
        if any(row.values()):
            rows.append(row)
    if not rows:
        raise DomainError("抽样交割文件没有样袋明细")
    return rows


def _normalize_rows(payload_rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    """让 JSON 行与 CSV 行走同一条解析路径。"""
    rows: list[dict[str, str]] = []
    for raw in payload_rows:
        row = {str(key): _text(value) for key, value in raw.items()}
        if "检测项目" in row:
            row["检测项目"] = "、".join(_split_items(row["检测项目"]))
        if any(row.values()):
            rows.append(row)
    if not rows:
        raise DomainError("抽样交割文件没有样袋明细")
    for column in REQUIRED_COLUMNS:
        if not any(row.get(column) for row in rows):
            raise DomainError(f"抽样交割文件缺少列：{column}")
    return rows


def _csv_text(rows: list[dict[str, Any]]) -> str:
    output = io.StringIO()
    output.write("﻿")
    writer = csv.DictWriter(
        output, fieldnames=DOC_COLUMNS, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: row.get(column, "") for column in DOC_COLUMNS})
    return output.getvalue()


def _document_public(document: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if key != "指纹"}


def _doc_line(document: dict[str, Any], bag: str) -> dict[str, Any] | None:
    return next(
        (line for line in document.get("样袋", []) if _text(line.get("样袋编号")) == bag),
        None,
    )


def _export_row(document: dict[str, Any], line: dict[str, Any] | None) -> dict[str, Any]:
    line = line or {}
    return {
        "文件编号": document.get("文件编号", ""),
        "版本": document.get("版本", ""),
        "原文件编号": document.get("原文件编号", ""),
        "修订原因": document.get("修订原因", ""),
        "核对模式": document.get("核对模式", ""),
        "续办人": document.get("续办人", ""),
        "施药记录": document.get("施药记录", ""),
        "药剂名称": document.get("药剂名称", ""),
        "药剂批号": line.get("药剂批号") or document.get("药剂批号", ""),
        "施药田块": line.get("施药田块") or document.get("施药田块", ""),
        "移交人": document.get("移交人", ""),
        "接收人": document.get("接收人", ""),
        "移交日期": document.get("移交日期", ""),
        "样袋编号": line.get("样袋编号", ""),
        "样别": line.get("样别", ""),
        "标签状态": line.get("标签状态", ""),
        "检测项目": "、".join(_split_items(line.get("检测项目"))),
        "凭证编号": line.get("凭证编号", ""),
        "实收": line.get("实收", ""),
        "经办人": line.get("经办人", ""),
    }


def _bag_brief(document: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "样袋编号": line.get("样袋编号"),
            "样别": line.get("样别"),
            "检测项目": list(line.get("检测项目") or []),
            "施药田块": line.get("施药田块"),
        }
        for line in document.get("样袋", [])
    ]


class SamplingService:
    """抽样交割文件 + 样品受理 + 实验室待办。"""

    # ------------------------------------------------------------ 导出

    def export_handover(self, *, bag: str | None = None,
                        document_no: str | None = None,
                        pesticide_id: int | None = None) -> tuple[str, str]:
        latest = _latest_docs()

        if document_no:
            document = next(
                (doc for doc in latest
                 if document_no in {_text(doc.get("文件编号")), _base_of(doc)}), None)
            if document is None:
                raise DomainError(f"抽样交割文件 {document_no} 不存在")
            rows = [_export_row(document, line) for line in document.get("样袋", [])]
            return _csv_text(rows), f"{_base_of(document)}.csv"

        if bag:
            containing = [doc for doc in latest if _doc_line(doc, bag) is not None]
            if not containing:
                raise DomainError(f"样袋 {bag} 没有可导出的抽样交割文件")
            document = containing[-1]
            rows = [_export_row(document, _doc_line(document, bag))]
            return _csv_text(rows), f"{_base_of(document)}-{bag}.csv"

        if pesticide_id is not None:
            pest = store.find("pesticide", pesticide_id)
            if pest is None:
                raise DomainError(f"植保记录 {pesticide_id} 不存在")
            bag_code = _text(pest.get("样袋编号")) or (
                f"BAG-{_text(_pick(pest, '登记编号', default=pest.get('id')))}")
            containing = [doc for doc in latest if _doc_line(doc, bag_code) is not None]
            if containing:
                document = containing[-1]
                rows = [_export_row(document, _doc_line(document, bag_code))]
                return _csv_text(rows), f"{_base_of(document)}-{bag_code}.csv"
            rows = [{
                "文件编号": f"SH-{_text(_pick(pest, '登记编号', default=pest.get('id')))}",
                "版本": "V1",
                "核对模式": _text(pest.get("核对模式")) or MODE_INDEPENDENT,
                "续办人": _text(pest.get("续办人")),
                "施药记录": _text(pest.get("id")),
                "药剂名称": _text(pest.get("药剂名称")),
                "药剂批号": _batch_of(pest),
                "施药田块": _field_of(pest),
                "移交人": _text(pest.get("负责人")),
                "移交日期": _today(),
                "样袋编号": bag_code,
                "样别": "甲样",
                "标签状态": "已贴标",
                "检测项目": "、".join(_split_items(pest.get("检测项目")) or ["R"]),
            }]
            return _csv_text(rows), f"sampling-handover-{bag_code}.csv"

        rows = []
        for document in latest:
            rows.extend(_export_row(document, line) for line in document.get("样袋", []))
        return _csv_text(rows), "sampling-handover.csv"

    def export_template(self) -> tuple[str, str]:
        return _csv_text([]), "sampling-handover-template.csv"

    # ------------------------------------------------------------ 导入

    def import_handover(self, *, content: str | None = None,
                        rows: list[dict[str, Any]] | None = None,
                        actor: str | None = None,
                        remark: str | None = None,
                        continue_owner: str | None = None) -> dict[str, Any]:
        """导入抽样交割文件：登记待实收，或给已收样袋补件。

        修订文件永远不能把实物再次入账；已收样袋的实收凭证、签收时间都保持
        首次记录，只追加调整与经手记录。
        """
        file_rows = _parse_csv(content) if content else _normalize_rows(rows or [])
        fingerprint = _fingerprint(file_rows)
        actor_name = _text(actor) or "检验员"

        with store.edit_many(DOCS, TODOS, EVENTS) as records:
            docs, todos = records[DOCS], records[TODOS]

            duplicate = next((doc for doc in docs if doc.get("指纹") == fingerprint), None)
            if duplicate is not None:
                _add_event(
                    records, 类别="导入", 结果="重复导入",
                    文件编号=duplicate.get("文件编号"), 版本=duplicate.get("版本"),
                    经办人=actor_name,
                    说明="同一份抽样交割文件已导入过，原受理记录保持不变。",
                )
                return {
                    "ok": True,
                    "duplicate": True,
                    "message": "该抽样交割文件此前已导入，原受理记录保持不变。",
                    "document": _document_public(duplicate),
                    "bags": _bag_brief(duplicate),
                }

            document_no = _text(file_rows[0].get("文件编号"))
            if not document_no:
                raise DomainError("缺少文件编号，无法建立抽样交割版本链")
            base_no = _text(file_rows[0].get("原文件编号")) or document_no
            version = self._next_version(base_no, file_rows)
            file_mode = next(
                (_text(row.get("核对模式")) for row in file_rows if _text(row.get("核对模式"))),
                "",
            )
            if file_mode and file_mode not in MODES:
                raise DomainError(f"核对模式只能是{'或'.join(MODES)}")
            file_owner = _text(continue_owner) or next(
                (_text(row.get("续办人")) for row in file_rows if _text(row.get("续办人"))),
                "",
            )

            seen_bags: dict[str, dict[str, str]] = {}
            for row in file_rows:
                bag = _text(row.get("样袋编号"))
                if not bag:
                    raise DomainError("样袋行缺少样袋编号")
                if bag in seen_bags:
                    raise DomainError(f"样袋 {bag} 在同一份文件中重复出现")
                if not _split_items(row.get("检测项目")):
                    raise DomainError(f"样袋 {bag} 未填写检测项目")
                seen_bags[bag] = row

            ledger = _receipt_ledger()
            bags_summary: list[dict[str, Any]] = []
            adjustments: list[dict[str, Any]] = []

            for bag, row in seen_bags.items():
                items = _split_items(row.get("检测项目"))
                parcel = _text(row.get("样别")) or "甲样"
                pest = _pesticide_for_line({**row, "样袋编号": bag})
                expected_field = _field_of(pest) or _text(row.get("施药田块"))
                stated_field = _text(row.get("施药田块")) or expected_field
                stated_batch = _text(row.get("药剂批号")) or _batch_of(pest)
                line_mode = _text(row.get("核对模式")) or file_mode
                owner = _text(row.get("续办人")) or file_owner
                label_status = _text(row.get("标签状态"))

                if bag not in ledger:
                    bag_todos = [t for t in todos if _text(t.get("样袋编号")) == bag]
                    known = {_text(t.get("检测项目")): t for t in bag_todos}
                    for item in items:
                        todo = known.get(item)
                        if todo is None:
                            todo = self._new_todo(
                                todos, bag, item, parcel, expected_field, stated_batch,
                                label_status)
                            known[item] = todo
                        todo["来源文件编号"] = base_no
                        todo["来源版本"] = version
                        todo["原施药田块"] = expected_field
                        todo["实际施药田块"] = stated_field or expected_field
                        if stated_batch:
                            todo["药剂批号"] = stated_batch
                        if label_status:
                            todo["标签状态"] = label_status
                        if todo.get("状态") not in (TODO_INVALID, TODO_DONE):
                            todo["状态"] = TODO_PENDING
                    claimed = _truthy(row.get("实收"))
                    _add_event(
                        records, 类别="导入", 结果="登记待实收", 文件编号=base_no,
                        版本=version, 样袋编号=bag, 经办人=actor_name,
                        说明=(
                            "文件声明已实收但缺少样品受理凭证，仍按待实收处理。"
                            if claimed else
                            "现场抽样交割文件已导入，等待实验室按受理凭证核对实收。"),
                        检测项目=items,
                    )
                    bags_summary.append({
                        "样袋编号": bag,
                        "样别": parcel,
                        "已实收": False,
                        "本次入账": False,
                        "检测项目": items,
                        "待办": "、".join(
                            f"{item}:{known[item].get('状态')}" for item in items),
                    })
                    continue

                # ---- 已实收样袋：只补件，不重新入账 ----
                receipt = ledger[bag]
                bag_todos = [t for t in todos if _text(t.get("样袋编号")) == bag]
                known = {_text(t.get("检测项目")): t for t in bag_todos}
                old_items = [t for t in bag_todos if t.get("实收")]
                old_started = any(bool(t.get("已启测")) for t in old_items)
                mode = line_mode or (MODE_INDEPENDENT if old_started else MODE_MERGE)
                owner = owner or "另一岗位"

                bag_adjustments: list[dict[str, Any]] = []
                old_batch = next(
                    (_text(t.get("药剂批号")) for t in old_items if t.get("药剂批号")),
                    _text(receipt.get("药剂批号")),
                )
                if stated_batch and old_batch and stated_batch != old_batch:
                    adjustment = {
                        "样袋编号": bag,
                        "类型": "药剂批号更正",
                        "原值": old_batch,
                        "新值": stated_batch,
                        "说明": f"药剂批号由 {old_batch} 更正为 {stated_batch}",
                    }
                    bag_adjustments.append(adjustment)
                if expected_field and stated_field and expected_field != stated_field:
                    adjustment = {
                        "样袋编号": bag,
                        "类型": "施药田块更正",
                        "原值": expected_field,
                        "新值": stated_field,
                        "说明": f"施药田块由 {expected_field} 更正为 {stated_field}",
                    }
                    bag_adjustments.append(adjustment)
                new_items = [item for item in items if item not in known]
                for item in new_items:
                    bag_adjustments.append({
                        "样袋编号": bag,
                        "类型": "追加检测项目",
                        "项目": item,
                        "说明": f"修订文件为样袋 {bag} 追加检测项目 {item}",
                    })
                adjustments.extend(bag_adjustments)

                for todo in old_items:
                    if todo.get("状态") == TODO_INVALID:
                        continue
                    todo["核对模式"] = mode
                    for adjustment in bag_adjustments:
                        self._append_adjustment(todo, adjustment)
                    if todo.get("状态") == TODO_DONE:
                        todo["决定"] = "原项目已完成，不重开"
                        continue
                    todo["原项目已启测"] = bool(todo.get("已启测"))
                    if todo.get("已启测"):
                        todo["状态"] = TODO_TESTING
                        todo["决定"] = "原项目已启测，可独立完成"
                        # 报告保留实际采用的药批：不覆盖已启测项目的药剂批号。
                        continue
                    if mode == MODE_MERGE and bag_adjustments:
                        todo["状态"] = TODO_MERGE
                        todo["决定"] = "待合并核对"
                        for adjustment in bag_adjustments:
                            self._block(todo, adjustment["说明"])
                    else:
                        if todo.get("状态") == TODO_MERGE:
                            self._clear_merge_blocks(todo)
                        todo["状态"] = (
                            TODO_WAIT_LABEL if _label_missing(todo.get("标签状态"))
                            else TODO_READY)
                        todo["决定"] = "原项目可独立完成"

                for item in new_items:
                    todo = self._new_todo(
                        todos, bag, item, parcel, expected_field, stated_batch, label_status)
                    todo.update({
                        "实收": True,
                        "凭证编号": receipt.get("凭证编号"),
                        "实际施药田块": receipt.get("施药田块") or expected_field,
                        "标签状态": next(
                            (_text(t.get("标签状态")) for t in old_items
                             if _text(t.get("标签状态"))), ""
                        ) or receipt.get("标签状态") or label_status,
                        "来源文件编号": base_no,
                        "来源版本": version,
                        "原项目已启测": old_started,
                        "核对模式": mode,
                        "续办人": owner if (old_started or mode == MODE_INDEPENDENT) else "",
                        "经办人": _text(row.get("经办人")) or actor_name,
                    })
                    for adjustment in bag_adjustments:
                        self._append_adjustment(todo, adjustment)
                    if old_started or mode == MODE_INDEPENDENT:
                        if _label_missing(todo.get("标签状态")):
                            todo["状态"] = TODO_WAIT_LABEL
                        else:
                            todo["状态"] = TODO_CONTINUE
                        todo["决定"] = f"须由{owner}续办"
                        todo["续办人"] = owner
                        self._block(todo, f"追加项目 {item} 须由{owner}续办")
                    else:
                        todo["状态"] = (
                            TODO_WAIT_LABEL if _label_missing(todo.get("标签状态"))
                            else TODO_MERGE)
                        todo["决定"] = "待合并核对"
                        for adjustment in bag_adjustments:
                            self._block(todo, adjustment["说明"])

                _add_event(
                    records, 类别="导入", 结果="已收实物补件", 文件编号=base_no,
                    版本=version, 样袋编号=bag,
                    经办人=actor_name,
                    说明="样袋已实收，修订文件只追加调整与经手记录，不重复入账。",
                    检测项目=items, 追加项目=new_items, 核对模式=mode,
                )
                bag_todos = [t for t in todos if _text(t.get("样袋编号")) == bag
                             and _text(t.get("检测项目")) in items]
                bags_summary.append({
                    "样袋编号": bag,
                    "样别": parcel,
                    "已实收": True,
                    "本次入账": False,
                    "凭证编号": receipt.get("凭证编号"),
                    "核对模式": mode,
                    "原项目已启测": old_started,
                    "续办人": owner,
                    "检测项目": items,
                    "追加项目": new_items,
                    "待办": "、".join(
                        f"{t.get('检测项目')}:{t.get('状态')}" for t in bag_todos),
                })

            document = {
                "id": _next_id(docs),
                "文件编号": document_no,
                "版本": version,
                "原文件编号": "" if version == "V1" else base_no,
                "修订原因": _text(remark) or _text(file_rows[0].get("修订原因")),
                "核对模式": file_mode,
                "续办人": file_owner,
                "施药记录": _text(file_rows[0].get("施药记录")),
                "药剂名称": _text(file_rows[0].get("药剂名称")),
                "药剂批号": _text(file_rows[0].get("药剂批号")),
                "施药田块": _text(file_rows[0].get("施药田块")),
                "移交人": _text(file_rows[0].get("移交人")),
                "接收人": _text(file_rows[0].get("接收人")),
                "移交日期": _text(file_rows[0].get("移交日期")) or _today(),
                "样袋": [
                    {
                        "样袋编号": bag,
                        "样别": _text(row.get("样别")) or "甲样",
                        "标签状态": _text(row.get("标签状态")),
                        "检测项目": _split_items(row.get("检测项目")),
                        "施药田块": _text(row.get("施药田块")),
                        "药剂批号": _text(row.get("药剂批号")),
                        "核对模式": _text(row.get("核对模式")),
                        "续办人": _text(row.get("续办人")),
                        "凭证编号": _text(row.get("凭证编号")),
                        "实收": _text(row.get("实收")),
                        "经办人": _text(row.get("经办人")),
                    }
                    for bag, row in seen_bags.items()
                ],
                "调整": adjustments,
                "经办人": actor_name,
                "指纹": fingerprint,
                "导入时间": _now(),
            }
            docs.append(document)

            return {
                "ok": True,
                "duplicate": False,
                "message": f"抽样交割文件 {base_no} {version} 已导入。",
                "document": _document_public(document),
                "bags": bags_summary,
                "adjustments": adjustments,
                "receipt_note": "文件导入只登记待办；实收以样品受理凭证为准，同一实物只入账一次。",
            }

    @staticmethod
    def _next_version(base_no: str, rows: list[dict[str, str]]) -> str:
        existing = [
            doc for doc in store.rows(DOCS)
            if base_no in {_text(doc.get("文件编号")), _base_of(doc)}
        ]
        highest = max((_version_number(doc.get("版本")) for doc in existing), default=0)
        stated = _version_number(rows[0].get("版本"))
        if not existing and stated:
            return f"V{stated}"
        return f"V{highest + 1}"

    @staticmethod
    def _new_todo(todos: list[dict[str, Any]], bag: str, item: str, parcel: str,
                  field: str, batch: str, label_status: str) -> dict[str, Any]:
        todo = {
            "id": _next_id(todos),
            "样袋编号": bag,
            "样别": parcel,
            "检测项目": item,
            "原施药田块": field,
            "实际施药田块": field,
            "药剂批号": batch,
            "状态": TODO_PENDING,
            "标签状态": label_status,
            "实收": False,
            "凭证编号": "",
            "已启测": False,
            "启测时间": "",
            "启测凭证": "",
            "经办人": "",
            "续办人": "",
            "核对模式": "",
            "原项目已启测": False,
            "决定": "",
            "阻塞原因": [],
            "调整": [],
            "报告": {"有效": False},
            "来源文件编号": "",
            "来源版本": "",
            "导入时间": _now(),
        }
        todos.append(todo)
        return todo

    @staticmethod
    def _append_adjustment(todo: dict[str, Any], adjustment: dict[str, Any]) -> None:
        key = (
            adjustment.get("类型"), adjustment.get("项目"),
            adjustment.get("原值"), adjustment.get("新值"),
        )
        for existing in todo.get("调整", []):
            if (existing.get("类型"), existing.get("项目"),
                    existing.get("原值"), existing.get("新值")) == key:
                return
        todo.setdefault("调整", []).append(dict(adjustment))

    @staticmethod
    def _block(todo: dict[str, Any], reason: str) -> None:
        reasons = todo.setdefault("阻塞原因", [])
        if reason not in reasons:
            reasons.append(reason)

    @staticmethod
    def _clear_merge_blocks(todo: dict[str, Any]) -> None:
        todo["阻塞原因"] = [
            reason for reason in todo.get("阻塞原因", [])
            if not any(keyword in reason for keyword in ("追加检测项目", "合并核对", "更正"))
        ]

    # ------------------------------------------------------------ 受理凭证

    def accept_receipt(self, payload: dict[str, Any]) -> dict[str, Any]:
        """登记样品受理凭证：核对样袋、检测项目和原施药田块，实收只入账一次。"""
        receipt_no = _text(_pick(payload, "凭证编号", "receipt_no", "number"))
        if not receipt_no:
            raise DomainError("缺少凭证编号")
        lines = _pick(payload, "行", "明细", "lines", "sample_lines", default=[])
        if isinstance(lines, dict):
            lines = [lines]
        if not isinstance(lines, list) or not lines:
            raise DomainError("受理凭证没有样袋明细")
        actor = _text(_pick(payload, "经办人", "actor")) or "收样员"

        prepared: list[dict[str, Any]] = []
        for raw in lines:
            bag = _text(_pick(raw, "样袋编号", "bag", "sample_bag"))
            if not bag:
                raise DomainError("受理凭证存在未填写样袋编号的行")
            items = _split_items(_pick(raw, "检测项目", "items", "项目", default=[]))
            if not items:
                raise DomainError(f"样袋 {bag} 的受理凭证未指定检测项目")
            prepared.append({
                "样袋编号": bag,
                "样别": _text(_pick(raw, "样别", "parcel")) or "甲样",
                "检测项目": items,
                "施药田块": _text(_pick(raw, "施药田块", "field")),
                "标签状态": _text(_pick(raw, "标签状态", "label_status")),
                "药剂批号": _text(_pick(raw, "药剂批号", "batch")),
                "实收": True if "实收" not in raw else _truthy(raw.get("实收")),
                "经办人": _text(_pick(raw, "经办人", "actor")) or actor,
            })
        bags = [line["样袋编号"] for line in prepared]
        if len(set(bags)) != len(bags):
            raise DomainError("受理凭证内样袋编号重复")

        with store.edit_many(RECEIPTS, TODOS, EVENTS) as records:
            receipts, todos = records[RECEIPTS], records[TODOS]

            existing = next(
                (row for row in receipts if _text(row.get("凭证编号")) == receipt_no), None)
            if existing is not None:
                existing_bags = {_text(line.get("样袋编号")) for line in existing.get("行", [])}
                if existing_bags == set(bags):
                    _add_event(
                        records, 类别="受理", 结果="重复提交", 凭证编号=receipt_no,
                        经办人=actor,
                        说明="同一份受理凭证重复提交，原实收记录保持不变。",
                    )
                    return {
                        "ok": True,
                        "duplicate": True,
                        "message": f"受理凭证 {receipt_no} 已登记，未重复入账。",
                        "receipt": existing,
                        "bags": [self.bag_view(bag) for bag in bags],
                    }
                raise DomainError(
                    f"受理凭证 {receipt_no} 已登记样袋 {'、'.join(sorted(existing_bags))}，"
                    f"不能改用于 {'、'.join(sorted(set(bags)))}",
                    borrow=True)

            ledger = _receipt_ledger()
            receipt_time = _text(_pick(payload, "接收时间", "received_at")) or _now()
            stored_lines: list[dict[str, Any]] = []
            per_bag: dict[str, dict[str, Any]] = {}
            for line in prepared:
                bag = line["样袋编号"]
                bag_todos = [t for t in todos if _text(t.get("样袋编号")) == bag]
                documents = [
                    doc for doc in store.rows(DOCS)
                    if _doc_line(doc, bag) is not None
                ]
                if not documents:
                    raise DomainError(
                        f"样袋 {bag} 未见抽样交割文件，现场移交实物缺少抽样文件，不能受理")
                document = sorted(
                    documents,
                    key=lambda doc: (_version_number(doc.get("版本")), doc.get("id", 0)),
                )[-1]
                doc_line = _doc_line(document, bag) or {}
                pest = _pesticide_for_line({**doc_line, "样袋编号": bag})
                expected_field = _field_of(pest) or _text(doc_line.get("施药田块"))
                stated_field = line["施药田块"] or expected_field
                already = bag in ledger
                first_receipt = ledger.get(bag)
                # 已实收样袋的原施药田块以首次凭证为准，后续凭证只记经手，
                # 不能借修订文件把原田块改成另一个。
                stored_field = (
                    (_text(first_receipt.get("施药田块")) or expected_field)
                    if already else stated_field
                )

                if not bag_todos:
                    for item in line["检测项目"]:
                        bag_todos.append(self._new_todo(
                            todos, bag, item, line["样别"], expected_field,
                            line["药剂批号"] or _text(doc_line.get("药剂批号")),
                            line["标签状态"] or _text(doc_line.get("标签状态"))))
                known = {_text(t.get("检测项目")): t for t in bag_todos}
                for item in line["检测项目"]:
                    if item not in known:
                        known[item] = self._new_todo(
                            todos, bag, item, line["样别"], expected_field,
                            line["药剂批号"] or _text(doc_line.get("药剂批号")),
                            line["标签状态"] or _text(doc_line.get("标签状态")))
                for todo in bag_todos:
                    if not todo.get("来源文件编号"):
                        todo["来源文件编号"] = _base_of(document)
                        todo["来源版本"] = document.get("版本")

                mismatch = bool(expected_field and stated_field
                                and expected_field != stated_field)
                adjustment = None
                if mismatch:
                    adjustment = {
                        "样袋编号": bag,
                        "类型": "施药田块不一致",
                        "原值": expected_field,
                        "新值": stated_field,
                        "说明": f"受理凭证登记的 {stated_field} 与原施药田块 {expected_field} 不一致",
                    }

                for item in line["检测项目"]:
                    todo = known[item]
                    if not already:
                        todo["实收"] = True
                        todo["凭证编号"] = receipt_no
                        todo["实际经手"] = todo.get("实际经手") or line["经办人"]
                        todo["入账时间"] = todo.get("入账时间") or receipt_time
                        todo["首次经办人"] = line["经办人"]
                    else:
                        # 后续凭证只记经手，首次凭证、实收时间与入账次数不动。
                        todo.setdefault("后续凭证", [])
                        if receipt_no not in todo["后续凭证"]:
                            todo["后续凭证"].append(receipt_no)
                        todo.setdefault("经手记录", []).append({
                            "凭证编号": receipt_no,
                            "经办人": line["经办人"],
                            "时间": _now(),
                            "说明": "后续凭证经手，不重复入账",
                        })
                    todo["原施药田块"] = expected_field
                    todo["实际施药田块"] = stored_field
                    if line["标签状态"]:
                        if not already or _label_missing(todo.get("标签状态")):
                            # 首次实收的标签状态即签收事实；后续凭证只能把
                            # 缺标签补成已贴标，不能把已签收的甲样改成缺标签。
                            todo["标签状态"] = line["标签状态"]
                    if line["药剂批号"] and not todo.get("已启测"):
                        todo["药剂批号"] = line["药剂批号"]
                    if adjustment:
                        self._append_adjustment(todo, adjustment)
                        if not already:
                            self._block(todo, adjustment["说明"])
                    if todo.get("状态") == TODO_INVALID:
                        continue
                    if todo.get("状态") == TODO_DONE:
                        continue
                    if mismatch and not already:
                        todo["状态"] = TODO_MERGE
                    elif _label_missing(todo.get("标签状态")):
                        todo["状态"] = TODO_WAIT_LABEL
                    elif todo.get("已启测"):
                        todo["状态"] = TODO_TESTING
                    elif todo.get("阻塞原因"):
                        todo["状态"] = TODO_MERGE
                    elif todo.get("续办人"):
                        todo["状态"] = TODO_CONTINUE
                    else:
                        todo["状态"] = TODO_READY

                stored_lines.append({
                    "样袋编号": bag,
                    "样别": line["样别"],
                    "实收": not already,
                    "首次实收": not already,
                    "经手": already,
                    "检测项目": list(line["检测项目"]),
                    "施药田块": stored_field,
                    "原施药田块": expected_field,
                    "田块一致": not mismatch,
                    "标签状态": next(
                        (_text(t.get("标签状态")) for t in bag_todos
                         if _text(t.get("检测项目")) in line["检测项目"]),
                        line["标签状态"] or _text(doc_line.get("标签状态"))),
                    "药剂批号": line["药剂批号"] or _text(doc_line.get("药剂批号")),
                    "文件编号": _base_of(document),
                    "版本": document.get("版本"),
                    "经办人": line["经办人"],
                })
                per_bag[bag] = {
                    "样袋编号": bag,
                    "首次实收": not already,
                    "已实收": True,
                    "凭证编号": first_receipt.get("凭证编号") if already else receipt_no,
                    "入账": False if already else True,
                    "田块一致": not mismatch,
                    "标签状态": stored_lines[-1]["标签状态"],
                    "检测项目": list(line["检测项目"]),
                    "待办": "、".join(
                        f"{t.get('检测项目')}:{t.get('状态')}"
                        for t in todos
                        if _text(t.get("样袋编号")) == bag
                        and _text(t.get("检测项目")) in line["检测项目"]),
                }
                _add_event(
                    records, 类别="受理",
                    结果="首次实收" if not already else "后续凭证经手",
                    凭证编号=receipt_no, 样袋编号=bag, 经办人=line["经办人"],
                    说明=(
                        f"受理凭证 {receipt_no} 核对样袋 {bag}，实收一次入账。"
                        if not already else
                        f"样袋 {bag} 已于凭证 {first_receipt.get('凭证编号')} 实收，"
                        f"本凭证只追加经手记录。"),
                    检测项目=line["检测项目"], 田块一致=not mismatch,
                )

            referenced = {
                _text(line.get("文件编号")) for line in stored_lines if line.get("文件编号")
            }
            referenced_versions = {
                _text(line.get("版本")) for line in stored_lines if line.get("版本")
            }
            receipt = {
                "id": _next_id(receipts),
                "凭证编号": receipt_no,
                "文件编号": _text(_pick(payload, "文件编号", "document_no")) or (
                    referenced.pop() if len(referenced) == 1 else
                    "多份抽样交割文件" if referenced else ""),
                "版本": _text(_pick(payload, "版本", "version")) or (
                    next(iter(referenced_versions)) if len(referenced_versions) == 1 else
                    "多版本" if referenced_versions else ""),
                "经办人": actor,
                "接收时间": receipt_time,
                "说明": _text(_pick(payload, "说明", "remark")),
                "行": stored_lines,
            }
            receipts.append(receipt)

            return {
                "ok": True,
                "duplicate": False,
                "message": f"受理凭证 {receipt_no} 已登记。",
                "receipt": receipt,
                "bags": list(per_bag.values()),
            }

    # ------------------------------------------------------------ 补标签

    def update_label(self, bag: str, *, label: str,
                     actor: str | None = None) -> dict[str, Any]:
        """补齐标签后沿原待办行继续办理，不重新受理。"""
        if not _text(label):
            raise DomainError("缺少标签状态")
        bag = _text(bag)
        with store.edit_many(TODOS, EVENTS) as records:
            todos = [t for t in records[TODOS] if _text(t.get("样袋编号")) == bag]
            if not todos:
                raise DomainError(f"样袋 {bag} 没有待办记录")
            changed = []
            for todo in todos:
                prior = todo.get("标签状态")
                todo["标签状态"] = _text(label)
                if todo.get("状态") == TODO_WAIT_LABEL and not _label_missing(label):
                    if todo.get("阻塞原因"):
                        todo["状态"] = TODO_MERGE
                    elif todo.get("续办人"):
                        todo["状态"] = TODO_CONTINUE
                    else:
                        todo["状态"] = TODO_READY
                changed.append({
                    "检测项目": todo.get("检测项目"),
                    "原标签": prior,
                    "标签状态": todo.get("标签状态"),
                    "状态": todo.get("状态"),
                })
            _add_event(
                records, 类别="补标签", 结果="沿原行继续", 样袋编号=bag,
                经办人=_text(actor) or "收样员",
                说明=f"样袋 {bag} 标签补齐为 {_text(label)}，沿用原受理行继续办理。",
            )
            return {"ok": True, "message": f"样袋 {bag} 标签已更新。", "todos": changed}

    # ------------------------------------------------------------ 实验室待办

    def list_todos(self, *, bag: str | None = None, status: str | None = None,
                   effective_only: bool = False) -> list[dict[str, Any]]:
        rows = list(store.rows(TODOS))
        if bag:
            rows = [row for row in rows if _text(row.get("样袋编号")) == _text(bag)]
        if status:
            rows = [row for row in rows if row.get("状态") == status]
        if effective_only:
            rows = [row for row in rows if row.get("状态") not in (TODO_INVALID, TODO_DONE)]
        return sorted(rows, key=lambda row: (row.get("样袋编号", ""), row.get("id", 0)))

    def start_todo(self, todo_id: int, *, actor: str | None = None,
                   receipt_no: str | None = None) -> dict[str, Any]:
        """开始检测：校验实收、标签、合并核对阻塞与续办人。"""
        actor_name = _text(actor) or "检测员"
        with store.edit_many(TODOS, EVENTS) as records:
            todo = next((t for t in records[TODOS] if t.get("id") == todo_id), None)
            if todo is None:
                raise DomainError(f"实验室待办 {todo_id} 不存在")
            if todo.get("状态") == TODO_INVALID:
                raise DomainError("该项目已失去资格，不能开测")
            if not todo.get("实收"):
                raise DomainError("样袋尚未实收，不能开测")
            if _label_missing(todo.get("标签状态")):
                raise DomainError("样袋缺标签，不能开测；请先补齐标签")
            if todo.get("状态") == TODO_MERGE:
                reason = "；".join(todo.get("阻塞原因") or []) or "原申请待合并核对"
                raise DomainError(f"原申请暂不能独立开测：{reason}", blocked=True)
            if todo.get("状态") == TODO_DONE:
                raise DomainError("该项目已完成，无需重复开测")
            if todo.get("状态") == TODO_WAIT_LABEL:
                raise DomainError("样袋缺标签，不能开测；请先补齐标签")
            if todo.get("状态") == TODO_PENDING:
                raise DomainError("样袋尚未实收，不能开测")
            if todo.get("状态") == TODO_CONTINUE and not todo.get("续办人"):
                raise DomainError("追加项目尚无人续办，不能开测")
            if todo.get("状态") not in (TODO_READY, TODO_CONTINUE, TODO_TESTING):
                raise DomainError(f"当前状态「{todo.get('状态')}」不能开测")
            if todo.get("状态") == TODO_TESTING:
                return {"ok": True, "message": "该项目已在检测中。", "todo": todo}
            todo["已启测"] = True
            todo["状态"] = TODO_TESTING
            todo["启测时间"] = _now()
            todo["启测凭证"] = _text(receipt_no) or todo.get("凭证编号")
            todo["经办人"] = actor_name
            _add_event(
                records, 类别="开测", 结果="开始检测", 样袋编号=todo.get("样袋编号"),
                检测项目=todo.get("检测项目"), 凭证编号=todo.get("启测凭证"),
                经办人=actor_name,
                说明=f"持凭证 {todo.get('启测凭证')} 开始检测 {todo.get('检测项目')}。",
            )
            return {"ok": True, "message": "已开始检测。", "todo": todo}

    def report_todo(self, todo_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """出具报告：真正采用的药批和检测项目以实际检测为准。"""
        payload = payload or {}
        actor_name = _text(_pick(payload, "经办人", "actor")) or "检测员"
        with store.edit_many(TODOS, EVENTS) as records:
            todo = next((t for t in records[TODOS] if t.get("id") == todo_id), None)
            if todo is None:
                raise DomainError(f"实验室待办 {todo_id} 不存在")
            if todo.get("状态") == TODO_INVALID:
                raise DomainError("该项目已失去资格，不能出具有效报告")
            report = todo.get("报告") or {}
            if report.get("有效"):
                raise DomainError("该项目已出具有效报告，不能重复出具")
            if not todo.get("已启测"):
                raise DomainError("该项目尚未开始检测，不能出具报告")
            item = _text(_pick(payload, "检测项目", "item", "项目")) or _text(
                todo.get("检测项目"))
            batch = _text(_pick(payload, "药剂批号", "batch", "药批")) or _text(
                todo.get("药剂批号"))
            conclusion = _text(_pick(payload, "结论", "result", "检测结果")) or "符合"
            todo["状态"] = TODO_DONE
            todo["报告"] = {
                "有效": True,
                "检测项目": item,
                "实际药剂批号": batch,
                "结论": conclusion,
                "出具时间": _now(),
                "经办人": actor_name,
            }
            _add_event(
                records, 类别="报告", 结果="有效报告", 样袋编号=todo.get("样袋编号"),
                检测项目=item, 凭证编号=todo.get("启测凭证"), 经办人=actor_name,
                说明=f"报告采用检测项目 {item}、药剂批号 {batch}；以实际检测为准。",
                报告=todo["报告"],
            )
            return {"ok": True, "message": "报告已出具。", "todo": todo}

    def invalidate_todo(self, todo_id: int, *, reason: str,
                        actor: str | None = None) -> dict[str, Any]:
        """标注项目失去资格：既有报告同步失效，旧文件仍存也不能再出有效报告。"""
        reason_text = _text(reason)
        if not reason_text:
            raise DomainError("缺少失效原因")
        actor_name = _text(actor) or "质量主管"
        with store.edit_many(TODOS, EVENTS) as records:
            todo = next((t for t in records[TODOS] if t.get("id") == todo_id), None)
            if todo is None:
                raise DomainError(f"实验室待办 {todo_id} 不存在")
            todo["状态"] = TODO_INVALID
            todo["决定"] = "不可开测"
            todo.setdefault("报告", {})["有效"] = False
            todo["失效原因"] = reason_text
            self._block(todo, f"项目已失去资格：{reason_text}")
            _add_event(
                records, 类别="资格", 结果="项目失去资格", 样袋编号=todo.get("样袋编号"),
                检测项目=todo.get("检测项目"), 经办人=actor_name,
                说明=f"项目失去资格：{reason_text}；不得再出具有效报告。",
            )
            return {"ok": True, "message": "项目已标注为不可开测。", "todo": todo}

    # ------------------------------------------------------------ 查询

    def list_documents(self) -> list[dict[str, Any]]:
        return [_document_public(doc) for doc in _latest_docs()]

    def list_receipts(self, bag: str | None = None) -> list[dict[str, Any]]:
        rows = store.rows(RECEIPTS)
        if bag:
            rows = [
                row for row in rows
                if any(_text(line.get("样袋编号")) == _text(bag)
                       for line in row.get("行", []))
            ]
        return sorted(rows, key=lambda row: (row.get("接收时间", ""), row.get("id", 0)))

    def list_bags(self) -> list[dict[str, Any]]:
        bags: dict[str, dict[str, Any]] = {}
        for todo in store.rows(TODOS):
            bag = _text(todo.get("样袋编号"))
            if not bag:
                continue
            entry = bags.setdefault(bag, {
                "样袋编号": bag,
                "实收": False,
                "凭证编号": "",
                "检测项目": [],
                "状态": [],
            })
            if todo.get("实收"):
                entry["实收"] = True
                entry["凭证编号"] = entry["凭证编号"] or todo.get("凭证编号")
            if todo.get("检测项目") not in entry["检测项目"]:
                entry["检测项目"].append(todo.get("检测项目"))
            if todo.get("状态") not in entry["状态"]:
                entry["状态"].append(todo.get("状态"))
        return sorted(bags.values(), key=lambda row: row["样袋编号"])

    def bag_view(self, bag: str) -> dict[str, Any]:
        """品质检测视角：实收、原施药田块、有效待办、全部经手记录。"""
        bag = _text(bag)
        if not bag:
            raise DomainError("缺少样袋编号")
        todos = [todo for todo in store.rows(TODOS) if _text(todo.get("样袋编号")) == bag]
        receipts = self.list_receipts(bag)
        events = [
            event for event in store.rows(EVENTS)
            if _text(event.get("样袋编号")) == bag
        ]
        all_documents = [
            doc for doc in store.rows(DOCS)
            if any(_text(line.get("样袋编号")) == bag for line in doc.get("样袋", []))
        ]
        if not todos and not receipts and not all_documents:
            raise DomainError(f"样袋 {bag} 没有抽样交割、受理或待办记录")

        receipt_count = sum(
            1 for receipt in store.rows(RECEIPTS) for line in receipt.get("行", [])
            if _text(line.get("样袋编号")) == bag and line.get("实收")
        )
        pest = next(
            (row for row in store.rows("pesticide")
             if _text(row.get("样袋编号")) == bag), None)
        effective_todos = [
            todo for todo in todos
            if todo.get("状态") not in (TODO_INVALID, TODO_DONE)
        ]
        reports = [
            {"检测项目": todo.get("检测项目"), **todo.get("报告", {})}
            for todo in todos if (todo.get("报告") or {}).get("出具时间")
        ]
        return {
            "ok": True,
            "样袋编号": bag,
            "实收": _receipt_ledger().get(bag),
            "入账次数": receipt_count,
            "实收凭证": [
                row.get("凭证编号") for row in receipts
                if any(line.get("样袋编号") == bag and line.get("实收")
                       for line in row.get("行", []))
            ],
            "凭证": receipts,
            "原施药田块": (
                _field_of(pest)
                or next((_text(t.get("原施药田块")) for t in todos if t.get("原施药田块")), "")
            ),
            "施药记录": ({
                "id": pest.get("id"),
                "登记编号": pest.get("登记编号"),
                "药剂名称": pest.get("药剂名称"),
                "药剂批号": _batch_of(pest),
                "施药田块": _field_of(pest),
            } if pest else None),
            "检测项目": [t.get("检测项目") for t in todos],
            "待办": todos,
            "有效待办": effective_todos,
            "报告": reports,
            "经手": sorted(events, key=lambda row: (row.get("时间", ""), row.get("id", 0))),
            "文件": [_document_public(doc) for doc in all_documents],
            "最新文件": [
                _document_public(doc) for doc in _latest_docs() if _doc_line(doc, bag)
            ],
        }

    def quality_overview(self) -> dict[str, Any]:
        bags = [self.bag_view(row["样袋编号"]) for row in self.list_bags()]
        return {
            "ok": True,
            "bags": bags,
            "total": len(bags),
            "received": sum(1 for row in bags if row["实收"]),
            "effective_todos": sum(len(row["有效待办"]) for row in bags),
        }


sampling_service = SamplingService()
