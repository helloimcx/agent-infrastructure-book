# OpenSandbox：统一协议与异构运行时

> 2026-12-13 · L3（CompositeSandboxService 的分发与聚合路径）；其余系统架构为 L2。固定 [6e6af7f01fb5](https://github.com/opensandbox-group/OpenSandbox/commit/6e6af7f01fb5f06350ee9c15bd7a3eba511f8c9c)。未部署或运行上游测试。

## 1. 为什么需要统一 Sandbox API

应用需要一个稳定的 create / get / exec / delete 契约，但实际环境可能是开发机 Docker、集群中的容器，或具备独立 guest kernel 的 MicroVM。OpenSandbox 的重点是让 SDK 与这些运行环境解耦，不是强制所有后端拥有相同隔离强度、快照语义或性能。

![OpenSandbox 的三类流量](/diagrams/opensandbox-planes.svg)

根据[架构文档](https://github.com/opensandbox-group/OpenSandbox/blob/6e6af7f01fb5f06350ee9c15bd7a3eba511f8c9c/docs/architecture/index.md)，系统按生命周期控制、入站执行流量、出站访问策略三类路径组织。

- 生命周期 API：鉴权、租户范围、创建和回收、endpoint 解析。
- 执行数据面：客户端获取 endpoint 后访问 execd 的命令、文件、PTY 和应用端口，不需要把大文件与长命令流都经过控制面。
- 出站数据面：根据配置施加网络策略；Credential Vault 由受控代理在匹配的请求上处理凭证。它不代表任意第三方插件或任意协议都获得相同保护。

## 2. 运行时组合，而不是后端大一统

源码：[composite_service.py](https://github.com/opensandbox-group/OpenSandbox/blob/6e6af7f01fb5f06350ee9c15bd7a3eba511f8c9c/server/opensandbox_server/services/composite_service.py)。

CompositeSandboxService 持有 KubernetesSandboxService 与 FastSandboxService 两个实例。create_sandbox 根据请求中的资源来源选后端，而不是在每次调用中重新进行全局负载均衡。

| 请求 | 实际分发 |
|---|---|
| 非空 template_id | FastSandboxService |
| 非空 snapshot_id 且 resolved_snapshot_backend 为 fsb | FastSandboxService |
| 其他创建请求 | KubernetesSandboxService |
| 已有 sandbox_id 以 fsb- 开头 | FastSandboxService |
| 其他已有 ID | KubernetesSandboxService |

get_sandbox、delete_sandbox、pause_sandbox、resume_sandbox、renew_expiration 和 get_endpoint 共用 _backend。资源类型与标识在创建阶段建立绑定，后续生命周期操作稳定路由到原后端。这是组合模式（composition），并不证明每个后端有相同的内部调用链。

旧式设计常在所有 REST handler 中散落 if runtime == ...；这里将分发集中在 service 层，公共 API 无需感知各运行时细节。新增后端时仍需考虑 ID 命名空间、snapshot 来源、跨后端转换和 capability matrix，不宜把字符串前缀无限扩展。

## 3. List 不是简单的后端转发

list_sandboxes 同时读取 Kubernetes 与 Fast Sandbox 的对象列表，合并并按 ID 排序，再调用 build_list_sandboxes_response。出现非 HTTPException 的错误时返回 503 SANDBOX_LIST_UNAVAILABLE；不悄悄把一个失联后端解释为没有资源。

这揭示了异构平台容易遗漏的可用性问题：单实例操作可按 ID 路由，但全集查询、分页、跨后端配额和租户统计需要聚合。调用者若允许部分结果，应通过显式 partial / unavailable 字段建立不同契约，而非吞掉后端错误。

## 4. 生命周期和状态所有权

[Lifecycle Server](https://github.com/opensandbox-group/OpenSandbox/blob/6e6af7f01fb5f06350ee9c15bd7a3eba511f8c9c/docs/architecture/control-plane/server.md) 说明：

- 创建是异步生命周期，客户端等待 Running 与 execd 健康。
- 绝对 expiresAt 比进程内计时器更容易跨服务重启保持一致。
- 容器和 Kubernetes CR 是活跃资源的权威来源；服务数据库用于快照和模板等目录记录。不要额外复制一套互相竞争的运行态。
- PostgreSQL 支撑部分 snapshot 协调场景，但文档仍将通用多副本负载均衡生命周期 HA 列为当前设计范围之外；不能将数据库迁移等同于控制面全面高可用。

Docker 是单机后端；Kubernetes 后端可利用 BatchSandbox / Pool、agent-sandbox 或 Fast Sandbox 的模板化 Firecracker 执行。Fast Sandbox 由预热 Fastlet Pod 承载 MicroVM，设计上避免每个 VM 独立等待 Kubernetes 调度。这里的 Fastlet 机制来自文档，尚未阅读其实现。

## 5. 对自研平台的启发（L1）

把 lifecycle、execution、network policy 划分为契约，维护后端能力矩阵。统一 API 不应假装所有后端支持相同的完整内存快照、强隔离、续租、重连或跨节点恢复。建议 create 明确返回 backend / isolation class / capabilities；对不支持的能力在执行之前拒绝请求。

测试建议：相同 SDK 用例对 Docker、Kubernetes、Fast Sandbox 分别执行，核查创建与 readiness、TTL 续租、文件语义、网络策略、错误分类和快照恢复；单独验证一个后端失联时 list 的一致性。Linux 5.15 环境需要核对实际后端版本与 KVM、cgroup、网络功能要求，而非依据平台整体名称判断。

## 6. 证据范围

源码已核实：组合服务的创建选择、ID 路由、列表聚合、部分网络策略与 credential vault 方法向 Fast Sandbox 转发。未核实：API 鉴权全链路、factory 的全部配置组合、FastPath 放置、Fastlet 实例创建、execd 协议、Kubernetes reconcile 和 HA 压测。

关联：[Sandbox 方案比较](../handbook/04-agent-sandbox/comparison.md)、[状态所有权与检查点发布](../architecture/state-and-checkpoints.md)。
