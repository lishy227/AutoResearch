"""从自包含技能目录加载清单、指令和契约。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

from .models import SkillDefinition, SkillExecutionError, SkillManifest


FRONTMATTER = re.compile(r"\A---\s*\n(?P<meta>.*?)\n---\s*\n(?P<body>.*)\Z", re.DOTALL)


class SkillRegistry:
    def __init__(self, skills_root: str | Path):
        self.skills_root = Path(skills_root).resolve()
        self._skills: dict[str, SkillDefinition] = {}

    def discover(self, *, refresh: bool = False) -> list[SkillDefinition]:
        if self._skills and not refresh:
            return list(self._skills.values())
        found: dict[str, SkillDefinition] = {}
        if not self.skills_root.exists():
            return []
        for manifest_path in sorted(self.skills_root.glob("*/skill.json")):
            skill = self._load_dir(manifest_path.parent)
            if skill.id in found:
                raise SkillExecutionError(f"技能 ID 重复: {skill.id}")
            found[skill.id] = skill
        for skill in found.values():
            missing = set(skill.manifest.dependencies) - set(found)
            if missing:
                raise SkillExecutionError(
                    f"技能 {skill.id} 声明了不存在的依赖: {', '.join(sorted(missing))}"
                )
        self._skills = found
        return list(found.values())

    def load(self, skill_id: str) -> SkillDefinition:
        if not self._skills:
            self.discover()
        try:
            return self._skills[skill_id]
        except KeyError as exc:
            raise SkillExecutionError(f"未找到技能: {skill_id}") from exc

    def _load_dir(self, root: Path) -> SkillDefinition:
        manifest = SkillManifest.model_validate_json((root / "skill.json").read_text(encoding="utf-8"))
        if root.name != manifest.id:
            raise SkillExecutionError(f"技能目录名 {root.name} 必须等于清单 ID {manifest.id}")
        skill_md = root / "SKILL.md"
        if not skill_md.exists():
            raise SkillExecutionError(f"技能缺少 SKILL.md: {manifest.id}")
        instructions = self._parse_skill_md(skill_md, manifest.id)
        input_schema = self._load_schema(root, manifest.input_contract)
        output_schema = self._load_schema(root, manifest.output_contract)
        system_prompt = ""
        if manifest.system_prompt:
            system_prompt = self._safe_child(root, manifest.system_prompt).read_text(encoding="utf-8")
        for validator in manifest.validators:
            # 清单可声明验证器，但 Runtime 只允许显式注册的同名实现。
            if not validator.strip():
                raise SkillExecutionError(f"{manifest.id} 包含空验证器名称")
        return SkillDefinition(
            manifest=manifest,
            root=root,
            instructions=instructions,
            input_schema=input_schema,
            output_schema=output_schema,
            system_prompt=system_prompt,
        )

    def _load_schema(self, root: Path, relative: str) -> dict:
        path = self._safe_child(root, relative)
        schema = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        return schema

    @staticmethod
    def _parse_skill_md(path: Path, expected_name: str) -> str:
        content = path.read_text(encoding="utf-8")
        match = FRONTMATTER.match(content)
        if not match:
            raise SkillExecutionError(f"SKILL.md 缺少有效 YAML frontmatter: {expected_name}")
        name_match = re.search(r"(?m)^name:\s*([^\s]+)\s*$", match.group("meta"))
        if not name_match or name_match.group(1) != expected_name:
            raise SkillExecutionError(f"SKILL.md name 必须等于 {expected_name}")
        body = match.group("body").strip()
        if not body:
            raise SkillExecutionError(f"SKILL.md 指令为空: {expected_name}")
        return body

    @staticmethod
    def _safe_child(root: Path, relative: str) -> Path:
        path = (root / relative).resolve()
        if not path.is_relative_to(root.resolve()):
            raise SkillExecutionError(f"技能路径越界: {relative}")
        if not path.is_file():
            raise SkillExecutionError(f"技能文件不存在: {relative}")
        return path
