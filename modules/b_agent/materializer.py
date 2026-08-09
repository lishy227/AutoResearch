"""把模型产生的结构化论文安全地物化为文件。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .core.artifacts import SAFE_ID, ArtifactStore
from .figures import copy_figure_assets


class PaperMaterializer:
    def __init__(self, store: ArtifactStore, run_id: str):
        self.store = store
        self.run_id = run_id

    def write_draft(self, paper: dict[str, Any], directory_name: str = "paper_files") -> Path:
        root = self.store.run_dir(self.run_id) / directory_name
        sections = root / "sections"
        sections.mkdir(parents=True, exist_ok=True)
        copy_figure_assets(self.store.run_dir(self.run_id) / "figure_assets", root / "figures")
        main_tex = self._main_tex_with_section_paths(paper)
        (root / "main.tex").write_text(main_tex, encoding="utf-8", newline="\n")
        (root / "refs.bib").write_text(paper.get("refs_bib", ""), encoding="utf-8", newline="\n")
        for section in paper["sections"]:
            filename = section["filename"]
            if Path(filename).name != filename or not filename.endswith(".tex"):
                raise ValueError(f"不安全的章节文件名: {filename}")
            content = self._section_with_figure_paths(str(section["content"]))
            (sections / filename).write_text(content, encoding="utf-8", newline="\n")
        return root

    def write_handoff(self, paper: dict[str, Any], manifest: dict[str, Any], artifacts: dict[str, Any]) -> Path:
        draft_dir = self.write_draft(paper, "handoff")
        main = draft_dir / "main.tex"
        main.replace(draft_dir / "paper.tex")
        (draft_dir / "paper.json").write_text(
            json.dumps(paper, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        for name, payload in artifacts.items():
            if not SAFE_ID.fullmatch(name):
                raise ValueError(f"不安全的 handoff 产物名: {name}")
            (draft_dir / f"{name}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
            )
        (draft_dir / "handoff_to_c.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        return draft_dir

    def publish_to_project(self, paper: dict[str, Any], *, mode: str = "append") -> list[str]:
        """最终门禁通过后将 B 的产出发布到 B/publish/ 下，不污染项目根目录。"""
        root = self.store.paper_dir / "B" / "publish"
        sections = root / "sections"
        sections.mkdir(parents=True, exist_ok=True)
        copy_figure_assets(self.store.run_dir(self.run_id) / "figure_assets", root / "figures")
        if mode == "overwrite":
            for old in sections.glob("*.tex"):
                old.unlink()
        written = ["main.tex", "refs.bib"]
        main_tex = self._main_tex_with_section_paths(paper)
        (root / "main.tex").write_text(main_tex, encoding="utf-8", newline="\n")
        (root / "refs.bib").write_text(paper.get("refs_bib", ""), encoding="utf-8", newline="\n")
        for section in paper["sections"]:
            filename = section["filename"]
            if Path(filename).name != filename or not filename.endswith(".tex"):
                raise ValueError(f"不安全的章节文件名: {filename}")
            content = self._section_with_figure_paths(str(section["content"]))
            (sections / filename).write_text(content, encoding="utf-8", newline="\n")
            written.append(f"sections/{filename}")
        from autolib.project_sync import sync_main_tex
        sync_main_tex(root)
        return written

    @staticmethod
    def _section_with_figure_paths(content: str) -> str:
        """Store all generated assets in figures/ and keep LaTeX paths aligned."""
        pattern = r"\\includegraphics(?P<options>\[[^]]*\])?\{(?P<path>[^}]+)\}"
        def replace(match: re.Match[str]) -> str:
            raw = match.group("path")
            path = Path(raw)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"Unsafe figure path: {raw}")
            normalized = raw if path.parts and path.parts[0] == "figures" else f"figures/{path.name}"
            return f"\\includegraphics{match.group('options') or ''}{{{normalized}}}"
        return re.sub(pattern, replace, content)

    @staticmethod
    def _main_tex_with_section_paths(paper: dict[str, Any]) -> str:
        """Keep main.tex references consistent with files stored in sections/."""
        main_tex = str(paper["main_tex"])
        for section in paper["sections"]:
            filename = str(section["filename"])
            if Path(filename).name != filename or not filename.endswith(".tex"):
                raise ValueError(f"Unsafe section filename: {filename}")
            stem = filename[:-4]
            # Accept model output with or without the extension, but do not
            # rewrite an already-correct sections/ reference.
            pattern = rf"\\(input|include)\{{(?:\./)?{re.escape(stem)}(?:\.tex)?\}}"
            main_tex = re.sub(
                pattern,
                lambda match: rf"\{match.group(1)}{{sections/{stem}}}",
                main_tex,
            )
        return main_tex
