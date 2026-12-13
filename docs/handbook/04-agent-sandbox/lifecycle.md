# Sandbox 生命周期与集群调度

> 2026-12-13 · L2 文档级案例与 L1 参考设计，未实测集群。

## 控制面不能把 Pod 或 VM ID 当业务 ID

稳定 sandbox_id 映射到可变化的 node_id、runtime_instance_id、generation、workspace_id。用户操作只作用于当前 generation。控制面保存 desired state，节点上报 observed state，协调器反复收敛，而非假设一次 RPC 就能完成创建。

状态建议：requested → provisioning → ready → draining → stopped / deleted；pause、snapshot、restore 有独立中间态与超时处理。控制面接受删除后仍需确认实际资源被释放，定期扫描孤儿实例与失效路由。

## Warm Pool 的资源模型

预热池减少镜像拉取、启动和初始化的关键路径，但会占用资源。模板按镜像 digest、资源形状、网络策略、runtime class 和区域区分。已使用过的 Sandbox 不能未经清理直接转入跨租户预热池。

估算：假设峰值创建速率为 4/s，补池平均耗时 8s，稳定负载下补池过程中约有 32 个需求。可用库存还需结合突发分布、并发创建上限及预算。这里是容量计算示例，不是项目实测结果。

## 调度与隔离

先过滤硬约束（区域、可用 CPU/内存、KVM、镜像、租户隔离），再按软约束评分（模板缓存、节点压力、网络距离）。实际节点创建必须原子预留资源，失败释放配额。节点失联时不要立刻在新节点重复执行未知状态的操作；先隔离旧 generation 的路由与授权。

## E2B 和 Kubernetes 的不同控制面

E2B Runtime 的公开架构包含 API、每节点 Orchestrator、VM 内部执行服务及边缘路由，使用预启动快照作为快速恢复基础。Kubernetes Agent Sandbox 则以 CRD 和控制器实现声明式生命周期；WarmPool、Template、Claim 提供预热分配机制。两者解决相似的资源生命周期问题，但抽象与底层隔离来源不同。

## 测试计划

| 指标 | 定义 |
|---|---|
| Provision latency | 接受请求至可执行首条命令 |
| Warm hit rate | 预热命中数 / 有资格使用预热的请求数 |
| Orphan count | 实例存在但无有效业务记录 |
| Reconcile lag | desired 状态变更至 observed 收敛 |
| Reclaim latency | 请求删除至资源和路由释放 |

故障注入：节点失联、重复 create、镜像不可用、补池失败、PVC 挂载失败。性能对比需固定镜像、资源形状、区域、网络和并发。

资料：[E2B Runtime architecture](https://github.com/e2b-dev/runtime/blob/main/docs/ARCHITECTURE.md)、[Kubernetes Agent Sandbox warm-pool quickstart](https://github.com/kubernetes-sigs/agent-sandbox/blob/main/examples/warmpool-quickstart/README.md)、[GKE Agent Sandbox](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/how-install-agent-sandbox)。

## 源码案例：E2B

[E2B Runtime 源码研究](../../projects/e2b.md) 核实 placement 的容量拒绝、启动失败及退避分类，以及 cold boot / snapshot resume 的独立 factory 和 envd readiness 边界。E2B 的 API create 不等于底层 CreateSandbox 函数，需区分模板类型。
