# 第六篇：Cloud Agent

> 本页为旧编号导航。V3 正式阅读顺序见[全书目录](../index.md)，本页内容归入第 IV 篇；原章节编号、图号、链接和实验入口保留。

V3 前三篇建立了逻辑循环、运行时、隔离资源与执行环境。本篇将它们组合为一个面向多租户的云端 Agent 产品。核心问题是：如何使用户的目标独立于设备连接，并让长期身份、执行任务与计算资源具有各自的生命周期。

## V3 阅读顺序

1. [6.1 Cloud Agent：从单机 Run 到集群控制面](./reference.md) 区分状态所有权、新分配与既有执行恢复。
2. [6.2 Always-on Agent](./always-on.md) 讨论在等待事件期间释放计算。
3. [6.3 持久身份与按需激活](./activation.md) 讨论稳定身份、唤醒及恢复。
4. [多 Agent 调度](../09-orchestration/scheduling.md) 讨论父子等待、资源形状、配额和公平。

案例：[Claude Managed Agents](./claude-managed-agents.md) · [Pi Roam](./pi-roam.md)。案例服务于机制，不替代可执行的主线。

执行后端、身份与激活生命周期不同；[Always-on](./always-on.md) 推导业务时间、漏跑和空闲计算，[激活控制面](./activation.md) 实验验证持久义务在通知丢失后的恢复、跨设备重连与审批，避免目录重复讲述机制。

## 6.5 多租户成本与资源隔离

[参考架构](./reference.md) 区分静态 Cell、节点绑定和受信控制面；[调度与公平](../09-orchestration/scheduling.md) 说明多维资源预留和未决占用。闲置 Agent 的计算、对象保留及计划唤醒的成本并不相同，生产工程篇进一步推导容量和成本。

## 6.6 从单机原型到生产

第一版只需要一个可信 Agent Server、关系数据库、独立 Sandbox 接口和对象存储。先实现稳定 Run ID、可重连事件、资源权限、最小操作账本和交付产物；随后引入公平调度、独立 Worker Pool、弹性环境池与恢复机制。不要在未验证用户目标前构建多集群调度。

发布前用故障矩阵检验：API 响应丢失、Worker 重启、Sandbox 节点失联、客户端断网、审批超时、模型限流和外部工具未知结果。只有在状态正确、权限可控的前提下再优化激活与首 token 延迟。

本篇架构为参考设计，未声称对应任何闭源 Cloud Agent 的内部实现。下一篇讨论支撑持久身份与任务恢复的数据基础设施。

[上一篇：执行环境](../05-execution-environment/) · [下一篇：State & Memory](../07-state-and-memory/)
