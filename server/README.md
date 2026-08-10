# server — FastAPI 后端

入口 `server/main.py`，路由在 `routes/`，业务服务在 `services/`。

## 启动

```bash
uvicorn server.main:app --reload --host 0.0.0.0 --port 8000
# 浏览器打开 http://127.0.0.1:8000
```

## API 路由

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
| `request.py` | `POST /api/request/...` | C/D/E 请求文件（request.json）写入（备用入口，前端走 edit/preview 与 /api/b/*） |
| `tasks.py` | SSE | C/D/E 任务执行流式通道（done 事件带 result 才结束流）；`POST /api/tasks/{project}/{group}/cancel` 真取消（协作式：模块在关键循环点检查 cancel_event 抛 TaskCancelled → SSE 推 cancelled 事件，前端 abort 按钮调用） |
| `git.py` | `GET /api/git/...` | Git 版本管理（log/diff/revert） |

## services — 后端服务

| 模块 | 功能 |
|---|---|
| `merge_svc.py` | 统一文档视图：多文件合并展示 + 双策略保存（offset/structural），写回走 DocGraph 批量接口 + `sync_project()` 收尾 |
| `context_svc.py` | AI 上下文组装（L1-L5：L1 当前段落 / L2 结构上下文 / L3 引用摘要 / L4 风格采样 / L5 论文骨架，带 token 预算控制） |
| `b_provider_svc.py` | B 组 LLM provider 状态/工厂 |
| `b_run_svc.py` | B 组运行协调器（单任务锁，防止并发 run 冲突） |
| `compile_svc.py` | LaTeX 编译（xelatex，自动处理交叉引用） |
| `git_svc.py` | Git 版本管理（commit/log/diff/revert） |
| `formula_svc.py` | 公式识别服务 |

## 统一文档视图（合并视图）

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
