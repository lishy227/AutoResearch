"""
loader.py — 从磁盘加载 nature-skills 的 SKILL.md + manifest.yaml

职责:
  1. 扫描 skills 目录，发现所有 nature-* 技能
  2. 解析 SKILL.md 的 YAML frontmatter
  3. 解析 manifest.yaml 的轴定义
  4. 统一返回 SkillDef
"""

from __future__ import annotations

import re
import logging
from pathlib import Path
from typing import Optional

from .schema import (
    SkillDef,
    ManifestAxes,
    AxisDef,
)

logger = logging.getLogger("autoresearch.nature_skills.loader")


# ── YAML frontmatter 解析（不依赖 yaml 库）───────────────


def _parse_frontmatter(text: str) -> dict:
    """从 SKILL.md 中提取 YAML frontmatter。

    只支持简单 key: value / key: >- 形式的 frontmatter。
    返回 dict，空/解析失败返回 {}。
    """
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    if not m:
        return {}
    raw = m.group(1)
    result: dict = {}
    current_key: Optional[str] = None
    current_lines: list[str] = []

    def _flush():
        if current_key and current_lines:
            val = "\n".join(current_lines).strip()
            val = re.sub(r"^>\-\s*\n", "", val).strip()
            result[current_key] = val

    for line in raw.split("\n"):
        kv_match = re.match(r"(\w[\w-]*)\s*:\s*(.*)", line)
        if kv_match:
            _flush()
            current_key = kv_match.group(1)
            rest = kv_match.group(2).strip()
            if rest:
                current_lines = [rest]
            else:
                current_lines = []
        elif current_key and line.strip():
            current_lines.append(line.strip())
        else:
            _flush()
            current_key = None
            current_lines = []

    _flush()
    return result


# ── 缩进块解析（用于嵌套 YAML 结构）─────────────────────


def _extract_block(text: str, key: str, start_idx: int = 0) -> str | None:
    """提取 YAML 顶层 key 的块内容（基于缩进）。

    例: 从 "axes:\\n  paper_type:\\n    values:..." 中提取 "  paper_type:\\n    values:..."
    """
    pattern = re.compile(rf"^{key}:\s*$", re.MULTILINE)
    m = pattern.search(text, start_idx)
    if not m:
        return None

    lines = text[m.end():].split("\n")
    block_lines = []
    base_indent = None

    for line in lines:
        if not line.strip() or line.strip().startswith("#"):
            block_lines.append(line)
            continue
        indent = len(line) - len(line.lstrip())
        if base_indent is None:
            base_indent = indent
            block_lines.append(line)
        elif indent >= base_indent:
            block_lines.append(line)
        else:
            break

    return "\n".join(block_lines) if block_lines else None


def _collect_multiline(lines: list[str], start: int) -> str:
    """收集多行文本（缩进内容）直到缩进降级。"""
    if start >= len(lines):
        return ""
    base_indent = len(lines[start]) - len(lines[start].lstrip()) if lines[start].strip() else 4
    parts = []
    for k in range(start, len(lines)):
        line = lines[k]
        if not line.strip() or line.strip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent < base_indent:
            break
        parts.append(line.strip())
    return " ".join(parts) if parts else ""


# ── manifest.yaml 解析 ──────────────────────────────────


def _parse_manifest(text: str) -> ManifestAxes:
    """解析 manifest.yaml 的 axes 定义。

    处理两种格式:
      简单:  values: [a, b, c]
      Router: values: {a: path/to/file.md, b: path/to/other.md}
    """
    axes = ManifestAxes()

    # ── always_load ──
    al_block = _extract_block(text, "always_load")
    if al_block:
        axes.always_load = [
            line.strip().lstrip("-").strip().strip('"').strip("'")
            for line in al_block.split("\n")
            if line.strip().startswith("-")
        ]

    # ── 提取 axes 区块 ──
    axes_block = _extract_block(text, "axes")
    if axes_block is None:
        return axes

    lines = axes_block.split("\n")
    i = 0
    KNOWN_AXES = {
        "paper_type", "section", "language", "journal",
        "workflow", "task", "intent", "focus", "topic",
    }

    while i < len(lines):
        line = lines[i]
        # 匹配 "  paper_type:" (2 空格缩进的轴名)
        m = re.match(r"^  (\w[\w-]*):\s*$", line)
        if not m or m.group(1) in ("name", "version", "description",
                                    "always_load", "references"):
            i += 1
            continue

        axis_name = m.group(1)

        # 开始解析这个轴的子字段
        val_names: list[str] = []
        val_files: dict[str, list[str]] = {}
        default_val = ""
        detect_val = ""
        in_values_dict = False
        j = i + 1

        while j < len(lines):
            sub = lines[j]
            stripped = sub.strip()
            indent = len(sub) - len(sub.lstrip())

            # 缩进回到 2 或更少 → 下一个轴开始 (除非是 values/files 的子行)
            if stripped and indent <= 2 and ":" in stripped:
                nxt = stripped.rstrip(":")
                if nxt in KNOWN_AXES and indent == 2:
                    break
                # values:/files:/detect:/default: 不是轴名，继续
                if nxt not in ("values", "files", "detect", "default", "multi"):
                    break

            # values: [a, b] 列表格式
            vm = re.match(r"^  \w:\s*values:\s*\[(.*)\]$", sub)
            if not vm:
                vm = re.match(r"^\s+values:\s*\[(.*)\]$", sub)
            if vm:
                val_names = [
                    v.strip().strip("'\"").strip("'\"")
                    for v in vm.group(1).split(",") if v.strip()
                ]
                j += 1
                continue

            # values: 字典格式（换行后 key: path）
            vm2 = re.match(r"^\s+values:\s*$", sub)
            if vm2:
                in_values_dict = True
                j += 1
                continue

            # 字典值: "      research: static/fragments/..."
            if in_values_dict:
                kv = re.match(r"^\s{6,}(\w[\w-]*):\s+(.+)$", sub) or \
                     re.match(r"^\s{4,}(\w[\w-]*):\s+(.+)$", sub)
                if kv:
                    key = kv.group(1)
                    path = kv.group(2).strip().strip('"').strip("'")
                    val_files.setdefault(key, []).append(path)
                    val_names.append(key)
                    j += 1
                    continue
                elif stripped and not stripped.startswith("#"):
                    in_values_dict = False

            # detect 行
            dm = re.match(r"^\s+detect:\s*(.*)$", sub)
            if dm:
                raw = dm.group(1).strip().strip('"').strip("'")
                if raw == "" or raw == "|":
                    detect_val = _collect_multiline(lines, j + 1)
                else:
                    detect_val = raw
                j += 1
                continue

            # default 行
            dm2 = re.match(r"^\s+default:\s*(.+)$", sub)
            if dm2:
                default_val = dm2.group(1).strip().strip('"').strip("'")
                j += 1
                continue

            j += 1

        if val_names or val_files:
            vals = val_names if val_names else list(val_files.keys())
            files = val_files if val_files else {v: [] for v in vals}
            ad = AxisDef(
                name=axis_name,
                values=vals or [],
                default=default_val or (vals[0] if vals else ""),
                detect=detect_val,
                files=files,
            )
            axes.axes[axis_name] = ad

        i = j

    return axes


# ── 公开接口 ─────────────────────────────────────────────


def discover_skills(skills_dir: str | Path) -> list[str]:
    """扫描 skills/ 目录，返回所有 nature-* 技能名称列表。"""
    base = Path(skills_dir)
    if not base.is_dir():
        return []
    names = []
    for entry in sorted(base.iterdir()):
        if entry.is_dir() and entry.name.startswith("nature-"):
            if (entry / "SKILL.md").exists():
                names.append(entry.name)
    return names


def load_skill(skill_name: str, skills_dir: str | Path) -> SkillDef:
    """加载一个 nature-skill 的完整定义。

    Args:
        skill_name: "nature-polishing" 或短名 "polishing"
        skills_dir: skills/ 根目录

    Returns:
        SkillDef 实例

    Raises:
        FileNotFoundError: skill 不存在或 SKILL.md 缺失
    """
    base = Path(skills_dir)

    # 匹配技能目录
    skill_dir = base / skill_name
    if not skill_dir.is_dir():
        prefixed = base / f"nature-{skill_name.removeprefix('nature-')}"
        if prefixed.is_dir():
            skill_dir = prefixed
        else:
            candidates = [d for d in base.iterdir()
                          if d.is_dir() and d.name.startswith("nature-")]
            for c in candidates:
                if skill_name in c.name:
                    skill_dir = c
                    break
            else:
                raise FileNotFoundError(
                    f"Skill '{skill_name}' not found in {base}. "
                    f"Available: {', '.join(discover_skills(skills_dir))}"
                )

    # 读 SKILL.md
    skill_md_path = skill_dir / "SKILL.md"
    if not skill_md_path.exists():
        raise FileNotFoundError(f"{skill_md_path} not found")
    skill_md = skill_md_path.read_text(encoding="utf-8", errors="replace")

    # 解析 frontmatter
    meta = _parse_frontmatter(skill_md)
    name = meta.get("name", skill_dir.name)
    description = meta.get("description", "")
    version = meta.get("version", "")
    author = meta.get("author", "")

    # 读 manifest.yaml
    manifest_path = skill_dir / "manifest.yaml"
    manifest_text = ""
    axes = ManifestAxes()
    if manifest_path.exists():
        manifest_text = manifest_path.read_text(encoding="utf-8", errors="replace")
        axes = _parse_manifest(manifest_text)

    # 兜底: 有 static/ 但 manifest 未解析出轴 → 全量加载 static/
    if not axes.axes and (skill_dir / "static").is_dir():
        static_dir = skill_dir / "static"
        axes.always_load = [
            str(p.relative_to(skill_dir))
            for p in sorted(static_dir.rglob("*"))
            if p.is_file() and p.suffix in (".md", ".yaml", ".json", ".txt")
        ]

    return SkillDef(
        name=name,
        description=description,
        version=version,
        author=author,
        skill_dir=str(skill_dir.resolve()),
        axes=axes,
        skill_md_content=skill_md,
        manifest_content=manifest_text,
    )
