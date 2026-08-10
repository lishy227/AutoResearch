# modules — AI 处理模块

四组模块（B/C/D/E）各自实现自己的处理逻辑，对外暴露**单一入口函数**：

```python
run(paper_dir: str, progress: Callable | None = None,
    cancel_event: threading.Event | None = None) -> dict | str | list[dict]
```

- 任务从 `tasks/{project}/{组}/request.json` 读取（完整 schema 见 `docs/request-schema.md`）
- C/D/E 支持**协作取消**：传 `cancel_event`（threading.Event）后在关键循环点检查，已取消则抛 `TaskCancelled`（见 `autolib/cancel.py`）
- `progress(stage, message, percent)` 可选回调，向前端 SSE 推送进度
- 各组的返回格式：B → `dict`；C → `str`（润色后文本）；D → `list[dict]`（问题条目）；E → `dict`（next/done/gates）

新增模块的开发指南见 `docs/MODULE_DEV_GUIDE.md`。

## 各组总览

| 模块 | 状态 | 职责 |
|---|---|---|
| `b_agent` | ✅ 完整实现 | 论文生成 Agent 流水线（六层架构，见下） |
| `c_polish` | ✅ 已实现（DeepSeek 驱动） | 学术润色引擎：academic / concise / fluent 三风格 × selection / full 双 scope |
| `d_lang_check` | ✅ 已实现（DeepSeek 驱动） | 学术语言工具箱 6 大能力 + 全文检查（分块+剥离+并发） |
| `e_workflow` | ✅ 已实现 | 工作流状态机 + SkillRegistry + 6 道质量 Gate |

## B 组 — b_agent（论文生成）

**六层架构**：Intake（入口模式判断）→ StateMachine（14 个 Stage 状态机，暂停/恢复/重试/人工检查点）→ SkillRuntime（15 个内置 skill：clarify-research-question / plan-literature-search / search-literature / verify-sources / synthesize-evidence / plan-paper / write-sections / audit-integrity / review-paper / plan-revision / revise-paper / rereview-paper / final-audit / handoff-to-c / render-figures）→ Scheduler → LLM Provider（OpenAI 兼容，默认 DeepSeek）→ 校验器（确定性代码层校验，不依赖 prompt）。

- 文献检索走 OpenAlex + Crossref，带缓存与 provenance 追踪
- 修订写回走 DocGraph
- 支持多入口（from_topic / from_draft / from_review / fact_check 等）、人工检查点（approve/reject/retry/rerun）、断点恢复（run_id）
- ⚠️ 本项目最大风险缺口：**B 组零测试**

## C 组 — c_polish（润色）

request.json → preamble 自动剥离（`\documentclass` / `\title` / `\author` 等元信息）→ DeepSeek 润色（保留 `\cite` / `\ref` / `\label` 等 LaTeX 命令）→ 纯文本返回。

- **full 模式按段落分块**（LaTeX 环境不拆，块 ≤3000 字符，串行润色后拼接，失败块保留原文）防输出截断
- API 失败降级返回原文
- 环境变量惰性读取 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`（与 D 组约定一致，兼容 `DEEPSEEK_API_KEY`）

## D 组 — d_lang_check（语言工具箱）

6 大能力全部由 DeepSeek 驱动（capabilities + llm_service + llm_prompts）：语言检查 / Academizer 学术风格转换 / 标题 & 摘要生成 / 5 维段落改写 / 引用完整性审计 / 全文检查。`D_LANG_SERVICE=mock` 可切离线模式（mock 仅覆盖选区检查，全文检查走 LLM）。

### 全文检查数据流

语言检查是行/句级独立任务，块间零依赖，因此设计为「分块 + 剥离 + 并发」：

```
tasks/{project}/ 多文件 LaTeX
  ↓ merge_svc.merge_project()（唯一文件接口）
按文件切块（segments 字符偏移 → 合并视图行号；preamble 天然排除）
  ↓ autolib.tex_text.latex_to_text()（纯函数，行号 1:1）
纯文本（公式/引用/注释/LaTeX 命令已剥离，节标题/表格/算法中文保留）
  ↓ detect_text_language()：CJK ≥ 30% → 中文提示词，否则英文提示词
ThreadPoolExecutor(max_workers=3) 并发逐块调 DeepSeek
  ↓ 每块：LLM 报块内行号 → 合并视图行号 = 块起始行 + line - 1
结果按行号排序合并 → SSE done 事件携带全部 result 返回前端
```

### 可靠性设计（踩坑沉淀）

- **JSON 容错链**：markdown fence → 尾逗号 → 非法转义（`\%` 等 LaTeX 残留）→ 截断恢复（栈最短闭合处截断 + 补括号）。响应被 max_tokens 截断或含非法字符都能尽量救回
- **单块失败容错**：并发下某文件失败不中断整体，错误条目 + 其余块结果都返回
- **SSE done 语义**：模块内 `_p("done")` 仅进度信息（无 result），真正的 done 由 tasks.py 携带 result 推送；前端只在 `result !== undefined` 时渲染结果面板
- **中文提示词**含中英混排政策（公式/表格/算法/专有名词保持英文不检查；英文段落按英文规范检查；忽略换行排版特征；确认无问题不输出条目）

## E 组 — e_workflow（工作流编排）

工作流状态机（idle → draft_done → polish_done → check_done → ready）+ SkillRegistry（**4 个内嵌实体 skill**：academic-search / citation / polishing / reviewer）+ **6 道质量 Gate**（G1 引用核验 / G2 数据完整性 / G3 逻辑一致性 / G4 过度声称 / G5 格式合规 / G6 隐私审查，正则扫描 .tex 真实执行）+ WorkflowEngine 编排。

**Gate 阻断语义**：任一 Gate 未通过 → `gate_blocked=True` + `blocked_gates` 列出失败项，`next` 回退到 `retry_next`（check_done→check / polish_done→polish），不再放行到编译。

注意：SkillRegistry 只注册 4 个内嵌实体 skill；其余 13 个 nature-skill 仅存在于元数据描述中，`resolve_intent` 与 PIPELINE 不会返回它们。nature-skills 整体未接入，详见 `autolib/README.md`。
