# AutoSciPlot 数字员工架构

目前接入研究 Harness 的岗位有 **1 个**，即 `deep_researcher`。它面向长时研究任务，能搜索与阅读资料、调整计划、保存证据并交付 Markdown。StepFun 和兼容中转是模型接入选项，同一岗位可以同时执行多条独立任务。 [研究岗位定义](../backend/app/employees/deep_researcher/employee.yaml)

项目还保留一条独立科研绘图链路。`ResearchFigureAgent` 通过 `/api/figures` 和 `/api/jobs` 提供绘图，其中异步任务使用进程内存储。持久化研究队列目前只承载 `deep_researcher`。 [绘图接口](../backend/app/api/routes.py) · [绘图实现](../backend/app/agents/research_figure_agent.py)

```mermaid
flowchart LR
    UI[研究工作台] --> API[研究任务 API]
    API --> DB[(SQLite 任务与检查点)]
    DB --> W[研究 Worker]
    W --> H[Harness 执行循环]
    H --> R[研究岗位规则与成果验收]
    H --> G[模型网关]
    H --> T[工具授权与参数校验]
    T --> C[公共搜索与网页读取]
    T --> E[研究岗位证据工具]
    H --> DB
    DB --> P[计划、证据、执行事件与报告]
    P --> API
```

## 当前的职责边界

| 模块 | 现有职责 | 代码入口 |
| --- | --- | --- |
| 研究岗位 | 岗位提示词、工具授权、默认预算和岗位并发上限。定义研究计划、证据笔记、引用校验和报告输出要求。 | [岗位配置](../backend/app/employees/deep_researcher/employee.yaml) · [岗位动作](../backend/app/employees/deep_researcher/employee.py) · [引用验证](../backend/app/employees/deep_researcher/verifier.py) · [报告成稿](../backend/app/employees/deep_researcher/synthesis.py) |
| Harness | 由当前任务、计划和证据构造上下文，校验模型提出的动作并执行，管理预算、重试和结项。 | [执行循环](../backend/app/harness/loop.py) · [上下文](../backend/app/harness/context_manager.py) |
| 公共模型与工具 | 处理模型配置、请求格式、超时和错误。通用工具负责搜索及网页读取，注册器依据岗位白名单校验工具与参数。附件解析器提取文档文字，可通过已选模型识读图片。 | [模型网关](../backend/app/infra/gateway/model_gateway.py) · [工具注册](../backend/app/infra/tools/registry.py) · [网页工具](../backend/app/infra/tools/web.py) · [附件解析](../backend/app/infra/artifacts/attachments.py) |
| 公共调度与存储 | Worker 以租约领取并续租任务。SQLite 保存岗位和运行设置快照、动作、检查点、事件及报告。证据和报告可以导出。 | [Worker 入口](../backend/app/worker.py) · [并发消费](../backend/app/infra/queue/worker.py) · [持久化](../backend/app/infra/state/sqlite.py) · [导出](../backend/app/infra/artifacts/export.py) |
| 工作台与接口 | 接收任务并返回任务 `id`，按任务查询计划、已读来源和笔记、执行事件及 Markdown。 | [研究工作台](../frontend/src/ResearchWorkspace.tsx) · [研究 API](../backend/app/api/research_routes.py) |

## Harness 如何执行一项任务

1. **提交和领取。** API 保存岗位版本、授权工具、任务预算和读取设置。Worker 从 SQLite 领取任务，持有有效租约时推进执行。 [提交接口](../backend/app/api/research_routes.py) · [领取与续租](../backend/app/infra/queue/worker.py)
2. **交给模型决策。** Harness 用已有计划、候选来源、摘录、保存的发现和剩余预算构造上下文。第一轮先搜索，出现真实候选后允许模型提交或修订计划。计划中的研究对象需要关联本次发现的来源。 [上下文构造](../backend/app/harness/context_manager.py) · [计划校验](../backend/app/harness/loop.py)
3. **校验后执行。** 模型输出一个结构化动作。`tool_call` 调用允许的工具，`revise_plan` 更新研究计划，`finish` 请求验收和成稿。`decide` 和 `synthesize` 是 Harness 自己调度的内部步骤。 [动作契约](../backend/app/models/research.py) · [动作解析](../backend/app/harness/action_parser.py) · [调度与执行](../backend/app/harness/loop.py)
4. **保存并继续。** Harness 将工具结果和错误写入观察记录，提供给下一轮决策。SQLite 同时保存执行事件、未完成动作和任务检查点。可重试的失败会保留重试时间，进程中断后可由新 Worker 接管。 [重试与回填](../backend/app/harness/loop.py) · [动作与检查点存储](../backend/app/infra/state/sqlite.py)
5. **验收和交付。** 研究岗位检查对象、比较维度、结论覆盖及其证据引用，然后交付 Markdown。触及预算或停滞时，Harness 可以保存已有发现和阶段性结果。 [引用与成果验收](../backend/app/employees/deep_researcher/verifier.py) · [报告成稿](../backend/app/employees/deep_researcher/synthesis.py)

### 岗位数量、并发和任务步骤

- **Worker 进程**由部署启动。每个研究 Worker 的 `RESEARCH_WORKER_CONCURRENCY` 默认提供 2 个并发执行槽。
- **岗位配额**由 `employee.yaml` 的 `max_concurrent_runs` 定义。研究岗位默认允许 2 条同时持有有效租约的任务，领取时 SQLite 按岗位快照核对。
- **任务步骤**由模型逐步决定。模型从允许的动作中选择搜索、读资料、保存发现、改计划或请求结束。任务预算规定最大使用次数和总时长。

## 工具归谁维护，由谁执行

Harness 提供工具执行机制，研究岗位在 `employee.yaml` 中授权工具并在 `employee.py` 装配注册表。每次调用时，Harness 根据岗位白名单和当前阶段计算可用工具，注册器检查工具名称和参数，Runner 再执行具体处理函数。浏览器中看到的搜索、阅读和保存证据都走这条链路。 [岗位授权](../backend/app/employees/deep_researcher/employee.yaml) · [工具装配](../backend/app/employees/deep_researcher/employee.py) · [通用注册器](../backend/app/infra/tools/registry.py) · [执行入口](../backend/app/harness/loop.py)

| 归属 | 能力 | 当前实现 |
| --- | --- | --- |
| 公共工具，研究岗位按需授权 | `web_search` 搜索公开来源。`read_source` 按 URL 读取网页或仓库文件，包含 HTTPS 来源校验。 | [公共网页工具](../backend/app/infra/tools/web.py) |
| 研究岗位工具 | `search_source` 在本任务已读取的正文中定位摘录。`save_finding` 和 `save_findings` 分别保存单条和多条研究发现，校验研究对象、比较维度和摘录引用。 | [研究工具实现](../backend/app/employees/deep_researcher/employee.py) |
| 公共输入处理 | 文档提取、图片识读和附件来源整理。上传接口按文件类型处理并保存提取结果，随后研究岗位可用 `search_source` 查询这些内容。 | [上传接口](../backend/app/api/research_routes.py) · [附件解析](../backend/app/infra/artifacts/attachments.py) |
| Harness 与公共运行服务 | 通用动作校验、参数权限、超时、预算、动作记录、重试、租约、检查点和产物输出接口。用于支撑各岗位工具的执行生命周期。 | [Harness 执行循环](../backend/app/harness/loop.py) · [通用调度](../backend/app/infra/queue/worker.py) · [运行存储](../backend/app/infra/state/sqlite.py) |

## 接入第二个岗位时

当前 API 和 Runner 直接导入 `deep_researcher` 的配置、动作或报告实现，动作模型也包含研究特有字段。接入第二个岗位时，先在装配层登记 `employee_id` 对应的岗位实现，提交时校验该标识并保存岗位版本。Runner 领取任务后按快照解析岗位，调用统一接口完成上下文生成、岗位动作解释和成果验收。 [API 绑定点](../backend/app/api/research_routes.py) · [Runner 绑定点](../backend/app/harness/loop.py) · [动作契约](../backend/app/models/research.py)

岗位扩展提供流程、专业工具、领域规则和成果结构。可以复用的公共能力包括任务队列、租约与预算、工具运行权限、模型接入、文件处理、状态保存、事件和产物查询。可用科研绘图作为第二个接入验证，提交时选择岗位，仍使用相同的领取与恢复机制，由绘图岗位提供 SVG 成果和校验规则。接入验证覆盖岗位 A、B 同时执行、各自遵守并发配额与工具授权，以及 Worker 重启后使用原岗位版本恢复。
