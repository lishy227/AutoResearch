"""运行目录、版本化产物和只追加事件日志。"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .models import RunEvent, RunState, RunStatus, Stage, utc_now


SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class ArtifactStore:
    def __init__(self, paper_dir: str | Path):
        self.paper_dir = Path(paper_dir).resolve()
        self.runs_dir = self.paper_dir / "B" / "runs"

    def create_run(self, run_id: str, request: dict[str, Any], target_stage: Stage) -> RunState:
        run_dir = self.run_dir(run_id)
        if run_dir.exists():
            raise FileExistsError(f"run 已存在: {run_id}")
        for name in ("artifacts", "prompts", "model_calls", "handoff"):
            (run_dir / name).mkdir(parents=True, exist_ok=True)
        self._write_json(run_dir / "request.json", request)
        state = RunState(run_id=run_id, target_stage=target_stage, status=RunStatus.PENDING)
        self.save_state(state)
        self.append_event(RunEvent(event_type="run_created", run_id=run_id, stage=Stage.INTAKE, status=state.status))
        return state

    def run_dir(self, run_id: str) -> Path:
        if not SAFE_ID.fullmatch(run_id):
            raise ValueError("run_id 只能包含字母、数字、点、下划线和连字符")
        return self.runs_dir / run_id

    def save_state(self, state: RunState) -> None:
        state.updated_at = utc_now()
        self._write_json(self.run_dir(state.run_id) / "state.json", state.model_dump(mode="json"))

    def load_state(self, run_id: str) -> RunState:
        return RunState.model_validate_json((self.run_dir(run_id) / "state.json").read_text(encoding="utf-8"))

    def save_artifact(self, run_id: str, name: str, payload: Any) -> Path:
        if not SAFE_ID.fullmatch(name):
            raise ValueError("artifact 名称不安全")
        state = self.load_state(run_id)
        version = state.artifact_versions.get(name, 0) + 1
        path = self.run_dir(run_id) / "artifacts" / f"{name}.v{version}.json"
        self._write_json(path, payload)
        state.artifact_versions[name] = version
        self.save_state(state)
        return path

    def load_artifact(self, run_id: str, name: str, version: int | None = None) -> Any:
        if not SAFE_ID.fullmatch(name):
            raise ValueError("artifact 名称不安全")
        state = self.load_state(run_id)
        selected = version or state.artifact_versions.get(name)
        if selected is None:
            raise FileNotFoundError(f"产物不存在: {name}")
        path = self.run_dir(run_id) / "artifacts" / f"{name}.v{selected}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def save_model_call(self, run_id: str, call_id: str, payload: Any) -> Path:
        if not SAFE_ID.fullmatch(call_id):
            raise ValueError("call_id 不安全")
        path = self.run_dir(run_id) / "model_calls" / f"{call_id}.json"
        if path.exists():
            raise FileExistsError(f"模型调用记录已存在: {call_id}")
        self._write_json(path, payload)
        return path

    def save_prompt(self, run_id: str, call_id: str, prompt: str) -> Path:
        if not SAFE_ID.fullmatch(call_id):
            raise ValueError("call_id 不安全")
        path = self.run_dir(run_id) / "prompts" / f"{call_id}.txt"
        if path.exists():
            raise FileExistsError(f"Prompt 记录已存在: {call_id}")
        path.write_text(prompt, encoding="utf-8", newline="\n")
        return path

    def append_event(self, event: RunEvent) -> None:
        path = self.run_dir(event.run_id) / "events.jsonl"
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(event.model_dump_json() + "\n")

    @staticmethod
    def _write_json(path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(temp_name, path)
        except Exception:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise
