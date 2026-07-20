# AutoResearch — CLAUDE.md

## 项目定位

AI 驱动的学术论文协作写作平台。将 Prism、ARS、PaperOrchestrator、Paperpal、Writefull、nature-skills 六类资源整合为完整的科技论文写作助手。

## 我的角色：同学E — 流程编排与标准化组（nature-skills 方向）

负责资源：nature-skills（https://github.com/Yuan1z0825/nature-skills，MIT 开源）

核心职责：
1. 实现 5 大核心 Skill：nature-figure、nature-polishing、nature-citation、nature-data、nature-reader
2. 实现 12 步 checklist 式工作流引擎（断句→章节识别→沙漏结构→时态审计→句子修改→词汇升级→模板检查→引用审查→期刊风格→过度声称→校对→纯文本输出）
3. Prompt → Workflow 转化框架（Extract → Structure → Package → Validate）
4. 建立科研 AI 使用规范与质量控制标准（6 道 Gate：G1引用核验→G2数据完整性→G3逻辑一致性→G4过度声称→G5格式合规→G6隐私审查）
5. Skill 注册/发现/编排管理框架

交付物：标准化工作流引擎、Skill 管理框架、4 份规范文档

## 我需要改的唯一文件

`modules/e_workflow/__init__.py`

## 接口契约

- **入口函数**：`run(paper_dir: str, progress=None) -> dict`
- **输入**：从 `tasks/{project}/E/request.json` 读取（含 checkpoint、trigger、intent）
- **返回**：`{"next": str, "done": list[str], "notes": str}`
- **progress 回调**：`progress(stage, message, percent)`，可选

## E/request.json 结构
```json
{
  "_meta": {"task": "workflow", "project": "my-paper", "paper_dir": "tasks/my-paper", "created_at": "..."},
  "checkpoint": "draft_done | polish_done | check_done | idle",
  "trigger": "manual | auto",
  "intent": "用户补充意图"
}
```

## 核心参考：nature-skills
- GitHub: https://github.com/Yuan1z0825/nature-skills
- 作者：袁一哲（上海交大博士生），协议：MIT
- 架构：静态层（static/） + 动态层（SKILL.md + manifest）
- 最成熟 Skill：nature-polishing（Stable v5.0.2），12 步 checklist
- 集成方式：文件复制到 `.claude/skills/`，零代码修改

## 开发计划
### Week 1: 基础建设与核心 Skill 部署
- Day 1-2: 环境搭建，clone nature-skills，复制 5 个核心 Skill
- Day 3-4: 调试各 Skill
- Day 5: 编写 4 份规范文档

### Week 2: 质量 Gate 实现与集成联调
- Day 1-2: 6 道 Gate 实现 + sciwrite-lint
- Day 3-4: 中山大学论文格式定制
- Day 5: 端到端联调（B/C/F 组）

## 协作要点
- 与 A+B 协作引用管理，与 C+D 协作润色流水线
- autolib/ 只读，各组通过文件系统契约（request.json）解耦

## 当前进度
- [x] 项目 clone 完成
- [x] 调研 PPT 完成
- [x] 接口文档阅读完成
- [ ] E 模块 run() 实现
- [ ] 12 步工作流引擎
- [ ] 6 道质量控制 Gate
- [ ] 4 份规范文档
- [ ] 端到端联调

## 技术栈
Python 3.12+ / FastAPI / autolib（LaTeX解析、知识图谱）/ Claude Code Skills / sciwrite-lint（MIT）
