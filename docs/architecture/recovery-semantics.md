# 三种恢复语义：Session、Fiber 与 MicroVM

> L1 架构综合，依据三个固定版本的限定源码研究；不是性能排名。

## 1. 先区分被恢复的对象

| 机制 | 保存的对象 | 恢复后得到什么 | 不自动恢复 |
|---|---|---|---|
| [Pi SessionManager](../projects/pi-session.md) | JSONL 历史树及上下文投影信息 | 指定分支的模型上下文与设置 | 运行中的工具、进程、外部副作用 |
| [Cloudflare Fiber](../projects/cloudflare-agents.md) | Task 记录及应用显式 checkpoint | 任务身份、恢复 hook 所需状态 | 原 closure、未持久化执行位置、外部副作用 |
| [E2B UFFD](../projects/e2b-memory.md) | VM 内存、设备及对应 rootfs 快照 | 兼容环境的 guest 执行状态 | 外部系统的一致回滚、模型服务当前状态 |

三者不是互相替代的方案。Pi 是语义历史；Fiber 是逻辑任务恢复；E2B 是机器状态恢复。若只做 coding 文件任务，可能无需 VM 内存快照；若操作长期运行的桌面应用，则仅恢复 transcript 不够。

## 2. 一个故障案例

Agent 发起远端编译并收到执行 ID；修改工作区后准备提交；此时 Runtime 崩溃。若只恢复消息历史，不知道编译是否仍在执行。若只恢复 Fiber snapshot，但缺少 Workspace 版本，可能恢复错误文件。若恢复旧 VM 镜像，则可能重新发起已经完成的外部请求。

推荐独立建立 operation ledger 与 checkpoint manifest，记录 run_id、session leaf、event_seq、workspace version、execution_id、可选 VM snapshot ID 与 remote readiness。恢复次序：

1. 获取有效 Run lease / fencing token。
2. 检查已发布的 manifest 及兼容性。
3. 恢复 Session 语义历史和相匹配的 Workspace。
4. 查询未完成 execution / tool operation；可恢复环境则附接，不盲目重复执行。
5. 从已确认的逻辑边界重建 Agent Loop，必要时等待人工核对。

不要把数据库更新、对象存储上传、外部操作及 VM 暂停假定为一个原子事务。分别定义提交边界与不确定结果处理。

## 3. 选择恢复粒度

| 任务类型 | 优先持久化 | 何时增加 VM snapshot |
|---|---|---|
| 问答、短时工具 Agent | transcript 与工具账本 | 通常不必要 |
| Coding Agent | 上述 + Workspace 版本与产物 | 环境难以重建或运行态很重要 |
| 长时间浏览器、IDE、桌面 | 上述 + 环境句柄与业务恢复点 | 需恢复进程内存/桌面状态且兼容条件满足 |
| Always-on Agent | 持久身份、inbox、计划及任务 checkpoint | 某次 activation 确实依赖复杂运行态时 |

任务恢复 SLO 至少包含语义恢复正确性、RPO、RTO、重复外部动作风险、用户可见进度一致性。不能用 microVM 启动时间替代完整任务恢复时间。

## 4. 最小验收方案

构造四个故障点：模型响应提交前、工具成功但结果未落盘、Workspace 提交完成但 manifest 未发布、VM snapshot 仅本地就绪。分别注入 kill 或模拟失联，核查恢复者不会把不同版本的状态混合，也不会对不确定写操作直接重试。

本页是参考设计，未完成跨三个上游系统的集成实验。可先复用 [持久执行故障注入](../labs/durable-recovery.md) 的本地模型，再扩展至真实集群。

关联：[状态所有权与检查点发布](./state-and-checkpoints.md)。
