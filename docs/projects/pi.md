# Pi：可嵌入的 Agent Harness 核心

> 研究日期 2026-12-13 · L3（限定于下述源码路径）· commit [631b8b1af330](https://github.com/earendil-works/pi/commit/631b8b1af33061a565d0775076ba8642c79322ad)。未运行上游测试，未完整审计 CLI、插件与持久化。

## 为什么研究 Pi

Pi 的价值不只是一个终端 Coding Agent，而是其将模型适配、决策循环、工具执行和上层产品交互分离的方式。原 badlogic/pi-mono 已于 2026-05-07 宣布迁移至 earendil-works/pi；安装包命名也已迁移。本文以新仓库固定 commit 为准，不将旧版本的接口视为当前接口。

| 层次 | 责任 | 本文证据 |
|---|---|---|
| pi-ai | 模型协议、流式响应及消息类型 | agent-loop 的调用接口，未全面审计 |
| pi-agent-core | Agent 状态、循环、工具编排 | agent.ts、agent-loop.ts |
| pi-coding-agent | 上层交互、工具集与扩展 | containerization 文档，未审计完整 CLI |
| 外部执行环境 | 约束实际命令、文件和网络 | 官方隔离说明；不是 core 自带安全边界 |

## 1. 入口与状态所有权

![Pi 核心调用链](/diagrams/pi-loop.svg)

在 [agent.ts L376–510](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/agent/src/agent.ts#L376-L510)，Agent.prompt 检查 activeRun，拒绝同一对象上的并发 prompt；runPromptMessages 使用 runWithLifecycle 承载 runAgentLoop，将上下文快照、配置和事件回调传给循环。createContextSnapshot 对消息和工具数组做浅拷贝，不能由此推断深度不可变性或跨进程事务隔离。

Agent.continue 并非任意恢复：它检查历史，并根据最后消息角色与 steering/follow-up 队列决定继续或报错。低层 runAgentLoopContinue 也限制以 assistant 结尾的历史。将这个方法直接当作 crash recovery API 会遗漏外部副作用、持久化边界及未完成工具调用。

**设计启发：**一个 Agent 对象的单运行限制只保护本进程内的状态；多 Worker 服务化还要建立 Session 级租约与 fencing token。见 [Agent Server](../handbook/03-agent-runtime/agent-server.md)。

## 2. 双层循环：工具推进与新消息调度

[agent-loop.ts L172–333](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/agent/src/agent-loop.ts#L172-L333) 的 runLoop 包含两层循环。

- 内层负责一轮推理、工具批次、工具结果入上下文，并检查 steering 消息。
- 外层在自然结束时检查 follow-up 队列，以及 finishTurn 是否明确要求继续一轮。
- prepareNextTurn 可更新 context/model/thinkingLevel；prepareRequest 在具体模型请求前再调整配置。
- error、aborted 等停止原因直接走结束分支；达到输出长度限制时，工具参数可能被截断，即使能解析也不能执行。

这里最值得复用的是**将运行中的输入与自然结束后的输入区分开**，而不是把所有新消息都塞进同一个 FIFO。steer 并不意味着能在任意位置抢占已发起的外部操作。取消信号也不是已完成副作用的撤销协议。

## 3. Context 与模型适配的边界

[streamAssistantResponse L390–480](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/agent/src/agent-loop.ts#L390-L480) 的请求路径依次使用 transformContext、convertToLlm、normalizeContext、getApiKey 和 streamFunction。流式事件更新当前 assistant 消息，结束时以最终结果替换中间状态并发出 message_end。

这表明内部 AgentMessage 与模型协议消息不是同一层；对自研系统而言，原始事件记录、上下文视图、供应商请求三者应分别建模。getApiKey 可动态解析凭证，但不是租户鉴权或秘密代理。

[declareToolChanges L342–385](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/agent/src/agent-loop.ts#L342-L385) 将实际可执行工具与消息历史声明的工具集合进行比较，并将差异加入 system 消息。这个版本不是简单地永远复用初始化时的工具列表。回放工具声明能帮助恢复模型可见能力的历史，但真正执行仍需要运行时授权。

## 4. 工具批次与事件顺序

[executeToolCalls L518–535](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/agent/src/agent-loop.ts#L518-L535) 检查全局执行模式和单个工具的 executionMode；任一工具声明 sequential 会使该批走串行路径。

[executeToolCallsParallel L592–656](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/agent/src/agent-loop.ts#L592-L656) 先按工具调用顺序执行准备步骤，再并发启动已准备的执行函数。完成事件可以乱序出现；Promise.all 按输入顺序返回结果，随后按这一顺序构造 toolResult 消息。因而 UI 的完成事件顺序与模型 transcript 顺序不是一回事。

| 行为 | 启发 |
|---|---|
| 准备与执行分离 | 权限和参数校验可放在执行前 |
| 并发执行、顺序汇集 | 以 tool call ID 关联事件和结果 |
| 批次级串行退化 | 有依赖的写操作必须明确排序 |
| 截断输出拒绝执行 | 不将可解析 JSON 等同完整意图 |

源码只证明当前调度分支，不证明并发文件修改一定安全。对于同一个 Workspace 的写入，仍需工具级锁、版本检查或独立工作树。

## 5. 安全与 Runtime/Sandbox 解耦

[官方隔离文档](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/coding-agent/docs/containerization.md) 列出了全进程 Docker、Docker Sandboxes、OpenShell、Gondolin 工具委派等模式。其中 Gondolin 示例保留宿主 Pi，把内置工具和交互命令委派到 VM；未委派的扩展仍可能在宿主执行，命令也可能继承宿主环境变量。故工具委派必须覆盖所有可执行入口、过滤环境与凭证、在服务端实施权限校验，不能只替换 bash 就声称全量隔离。

## 6. 面向 Cloud Agent 的改造建议（L1）

将 Agent core 作为可信 Runtime 的一个实例，而不是直接暴露给用户执行任意扩展。每次 activation 加载持久 transcript 和授权工具，模型调用经过网关，远程工具委派给 Sandbox，事件订阅器保存最终模型响应和工具结果。崩溃恢复时需先对账未完成工具操作，再决定重建 Agent 或继续上下文。

最小验证应使用 mock streamFunction 和 fake remote executor：测试 steering 与 follow-up、混合串并行工具、输出截断、取消信号、乱序完成和 Worker 崩溃。本文仅完成静态源码研究，没有实际运行该版本 Pi。

## 参考与边界

- [迁移公告](https://pi.dev/changelog/2026/5/7/pi-has-a-new-home)
- [agent.ts](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/agent/src/agent.ts)
- [agent-loop.ts](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/agent/src/agent-loop.ts)
- [containerization.md](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/coding-agent/docs/containerization.md)

下一轮：SessionManager 的树状历史、扩展注册和实际工具后端调用路径。现有研究不能替代这些模块的源码验证。

## 二期源码研究

[SessionManager：树状历史与上下文重建](./pi-session.md) 已核实持久化、历史投影与分支路径（同 commit）。扩展及工具后端仍待研究。

## Pi Roam：从 Harness 到 Agent 应用平台

[第 6.8 章：Pi Roam 深度研究](../handbook/06-cloud-agent/pi-roam.md) 基于 v1.11.0 的固定源码核实 Session Worker、Pi Durable、Chord、动态插件、共享权限及工作机器边界，与本文的 Pi CLI core 研究互补。
