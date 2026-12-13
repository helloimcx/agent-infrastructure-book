# Sandbox 底层隔离技术

> 初版研究笔记 · 2026-12-13 · 参考设计或文档级证据，尚非源码/实验审计。

隔离设计首先要明确威胁模型：用户代码是否恶意、是否允许联网、是否处理其他租户数据、是否允许执行特权操作。资源限制和安全隔离是两个不同问题，Cgroups 限制 CPU 和内存，并不能独立阻止访问其他租户文件。

| 技术 | 隔离边界 | 需要验证 |
|---|---|---|
| Linux 容器 | 共享宿主内核，Namespace 与权限策略 | capabilities、seccomp、挂载、网络 |
| gVisor | 用户态内核处理大量系统调用 | 兼容性、I/O 开销、平台配置 |
| MicroVM | 客户机内核与虚拟化边界 | KVM、虚拟设备、VMM 和宿主配置 |

## 选型不能只看冷启动

将真实 Agent 工作负载拆为进程启动、文件 I/O、网络请求、编译、浏览器和长任务。测试不同并发下的 p50/p95/p99 启动时间、峰值内存、CPU、磁盘写放大和回收时间。把镜像拉取与环境初始化单独计时。Linux 内核版本、KVM 是否可用、架构和云主机嵌套虚拟化能力都必须按目标版本验证。

Firecracker 官方设计使用轻量 MicroVM；生产部署还需正确配置 jailer 与宿主安全边界。参考：[Firecracker 设计](https://github.com/firecracker-microvm/firecracker/blob/main/docs/design.md) · [Firecracker 部署说明](https://github.com/firecracker-microvm/firecracker/blob/main/docs/getting-started.md) · [gVisor 文档](https://gvisor.dev/docs/)。
