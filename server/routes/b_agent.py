"""Public, run-centric HTTP API for the B Agent workflow."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from modules.b_agent.core import (
    ArtifactStore, EntryMode, IntakeService, PaperRequest, RunStatus, Stage, StateMachine,
)
from modules.b_agent.core.bootstrap import bootstrap_run
from modules.b_agent.core.state_machine import InvalidTransition
from server import TASKS_DIR, check_project
from server.services.b_provider_svc import provider_status
from server.services.b_run_svc import RunAlreadyActive, b_run_coordinator

router = APIRouter()


def _error(status: int, code: str, message: str, **details):
    raise HTTPException(status, {"error": {"code": code, "message": message, "details": details}})


def _project(project: str) -> Path:
    check_project(project)
    root = TASKS_DIR.resolve(); target = (root / project).resolve()
    try: target.relative_to(root)
    except ValueError: _error(400, "B_PROJECT_INVALID", "项目路径越界")
    return target


def _store(project: str) -> ArtifactStore:
    return ArtifactStore(_project(project))


def _state_payload(project: str, run_id: str) -> dict[str, Any]:
    try:
        state = _store(project).load_state(run_id)
    except (OSError, ValueError) as exc:
        _error(404, "B_RUN_NOT_FOUND", f"找不到运行 {run_id}")
    payload = state.model_dump(mode="json")
    payload["active"] = b_run_coordinator.active(project, run_id)
    return payload


class IntakeAnswers(BaseModel):
    has_research_question: bool = False
    has_draft: bool = False
    has_reviews: bool = False
    has_literature: bool = False
    has_outline: bool = False
    has_materials: bool = False
    needs_fact_check_only: bool = False
    paper_type: str = "conceptual"
    target_stage: str = "HANDOFF_TO_C"


class RunCreate(BaseModel):
    request: PaperRequest
    run_id: str | None = None
    start_immediately: bool = False


class Feedback(BaseModel):
    feedback: str = ""
    expected_updated_at: str | None = None
    start_immediately: bool = True


class RejectRequest(Feedback):
    target_stage: Stage
    feedback: str = Field(min_length=1)


class RetryRequest(BaseModel):
    target_stage: Stage | None = None
    start_immediately: bool = True


class RerunRequest(BaseModel):
    target_stage: Stage
    reason: str = Field(min_length=1)
    start_immediately: bool = True


class RunMaterialsUpdate(BaseModel):
    draft_material_id: str | None = None
    literature_material_id: str | None = None
    review_material_ids: list[str] = Field(default_factory=list)
    experiment_material_ids: list[str] = Field(default_factory=list)
    resume_if_ready: bool = True
    start_immediately: bool = False


@router.get("/capabilities")
async def capabilities():
    return {
        "api_version": "1.0",
        "credential_mode": "server_managed",
        "provider": provider_status(),
        "entry_modes": [item.value for item in EntryMode if item != EntryMode.RESUME],
        "paper_types": ["conceptual", "review", "empirical"],
        "target_stages": [item.value for item in Stage],
        "checkpoint_actions": ["approve", "reject", "defer"],
        "figure_types": ["bar", "grouped_bar", "line", "scatter", "heatmap"],
    }


@router.get("/intake/questions")
async def intake_questions():
    return {"version": "1.0", "questions": [
        {"id": "has_research_question", "type": "boolean", "required": True},
        {"id": "has_draft", "type": "boolean", "required": True},
        {"id": "has_reviews", "type": "boolean", "required": True},
        {"id": "has_literature", "type": "boolean", "required": True},
        {"id": "has_outline", "type": "boolean", "required": True},
        {"id": "has_materials", "type": "boolean", "required": True},
        {"id": "needs_fact_check_only", "type": "boolean", "required": True},
        {"id": "paper_type", "type": "enum", "options": ["conceptual", "review", "empirical"]},
    ]}


@router.post("/intake/evaluate")
async def evaluate_intake(body: IntakeAnswers):
    if body.has_reviews:
        mode = EntryMode.FROM_REVIEWS
    elif body.has_draft:
        mode = EntryMode.FROM_DRAFT
    elif body.has_literature:
        mode = EntryMode.FROM_LITERATURE
    elif body.has_outline:
        mode = EntryMode.FROM_OUTLINE
    elif body.has_materials:
        mode = EntryMode.FROM_MATERIALS
    elif body.has_research_question:
        mode = EntryMode.FROM_RESEARCH_QUESTION
    else:
        mode = EntryMode.FROM_TOPIC
    target = Stage.INTEGRITY_AUDIT if body.needs_fact_check_only else Stage(body.target_stage)
    skeleton = PaperRequest(
        topic="待用户填写" if mode == EntryMode.FROM_TOPIC else "",
        research_question="待用户填写" if body.has_research_question else "",
        outline="待用户上传或填写" if body.has_outline else "",
        draft_path="B/materials/draft.pending" if body.has_draft else None,
        literature_path="B/materials/literature.pending" if body.has_literature else None,
        review_paths=["B/materials/review.pending"] if body.has_reviews else [],
        entry_mode=mode, paper_type=body.paper_type, target_stage=target,
    )
    required = IntakeService().required_material_ids(skeleton, mode)
    if mode == EntryMode.FROM_TOPIC:
        required = ["topic", *required]
    if mode == EntryMode.FROM_RESEARCH_QUESTION:
        required = ["research_question", *required]
    return {
        "recommended_profile": {"entry_mode": mode.value, "paper_type": body.paper_type, "target_stage": target.value,
                                "workflow_mode": "full", "interaction_mode": "stage_checkpoints"},
        "required_materials": list(dict.fromkeys(required)), "optional_materials": ["target_venue", "venue_template", "constraints"],
        "supported": True, "warnings": [],
    }


@router.post("/projects/{project}/materials", status_code=201)
async def upload_material(project: str, kind: str = Form(...), file: UploadFile = File(...)):
    root = _project(project) / "B" / "materials"
    root.mkdir(parents=True, exist_ok=True)
    name = Path(file.filename or "material.bin").name
    if name in {"", ".", ".."}:
        _error(400, "B_MATERIAL_INVALID", "文件名无效")
    allowed = {
        "draft": {".json", ".tex"}, "literature": {".json"}, "review_report": {".json"},
        "experimental_results": {".csv", ".xlsx", ".json", ".md"},
        "general": {".json", ".tex", ".csv", ".xlsx", ".md", ".txt", ".pdf", ".docx"},
    }
    if kind not in allowed:
        _error(400, "B_MATERIAL_INVALID", f"未知材料类型: {kind}")
    if Path(name).suffix.lower() not in allowed[kind]:
        _error(400, "B_MATERIAL_INVALID", f"{kind} 不支持 {Path(name).suffix or '无扩展名'} 格式", accepted=sorted(allowed[kind]))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    material_id = f"mat-{stamp}"
    target = root / f"{material_id}-{name}"
    size = 0
    import hashlib
    digest = hashlib.sha256()
    with target.open("wb") as stream:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > 100 * 1024 * 1024:
                target.unlink(missing_ok=True)
                _error(413, "B_MATERIAL_TOO_LARGE", "单个材料不能超过 100 MiB")
            digest.update(chunk); stream.write(chunk)
    if size == 0:
        target.unlink(missing_ok=True)
        _error(400, "B_MATERIAL_INVALID", "材料文件不能为空")
    metadata = {"material_id": material_id, "kind": kind, "filename": name, "media_type": file.content_type,
                "size": size, "sha256": digest.hexdigest(), "path": str(target.relative_to(_project(project))).replace("\\", "/"),
                "status": "validated", "created_at": datetime.now(timezone.utc).isoformat()}
    (root / f"{material_id}.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return metadata


@router.get("/projects/{project}/materials")
async def list_materials(project: str):
    root = _project(project) / "B" / "materials"
    if not root.exists(): return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(root.glob("mat-*.json"))]


@router.delete("/projects/{project}/materials/{material_id}")
async def delete_material(project: str, material_id: str):
    root = _project(project) / "B" / "materials"
    meta = root / f"{material_id}.json"
    if not meta.exists(): _error(404, "B_MATERIAL_NOT_FOUND", "材料不存在")
    data = json.loads(meta.read_text(encoding="utf-8"))
    (_project(project) / data["path"]).unlink(missing_ok=True); meta.unlink()
    return {"deleted": material_id}


@router.post("/projects/{project}/runs", status_code=201)
async def create_run(project: str, body: RunCreate):
    project_dir = _project(project)
    if body.start_immediately and not provider_status()["configured"]:
        _error(503, "B_PROVIDER_UNAVAILABLE", "服务端尚未配置 LLM_API_KEY")
    run_id = body.run_id or datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%S%fZ")
    request = body.request.model_dump(mode="json", exclude_none=True)
    b_dir = project_dir / "B"; b_dir.mkdir(parents=True, exist_ok=True)
    request_path = b_dir / "request.json"
    request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        result = bootstrap_run(project_dir, run_id)
    except FileExistsError:
        _error(409, "B_RUN_ALREADY_EXISTS", f"运行 {run_id} 已存在")
    if body.start_immediately and result["status"] != RunStatus.BLOCKED_BY_MATERIALS.value:
        _start(project, run_id)
    return {**result, "active": b_run_coordinator.active(project, run_id)}


@router.get("/projects/{project}/runs")
async def list_runs(project: str):
    store = _store(project); rows = []
    if store.runs_dir.exists():
        for path in store.runs_dir.glob("*/state.json"):
            try: rows.append(_state_payload(project, path.parent.name))
            except HTTPException: pass
    return sorted(rows, key=lambda x: x["updated_at"], reverse=True)


@router.get("/projects/{project}/runs/{run_id}")
async def get_run(project: str, run_id: str): return _state_payload(project, run_id)


def _material_path(project: str, material_id: str, expected_kind: str) -> str:
    meta = _project(project) / "B" / "materials" / f"{material_id}.json"
    if not meta.is_file(): _error(404, "B_MATERIAL_NOT_FOUND", f"材料 {material_id} 不存在")
    data = json.loads(meta.read_text(encoding="utf-8"))
    if data["kind"] != expected_kind:
        _error(400, "B_MATERIAL_KIND_MISMATCH", f"材料 {material_id} 类型应为 {expected_kind}", actual=data["kind"])
    path = _project(project) / data["path"]
    import hashlib
    if (not path.is_file() or path.stat().st_size != data["size"]
            or hashlib.sha256(path.read_bytes()).hexdigest() != data["sha256"]):
        _error(409, "B_MATERIAL_INTEGRITY_ERROR", f"材料 {material_id} 文件缺失或大小发生变化")
    return data["path"]


@router.post("/projects/{project}/runs/{run_id}/materials")
async def attach_run_materials(project: str, run_id: str, body: RunMaterialsUpdate):
    store = _store(project); state = store.load_state(run_id)
    if b_run_coordinator.active(project, run_id): _error(409, "B_RUN_ALREADY_ACTIVE", "运行正在执行")
    request_path = store.run_dir(run_id) / "request.json"
    request = PaperRequest.model_validate_json(request_path.read_text(encoding="utf-8"))
    update: dict[str, Any] = {}
    if body.draft_material_id: update["draft_path"] = _material_path(project, body.draft_material_id, "draft")
    if body.literature_material_id: update["literature_path"] = _material_path(project, body.literature_material_id, "literature")
    if body.review_material_ids: update["review_paths"] = [_material_path(project, x, "review_report") for x in body.review_material_ids]
    if body.experiment_material_ids: update["experiment_data_paths"] = [_material_path(project, x, "experimental_results") for x in body.experiment_material_ids]
    request = request.model_copy(update=update)
    plan = IntakeService().build_plan(request)
    request_path.write_text(json.dumps(request.model_dump(mode="json", exclude_none=True), ensure_ascii=False, indent=2), encoding="utf-8")
    (store.run_dir(run_id) / "plan.json").write_text(json.dumps(plan.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8")
    if plan.missing_materials:
        state.status = RunStatus.BLOCKED_BY_MATERIALS; state.blocked_reason = "缺少必需材料"; store.save_state(state)
    elif body.resume_if_ready and state.status == RunStatus.BLOCKED_BY_MATERIALS:
        StateMachine(store, run_id).resume()
    if body.start_immediately and store.load_state(run_id).status in {RunStatus.READY, RunStatus.RETRY_PENDING}: _start(project, run_id)
    return {"run": _state_payload(project, run_id), "plan": plan.model_dump(mode="json")}


def _start(project: str, run_id: str):
    if not provider_status()["configured"]:
        _error(503, "B_PROVIDER_UNAVAILABLE", "服务端尚未配置 LLM_API_KEY")
    state = _store(project).load_state(run_id)
    if state.status not in {RunStatus.READY, RunStatus.RETRY_PENDING}:
        _error(409, "B_RUN_INVALID_TRANSITION", f"状态 {state.status.value} 不能启动", current_status=state.status.value)
    try: b_run_coordinator.start(project, _project(project), run_id)
    except RunAlreadyActive as exc: _error(409, "B_RUN_ALREADY_ACTIVE", str(exc))


@router.post("/projects/{project}/runs/{run_id}/start", status_code=202)
async def start_run(project: str, run_id: str):
    _start(project, run_id); return _state_payload(project, run_id)


@router.post("/projects/{project}/runs/{run_id}/pause")
async def pause_run(project: str, run_id: str, body: Feedback):
    if b_run_coordinator.active(project, run_id):
        _error(409, "B_RUN_BUSY", "当前阶段正在执行；只能在阶段边界暂停")
    try: StateMachine(_store(project), run_id).pause(body.feedback or None)
    except (InvalidTransition, ValueError) as exc: _error(409, "B_RUN_INVALID_TRANSITION", str(exc))
    return _state_payload(project, run_id)


@router.post("/projects/{project}/runs/{run_id}/resume")
async def resume_run(project: str, run_id: str, body: Feedback):
    if b_run_coordinator.active(project, run_id): _error(409, "B_RUN_ALREADY_ACTIVE", "运行已在执行")
    try: StateMachine(_store(project), run_id).resume()
    except (InvalidTransition, ValueError) as exc: _error(409, "B_RUN_INVALID_TRANSITION", str(exc))
    if body.start_immediately: _start(project, run_id)
    return _state_payload(project, run_id)


@router.post("/projects/{project}/runs/{run_id}/retry")
async def retry_run(project: str, run_id: str, body: RetryRequest):
    try: StateMachine(_store(project), run_id).retry(body.target_stage)
    except (InvalidTransition, ValueError) as exc: _error(409, "B_RUN_INVALID_TRANSITION", str(exc))
    if body.start_immediately: _start(project, run_id)
    return _state_payload(project, run_id)


@router.post("/projects/{project}/runs/{run_id}/rerun")
async def rerun(project: str, run_id: str, body: RerunRequest):
    if b_run_coordinator.active(project, run_id): _error(409, "B_RUN_ALREADY_ACTIVE", "运行已在执行")
    try: StateMachine(_store(project), run_id).rerun_from(body.target_stage, body.reason)
    except (InvalidTransition, ValueError) as exc: _error(409, "B_RUN_INVALID_TRANSITION", str(exc))
    if body.start_immediately: _start(project, run_id)
    return _state_payload(project, run_id)


def _checkpoint(project: str, run_id: str):
    store = _store(project); state = store.load_state(run_id)
    if state.status != RunStatus.WAITING_HUMAN_APPROVAL:
        _error(409, "B_CHECKPOINT_NOT_ACTIONABLE", "当前没有等待处理的检查点")
    return store, state, store.load_artifact(run_id, "human_checkpoint")


@router.get("/projects/{project}/runs/{run_id}/checkpoint")
async def get_checkpoint(project: str, run_id: str):
    store, state, payload = _checkpoint(project, run_id)
    return {"run_id": run_id, "state_version": state.updated_at.isoformat(), "checkpoint": payload}


def _check_version(state, expected):
    if expected:
        stored = state.updated_at.isoformat().replace("Z", "+00:00")
        expected = expected.replace("Z", "+00:00")
        if stored != expected:
            _error(409, "B_CHECKPOINT_STALE", "检查点已被其他操作更新", current_updated_at=state.updated_at.isoformat())


@router.post("/projects/{project}/runs/{run_id}/checkpoint/approve")
async def approve_checkpoint(project: str, run_id: str, body: Feedback):
    store, state, _ = _checkpoint(project, run_id); _check_version(state, body.expected_updated_at)
    StateMachine(store, run_id).approve(body.feedback or None)
    # 唤醒在检查点等待的 asyncio 任务，不重新启动
    woken = b_run_coordinator.signal(project, run_id)
    if not woken and body.start_immediately:
        # 没有等待的任务（退化路径），回退到旧行为
        _start(project, run_id)
    return _state_payload(project, run_id)


@router.post("/projects/{project}/runs/{run_id}/checkpoint/reject")
async def reject_checkpoint(project: str, run_id: str, body: RejectRequest):
    store, state, _ = _checkpoint(project, run_id); _check_version(state, body.expected_updated_at)
    try: StateMachine(store, run_id).reject(body.target_stage, body.feedback)
    except (InvalidTransition, ValueError) as exc: _error(409, "B_RUN_INVALID_TRANSITION", str(exc))
    # 唤醒在检查点等待的 asyncio 任务，不重新启动
    woken = b_run_coordinator.signal(project, run_id)
    if not woken and body.start_immediately:
        _start(project, run_id)
    return _state_payload(project, run_id)


@router.post("/projects/{project}/runs/{run_id}/checkpoint/defer")
async def defer_checkpoint(project: str, run_id: str, body: Feedback):
    store, state, _ = _checkpoint(project, run_id); _check_version(state, body.expected_updated_at)
    from modules.b_agent.core import RunEvent
    store.append_event(RunEvent(event_type="human_checkpoint_deferred", run_id=run_id, stage=state.current_stage,
                                status=state.status, details={"feedback": body.feedback}))
    return _state_payload(project, run_id)


@router.get("/projects/{project}/runs/{run_id}/events")
async def events(project: str, run_id: str, after: int = Query(0, ge=0), follow: bool = True):
    _state_payload(project, run_id)
    HEARTBEAT_INTERVAL = 15  # 秒

    async def stream():
        cursor = after
        idle = 0
        last_heartbeat = 0.0
        import time
        while True:
            batch = b_run_coordinator.read_events(_project(project), run_id, cursor)
            for item in batch:
                cursor = item["event_id"]
                yield f"id: {cursor}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
            if not follow:
                break

            state = _store(project).load_state(run_id)
            now = time.monotonic()

            if not b_run_coordinator.active(project, run_id) and state.status not in {RunStatus.RUNNING, RunStatus.VALIDATING}:
                idle += 1
                if idle >= 2:
                    break
            else:
                idle = 0
                # 任务存活但等待检查点（无新事件）时发心跳保活
                if now - last_heartbeat >= HEARTBEAT_INTERVAL:
                    yield ": heartbeat\n\n"
                    last_heartbeat = now

            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/projects/{project}/runs/{run_id}/artifacts")
async def list_artifacts(project: str, run_id: str):
    state = _store(project).load_state(run_id)
    return [{"name": name, "latest_version": version, "content_type": "application/json"}
            for name, version in sorted(state.artifact_versions.items())]


@router.get("/projects/{project}/runs/{run_id}/artifacts/{name}")
async def get_artifact(project: str, run_id: str, name: str, version: int | None = Query(None, ge=1)):
    try: payload = _store(project).load_artifact(run_id, name, version)
    except (OSError, ValueError) as exc: _error(404, "B_ARTIFACT_NOT_FOUND", str(exc))
    state = _store(project).load_state(run_id)
    return {"name": name, "version": version or state.artifact_versions.get(name), "payload": payload}


@router.get("/projects/{project}/runs/{run_id}/paper/sections")
async def sections(project: str, run_id: str):
    store = _store(project)
    for artifact in ("revised_paper", "paper_draft"):
        if artifact in store.load_state(run_id).artifact_versions:
            paper = store.load_artifact(run_id, artifact); paper = paper.get("paper", paper)
            return [{"section_id": x["section_id"], "filename": x["filename"], "content": x["content"]} for x in paper["sections"]]
    _error(404, "B_ARTIFACT_NOT_FOUND", "运行尚未生成论文章节")


@router.get("/projects/{project}/runs/{run_id}/figures")
async def figures(project: str, run_id: str):
    store = _store(project); state = store.load_state(run_id)
    return store.load_artifact(run_id, "figure_assets") if "figure_assets" in state.artifact_versions else {"assets": []}


@router.get("/projects/{project}/runs/{run_id}/figures/{figure_id}/content")
async def figure_content(project: str, run_id: str, figure_id: str):
    path = _store(project).run_dir(run_id) / "figure_assets" / f"{figure_id}.png"
    if not path.is_file(): _error(404, "B_FIGURE_NOT_FOUND", "图表不存在")
    return FileResponse(path, media_type="image/png", filename=path.name)


@router.get("/projects/{project}/runs/{run_id}/compile/report")
async def compile_report(project: str, run_id: str):
    store = _store(project); state = store.load_state(run_id)
    if "compile_report" not in state.artifact_versions: _error(404, "B_ARTIFACT_NOT_FOUND", "最终编译报告尚未生成")
    return store.load_artifact(run_id, "compile_report")


@router.get("/projects/{project}/runs/{run_id}/paper/pdf")
async def paper_pdf(project: str, run_id: str):
    root = _project(project); run = _store(project).run_dir(run_id)
    candidates = [run / "revised_files" / "build" / "main.pdf", run / "paper_files" / "build" / "main.pdf",
                  root / "build" / "main.pdf", run / "handoff" / "paper.pdf"]
    path = next((p for p in candidates if p.is_file()), None)
    if path is None: _error(404, "B_PDF_NOT_FOUND", "PDF 尚未生成")
    return FileResponse(path, media_type="application/pdf", filename=f"{run_id}.pdf")


@router.get("/projects/{project}/runs/{run_id}/handoff")
async def handoff(project: str, run_id: str):
    path = _store(project).run_dir(run_id) / "handoff" / "handoff_to_c.json"
    if not path.is_file(): _error(404, "B_HANDOFF_NOT_FOUND", "handoff 尚未生成")
    return json.loads(path.read_text(encoding="utf-8"))
