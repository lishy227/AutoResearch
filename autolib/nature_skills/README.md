# nature_skills — SkillExecutor 封装层

> 将 nature-skills（4 个核心 skill）封装为可编程 API，通过 DocGraph 注入论文上下文。
> 不依赖外部仓库，项目内独立可用。

---

## 一句话

```python
from autolib.nature_skills import SkillExecutor

executor = SkillExecutor(
    skills_dir="autolib/nature_skills/skills/",
    graph=graph,         # DocGraph 实例（可选，注入论文上下文用）
    project_dir="...",   # 论文项目目录（可选，读取 argument.md 用）
)

result = executor.run("polishing", user_input="润色这段", section_id="sec:intro")
prompt = result.prompt  # ← 这就是你要的东西：skill 指令 + 论文上下文
```

---

## 4 个可用 Skill

| 名字 | 用途 | 接给谁 |
|------|------|--------|
| `polishing` | 学术润色 / 语言检查 / Academizer | **C 组、D 组** |
| `reviewer` | 模拟审稿人评估 / 语义门禁 | **E 组**（G3/G4） |
| `citation` | 把段落拆 claim → 搜 CNS 补引用 | **D 组** cite_checker |
| `academic-search` | 多源文献搜索 / 引用验证 / 他引审计 | **B 组**（可选） |

---

## 接口

### `executor.list_skills()`
返回 4 个可调用的 skill 名列表。

### `executor.run(skill_name, **kwargs)`
核心接口。返回 `ExecResult`。

```python
result = executor.run(
    "polishing",                  # skill 名（自动补 nature- 前缀）
    user_input="原文文本...",      # 用户输入
    section_id="sec:intro",       # 当前操作的 section ID（可选）
    section_title="引言",          # 当前操作的 section 标题（可选，备选定位）
    explicit_axes={               # 显式指定轴值（可选，覆盖自动检测）
        "language": "zh-to-en",
        "journal": "generic",
    },
    max_tokens=8000,              # token 预算
)
```

返回的 `ExecResult`：

```python
result.status         # "ok" | "error"
result.prompt         # ★ 组装好的完整 prompt（skill 指令 + 论文上下文）
result.detected_axes  # {"paper_type": "research", "section": "abstract", ...}
result.fragments_loaded  # [{"axis": "always_load", "file": "...", "chars": 123}, ...]
result.token_estimate # prompt 字符数（≈token 数）
result.error          # 出错时的错误信息
```

### `executor.preview(skill_name)`
预览 skill 定义，不改论文。

```python
info = executor.preview("polishing")
# {
#   "name": "nature-polishing",
#   "version": "6.1.0",
#   "description": "...",
#   "manifest_axes": {"paper_type": {...}, "section": {...}, ...},
#   "always_load": [...],
# }
```

---

## 完整调用流程（调用方要做的事）

executor 只负责拼 prompt，**不调 LLM，不写文件**。调用方需要自己完成剩余步骤：

```python
# 1. 拿组装好的 prompt
result = executor.run("polishing",
    user_input=原文,
    section_id=section_id,
)
prompt = result.prompt

# 2. 调用 LLM（调用方自己接，可以是本地模型、OpenAI、Anything）
llm_output = your_llm_function(prompt)

# 3. 通过 doc_graph 写回文件（唯一合法写入路径）
graph.update_section(section_id, llm_output)
graph.sync_project()  # 一致性守卫：重建 input 列表 + 清理孤儿文件
```

**禁止直接写 .tex 文件。** 所有修改必须走 DocGraph 的 `update_section()` / `create_section()` / `delete_section()` 接口。

---

## 各组接入参考

### C 组（`modules/c_polish/`）

`c_polish.run(paper_dir)` 内部：

```python
# 解析论文 → 构建 DocGraph → 调 executor → LLM → 写回
parser = LatexParser(paper_dir)
paper = parser.parse_project(paper_dir + "/main.tex")
graph = DocGraph(paper, [paper_dir + "/refs.bib"])

executor = SkillExecutor("autolib/nature_skills/skills/", graph=graph, project_dir=paper_dir)
req = json.loads(open(paper_dir + "/C/request.json").read())

result = executor.run("polishing",
    user_input=req["selection"]["text"],
    section_id=req.get("section_id"),
    explicit_axes={"language": "zh-to-en" if "中文" in req else "en"},
)

# result.prompt → 本地 LLM → LLM 返回
# → graph.update_section(section_id, llm_output)
# → graph.sync_project()
```

### D 组（`modules/d_lang_check/`）

`BackupLLMService` 的 check_language() / academize()：

```python
class BackupLLMService(LanguageService):
    def check_language(self, text, focus=None, context="", intent=""):
        result = self.executor.run("polishing", user_input=text)
        # result.prompt → 本地 LLM → 结构化为 LanguageFeedbackResponse
        return self._format_as_language_feedback(llm_output)

    def academize(self, text):
        result = self.executor.run("polishing",
            user_input=text,
            explicit_axes={"language": "zh-to-en"},
        )
        # result.prompt → 本地 LLM
        return llm_output
```

### E 组（`modules/e_workflow/`）

`GateRunner` 的语义检查：

```python
class GateRunner:
    def _g3_logic_semantic(self):
        result = self.executor.run("reviewer",
            user_input="检查这篇论文的逻辑一致性，标记可能的逻辑断裂点",
        )
        # result.prompt → 本地 LLM → 提取检查结果
```

---

## Executor 内部做了什么

```
executor.run("polishing", user_input="...")
  │
  ├─ 1. loader.load_skill("nature-polishing")
  │     └─ 读 skills/nature-polishing/SKILL.md → 解析 frontmatter
  │     └─ 读 skills/nature-polishing/manifest.yaml → 解析轴
  │
  ├─ 2. resolver.detect_axes(user_input, explicit_axes)
  │     └─ 关键词匹配 → 推断 paper_type / section / language / journal
  │     └─ 显式指定覆盖自动检测
  │
  ├─ 3. resolver.select_fragments(detected_axes)
  │     └─ 加载 always_load 碎片
  │     └─ 按轴值加载匹配的 static/ 碎片
  │
  ├─ 4. PaperContextBuilder（如果传了 DocGraph）
  │     └─ outline() → 论文骨架
  │     └─ expand_context(section) → 引用摘要
  │     └─ section_neighbors() → 结构上下文
  │     └─ argument.md → 论证结构
  │     └─ broken_refs() / uncached_cites() → 健康检查
  │
  └─ 5. 组装最终 prompt → 返回 ExecResult
```

---

## 目录结构

```
autolib/nature_skills/
├── __init__.py           # 导出 SkillExecutor / SkillInstance / ExecResult
├── schema.py             # 数据模型（SkillDef / AxisDef / ExecResult / ExecContext）
├── loader.py             # 加载 SKILL.md + manifest.yaml 解析
├── resolver.py           # 轴值检测 + 碎片选择
├── context_builder.py    # DocGraph → 格式化的上下文文本
├── executor.py           # SkillExecutor 核心编排器
├── skills/               # 5 个 skill 的完整文件
│   ├── nature-polishing/        31 个文件
│   ├── nature-reviewer/         14 个文件
│   ├── nature-citation/         13 个文件
│   ├── nature-academic-search/  47 个文件
│   └── nature-shared/            9 个文件
└── README.md              ← 本文
```

---

## 边界

- **不调 LLM** — executor 只拼 prompt，调用方自行选择 LLM
- **不写文件** — 写操作走 DocGraph 的 `update_section()` / `sync_project()`
- **不管理运行状态** — 无 run_id / checkpoint / 暂停恢复
- **不格式化 LLM 输出** — executor 不知道返回的内容是什么结构
