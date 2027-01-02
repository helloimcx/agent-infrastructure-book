# 电子书目录

《Agent 基础设施：原理、架构与工程实践》研究的不是如何调用某个 Agent SDK，而是如何把不确定的模型决策变成可验证的执行，并在断网、并发、资源不足、权限撤回和外部结果不确定的情况下可靠交付。

从[序言](./preface.md)开始。正文采用六篇递进结构；边读边沿[综合实战六站](./12-hands-on/v3-walkthrough.md)运行对应实验。全书使用同一个修复测试的教学问题 R1，但不是所有示例运行于同一部署：各站明确标识独立 fixture、共享实现与真正传递的身份和产物。

## 第一篇 · Harness：从模型输出到可验证动作

**问题：** 模型会提出错误的工具参数、重复动作，或提前宣称成功。软件凭什么判定完成？

- [为什么需要 Agent 基础设施](./01-fundamentals/overview.md) · [组件的边界](./01-fundamentals/boundaries.md) · [资源模型与生命周期](./01-fundamentals/lifecycle.md) · [Agent-Native Infrastructure](./01-fundamentals/evolution.md)
- [从零实现 Agent Loop](./02-agent-harness/loop.md)：脚本化模型、真实失败测试、工具反馈和独立验收。
- [工具系统](./02-agent-harness/tools.md)：参数校验、调用身份、版本绑定与副作用。
- [上下文工程](./02-agent-harness/context.md)：有限预算下投影完整工具组，不改写权威历史。

读完可以实现一个有明确停止条件和验证条件的本机循环。若工作进程消失，循环如何继续？进入第二篇。

## 第二篇 · Runtime：跨故障保留运行状态

**问题：** 同一个请求在断网前是否已被接受？旧 Worker 的迟到结果是否仍有效？

- [Agent Server](./03-agent-runtime/agent-server.md)：请求身份、持久受理与事务。
- [Session](./03-agent-runtime/session.md)：不可变历史树与并发版本。
- [Event Stream](./03-agent-runtime/event-stream.md)：连续游标、重连与背压。
- [Event Store 与 Checkpoint](./07-state-and-memory/event-store.md)：权威状态、事件与可重建投影。
- [Runtime Pool](./03-agent-runtime/pool.md)：领取、租约、世代与容量。
- [Durable Execution](./03-agent-runtime/durable-execution.md)：外部效果发生与否不确定时如何接管。
- [Runtime 与 Sandbox 分离](./03-agent-runtime/separation.md)：跨进程执行、自有状态与远端资源身份。

读完可以区分一次逻辑 Run、历次领取以及外部操作，并基于持久证据恢复。下一篇把执行环境纳入同样严格的边界。

## 第三篇 · Sandbox：隔离与执行环境

**问题：** 同 UID 的工作目录不是安全隔离，绿灯测试也不一定对应现在的文件版本。

- [隔离原理](./04-agent-sandbox/isolation.md)：进程、文件系统、内核与虚拟化。
- [生命周期与分配](./04-agent-sandbox/lifecycle.md)：资源身份、预热、未知创建和回收。
- [快照与恢复](./04-agent-sandbox/snapshots.md)：从保存字节到满足恢复资格。
- [Workspace 文件接口](./05-execution-environment/workspace.md)：名字、路径解析与分层文件树。
- [Workspace 版本](./05-execution-environment/workspace-versions.md)：CAS、报告绑定与原子导入。
- [远程执行](./05-execution-environment/remote-execution.md)：命令身份、取消、日志游标。
- [Artifact](./05-execution-environment/artifacts.md)：不可变产物、查验、授权与回收。
- [Sandbox 选型](./04-agent-sandbox/comparison.md)：四类契约与端到端验收。

读完可以设计稳定的资源和文件版本接口，并区分本机逻辑实验与生产安全隔离。综合实战第三站将真实连接发布、执行与报告导入。

## 第四篇 · Cloud Agent：多租户与持续运行

**问题：** 用户离线、节点失联或等待子任务期间，目标仍然存在，但不必独占计算资源。

- [集群控制面](./06-cloud-agent/reference.md)：节点选择、容量与既有资源恢复。
- [任务调度与持久委派](./09-orchestration/scheduling.md)：依赖图、准入、公平与死锁反例。
- [Always-on Agent](./06-cloud-agent/always-on.md)：时间语义、漏触发与积压。
- [按需激活](./06-cloud-agent/activation.md)：持久 inbox、休眠与跨设备恢复。
- [Project Coordinator](./09-orchestration/project-coordinator.md)：项目级持久线程、事件订阅、注意力调度和共享记忆并发。
- [9.7 OpenAI EIM-1 案例](./09-orchestration/eim1.md)：同伴提议、目标变更与撤权后的消息重放。

读完可以设计不依赖某次设备连接的执行服务。下一篇交代服务能读取什么、被允许执行什么，以及为什么。

## 第五篇 · Memory & Security：证据、协议与授权

**问题：** 旧索引、模型输出或曾经有效的批准，都有可能已不能作为当前权威依据。

- [记忆流水线](./07-state-and-memory/memory-pipeline.md)：来源、revision、删除与检索回读。
- [Agent 记忆与 Dreaming](./07-state-and-memory/agent-memory.md)：候选、重新验证、发布与预算。
- [能力与模型网关](./08-capabilities-and-protocols/gateways.md)：协议适配、流式组装与审计身份。
- [多租户能力授权](./10-security/capability-authorization.md)：实际主体、资源、审批摘要和撤回。
- [凭据与模型代理](./10-security/credentials.md)：短期能力、一次性消费、未知费用与信任边界。

读完可以区分候选信息与权威事实、模型协议与执行授权，以及已受理与已生效。

## 第六篇 · Production：运维、容量与恢复

**问题：** 漂亮的仪表盘与绿灯 CI 是否足以证明用户的目标可靠交付？

- [可观测性与 SLO](./11-production-engineering/observability.md)：基于完成记录的指标、成熟 cohort 和对账。
- [可靠性与成本](./11-production-engineering/reliability-cost.md)：突发容量、预算、评测与灾难恢复的多水位。
- [综合实战：六站可复验路线](./12-hands-on/v3-walkthrough.md)：从干净 clone 复验各篇机制与真实跨层接缝，再进入参考集群。

本地可复验契约不代表真实云供应商、生产压力、模型效果、厂商费用或安全认证已验证。每章有证据与限制；[参考工程](./12-hands-on/)进一步提供独立集成实验和 CI 入口。

## 附录与旧编号

- [术语表](/glossary/)：统一身份、状态、执行与恢复语义。
- 业界研究：[Anthropic Prompting Playbook](./02-agent-harness/prompting-playbook.md)、[Opus 5.6 与目标驱动的 Harness](./02-agent-harness/opus56-harness.md)、[Claude Managed Agents](./06-cloud-agent/claude-managed-agents.md)、[Pi Roam](./06-cloud-agent/pi-roam.md)、[项目研究](/projects/)。
- [参考工程全部实验与旧四站路线](./12-hands-on/)：保留原 12.x 编号，适合按部署或机制选择更深的实验。

旧 URL、图号和章节编号保留，便于已有笔记与源码引用继续使用。以下是旧目录在六篇中的位置；旧目录中的概述和案例不等同于 V3 核心正文。

| 原目录 | 新阅读位置 |
|---|---|
| [01 基础与演进](./01-fundamentals/) · [02 Harness](./02-agent-harness/) | I |
| [03 Runtime](./03-agent-runtime/) | II |
| [04 Sandbox](./04-agent-sandbox/) · [05 执行环境](./05-execution-environment/) | III |
| [06 Cloud Agent](./06-cloud-agent/) · [09 编排](./09-orchestration/) | IV |
| [07 状态与记忆](./07-state-and-memory/) | II（Event Store）与 V（Memory） |
| [08 能力与协议](./08-capabilities-and-protocols/) · [10 安全](./10-security/) | V |
| [11 生产工程](./11-production-engineering/) · [12 工程实践](./12-hands-on/) | VI 与参考实验 |

V3 六篇核心正文、本机复验及首轮独立技术审读已完成；集成门禁是独立验收，不能用章节数量或构建成功代替。可在仓库的 V3 计划记录中查阅各次实验及尚未验证的边界。
