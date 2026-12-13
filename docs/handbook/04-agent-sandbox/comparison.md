# E2B、OpenSandbox、CubeSandbox 与 Kubernetes Agent Sandbox

> 初版研究笔记 · 2026-12-13 · 参考设计或文档级证据，尚非源码/实验审计。

此处比较各项目职责，结合固定版本的限定范围源码研究；尚未完成统一性能测试，不能据此排名隔离强度或速度。

| 方案 | 公开设计重心 | 建议验证 |
|---|---|---|
| E2B | 云端 Sandbox API；公开 Runtime 包括控制面、节点编排和 VM 内服务 | 模板、命令流、快照恢复、API 兼容 |
| OpenSandbox | SDK、生命周期控制面、运行时后端和数据面 | 后端差异、网络、文件与生命周期语义 |
| CubeSandbox | E2B 兼容平台；RustVMM/KVM、containerd Shim、节点存储与 Cubestor | 同/跨节点恢复、远端发布状态、目标兼容性 |
| Kubernetes Agent Sandbox | 通过 Sandbox CRD 管理有状态单例工作负载；扩展提供 Claim、Template、WarmPool | 调度、PVC 生命周期、预热池、底层 RuntimeClass |

## 不同抽象层可以组合

Kubernetes Agent Sandbox 是 Kubernetes 上的生命周期抽象，并不天然等于 MicroVM 隔离。若采用 Kata 等 RuntimeClass，隔离性质来自对应运行时配置。OpenSandbox 的控制面和运行时后端也应分别评估。E2B 的 SDK 兼容性不能仅靠接口路径判断：要覆盖输出流、超时、错误码、文件权限和断线重连。

## 建议验证矩阵

固定相同镜像、CPU、内存和区域；冷启动与热启动分开测试。分别记录 create 到 ready、首次 exec、持续流输出、快照恢复、删除到资源释放的延迟。多机集群需注入节点失联和重复创建请求，检查配额及孤儿资源。Daytona 等方案仍待研究，暂不填写未核实的指标。

## 固定版本研究入口

[E2B](../../projects/e2b.md) · [OpenSandbox](../../projects/opensandbox.md) · [CubeSandbox](../../projects/cubesandbox.md) · [状态所有权与检查点](../../architecture/state-and-checkpoints.md)。

来源：[E2B Runtime](https://github.com/e2b-dev/runtime) · [OpenSandbox Architecture](https://github.com/opensandbox-group/OpenSandbox/blob/main/docs/architecture/index.md) · [Kubernetes Agent Sandbox](https://github.com/kubernetes-sigs/agent-sandbox)。

## Kubernetes 控制面比较

[Kubernetes Agent Sandbox](../../projects/kubernetes-agent-sandbox.md) · [OpenKruise Agents](../../projects/openkruise-agents.md) · [Agent Substrate](../../projects/substrate.md) · [控制面选型](../../architecture/control-plane-models.md)。
