# frontend — Web 编辑器

单 HTML 文件（`index.html`），原生 HTML/CSS/JS，无构建步骤。暗色主题，代码编辑器 + diff 面板。

## 运行

- 方式一：浏览器直接打开 `frontend/index.html`
- 方式二：挂到 FastAPI static 路由（后端启动后访问 http://127.0.0.1:8000）
- 后端须运行在 http://127.0.0.1:8000（API 与 SSE 均指向该地址）

## 功能

- **项目选择**：列出 `tasks/` 下所有论文项目
- **文件树 + 合并视图编辑**：多 `.tex` 文件合成一篇完整文档编辑（SOURCE 标记分隔，标记区不可编辑）
- **选中段落操作**：C 组润色 / D 组检查 → diff 预览 → accept/reject
- **B 组面板**：创建/恢复运行、SSE 流式进度、人工检查点（approve/reject/retry/rerun）、材料管理
- **E 组工作流结果展示**：Gate 通过/阻断状态、待调用 skill 列表
- **任务取消**：abort 按钮 → `POST /api/tasks/{project}/{group}/cancel`（SSE 推 cancelled 事件）

## 与后端对接

- REST：`fetch` 调用 `/api/*`（项目、文件、编辑、编译、git、公式识别）
- 任务进度：`EventSource` 订阅 `/api/tasks/...` SSE 流（done 事件携带 result 才结束）
- 所有渲染逻辑集中在 `index.html` 单文件内，无独立 JS/CSS 文件
