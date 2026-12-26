# 第六篇：Cloud Agent

前五篇建立了逻辑循环、运行时、隔离资源与执行环境。本篇将它们组合为一个面向多租户的云端 Agent 产品。核心问题是：如何使用户的目标独立于设备连接，并让长期身份、执行任务与计算资源具有各自的生命周期。

## 第二版深化章节

- [6.4 持久身份与按需激活](./activation.md)

- [6.7 业界案例：Claude Managed Agents](./claude-managed-agents.md)
- [6.8 业界案例：Pi Roam —— 从持久化 Harness 到可演化的 Agent 应用平台](./pi-roam.md)

## 6.1 参考架构：一条任务如何贯穿系统

![Cloud Agent 参考架构](/diagrams/cloud.svg)

入口 Gateway 完成用户认证、租户选择、幂等提交与流量限制。Task Service 保存 Run 和 outbox；Scheduler 分配 Runtime Worker；Harness 通过 Model Gateway 调用模型，通过 Tool Gateway 访问 Sandbox 或外部能力。Event Store 保存权威进展，Artifact Store 保存交付文件，Workspace Store 保存可恢复的版本。

Sandbox Manager 根据执行要求分配环境，返回短期访问能力，而不是直接向客户端暴露任意节点管理权限。Run Service 不需要持有底层 hypervisor 操作权限；它只通过受控接口声明所需资源。

用户提交修复任务后，Run R1 被接受。Worker 读取 Session、获取 Workspace 和 Sandbox，模型产生工具调用，工具结果被持久化。测试长时间运行时，用户可断开连接。若 Worker 崩溃，新的 Attempt 核对 execution_id、最后事件与 Workspace 版本，再决定等待或继续。最终交付代码、测试证据和 PR 链接，按策略回收执行资源。参见[参考架构详解](./reference.md)。

## 6.2 三种 Agent Hosting 形态

| 模式 | 执行方式 | 适用与代价 |
|---|---|---|
| 每 Run 一个 Sandbox 内 Agent | 外层管理 CLI 进程 | 兼容既有 Agent，启动和凭证代理成本较高 |
| 共享可信 Runtime + 独立 Sandbox | 逻辑 Worker 驱动 Harness | 便于多租户控制，需维护远程工具协议 |
| 持久 Actor + 按需激活 | 事件激活逻辑或环境 | 适合大量闲置身份，需要复杂恢复与路由 |

第一种可以作为产品验证的起点；第二种适合能够控制 Harness 实现的工程团队；第三种并不一定需要完整 VM 恢复，可以按工作类型选择文件级或机器级持久化。Cloudflare Durable Object 与 Fiber 体现应用逻辑的按需激活，Substrate 则在隔离执行层实现 Actor/Worker 解耦，两者并非同一层。

## 6.3 异步任务、通知与人机协作

人机交互应建立在持久状态机上。Run 进入 waiting_approval 时保存 tool operation、参数摘要、请求人、到期时间与审批策略。批准后重新验证租户、资源权限和参数未变化，再重新调度。如果参数发生修改，则原审批失效。

对于长期任务，用户界面需要显示当前事实，而不是无限 spinning。状态可以分为等待资源、运行中、等待输入、恢复中、待核对和终态。每次进展事件附带 run_id、seq 和可理解的摘要；技术日志单独提供。通知事件通过 outbox 投递，重复消息按 notification_id 去重，发送失败不应该改变已完成 Run 的结果。

对于取消，先持久记录取消意图，再传递到 Runtime 与远端执行器。若外部工具已完成且无法撤销，最终状态必须描述该事实，不能将取消当作回滚。

## 6.4 Always-on Agent：不必永远占用计算

长期个人助手往往在等待用户消息、定时计划、外部任务完成或审批。应把 Agent 身份、inbox、计划、任务与激活资源分开。每次事件抵达，先持久保存，按 event_id 去重，再触发 activation。处理完成或进入可恢复等待时释放计算，持久化下一次唤醒条件。

定时任务需要明确时区、漏跑补偿、重复触发语义和最大积压。比如“工作日 9 点检查 PR”不能简单由一个常驻进程 setInterval 实现，进程重启或时钟变化可能产生漏跑或重复运行。应根据 schedule_id 与逻辑触发时间生成唯一 occurrence_id，记录是否已接受。

多个事件同时触发同一 Agent 时，系统应决定是串行更新同一 Session、创建独立 Run，还是合并相同事件。该决策由业务语义决定，不由网络到达顺序隐式决定。

Cloudflare Fiber 的 checkpoint 与恢复 hook、Substrate 的流量唤醒与 worker epoch 校验提供两个层次的案例。详见[Always-on Agent](./always-on.md)、[Cloudflare Agents](../../projects/cloudflare-agents.md) 与 [Substrate](../../projects/substrate.md)。

## 6.5 多租户成本与资源隔离

租户成本由模型 token、Runtime activation、Sandbox CPU/内存时间、持久存储和网络流量组成。空闲 Agent 不消耗专属 CPU 不代表免费，数据库记录、定时触发和快照仍有成本。配额应同时限制活跃 Run、累计 token、Sandbox 并发及存储，而不是仅限制请求次数。

调度时先检查预算和权限，再预留必要资源；等待用户确认时释放可释放的资源，避免长期空闲环境占满池。用户取消或任务结束后异步对账资源，处理未释放的租约和孤儿实例。计费记录按稳定 operation/usage ID 去重，不能因消息重复投递而重复计费。

## 6.6 从单机原型到生产

第一版只需要一个可信 Agent Server、关系数据库、独立 Sandbox 接口和对象存储。先实现稳定 Run ID、可重连事件、资源权限、最小操作账本和交付产物；随后引入公平调度、独立 Worker Pool、弹性环境池与恢复机制。不要在未验证用户目标前构建多集群调度。

发布前用故障矩阵检验：API 响应丢失、Worker 重启、Sandbox 节点失联、客户端断网、审批超时、模型限流和外部工具未知结果。只有在状态正确、权限可控的前提下再优化激活与首 token 延迟。

本篇架构为参考设计，未声称对应任何闭源 Cloud Agent 的内部实现。下一篇讨论支撑持久身份与任务恢复的数据基础设施。

[上一篇：执行环境](../05-execution-environment/) · [下一篇：State & Memory](../07-state-and-memory/)
