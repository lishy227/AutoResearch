# autolib — 文档解析引擎

AutoResearch 的核心引擎层。只做**确定性的文档解析与结构管理**，不碰 AI；AI 处理模块（modules/）通过这里的接口读写论文结构。

## 组件

| 模块 | 职责 |
|---|---|
| `latex_parser.py` | LaTeX 结构化解析。从 `.tex` 源码提取 Section 树、label、cite、ref，支持多文件项目（`\input`/`\include` 递归），带容错和行号定位。依赖 `pylatexenc` 做 AST 分析。 |
| `doc_graph.py` | 文档知识图谱，**读 + 写统一接口**。读：cite key → BibTeX 元数据、label → 反向引用、兄弟节导航、光标定位、论文骨架轮廓（O(1) 查询，不依赖 AI）。写：`update_section` / `create_section` / `delete_section` / `sync_project`（最终一致性守卫：main.tex `\input` 列表 ≡ sections/ 实际文件，删孤儿）。 |
| `project_sync.py` | `sync_main_tex()` — main.tex 与 sections/ 的一致性同步，`DocGraph.sync_project()` 的内部实现。 |
| `tex_text.py` | **LaTeX → 纯文本逐行剥离器**（纯函数，无文件 IO）。去格式化保留文本：公式/引用/注释/LaTeX 命令删除，节标题/表格内容/算法中文注释保留，LaTeX 转义字符（`\%` 等）还原。**输出行数与输入 1:1 对齐**（行号零映射成本）。供 D 组检查等消费方使用，LLM 物理上接触不到 LaTeX 命令。 |
| `paper_cache.py` | 论文 PDF 缓存管理器。文件系统-based，进程内单例。 |
| `arxiv_downloader.py` | ArXiv 论文下载器。给定 ID → 下载 PDF → 缓存。 |
| `cancel.py` | **任务取消协作机制**。`TaskCancelled` 异常 + `check_cancel()` 检查函数；C/D/E 模块在关键循环点调用，任务路由捕获后转为 SSE cancelled 事件。 |
| `utils.py` | 通用工具（`find_main_tex` 等）。 |

## nature_skills/ — ⚠️ 未接入

`nature_skills/` 是把 nature-skills 仓库（polishing / reviewer / citation / academic-search 4 个核心 skill）封装为可编程 API 的封装层：

loader 解析 SKILL.md+manifest.yaml → resolver 轴值检测+碎片选择 → context_builder 注入 DocGraph 论文上下文 → 组装最终 prompt。**只拼 prompt，不调 LLM、不写文件。**

当前状态：**无任何运行时调用方**（含测试）。B/C/D 组各有独立实现，E 组仅硬编码引用 4 个 skill 的元数据做意图路由与 `skills_to_invoke` 展示，不加载其文件、不执行；设计注释假设执行环境为 Claude Code，与项目实际运行的 FastAPI + DeepSeek 链路未打通。

若需启用：接 SkillExecutor 到 E 组（复用 C/D 组 llm_service 调 LLM）。skills/ 目录内容本身完好（UTF-8，中文 trigger 词完整）。

## 约定

- **只读约束**：autolib/ 是共享框架层，修改任何文件会影响所有模块。需要新能力走接口扩展，详见 `docs/MODULE_DEV_GUIDE.md`。
- 常用查询接口在 `doc_graph.py`：`cite_info()` / `ref_target()` / `ref_backlinks()` / `section_neighbors()` / `outline()` / `locate()` / `broken_refs()` / `uncached_cites()`。
