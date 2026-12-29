# 4.4 Sandbox 选型：契约优先于后端

> V3 正文 · L1 选型与容量推演；L2/L3 固定版本的四个项目源码及文档；L4 本地教学 SandboxPool 与 HTTP 执行器的故障回归。尚未部署四个上游集群或统一测量性能。表格不是产品排名。

R1 只是修复两个 Python 文件并产生测试报告。若处理的是受限算术源码，本书的 AST 白名单子进程就能执行固定验证；但把这种成功直接推广到不受信的 Coding Agent 任意 shell，会跨越根本不同的信任边界。若又要求用户关闭电脑后继续工作、第二天从别的节点恢复，仅选择更强隔离的虚拟机仍不够：文件、执行身份和结果都需要独立保存。

因此选型不是问「哪个 Sandbox 最好」，而是先回答三个可独立失败的问题：**隔离是否足够；控制面能否找到并管理正确资源；业务状态能否继续。**

## 1. 四个不能互相替代的层

| 层 | 拟解决的问题 | 不能由它推断的保证 |
|---|---|---|
| 执行隔离（Linux 原语、用户态内核、MicroVM） | 不可信程序在什么边界内运行 | 任务是否恰好分配一台资源，内容是否持久 |
| 节点/集群控制面 | 何时创建、在哪运行、谁领取、何时回收 | 底层隔离强度、客户端命令语义 |
| Sandbox 接口/数据面 | 如何调用命令、文件、端口、取消 | 相同 API 必然有相同后端语义 |
| Workspace、Snapshot、Artifact | 什么状态可以重建、迁移、交付 | 任意外部效果可以随着快照回滚 |

![四层选择与约束](/diagrams/v3-sandbox-selection.svg)

图 4-6：根据任务需求选择四层，任意一层验收失败即不能宣称系统达到目标；相同 Sandbox API 不消除后端差异。[查看原图](/diagrams/v3-sandbox-selection.svg)。

例如 Kubernetes Agent Sandbox 与 Firecracker 可以组合：前者负责 Kubernetes 声明式工作负载的控制器协调，后者是虚拟机管理器；需要相应的运行时集成，并非安装 CRD 就自动运行 Firecracker。类似地，OpenSandbox 的服务接口可抽象不同后端，安全属性必须查看各后端实际配置。

## 2. 从真实约束出发选择部署形态

设三个明确的假想工作负载（不是任何供应商承诺）：

- A：可信内部测试、固定程序、无宿主凭证、只访问专用数据；可先用受限制容器或特殊语法白名单验证 Runtime/版本/执行契约，不应将验证得出的结论称为面向不可信用户的生产隔离。
- B：多租户开放任意用户代码、联网访问公共依赖；硬约束是租户隔离、短期授权、拒绝宿主与其他租户数据。可评估 gVisor/独立 guest kernel 等边界，必须在目标配置上验证 syscall、设备、网络和 workload 兼容，不能仅以技术名称作为通过证据。
- C：数小时的交互工作，节点迁移后希望恢复。先确认究竟是重新构建模板+持久 Workspace 即可，还是必须保留打开的终端或 VM 内存。若业务只需交付代码、报告，通常更容易用不可变输入重新建立进程；如果不得丢失机器态，必须另测快照兼容、远端对象可达和外部连接失效。

具体部署时，若目标是自建在 Linux 5.15 的现有集群上，先检查 /dev/kvm 是否可用、架构、虚拟化/嵌套虚拟化、cgroup 模式和必要内核特性、根文件系统及快照存储、网络策略接口、版本兼容及运维权限。某单一 VMM 的最低 kernel 版本既不能证明整套平台兼容，也不能证明各节点配置一致。没有这些信息时应标「未知」，不能强行排名。

## 3. 四种方案的真实源码切口

以下是已有固定版本研究可用于选型的证据，均非当前线上托管产品功能承诺。每行选一项能影响系统契约的真实设计，而不把组件清单当深度。

| 方案和版本 | 已有证据 | 对本书契约的含义 | 仍应验证 |
|---|---|---|---|
| [E2B Runtime](../../projects/e2b.md) · a92d93a | placement.go 对 admission 拒绝与真正 create 错误不同计数（L3）；冷启动、恢复分开（L3） | 调度失败不能都当成一次 VM 启动；恢复必须核对兼容条件 | 真实 SDK 重复提交、节点丢失、存储与路由对账 |
| [OpenSandbox](../../projects/opensandbox.md) · 6e6af7f | composite_service.py 按 template/snapshot 及已有 sandbox_id 稳定分发（L3）；一个后端列表失败不返回假空列表（L3） | 资源 identity 必须绑定后端；公共 API 不等于可跨后端迁移 | 每个后端的隔离、取消、PTY、文件、错误码、出站策略 |
| [CubeSandbox](../../projects/cubesandbox.md) · 80159ef | remote_status 协调，区分本地与远端快照状态（L3）；Cubestor 存储设计（L2） | 本地 ready 不能当成跨节点恢复 ready | 目标节点读取完整快照、节点失联、恢复兼容及实例容量 |
| [Kubernetes Agent Sandbox](../../projects/kubernetes-agent-sandbox.md) · fc1fc81 | Claim adoption 先记录分配意图，再修改 Sandbox；冲突后找回原分配（L3） | 预热领取不是队列 pop；多对象协调必须能恢复 | 基础 RuntimeClass、CNI/CSI、PVC 生命周期和 CRD 生命周期延迟 |

例如 E2B 的 [placement 失败路径](https://github.com/e2b-dev/runtime/blob/a92d93a684fa725609ec3b01addbbf3f69603796/packages/api/internal/orchestrator/placement/placement.go#L395-L480) 区分资源耗尽与已触发创建的错误；Kubernetes 的 [adoption](https://github.com/kubernetes-sigs/agent-sandbox/blob/fc1fc8199862513e767d72be0546c323184c8038/extensions/controllers/sandboxclaim_controller.go#L1423-L1523) 先把分配写进 Claim。如果一台机器已经创建资源而应答丢失，不能直接等同「无容量，请换节点」。这正是 [生命周期](./lifecycle.md) 中 tombstone/identity 对账的实际应用。

不同控制面可有不同取舍：Kubernetes 适合复用既有调度、配额、控制器和存储体系；专用集群控制面可拥有 VM 放置、快照与路由的专用优化，但也自己承担一致性、升级、孤儿资源和监控成本。混合后端需要显式声明能力、资源归属和兼容边界。[控制面三种模型](../../architecture/control-plane-models.md) 与 [OpenKruise Agents](../../projects/openkruise-agents.md)、[Agent Substrate](../../projects/substrate.md) 可继续阅读。

## 4. 容量与延迟：冷启动平均值为何会误导

从用户按下「运行」到第一个有效测试结果，至少有：

```text
T_first = T_admission_queue + T_allocation + T_ready_probe
        + T_workspace_materialize + T_exec_queue + T_first_output
```

这是假设串行关键路径的加和，若存储预取和启动并行应按实际 DAG 的关键路径计时，不重复计算。分别记录 cold create、warm claim、实际 ready、首条输出和最终报告。不能把 create HTTP 返回当 ready。

假设 100 次请求中 90 次真正 warm，allocation 都为 0.2s，另 10 次 cold 都为 4s。平均 allocation 是 0.58s；按 nearest-rank，p95=p99=4s，而不是 0.58s。若平台只报成功命中的 warm 请求，看到的 p95 是 0.2s，但完全漏掉用户的真实冷请求体验。再假设峰值 10 秒到达 30 个请求，且这段时间最多补充 10 个可领取实例，起始库存至少需 20 个才能理论上全命中 warm（实际还需考虑 demand 分布和补充到达顺序）。若 10 个在第 10 秒才 ready，前面同时到达的请求仍可能不足。

预算也不能只看 Ready/Leased：设全局上限 50，有 28 leased、12 warm ready、6 creating、4 retiring，其中 4 个尚未确认删除。此刻不能再创建第 51 个，否则控制面在回执丢失时不断超配。安全容量和暖池启动速度有冲突：保留未决占位减少可调度数，正确做法是限制未知上限/告警/对账，不能静默释放预算。

*全部数字是示范输入，不是实测产品指标。* [Runtime Pool](../03-agent-runtime/pool.md) 与下一篇 Cloud Agent 会进一步处理多租户公平及排队。

## 5. 将需求变成可执行验收矩阵

先选定一份已知输入 Workspace、SHA、镜像 digest、规格、区域、并发量及负载生成条件；每个后端执行相同协议断言。不支持的能力标记 unsupported；未验收标记 unknown，不能混入通过样本。

| 故障/正常路径 | 通过标准 | 采集 |
|---|---|---|
| create ACK 丢失，在同 key 重试/查询 | 确认同一资源或明确未知，无额外孤儿 | 操作和资源 ID、节点、重试次数 |
| Worker 接管，旧 lease 返回 | 旧请求拒绝或不可变观察；权威状态不被覆盖 | epoch、资源身份、审计 |
| 断网、重连、取消 | 同执行 ID，日志缺口明确，终态有证据 | 数据面 offset、退出状态、截断标记 |
| 发布与迁移 | 完整 manifest/对象校验，目标节点重建相同内容 | 输入 ref、身份、SHA、恢复耗时 |
| 租户边界 | 跨租户路径/网络/凭证访问被权威边界拒绝 | 资源配置、拒绝证据 |
| 删除 ACK 丢失 | 占位保留，直到原资源已回收或有明确处置 | 未决容量、GC 时间 |

本书的有界教学实验可以先作为**协议正确性基线**：

```bash
python3 reference/smoke_sandbox_pool.py
python3 -m unittest discover -s reference -p 'test_sandbox_pool.py' -v
python3 -m unittest discover -s reference -p 'test_remote_sandbox.py' -v
```

本轮在 Darwin/arm64 + Python 3.12.15 的实际 smoke 中，固定两文件测试 1/4→4/4，报告版本 2，旧 lease 拒绝。此前 S3c 已在 Linux 实跑 9 个 loopback HTTP 验收；本轮仍不意味着四个产品跑过这些断言。对外部实际后端，需要在独立专用测试租户中逐项替换 driver 并提供真实观测；没有真实部署就不可写出排名、冷启动百分位或生产安全通过。

## 6. 练习与衔接

1. 将 B 类任务的取消要求改为「停止后不得有新的外部付款」。指出为什么只验证虚拟机停止还不够，什么样的外部服务契约才有可能满足。
2. 若请求 30 个但峰值同时到达，暖池只保有 20 个，即使 10 秒补池速率为 1/s，至少多少请求可能 cold/wait？为什么必须记录到达分布？
3. 某 K8s Claim 已写 AssignedSandboxName，转移 owner 未完成。说明哪项观测会让你继续原分配，而不是另造一个 Sandbox。

选择运行后端只是起点。下一篇 [执行环境](../05-execution-environment/) 将继续用逻辑文件、稳定执行 ID、固定版本与产物交付处理同一任务。

证据：四个项目详情页均固定上游 commit 和源码范围（研究日期 2026-12-13）；本章 2026-12-29 重新对照各篇已有证据与 reference。源地址、产品当前能力与所选平台的实际配置应在真实选型时重新核对。
