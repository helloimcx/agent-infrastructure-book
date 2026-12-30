# 第四篇：Agent Sandbox

> 本页为旧编号导航。V3 正式阅读顺序见[全书目录](../index.md)，本页内容归入第 III 篇；原章节编号、图号、链接和实验入口保留。

Agent 可以生成任意命令与程序。Sandbox 的目的是在允许有用操作的同时限制其对宿主、其他租户、平台凭证和外部系统的影响。它不是一种固定产品，也不等于 Docker。本篇讨论隔离、调度、快照、网络与执行协议。

## V3 阅读顺序

1. [隔离原理](./isolation.md)：为何工作目录、环境变量和资源限制分别不足以构成 Sandbox。
2. [生命周期与集群放置](./lifecycle.md)：稳定资源身份、原子领取、未确认创建/删除和真实本地故障实验。
3. [Snapshot](./snapshots.md)：保存什么、如何核验恢复；再进入 Workspace 与远端执行。
4. [方案比较](./comparison.md)：将原理用于真实选择。不同供应商的能力仍需按固定目标环境验证。

前三章建立隔离、资源身份与恢复的技术原理；第四章把这些约束变成实际选型验收表。Linux 5.15、Docker、gVisor、KVM 的兼容性需要目标机器实测；本地 POSIX 反例不是安全隔离的证明。在结束本篇后，计算资源可以回收，但逻辑 Workspace 与可验证交付仍由各自权威控制。

延伸研究：[控制面三类模型](../../architecture/control-plane-models.md) · [状态所有权与检查点](../../architecture/state-and-checkpoints.md)。网络与凭据安全在安全篇统一展开；远端执行协议见 [5.3](../05-execution-environment/remote-execution.md)。

[上一篇：Agent Runtime](../03-agent-runtime/) · [下一篇：执行环境](../05-execution-environment/)
