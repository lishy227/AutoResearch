"""Safe, deterministic rendering and integrity checks for paper figures."""

from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path
from typing import Any


SAFE_FIGURE_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
GRAPHICS = re.compile(r"\\includegraphics(?:\[[^]]*\])?\{([^}]+)\}")
ASPECT_SIZES = {
    "1:1": (3.4, 3.4), "3:2": (5.1, 3.4), "4:3": (4.0, 3.0),
    "5:4": (4.5, 3.6), "16:9": (5.5, 3.09), "21:9": (7.0, 3.0),
}
PALETTE = ["#2060cc", "#cc3030", "#208040", "#cc7020", "#8040cc", "#666666"]


class FigureError(RuntimeError):
    pass


class FigureRenderer:
    """Render declarative plot specs; never execute model-generated code."""

    def render_all(self, specs: dict[str, Any], output_dir: Path) -> dict[str, Any]:
        output_dir.mkdir(parents=True, exist_ok=True)
        expected: set[str] = set()
        assets: list[dict[str, Any]] = []
        for spec in specs.get("figures", []):
            figure_id = str(spec["figure_id"])
            if not SAFE_FIGURE_ID.fullmatch(figure_id):
                raise FigureError(f"Unsafe figure_id: {figure_id}")
            filename = str(spec["filename"])
            if Path(filename).name != filename or filename != f"{figure_id}.png":
                raise FigureError(f"Figure filename must be {figure_id}.png")
            if filename in expected:
                raise FigureError(f"Duplicate figure filename: {filename}")
            expected.add(filename)
            target = output_dir / filename
            self._render(spec, target)
            assets.append(self._asset_record(spec, target))
        for old in output_dir.glob("*.png"):
            if old.name not in expected:
                old.unlink()
        return {"assets": assets}

    @staticmethod
    def _render(spec: dict[str, Any], target: Path) -> None:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            import numpy as np
        except ImportError as exc:
            raise FigureError("Rendering figures requires matplotlib and numpy") from exc

        plt.rcParams.update({
            "font.size": 8, "axes.titlesize": 9, "axes.labelsize": 8,
            "legend.fontsize": 7, "figure.dpi": 300, "savefig.dpi": 300,
            "savefig.bbox": "tight", "savefig.pad_inches": 0.08,
        })
        chart_type = spec["type"]
        fig, ax = plt.subplots(figsize=ASPECT_SIZES[spec["aspect_ratio"]])
        series = spec.get("series", [])
        labels = spec.get("x_labels", [])

        if chart_type == "bar":
            values = series[0]["y"]
            x = np.arange(len(values))
            ax.bar(x, values, color=PALETTE[0])
            ax.set_xticks(x, labels)
        elif chart_type == "grouped_bar":
            x = np.arange(len(labels)); width = 0.8 / len(series)
            for index, item in enumerate(series):
                offset = (index - (len(series) - 1) / 2) * width
                ax.bar(x + offset, item["y"], width, label=item["name"], color=PALETTE[index % len(PALETTE)])
            ax.set_xticks(x, labels); ax.legend(loc=spec.get("legend_loc", "best"))
        elif chart_type in {"line", "scatter"}:
            for index, item in enumerate(series):
                x = item.get("x") or list(range(len(item["y"])))
                if chart_type == "line":
                    ax.plot(x, item["y"], label=item["name"], color=PALETTE[index % len(PALETTE)])
                else:
                    ax.scatter(x, item["y"], label=item["name"], color=PALETTE[index % len(PALETTE)])
            if any(item.get("name") for item in series): ax.legend(loc=spec.get("legend_loc", "best"))
        elif chart_type == "heatmap":
            image = ax.imshow(spec["matrix"], cmap="Blues", aspect="auto")
            ax.set_xticks(range(len(labels)), labels)
            y_labels = spec.get("y_labels", [])
            ax.set_yticks(range(len(y_labels)), y_labels)
            fig.colorbar(image, ax=ax, fraction=0.04, pad=0.02)
        else:
            raise FigureError(f"Unsupported chart type: {chart_type}")

        ax.set_title(spec["title"])
        if spec.get("xlabel"): ax.set_xlabel(spec["xlabel"])
        if spec.get("ylabel"): ax.set_ylabel(spec["ylabel"])
        ax.spines["top"].set_visible(False); ax.spines["right"].set_visible(False)
        fig.tight_layout(); fig.savefig(target, dpi=300); plt.close(fig)

    @staticmethod
    def _asset_record(spec: dict[str, Any], target: Path) -> dict[str, Any]:
        from PIL import Image
        with Image.open(target) as image:
            image.verify()
        with Image.open(target) as image:
            width, height = image.size
            dpi = image.info.get("dpi", (300, 300))
        return {
            "figure_id": spec["figure_id"], "path": f"figures/{target.name}",
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            "width_px": width, "height_px": height,
            "dpi": round(float(dpi[0])), "data_source_ids": spec["data_source_ids"],
            "renderer": "matplotlib", "status": "rendered",
        }


def copy_figure_assets(source: Path, destination: Path) -> None:
    if not source.exists():
        return
    destination.mkdir(parents=True, exist_ok=True)
    for asset in source.glob("*.png"):
        shutil.copy2(asset, destination / asset.name)


def validate_materialized_figures(root: Path) -> list[str]:
    """Validate every LaTeX graphic reference against a decodable local asset."""
    from PIL import Image
    issues: list[str] = []
    tex_files = [root / "main.tex", *sorted((root / "sections").glob("*.tex"))]
    for tex_file in tex_files:
        if not tex_file.exists():
            continue
        for raw_ref in GRAPHICS.findall(tex_file.read_text(encoding="utf-8", errors="replace")):
            ref = Path(raw_ref)
            if ref.is_absolute() or ".." in ref.parts:
                issues.append(f"Unsafe figure path in {tex_file.name}: {raw_ref}")
                continue
            candidates = [root / ref]
            if not ref.suffix:
                candidates = [root / f"{raw_ref}{suffix}" for suffix in (".png", ".pdf", ".jpg", ".jpeg")]
            target = next((item for item in candidates if item.is_file()), None)
            if target is None:
                issues.append(f"Missing figure asset referenced by {tex_file.name}: {raw_ref}")
                continue
            if target.stat().st_size == 0:
                issues.append(f"Empty figure asset: {target.relative_to(root)}")
            if target.suffix.lower() in {".png", ".jpg", ".jpeg"}:
                try:
                    with Image.open(target) as image: image.verify()
                except Exception as exc:
                    issues.append(f"Unreadable figure asset {target.relative_to(root)}: {exc}")
    return issues
