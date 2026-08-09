# AutoResearch

AI 驱动的学术论文协作写作平台。基于 LaTeX，通过解析器提取论文结构 → 模块化 Agent 流水线处理 → Web 编辑器统一视图。

## 架构

```
autolib/          ← 核心引擎（LaTeX 解析、知识图谱、nature-skills 封装）
modules/          ← AI 处理模块（B/C/D/E 组，各自实现）
server/           ← FastAPI 后端（路由 + 服务）
frontend/         ← Web 编辑器（单 HTML 文件）
tasks/            ← 论文项目仓库（每篇论文一个目录）
cache/            ← 论文 PDF 缓存
```

## 快速开始

```bash
pip install -r requirements.txt
# 配置 .env（从 .env.example 复制）：
#   SIMPLETEX_TOKEN       公式识别
#   LLM_API_KEY/BASE_URL  B 组流水线 LLM（如 DeepSeek）
uvicorn server.main:app --reload --host 0.0.0.0 --port 8000
# 浏览器打开 http://127.0.0.1:8000
```

打开 `frontend/index.html`（或挂到 static 路由）。

## 核心模块

### autolib — 文档解析引擎

| 模块 | 功能 |
|---|---|
| `latex_parser.py` | LaTeX 结构化解析。从 `.tex` 源码提取 Section 树、label、cite、ref，支持多文件项目（`\input`/`\include` 递归），带容错和行号定位。依赖 `pylatexenc` 做 AST 分析。 |
| `doc_graph.py` | 文档知识图谱，**读 + 写统一接口**。读：cite key → BibTeX 元数据、label → 反向引用、兄弟节导航、光标定位、论文骨架轮廓（O(1) 查询，不依赖 AI）。写：`update_section` / `create_section` / `delete_section` / `sync_project`（最终一致性守卫：main.tex `\input` 列表 ≡ sections/ 实际文件，删孤儿）。 |
| `project_sync.py` | `sync_main_tex()` — main.tex 与 sections/ 的一致性同步，`DocGraph.sync_project()` 的内部实现。 |
| `context_svc.py` | 上下文格式化服务（位于 `server/services/`）。分层组装（L1 当前段落 / L2 结构上下文 / L3 引用摘要 / L4 风格采样 / L5 论文骨架），带 token 预算控制。 |
| `nature_skills/` | **SkillExecutor 封装层**。把 nature-skills（polishing/reviewer/citation/academic-search 4 个核心 skill）封装为可编程 API：loader 解析 SKILL.md+manifest.yaml → resolver 轴值检测+碎片选择 → context_builder 注入 DocGraph 论文上下文 → 组装最终 prompt。只拼 prompt，不调 LLM、不写文件。 |
| `paper_cache.py` | 论文 PDF 缓存管理器。文件系统-based，进程内单例。 |
| `arxiv_downloader.py` | ArXiv 论文下载器。给定 ID → 下载 PDF → 缓存。 |
| `tex_text.py` | **LaTeX → 纯文本逐行剥离器**。去格式化保留文本（公式/引用/注释删除，节标题/表格/算法中文保留），输出行数与输入 1:1 对齐，供 D 组检查等消费方使用，LLM 不接触 LaTeX 命令。 |

### modules — AI 处理模块

四组各自实现自己的处理逻辑，对外暴露单一入口函数 `run(paper_dir, progress=None)`，任务从 `tasks/{project}/{组}/request.json` 读取。

| 模块 | 状态 | 职责 |
|---|---|---|
| `b_agent` | ✅ 完整实现 | **论文生成 Agent 流水线**。六层架构：Intake（入口模式判断）→ StateMachine（14 个 Stage 状态机，暂停/恢复/重试/人工检查点）→ SkillRuntime（15 个内置 skill：clarify-research-question / plan-literature-search / search-literature / verify-sources / synthesize-evidence / plan-paper / write-sections / audit-integrity / review-paper / plan-revision / revise-paper / rereview-paper / final-audit / handoff-to-c / render-figures）→ Scheduler → LLM Provider（OpenAI 兼容，默认 DeepSeek）→ 校验器（确定性代码层校验，不依赖 prompt）。文献检索走 OpenAlex + Crossref，带缓存与 provenance 追踪。修订写回走 DocGraph。 |
| `c_polish` | ⬜ stub | 润色引擎（academic / concise / fluent）。接口就绪，逻辑待实现（可接 SkillExecutor 的 polishing skill）。 |
| `d_lang_check` | ✅ 已实现（DeepSeek 驱动） | 学术语言工具箱：语言检查 / Academizer 学术风格转换 / 标题 & 摘要生成 / 5 维段落改写 / 引用完整性审计，6 大能力全部由 DeepSeek LLM 驱动（capabilities + llm_service + llm_prompts），LaTeX 拆装保护，`D_LANG_SERVICE=mock` 离线模式。全文检查按文件分块（merge_svc segments 坐标，行号映射回合并视图，preamble 不送检）+ 中/英语言自动识别切提示词 + LaTeX 剥离（tex_text 去格式化，行号 1:1，公式/引用/LaTeX 命令不送检） |
| `e_workflow` | ✅ 已实现 | 工作流状态机（idle → draft_done → polish_done → check_done → ready）+ SkillRegistry（17 个 nature-skill 元数据注册）+ **6 道质量 Gate**（G1 引用核验 / G2 数据完整性 / G3 逻辑一致性 / G4 过度声称 / G5 格式合规 / G6 隐私审查，正则扫描 .tex 真实执行）+ WorkflowEngine 编排。 |

### server — API 层

| 路由 | 端点 | 功能 |
|---|---|---|
| `projects.py` | `GET/POST/DELETE /api/projects` | 项目管理（列/建/删） |
| `papers.py` | `GET /api/papers/{name}/tree` | 文件树 |
| | `GET/PUT /api/papers/{name}/file` | 文件读写 |
| | `GET /api/papers/{name}/merged` | **合并视图**（多文件→单文档） |
| | `PUT /api/papers/{name}/merged` | **保存合并视图**（自动 offset/structural 策略） |
| `b_agent.py` | `POST /api/b/runs` 等 | **B 组 run-centric API**：创建/恢复运行、SSE 流式进度、人工检查点批准/退回/重试、材料管理 |
| `edit.py` | `POST /api/edit/preview` | 选中段落 → 润色/检查 → diff 预览 |
| | `POST /api/edit/apply` | 确认修改 → 写回文件 + git commit |
| `compile.py` | `POST /api/compile/{name}` | xelatex 编译 PDF |
| | `GET /api/compile/{name}/pdf` | 获取 PDF |
| `formula.py` | `POST /api/formula/...` | 公式识别（SimpleTex/Mathpix） |
| `request.py` | `POST /api/request/...` | B/C/D/E 请求文件（request.json）写入 |
| `tasks.py` | SSE | 任务执行流式通道 |
| `git.py` | `GET /api/git/...` | Git 版本管理（log/diff/revert） |

### server/services — 后端服务

| 模块 | 功能 |
|---|---|
| `merge_svc.py` | 统一文档视图：多文件合并展示 + 双策略保存（offset/structural），写回走 DocGraph 批量接口 + `sync_project()` 收尾 |
| `context_svc.py` | AI 上下文组装（L1-L5） |
| `b_provider_svc.py` | B 组 LLM provider 状态/工厂 |
| `b_run_svc.py` | B 组运行协调器（单任务锁，防止并发 run 冲突） |
| `compile_svc.py` | LaTeX 编译（xelatex，自动处理交叉引用） |
| `git_svc.py` | Git 版本管理（commit/log/diff/revert） |
| `formula_svc.py` | 公式识别服务 |

## 统一文档视图

核心创新：前端展示一篇完整文档，背后由多个 `.tex` 文件组成。

### 展示

```
GET /api/papers/{name}/merged
→ { merged_text, segments, main_file }

物理文件                        用户看到
main.tex (preamble)     ┐
sections/intro.tex      ├──→  [一篇完整文档，可滚动编辑]
sections/method.tex     │    % === SOURCE 标记透明分隔
sections/results.tex   ┘
```

### 保存策略

- **Offset**（改动 < 1000 字符）：按 SOURCE 标记切分 → 写回原文件，毫秒级
- **Structural**（改动 ≥ 1000 字符或结构变化）：重新 parse Section 树 → 匹配旧节 → 新建/更新/删除文件 → 重建 `main.tex` 的 `\input` 列表（`DocGraph.sync_project()` 最终一致性检验）

## 论文项目结构

```
tasks/my-paper/
├── main.tex              # 入口：preamble + \input 列表 + \end{document}
├── argument.md           # 论证结构（可选，AI 上下文用）
├── refs.bib              # 参考文献
├── sections/
│   ├── intro.tex
│   ├── method.tex
│   └── results.tex
├── build/                # 编译产物（gitignore）
└── B/                    # B 组请求与运行产物（runs/ 与 retrieval_cache/ 不进 git）
    ├── request.json
    └── runs/run-<ts>/    # 每轮运行的 artifacts / events / model_calls / prompts / paper_files
```

## 工作流

```
创建项目 → [B 组 Agent 流水线：澄清问题→文献检索→证据综合→规划→写作→审计→审稿→修订→交接]
→ 编辑器编辑 → 选中段落 → [C 组润色 / D 组检查] → diff 预览 → accept/reject
→ [E 组工作流：6 道质量 Gate] → xelatex 编译 → 输出 PDF
```

B 组支持多入口（from_topic / from_draft / from_review / fact_check 等）、人工检查点（approve/reject/retry/rerun）、断点恢复（run_id）。每一步自动 git commit，可追溯回退。

## 技术栈

- **后端**: Python 3.12+ / FastAPI / pylatexenc / pydantic v2
- **前端**: 原生 HTML/CSS/JS（暗色主题，代码编辑器 + diff 面板）
- **编译**: xelatex（需安装 MiKTeX 或 TeX Live）
- **LLM**: OpenAI 兼容 API（.env 配置，默认 DeepSeek）
- **版本控制**: Git

## 测试

```bash
pip install pytest
pytest tests/ -q
```

覆盖：latex_parser（含边界用例）、doc_graph（含压力）、merge_svc、D 组 6 大能力（LLM 假响应注入，不触网）、llm_service JSON 容错与配置、D 组全文分块/行号映射/语言识别。当前 **139 用例全绿**。

## 已知限制

- C 组润色为 stub，待实现（可接 SkillExecutor polishing）
- D 组默认走 DeepSeek（.env 配 LLM_API_KEY）；`D_LANG_SERVICE=mock` 可切离线模式
- ⚠️ DeepSeek 坑：`response_format=json_object` 要求 prompt 中必须含英文 "json" 字样，否则 400（llm_service 已代码层兑底，自动追加 JSON 指令）
- E 组 SkillRegistry 注册 17 个 skill，但项目内只内嵌 4 个实体（polishing/reviewer/citation/academic-search）
- structural 策略在复杂 Section 重组场景可能不够精确
- 合并视图的 SOURCE 标记区域不可编辑（~35 字符分隔符）
- 仅支持单论文项目编辑，不支持多项目并行
