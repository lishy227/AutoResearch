"""入口识别与材料门禁；这些规则必须由代码执行，不能只写在 Prompt 中。"""

from __future__ import annotations

from .models import EntryMode, IntakePlan, MaterialGap, PaperRequest, PaperType, Stage


STAGE_ORDER = list(Stage)


class IntakeService:
    def build_plan(self, request: PaperRequest) -> IntakePlan:
        entry_mode = request.entry_mode or self.detect_entry_mode(request)
        missing = self.find_material_gaps(request, entry_mode)
        start = self.start_stage(entry_mode)
        end = STAGE_ORDER.index(request.target_stage)
        execution_plan = STAGE_ORDER[STAGE_ORDER.index(start) : end + 1] if STAGE_ORDER.index(start) <= end else []
        return IntakePlan(
            paper_type=request.paper_type,
            target_stage=request.target_stage,
            entry_mode=entry_mode,
            required_materials=self.required_material_ids(request, entry_mode),
            missing_materials=missing,
            execution_plan=execution_plan,
        )

    @staticmethod
    def detect_entry_mode(request: PaperRequest) -> EntryMode:
        if request.review_paths:
            return EntryMode.FROM_REVIEWS
        if request.draft_path:
            return EntryMode.FROM_DRAFT
        if request.literature_path:
            return EntryMode.FROM_LITERATURE
        if request.outline.strip():
            return EntryMode.FROM_OUTLINE
        if request.materials:
            return EntryMode.FROM_MATERIALS
        if request.research_question.strip():
            return EntryMode.FROM_RESEARCH_QUESTION
        return EntryMode.FROM_TOPIC

    @staticmethod
    def start_stage(entry_mode: EntryMode) -> Stage:
        return {
            EntryMode.FROM_TOPIC: Stage.INTAKE,
            EntryMode.FROM_RESEARCH_QUESTION: Stage.RESEARCH_FRAMING,
            EntryMode.FROM_MATERIALS: Stage.RESEARCH_FRAMING,
            EntryMode.FROM_LITERATURE: Stage.EVIDENCE_COLLECTION,
            EntryMode.FROM_OUTLINE: Stage.PAPER_PLANNING,
            EntryMode.FROM_DRAFT: Stage.INTEGRITY_AUDIT,
            EntryMode.FROM_REVIEWS: Stage.REVISION,
            EntryMode.RESUME: Stage.INTAKE,
        }[entry_mode]

    @staticmethod
    def required_material_ids(request: PaperRequest, entry_mode: EntryMode) -> list[str]:
        required: list[str] = []
        if entry_mode == EntryMode.FROM_DRAFT:
            required.append("draft")
        if entry_mode == EntryMode.FROM_LITERATURE:
            required.extend(["research_question", "literature"])
        if entry_mode == EntryMode.FROM_REVIEWS:
            required.extend(["draft", "review_reports"])
        if request.paper_type == PaperType.EMPIRICAL and request.target_stage in {
            Stage.DRAFTING,
            Stage.INTEGRITY_AUDIT,
            Stage.REVIEW,
            Stage.REVISION,
            Stage.RE_REVIEW,
            Stage.FINAL_AUDIT,
            Stage.HANDOFF_TO_C,
        }:
            required.append("experimental_results")
        return required

    def find_material_gaps(self, request: PaperRequest, entry_mode: EntryMode) -> list[MaterialGap]:
        gaps: list[MaterialGap] = []
        if entry_mode == EntryMode.FROM_DRAFT and not request.draft_path:
            gaps.append(self._draft_gap())
        if entry_mode == EntryMode.FROM_LITERATURE:
            if not request.research_question.strip():
                gaps.append(
                    MaterialGap(
                        material_id="research_question",
                        reason="直接核验已有文献必须提供研究问题，用于相关性评分",
                        required_for=[Stage.EVIDENCE_COLLECTION.value],
                        accepted_formats=["request.json string"],
                    )
                )
            if not request.literature_path:
                gaps.append(
                    MaterialGap(
                        material_id="literature",
                        reason="已有文献入口必须提供 literature_path",
                        required_for=[Stage.EVIDENCE_COLLECTION.value],
                        accepted_formats=["json"],
                    )
                )
        if entry_mode == EntryMode.FROM_REVIEWS:
            if not request.draft_path:
                gaps.append(self._draft_gap())
            if not request.review_paths:
                gaps.append(
                    MaterialGap(
                        material_id="review_reports",
                        reason="从评审阶段进入修订必须提供评审意见",
                        required_for=[Stage.REVISION.value],
                        accepted_formats=["json"],
                    )
                )
        if "experimental_results" in self.required_material_ids(request, entry_mode) and not request.experiment_data_paths:
            gaps.append(
                MaterialGap(
                    material_id="experimental_results",
                    reason="实证论文的结果章节必须基于真实实验或调查数据",
                    required_for=[Stage.DRAFTING.value, Stage.FINAL_AUDIT.value],
                    accepted_formats=["csv", "xlsx", "json", "md"],
                )
            )
        return gaps

    @staticmethod
    def _draft_gap() -> MaterialGap:
        return MaterialGap(
            material_id="draft",
            reason="该入口必须提供现有论文草稿",
            required_for=[Stage.INTEGRITY_AUDIT.value, Stage.REVISION.value],
            accepted_formats=["tex", "json"],
        )
