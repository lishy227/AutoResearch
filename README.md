# AutoResearch

AI 驱动的学术论文协作写作平台。基于 LaTeX，通过解析器提取论文结构 → 模块化 Agent 流水线处理 → Web 编辑器统一视图。

## 架构

```
autolib/          ← 核心引擎（LaTeX 解析、知识图谱、纯文本剥离、任务取消）→ autolib/README.md
modules/          ← AI 处理模块（B/C/D/E 组）                            → modules/README.md
server/           ← FastAPI 后端（路由 + 服务）                           → server/README.md
frontend/         ← Web 编辑器（单 HTML 文件）                            → frontend/README.md
tasks/            ← 论文项目仓库（每篇论文一个目录）
cache/            ← 论文 PDF 缓存
docs/             ← 开发指南 / request schema / 进度记录
```

## 快速开始

```bash
pip install -r requirements.txt
# 配置 .env（从 .env.example 复制）：
#   SIMPLETEX_TOKEN       公式识别
#   LLM_API_KEY/BASE_URL  B/C/D 组 LLM（如 DeepSeek），LLM_MODEL 默认 deepseek-chat
uvicorn server.main:app --reload --host 0.0.0.0 --port 8000
# 浏览器打开 http://127.0.0.1:8000
```

> ⚠️ 编译 PDF 需要本地安装 xelatex（MiKTeX 或 TeX Live）。Windows 安装教程见 `docs/LaTeX编译环境安装教程.md`（含常用包预装与 FAQ）。

## 文档地图

| 文档 | 内容 |
|---|---|
| `autolib/README.md` | 核心引擎：LaTeX 解析 / 知识图谱 / 文本剥离 / 任务取消 / nature-skills 未接入说明 |
| `modules/README.md` | AI 处理模块：B/C/D/E 四组设计要点、D 组全文检查数据流与可靠性设计 |
| `server/README.md` | FastAPI 后端：API 路由表 / services / 合并视图机制 |
| `frontend/README.md` | Web 编辑器：功能与运行方式 |
| `docs/MODULE_DEV_GUIDE.md` | **模块开发指南**：如何给 B/C/D/E 组新增模块（面向开发者，含 autolib 使用示例） |
| `docs/request-schema.md` | 各组 request.json 完整 schema |
| `docs/开发进度文档.md` | 开发进度与决策记录 |
| `docs/LaTeX编译环境安装教程.md` | 本地 xelatex 环境安装 |

## 工作流

```
创建项目 → [B 组 Agent 流水线：澄清问题→文献检索→证据综合→规划→写作→审计→审稿→修订→交接]
→ 编辑器编辑 → 选中段落 → [C 组润色 / D 组检查] → diff 预览 → accept/reject
→ [E 组工作流：6 道质量 Gate] → xelatex 编译 → 输出 PDF
```

B 组支持多入口（from_topic / from_draft / from_review / fact_check 等）、人工检查点（approve/reject/retry/rerun）、断点恢复（run_id）。每一步自动 git commit，可追溯回退。

**统一文档视图**：前端编辑一篇完整文档，背后由多个 `.tex` 文件组成（offset / structural 双策略保存），机制详见 `server/README.md`。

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

内置测试项目：
- `tasks/cn-test-paper/` — 中文 LaTeX 测试项目（5 章节含公式/表格/算法/BibTeX），B 组真实 run 产物所在地
- `tasks/d-test-paper/` — **D 组检验项目**：主题「基于深度学习的农作物病虫害识别」，intro/method/experiments 埋入 11 类语法问题（错别字/口语化/的-地/半角标点/混排空格/过度声称/冗余/英文主谓不一致/时态混用/术语不一致/语病），用于检验语言检查检出率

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

当前 **200 用例全绿**（latex_parser / doc_graph / merge_svc / tex_text / D 组能力与全文管线 / C 组润色 / E 组 Gate 与阻断语义 / llm_service JSON 容错 / 取消机制 / server 路径安全）。⚠️ B 组除外——**B 组零测试**，最大风险缺口。

## 已知限制

- `git_revert` 为 `git reset --hard`：直接销毁中间提交，误操作不可恢复（每一步自动 commit 的机制下需谨慎，建议后续改 revert 语义或加二次确认）
- 任务取消为**块粒度**：C/D/E 在关键循环点检查取消信号，正在执行的单个 LLM 请求无法中断（等当前块完成，下一块前生效）
- D 组并发（max_workers=3）下**术语一致性**（跨块维度）检查变弱 —— 已知可接受牺牲
- tex_text 剥离公式后，依赖公式变量的句子可能被报"成分残缺"（如"其中$K$为类别总数"→"其中为类别总数"）—— 剥离副作用的假阳性
- **nature-skills 未接入**：`autolib/nature_skills/` 封装层与 skills/ 目录无任何运行时调用方，E 组仅引用元数据做路由与展示。详见 `autolib/README.md`
- structural 策略在复杂 Section 重组场景可能不够精确
- 合并视图的 SOURCE 标记区域不可编辑（~35 字符分隔符）
- 仅支持单论文项目编辑，不支持多项目并行
