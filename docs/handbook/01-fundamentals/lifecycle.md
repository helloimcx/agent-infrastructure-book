# 1.3 Agent 的资源模型与生命周期

如果一个云端 Agent 服务只有 user_id 和 session_id 两个标识，早期也许足以保存聊天记录。一旦支持多个任务、工具并发、失败恢复及工作区保留，就会出现难以回答的问题：用户关闭页面后任务是否继续？第二次运行是否使用原文件？重试是新任务还是同一任务接管？一个已经结束的任务能否仍然拥有后台命令？

这些并不是 UI 细节，而是资源建模问题。

## 1. 将身份、任务和执行实例拆开

本书使用如下工作定义。它们是贯穿后续章节的设计词汇，不代表行业统一 API。

| 资源 | 生命周期 | 权威状态 |
|---|---|---|
| Agent | 从创建到删除 | 配置、能力策略、长期身份 |
| Session | 跨多次交互 | 历史树、当前 head、上下文设置 |
| Run | 接受目标到任务终态 | 状态机、预算、事件序列 |
| Attempt | 一次 Worker 领取到交还/失效 | lease、epoch、worker_id |
| Tool Operation | 一次逻辑工具调用 | operation_id、参数摘要、结果 |
| Execution | 一次具体远端执行 | execution_id、输出位置、退出状态 |
| Workspace | 创建到版本保留期结束 | 文件树、分支、产物 |
| Sandbox | 申请到回收 | 环境 ID、generation、节点及运行状态 |

这些标识不可随意互换。可从三个关系判断一个资源是否应该独立存在：

- 一对多：R1 故障接管后 A1 与 A2 是两次 Attempt，不能把第二次 Worker 领取记录成用户发起第二个 Run。
- 跨生命周期：R1 结束后 W1 的产物仍可能需要保留；B1 被回收不应把 W1 的权威版本同时删除。
- 独立失败：O1 的远程结果不确定，R1 可以暂停等待；另一个无关 Run 无需等待 O1。不能用同一个全局「运行中」布尔值表达这三种资源。

一个 Session 可有多个 Run；同一 Run 在故障后可以产生多个 Attempt。一个 Tool Operation 可由远程执行服务处理，并有独立 Execution 标识；是否允许发起第二次执行取决于工具的副作用语义。Workspace 可以跨多个 Sandbox 生命周期存在；一个 Agent 可以有多个 Session，也可以在没有活跃 Run 时继续拥有长期身份。

例如 R1 首次由 W-A 领取，得到 epoch=1；Worker 失联后由 W-B 获得 epoch=2。对用户仍是同一个 R1，而不是复制一份任务历史。epoch=1 的 Worker 若恢复网络，不再有权推进 R1 的权威状态。

## 2. Run 状态机

![Run 状态与资源生命周期](/diagrams/fundamentals-run.svg)

上图是目标状态机（简化了取消中间状态）；不能把所有转换都理解成当前参考实现已支持。现有 SQLite teaching server 有 queued、waiting_approval、running、cancel_requested、succeeded、failed、canceled，而等待远程工具与外部对账需要后续扩展。

一个教学状态机包括 queued、running、waiting_tool、waiting_approval、succeeded、failed 和 canceled。生产还可能需要 cancel_requested、needs_reconciliation 等状态。

| 转换 | 前置条件 | 需要持久化 |
|---|---|---|
| 接受 → queued | 权限、配额和幂等键通过 | Run 与待调度事件 |
| queued → running | Worker 取得有效租约 | Attempt、epoch |
| running → waiting_tool | 工具意图已提交 | operation_id、恢复条件 |
| running → waiting_approval | 需要人工授权 | 审批对象、参数摘要 |
| waiting → queued | 收到关联的有效结果或批准 | 输入事件、可执行状态 |
| running → succeeded | 目标完成、必要成果已保存 | 终态、结果引用 |
| 任意非终态 → cancel_requested | 合法取消请求 | 取消意图 |
| cancel_requested → canceled | 执行停止已确认，或满足明示的终止策略 | 终态及未确认副作用说明 |

是否在等待工具期间释放逻辑 Worker，由任务是否可恢复、工具协议能否重新查询、内存成本和时延目标决定。等待审批时尤其不应无条件占用昂贵计算资源。

用户关闭页面不是 canceled；HTTP 连接超时不是 failed；Sandbox 创建成功也不是 Run running 的充分条件。每个状态必须对应明确的事实。

## 3. 一个 Run 的时间线

假设用户提交修复任务：

- t0：服务持久接受 R1，返回 run_id，客户端订阅事件。
- t1：Worker 领取 R1，申请 Sandbox，保存环境引用。
- t2：模型响应包含工具调用，先记录 operation_id 后发起执行。
- t3：远端返回 execution_id，日志持续写入；客户端可以断线。
- t4：测试失败，工具结果入历史，Harness 继续决策。
- t5：需要用户确认创建 PR，Run 保存 waiting_approval 并释放可释放的计算。
- t6：批准事件到达，重新调度，检查参数和权限后执行。
- t7：交付成果，完成 Run，按策略保留 Workspace 并回收 Sandbox。

时间线不是硬编码计划；模型可以在 t2–t4 之间多次循环。基础设施规定的是每种动作的可观察边界。

## 4. 如何通过数据验证生命周期，而非只验证画面

试看真实的 [AgentStore](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/agent_server.py) 和 [RuntimeStore](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/persistent_runtime.py)（固定基线）。

在运行中的事务里，提交成功结果的条件是 state=running、worker/epoch 匹配且 lease 尚未过期。如果用户先成功写入 cancel_requested，那么之后旧 Attempt 提交成功时上述条件不成立；若成功事务先提交，则迟到的取消请求不覆写 succeeded。由此我们可以从「取消与成功同时发生」的反例推出：终态和结果不能由不同独立的无条件更新决定。

本地实验已有 `test_agent_lifecycle.py` 覆盖两种顺序、审批重复与迟到、过期取消者回收等边界。运行：

```bash
python -m unittest discover -s examples -p test_agent_lifecycle.py -v
```

该纯计算实现可以通过过期取消者回收直接进入 canceled；不能推广为真实副作用已经消失。复现实际远程确认是后续章节的职责。生命周期前缀、资源图和对应状态必须有可检查的事实支撑。

## 5. 为什么持久接受需要事务边界

Run 记录、用户请求身份与初始状态事件应该共同持久化。否则「已接受」可能只是一条孤立记录，或一个无法恢复的任务。在本地 teaching server 中，Worker 直接扫描持久队列；若引入外部消息队列，还须协调数据库提交和通知动作。完整反例、事务实现以及真实 HTTP 断线实验在 [Agent Server](../03-agent-runtime/agent-server.md) 中展开。

## 6. 一致性并不来自一个全局快照

Agent 的历史、文件和远端操作分属不同系统。假设 Worker 在修改文件后崩溃，工具结果还未记录。Session 看起来停在上一步，而 Workspace 已发生变化。如果此时直接重放工具，可能生成错误结果或重复外部动作。

正确做法是将各层的持久版本关联起来：记录 Session leaf、最后已提交 event_seq、Workspace 版本、远程 execution_id、未确认的 operation_id 及可选 Sandbox snapshot。恢复者先获得有效 Attempt，再核对这些引用。不能确认的写操作应进入明确的不确定状态，而非自动猜测。

相关源码案例包括 [Pi SessionManager](../../projects/pi-session.md)、[LayerFS Workspace](../../projects/layerfs.md)、[Cloudflare Fiber](../../projects/cloudflare-agents.md)。这些机制分别解决不同状态边界，不是完整恢复方案的替代关系。

## 7. 资源回收不是任务结束的同义词

Run 成功后可以释放 Worker，但用户可能仍要访问成果，因此 Workspace 保留期限可能长于 Sandbox。反之，用户删除 Workspace 时，仍在运行的任务需要取消或拒绝继续写入。回收者必须确认资源所有者、generation 和引用关系，避免旧的回收任务删除新实例。

最小资源指标包括：运行中 Run 数量、排队时间、等待审批时间、有效租约数、Sandbox 就绪延迟、未确认工具操作数量、Workspace 保留成本。单纯统计用户数量不能反映这些瓶颈。

## 思考题

1. 一个用户同时提交两个会修改同一仓库的 Run，如何防止文件互相覆盖？分别考虑 Session 单写者、Workspace 分支和工具锁。
2. 远端命令已经结束但 Runtime 未收到退出事件，恢复者应该从哪里确认状态？
3. 用户点击取消后，外部邮件已经发送。界面应怎样表达任务状态和不可撤销的副作用？

这些问题将在 Runtime、Sandbox 和安全章节逐步解决。本章状态机与 SQL 是教学参考（L1），并非可直接上线的生产实现。

下一章：[从本地 Agent 到 Agent-Native Infrastructure](./evolution.md)。
