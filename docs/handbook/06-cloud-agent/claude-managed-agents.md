# 6.7 业界案例：Claude Managed Agents

> 证据级别：L2（Anthropic 工程文章与官方部署文档），查阅于 2026-12-20。图为本文依据官方组件职责绘制，不是厂商的内部拓扑。本文未获得发行包进行部署实测。

一家企业希望 Agent 在内网仓库修复代码、在隔离环境执行测试，并在浏览器断线后继续工作。但它有两个不同的要求：源码需留在内网；会话和评审历史也要由企业保管。把 Agent 放进一个企业自建容器，不一定同时满足这两个要求。**先问谁执行代码、谁持久化历史、谁接收模型上下文，再决定自托管哪一层。**

## 三种部署模式，三个不同的边界

| 模式 | Agent API、循环与会话存储 | Shell / 文件工具执行 | 模型推理 | 适合解决的问题 |
|---|---|---|---|---|
| 全托管（云 Sandbox） | Anthropic | Anthropic Sandbox | Anthropic | 不维护 Agent 基础设施，先验证产品流程 |
| 仅自托管 Sandbox | Anthropic | 企业自有 Sandbox / Worker | Anthropic | 本地执行、内网访问、控制执行环境 |
| 自托管 Managed Agents 服务与 Sandbox | 企业的 `cma-server` 与数据库 | 企业自有 Sandbox / Worker | Anthropic 或文档支持的推理提供方 | 企业持有会话状态、接入指定推理路径 |

第二种模式迁移的是**执行面**：企业 Worker 从托管服务领取会话的执行工作，在本地运行工具，再返回结果。工具所处理的文件可以留在本地，但工具输入、返回结果和对话仍经过 Anthropic 托管服务；不能把它写成“代码、日志永不出网”。例如，测试在内网执行，但若 stdout 含源码且作为工具结果返回，仍会穿过服务边界。 此外，托管的 Web Search / Web Fetch 仍由 Anthropic 执行；自托管 Sandbox 不会自动把这些工具或远程 MCP 连接迁进内网。[官方环境选择](https://platform.claude.com/docs/en/managed-agents/choosing-an-environment) · [自托管 Sandbox](https://platform.claude.com/docs/en/managed-agents/self-hosted-sandboxes)

第三种模式把**控制面和会话存储**也迁进企业。默认推理仍调用 Claude API，并传送该次推理所需的对话与工具信息；切到其他支持的提供方，改变的是数据发往哪里，并不自动获得本地 Claude 权重、离线推理或数据不出网的保证。发行包需要向 Anthropic 客户团队申请；不同推理路由的能力也不能假定完全等价。[自托管服务](https://platform.claude.com/docs/en/managed-agents/self-hosted) · [推理提供方](https://platform.claude.com/docs/en/managed-agents/self-hosted/inference-provider)

## Kubernetes 参考部署：循环在 Server，工具在 Worker

![自托管 Claude Managed Agents：CMA Server 接收请求并驱动模型，PostgreSQL 持久化会话；Dispatcher 轮询工作并分配每会话 Sandbox Pod，Pod 内的 Worker 执行工具并把结果传回 Server。](/diagrams/claude-managed-agents.svg)

图中组件取自 [Anthropic 的 Kubernetes 指南](https://platform.claude.com/docs/en/managed-agents/self-hosted/kubernetes)。实线表达职责与主要数据流，不表示网络连接发起方向或精确的时序。

1. **CMA Server 接收会话请求并驱动 Agent Loop。** 它负责 API、会话状态与模型调用，不在自己的进程里运行 Agent 的 Shell 或文件工具。
2. **Dispatcher 从 Server 轮询待执行工作。** 在该 Kubernetes 参考部署中，它给每个 Session 分配独立的 Sandbox Pod；Pod 内的 Worker 运行命令和文件操作，并送回结果。这个例子说明部署可按会话隔离执行环境，不代表每个会话需要一份常驻 Runtime。
3. **PostgreSQL 独立于两套 Helm Chart。** 官方指南要求 PostgreSQL 16 或更高版本。数据库保存 Agent、Session 与历史，不能把它当作工作目录、进程内存或工具副作用的完整备份。

从运营角度看，集群必须落实 Sandbox 隔离与网络策略，不能只凭“每会话一个 Pod”就认定租户间隔离成立。官方自托管总览还特意说明：动态工作流脚本与普通 Shell / 文件工具不是同一条执行路径，工作流脚本运行在服务进程中。评估部署时应单独核对这项能力与不同信任级别的部署边界，不能将图里的 Sandbox 边界推广到所有执行能力。[自托管安全责任](https://platform.claude.com/docs/en/managed-agents/self-hosted#your-security-responsibilities)

## 为什么把 Session 从 Runtime 和 Sandbox 里拿出来

Anthropic 的[工程文章](https://www.anthropic.com/research/managed-agents)（2026-04-08）描述了从单容器走向三组件分离的原因：开始时 Harness、Session 和工具执行挤在一个容器里，容器故障有可能同时丢失会话与执行现场；将会话事件记录移到 Harness 之外后，新的 Harness 可以读回历史，Sandbox 则可按需准备。上下文窗口是 Harness 为当前推理挑出的视图，**不是会话历史本身**。只有需要执行资源的任务才要在关键路径上付出 Sandbox 启动开销。该文章介绍的是架构设计与厂商经验，不是所有部署模式的启动时延保证。

分离也带来新的故障问题。设想修复任务刚让工具创建了 PR，Worker 却在回包前掉线：**Session 能恢复，不代表 GitHub 写入没发生**。重新挂接一个 Pod 也不能凭空恢复上一实例的未持久化文件。对有外部副作用的工具，本书建议在调用前保存稳定的操作标识，恢复时先查询远端证据、再决定是否重试；只在确认文件版本可恢复时重建工作区。这是工程建议，不是对 CMA 的重试、去重或工作区恢复实现所作的断言。

## 对自研系统的启发

- **接口先分开，进程不必先拆多。** 小规模第一版可以同进程实现 API 与 Harness，单独隔离工具执行，把 Session 事件放入独立的持久存储；达到吞吐瓶颈后，再将调度和计算拆开。公开指南并未说明 CMA 单个 Server 进程到底承载多少 Session，不能据此反推其 Runtime Pool 内部模型。
- **权限随职责划分。** 自托管文档区分应用访问 Server 的凭证、Worker 访问环境的凭证、Server 访问推理提供方的凭证。验收时不仅查主机上存放了什么，还要看哪些字段出现在工具结果、模型请求和日志里。
- **用故障验证“私有化”。** 对测试仓库注入一个不应出网的标记，分别检查 Sandbox 网络和实际模型请求边界；在工具调用前、回包前分别中断 Worker，观察会话、工作区和外部操作是否能各自恢复或明确进入待核对。若只有服务健康和页面可用，不能宣称恢复链路已经验收。

**证据边界**：本文只确认公开文档描述的部署方式和工程思路。未验证专有发行包、真实推理、Worker 故障后文件保留、跨环境迁移、队列投递语义或性能。评估具体版本时还应复核[自托管与托管版的差异](https://platform.claude.com/docs/en/managed-agents/self-hosted/differences)。

延伸阅读：[Runtime 与 Sandbox 分离](../03-agent-runtime/separation.md) · [持久任务与故障恢复](../03-agent-runtime/durable-execution.md) · [可观测性与对账实验](../12-hands-on/observability-reconciliation.md)
