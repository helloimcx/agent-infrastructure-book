# 第十二篇：工程实践

> 本页为旧编号导航。V3 正式阅读顺序见[全书目录](../index.md)，本页内容归入第 VI 篇；原章节编号、图号、链接和实验入口保留。

这部分是前六篇正文的动手入口，保留旧版第十二篇的参考实现与实验编号。目标是实现一个能接受代码任务、执行受控工具、记录进展并处理部分故障的 Cloud Coding Agent。我们先构造可运行的本地教学模型，再逐步增加真实模型、数据库、远端 Sandbox 和生产控制面。

## V3 动手入口

第一遍请沿 [V3 综合实战：六站可复验路线](./v3-walkthrough.md)，从干净 clone 执行真实 commands，区分各自新建的 fixture 与同一 SandboxPool/CAS/Journal 的实际交付接缝。无需真实模型或云凭据即可走完本地核心；更深的参考集群属于单独验收。

## 四站阅读路线

贯穿任务：用户提交一个小项目，请 Agent 修复错误并交付可验证的变更。下文用 Run R1 表示任务、Attempt A1/A2 表示前后两次领取、Operation O1 表示远端命令。它们是阅读用的标记，不是实验里的固定 ID。**第一遍按每站的“先读”走；想复现、换供应商或实现更复杂的保证，再打开深挖。**

### 第一站：最小闭环

**先读：**[12.1 最小 Harness](#_12-1-最小-harness-先验证软件契约) → [最小 Agent Server 实验](../../labs/agent-server.md)。本机用 Python 3.12 运行示例即可，不需要模型密钥或容器。

**走完能判断：**Run R1 被接受后，可以按同一 ID 查询结果。关闭客户端不等于取消 Run；脚本化模型的成功不代表真实模型会修代码。

**可选深挖：**

- [12.7 模型适配、远端执行与独立 Worker](./adapters.md)
- [12.9 模型配置、请求预算与 Usage Ledger](./model-usage.md)
- [12.11 PostgreSQL 与多 Worker 部署](./postgres-reference.md)
- [12.12 统一 Cloud Agent：持久模型循环与远端执行](./unified-agent.md)
- [12.13 Durable Agent Harness：多轮与多操作批次](./durable-harness.md)
- [12.14 Durable Workspace：版本化文件与工具注册表](./durable-workspace.md)

### 第二站：远端执行与可验证交付

**先读：**[12.8 远端执行账本](./remote-operations.md) → [12.22 端到端容器实验](./unified-command-cluster.md) → [12.23 固定版本的项目交付](./llm-command-agent.md)。仓库先固定文件版本，再把 Operation O1 交给隔离执行器。

**走完能判断：**退出码和产物必须对应同一份工作区快照；测试后再次改文件不能沿用上一份绿灯。

**可选深挖：**

- [12.10 E2B Provider 与 Sandbox-local Journal](./e2b-provider.md)
- [12.15 Real Sandbox Execution：版本绑定的真实测试](./real-execution.md)
- [12.16 Workspace Manifest 与多文件执行、产物回收](./project-manifest.md)
- [12.17 Sandbox 生命周期：资源租约、内容寻址与提交协议](./sandbox-lifecycle.md)
- [12.18 PostgreSQL Sandbox Control Plane：资源意图与跨进程接管](./managed-control-plane.md)
- [12.19 Remote Sandbox Service：网络边界、可恢复 RPC 与身份校验](./remote-sandbox-service.md)
- [12.20 Multi-node Sandbox Scheduler：容量准入、健康探测与固定路由](./multi-node-scheduler.md)
- [12.21 Production-oriented Sandbox Provider：受控命令与容器回收](./production-command-provider.md)

### 第三站：多租户与安全

**先读：**[12.24 多租户 Cell](./multi-tenant-command-agent.md) → [12.25 制品与授权](./secure-artifact-infrastructure.md)。继续阅读 12.27 前，按该章指引先准备生命周期基础配置。

**走完能判断：**能访问 R1 不等于能读别的租户或 Run 的产物；模型凭据不能跟着测试命令进入 Sandbox。

**可选深挖：**

- [12.27 密钥与工作负载身份：受限模型代理](./secret-identity-infrastructure.md)

### 第四站：故障恢复

**先读：**[12.26 可恢复发布与资源回收](./production-lifecycle.md) → [12.28 对账实验](./observability-reconciliation.md)。先猜一次：A1 已发出 O1，回包却丢了；A2 接手后，该查状态还是再发一次？

**可选深挖：**[12.29 灾备与恢复验收](./recovery-readiness.md) → [12.30 独立集群恢复与 PITR](./postgres-disaster-recovery.md) → [12.31 恢复后的外部对账](./external-recovery-evidence.md)。

**走完能判断：**用原 O1 与输入摘要查询已有结果，结果不明就停放，不把接管当成重新执行。恢复 Run、恢复文件和确认远端副作用是三件事。

## 12.1 最小 Harness：先验证软件契约 {#_12-1-最小-harness-先验证软件契约}

仓库新增 examples/minimal_harness.py，使用脚本化模型与内存工具实现多轮决策。它不需要 API Key，不执行真实 shell，也不访问外部网络。模型输出工具调用后，Harness 先验证类型、工具名称与参数，再执行并记录事件。达到步数预算、未知工具、非法参数和截断输出时停止，不擅自继续。

在仓库根目录运行：

```bash
python -m unittest discover -s examples -v
```

可单独运行新实验：

```bash
python -m unittest discover -s examples -p 'test_minimal_harness.py' -v
```

该实验只验证本地控制流和有限工具契约，不模拟真实 LLM、分布式并发或外部权限系统。模型接口、事件结构与工具注册表可替换；生产需要将 EventSink 和操作账本持久化，并将真实工具放入独立安全边界。

## 12.2 Agent Server：把循环变成任务资源

第二版新增 [可运行的最小 Agent Server](../../labs/agent-server.md)，组合 SQLite 持久领取、脚本化 Harness 与真实本机 HTTP/SSE 接口。它只执行确定性文本计数，验证提交、接管、结果与重连，不是完整多租户或远端 Sandbox 服务。后续新增[生命周期实验](../../labs/agent-lifecycle.md)，验证提交前审批、取消与终态竞争。

建议第一版数据表为：

| 表 | 主要字段 |
|---|---|
| sessions | id、tenant_id、head、version |
| runs | id、session_id、status、epoch、lease_until |
| run_events | run_id、seq、kind、payload |
| operations | id、run_id、parameter_digest、state、result_ref |
| outbox | id、aggregate_id、event_type、delivery_state |
| workspaces | id、tenant_id、version、retention |

本地示例 API 在同一事务写入请求映射、runs 和初始事件，以同库 request_key 去重；正式多租户版本应在认证 scope 内去重。外部 broker 通知若需要，采用同事务 outbox；本地示例不依赖独立 broker。事件接口按 seq 追赶历史与实时更新。客户端不持有 Worker 生命周期；Worker 领取后才驱动 Harness。

最小服务可用任意熟悉的 Web 框架实现，关键不在语言选择，而在状态转换、事务和授权。第 3 篇提供领取 SQL 和状态机边界。实现完成后用重复提交、客户端断线和两个 Worker 同时领取测试。

## 12.3 接入远程 Sandbox

新增 [12.8 远端执行账本](./remote-operations.md)，复用 HTTP/SSE API 并接入独立持久供应商替身，验证 operation_id、等待释放、未知结果和取消确认。未运行真实 Sandbox。

新增 [模型与 Sandbox 适配器](./adapters.md)：真实 Chat Completions HTTP 接口、独立 Worker 进程和可选 E2B 固定命令 smoke。真实服务调用未实测；后续固定探测已接入独立 Run 状态机，见 12.8 与 12.10。

为 Executor 定义 create_environment、start_command、get_execution、read_output、cancel、delete_environment 等接口。选择支持目标集群的 SDK 后，先在隔离测试环境验证以下流程：

1. 从固定镜像创建 Sandbox，记录 environment_id 与 generation。
2. 通过受控文件接口写入测试文件，读取并确认内容。
3. 启动确定性命令，保存 execution_id 并获取输出。
4. 在命令运行时断开客户端，再查询状态与追赶日志。
5. 取消另一个长命令，验证执行服务报告真实终态。
6. 交付文件后回收 Sandbox，确认凭据、路由及资源释放。

不同 SDK 的参数、日志续接和生命周期能力并不相同，不能将上述接口名当作所有供应商的真实 API。E2B、OpenSandbox、CubeSandbox 和 Kubernetes Agent Sandbox 的研究入口见[方案比较](../04-agent-sandbox/comparison.md)。

本仓库没有实际 Sandbox 集群凭据，本节是可执行验收步骤，而非已完成的远端部署。

## 12.4 Worker 接管与持久执行实验

已有 examples/runtime_pool.py 和对应测试模拟 lease 与 fencing；examples/durable_recovery.py 使用 SQLite 模拟外部效果发生后本地结果尚未提交的恢复窗口。先分别运行[Runtime Pool 实验](../../labs/runtime-pool.md)和[持久执行故障注入](../../labs/durable-recovery.md)，理解为什么不能单靠重试恢复 Agent。

进一步集成时，Worker 领取 Run 后加载最后提交事件和 Workspace version。每次模型完成或工具执行结果落盘时更新 checkpoint；进入等待状态时保存恢复条件。Worker A 失联后由 B 取得新 epoch，先查询未完成工具，再重建模型上下文。若下游无法确认外部动作，则进入 needs_reconciliation，而不是自动再次执行。

## 12.5 从实验到完整产品

实施可分四个里程碑：

| 里程碑 | 可交付成果 | 验收条件 |
|---|---|---|
| M1 本地 Harness | 模型适配、受控工具、事件 | 固定任务测试通过 |
| M2 服务化 | Run API、数据库、事件订阅 | 重复接受、断线恢复 |
| M3 远端执行 | Sandbox、Workspace、凭证代理 | 授权、命令查询与资源回收 |
| M4 生产恢复 | Worker Pool、操作账本、观测 | 故障接管、预算、跨租户测试 |

真实 LLM 集成应记录模型版本、工具定义、实际调用成本与 stop reason。真实 Sandbox 集成需验证实际运行时的 Linux 内核、权限和网络要求。集群测试不能用本地 mock 结果替代。

交付物必须来自实际文件版本与测试状态。用户可获得 commit/diff、测试日志、任务摘要及失败限制。模型生成的完成说明不是唯一证据。

## 12.6 全书回顾

从 Harness 到 Cloud Agent，本书反复强调三类解耦：模型决策与不可信执行分离、持久身份与临时计算分离、语义历史与环境状态分离。每次解耦都带来接口、权限、状态一致性及故障恢复责任。

不要在第一天构建完整的多集群平台；先确保一个 Run 可以被安全接受、正确执行、可重连观察、验证交付和有限恢复，再按测量结果增加基础设施。技术研究库为后续版本提供真实实现证据，实验用于验证具体机制。

本篇同时包含脚本化示例和以真实 Docker／PostgreSQL 为底座的参考实验。真实 LLM、云供应商以及生产规模验证按各章的证据边界判断，不因为 CI 通过就自动成立。

[上一篇：生产工程](../11-production-engineering/) · [返回全书目录](../)


