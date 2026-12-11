"""抽样交割、样品受理与实验室待办 API。

实收以样品受理凭证为准；抽样交割文件负责现场移交实物的抽样依据，并可导入导出。
固定路径必须在通用 /api/{module} 资源路由之前注册。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.services.sampling import DomainError, sampling_service

router = APIRouter(prefix="/api", tags=["抽样交割与实验室"])


class HandoverRow(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class HandoverImport(BaseModel):
    content: str | None = None
    rows: list[dict[str, Any]] | None = None
    actor: str | None = None
    remark: str | None = None
    continue_owner: str | None = None
    filename: str | None = None


class ReceiptPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class LabelPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


class TodoActionPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)


def _fail(error: DomainError) -> dict[str, Any]:
    return {"ok": False, "message": str(error), **error.extra}


def _csv_response(text: str, filename: str) -> StreamingResponse:
    return StreamingResponse(
        iter([text]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/sampling/documents")
def list_documents() -> dict[str, Any]:
    items = sampling_service.list_documents()
    return {"items": items, "total": len(items)}


@router.get("/sampling/handover/template")
def handover_template() -> StreamingResponse:
    text, filename = sampling_service.export_template()
    return _csv_response(text, filename)


@router.get("/sampling/handover/export")
def handover_export(
    bag: str | None = Query(default=None),
    document_no: str | None = Query(default=None),
    pesticide_id: int | None = Query(default=None),
) -> StreamingResponse:
    try:
        text, filename = sampling_service.export_handover(
            bag=bag, document_no=document_no, pesticide_id=pesticide_id)
    except DomainError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return _csv_response(text, filename)


@router.post("/sampling/handover/import")
def handover_import(payload: HandoverImport) -> dict[str, Any]:
    try:
        return sampling_service.import_handover(
            content=payload.content,
            rows=payload.rows,
            actor=payload.actor,
            remark=payload.remark,
            continue_owner=payload.continue_owner,
        )
    except DomainError as error:
        return _fail(error)


@router.get("/sampling/receipts")
def list_receipts(bag: str | None = Query(default=None)) -> dict[str, Any]:
    items = sampling_service.list_receipts(bag)
    return {"items": items, "total": len(items)}


@router.post("/sampling/receipts")
def create_receipt(payload: ReceiptPayload) -> dict[str, Any]:
    try:
        return sampling_service.accept_receipt(payload.values)
    except DomainError as error:
        return _fail(error)


@router.get("/sampling/bags")
def list_bags() -> dict[str, Any]:
    items = sampling_service.list_bags()
    return {"items": items, "total": len(items)}


@router.get("/sampling/bags/{bag}")
def get_bag(bag: str) -> dict[str, Any]:
    try:
        return sampling_service.bag_view(bag)
    except DomainError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/sampling/bags/{bag}/label")
def update_label(bag: str, payload: LabelPayload) -> dict[str, Any]:
    values = payload.values
    try:
        return sampling_service.update_label(
            bag,
            label=str(values.get("标签状态") or values.get("label") or ""),
            actor=values.get("经办人") or values.get("actor"),
        )
    except DomainError as error:
        return _fail(error)


@router.get("/sampling/todos")
def list_todos(
    bag: str | None = Query(default=None),
    status: str | None = Query(default=None),
    effective_only: bool = Query(default=False),
) -> dict[str, Any]:
    items = sampling_service.list_todos(
        bag=bag, status=status, effective_only=effective_only)
    return {"items": items, "total": len(items)}


@router.post("/sampling/todos/{todo_id}/start")
def start_todo(todo_id: int, payload: TodoActionPayload) -> dict[str, Any]:
    values = payload.values
    try:
        return sampling_service.start_todo(
            todo_id,
            actor=values.get("经办人") or values.get("actor"),
            receipt_no=values.get("凭证编号") or values.get("receipt_no"),
        )
    except DomainError as error:
        return _fail(error)


@router.post("/sampling/todos/{todo_id}/report")
def report_todo(todo_id: int, payload: TodoActionPayload) -> dict[str, Any]:
    try:
        return sampling_service.report_todo(todo_id, payload.values)
    except DomainError as error:
        return _fail(error)


@router.post("/sampling/todos/{todo_id}/invalidate")
def invalidate_todo(todo_id: int, payload: TodoActionPayload) -> dict[str, Any]:
    values = payload.values
    try:
        return sampling_service.invalidate_todo(
            todo_id,
            reason=str(values.get("原因") or values.get("reason") or ""),
            actor=values.get("经办人") or values.get("actor"),
        )
    except DomainError as error:
        return _fail(error)


# ---- 品质检测视角 ----

@router.get("/quality/sampling/overview")
def quality_sampling_overview() -> dict[str, Any]:
    return sampling_service.quality_overview()


@router.get("/quality/sampling/bags/{bag}")
def quality_sampling_bag(bag: str) -> dict[str, Any]:
    try:
        return sampling_service.bag_view(bag)
    except DomainError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/quality/sampling/receipts")
def quality_sampling_receipts(bag: str | None = Query(default=None)) -> dict[str, Any]:
    items = sampling_service.list_receipts(bag)
    return {"items": items, "total": len(items)}


@router.get("/quality/sampling/todos")
def quality_sampling_todos(
    bag: str | None = Query(default=None),
    effective_only: bool = Query(default=True),
) -> dict[str, Any]:
    items = sampling_service.list_todos(bag=bag, effective_only=effective_only)
    return {"items": items, "total": len(items)}
