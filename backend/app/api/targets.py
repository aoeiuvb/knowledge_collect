"""采集任务相关路由：统一采集任务、提示词优化、快捷采集、运行记录、人工验证。"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from sse_starlette.sse import EventSourceResponse

from app.api.deps import Services, get_services
from app.api.schemas import (
    OptimizeIn,
    QuickCollectIn,
    TaskBatchCreate,
    TaskCreate,
    TaskUpdate,
    patch_dict,
)

router = APIRouter()


# ---------- 统一采集任务 ----------
@router.get("/tasks")
async def list_tasks(svc: Services = Depends(get_services)):
    return await svc.targets.list_tasks()


@router.post("/tasks")
async def create_task(body: TaskCreate, svc: Services = Depends(get_services)):
    data = body.model_dump(exclude={"run_now"})
    data["schedule"] = body.schedule.model_dump() if body.schedule else None
    return await svc.targets.create_task(data, run_now=body.run_now)


@router.post("/tasks/batch")
async def create_tasks_batch(body: TaskBatchCreate, svc: Services = Depends(get_services)):
    common = body.model_dump(exclude={"input", "run_now"})
    common["schedule"] = body.schedule.model_dump() if body.schedule else None
    return await svc.targets.create_tasks_batch(body.input, common, run_now=body.run_now)


@router.get("/tasks/{task_id}")
async def get_task(task_id: int, svc: Services = Depends(get_services)):
    return await svc.targets.get_task(task_id)


@router.patch("/tasks/{task_id}")
async def update_task(task_id: int, body: TaskUpdate, svc: Services = Depends(get_services)):
    return await svc.targets.update_task(task_id, patch_dict(body))


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: int, svc: Services = Depends(get_services)):
    await svc.targets.delete_task(task_id)
    return {"ok": True}


@router.post("/tasks/{task_id}/run")
async def run_task(task_id: int, force: bool = False, svc: Services = Depends(get_services)):
    return await svc.targets.run_task(task_id, force)


@router.post("/prompt-optimize")
async def optimize_prompt(body: OptimizeIn, svc: Services = Depends(get_services)):
    """流式优化提示词：event=delta 增量文本；event=done 最终 {optimized, notes}；event=error。"""

    async def gen():
        buffer = ""
        try:
            async for delta in svc.llm_tasks.optimize_stream(body.prompt):
                buffer += delta
                yield {"event": "delta", "data": json.dumps({"text": delta}, ensure_ascii=False)}
            optimized, notes = svc.llm_tasks.split_optimized(buffer)
            yield {"event": "done", "data": json.dumps({"optimized": optimized, "notes": notes}, ensure_ascii=False)}
        except Exception as exc:  # noqa: BLE001
            yield {"event": "error", "data": json.dumps({"error": str(exc)[:500]}, ensure_ascii=False)}

    return EventSourceResponse(gen())


# ---------- 快捷采集 ----------
@router.post("/collect/quick")
async def quick_collect(body: QuickCollectIn, svc: Services = Depends(get_services)):
    return await svc.targets.quick_collect(body.input)


# ---------- 运行记录 ----------
@router.get("/runs")
async def list_runs(
    status: str | None = None, target_type: str | None = None, target_id: int | None = None,
    limit: int = Query(50, le=500), offset: int = 0, svc: Services = Depends(get_services),
):
    return await svc.targets.list_runs(status=status, target_type=target_type, target_id=target_id, limit=limit, offset=offset)


@router.get("/runs/{run_id}")
async def get_run(run_id: int, svc: Services = Depends(get_services)):
    return await svc.targets.get_run(run_id)


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: int, svc: Services = Depends(get_services)):
    svc.container.verify_broker.cancel_by_run(run_id)
    return {"ok": await svc.queue.cancel(run_id)}


@router.delete("/runs")
async def clear_runs(svc: Services = Depends(get_services)):
    return {"deleted": await svc.targets.clear_runs()}


# ---------- 人工验证 ----------
@router.get("/verifications")
async def list_verifications(svc: Services = Depends(get_services)):
    return svc.container.verify_broker.list_pending()


@router.post("/verifications/{verify_id}/confirm")
async def confirm_verification(verify_id: str, svc: Services = Depends(get_services)):
    return {"ok": svc.container.verify_broker.resolve(verify_id, "continue")}


@router.post("/verifications/{verify_id}/cancel")
async def cancel_verification(verify_id: str, svc: Services = Depends(get_services)):
    return {"ok": svc.container.verify_broker.resolve(verify_id, "cancel")}
