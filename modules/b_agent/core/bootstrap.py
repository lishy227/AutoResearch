"""把现有 B/request.json 转成首个可恢复运行。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .artifacts import ArtifactStore
from .intake import IntakeService
from .models import PaperRequest, RunEvent, RunStatus, Stage


def bootstrap_run(paper_dir: str | Path, run_id: str | None = None) -> dict:
    paper_dir = Path(paper_dir)
    raw = json.loads((paper_dir / "B" / "request.json").read_text(encoding="utf-8"))
    request = PaperRequest.model_validate(raw)
    plan = IntakeService().build_plan(request)
    run_id = run_id or datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%SZ")
    store = ArtifactStore(paper_dir)
    state = store.create_run(run_id, request.model_dump(mode="json", exclude_none=True), request.target_stage)
    store._write_json(store.run_dir(run_id) / "plan.json", plan.model_dump(mode="json"))
    state.status = RunStatus.BLOCKED_BY_MATERIALS if plan.missing_materials else RunStatus.READY
    if plan.execution_plan:
        state.current_stage = plan.execution_plan[0]
    state.blocked_reason = "缺少必需材料" if plan.missing_materials else None
    store.save_state(state)
    store.append_event(
        RunEvent(
            event_type="intake_validated",
            run_id=run_id,
            stage=Stage.INTAKE,
            status=state.status,
            details={"missing_materials": [item.material_id for item in plan.missing_materials]},
        )
    )
    return {"run_id": run_id, "status": state.status.value, "plan": plan.model_dump(mode="json")}
