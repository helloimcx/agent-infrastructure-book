# Kubernetes Agent Sandbox

> 2026-12-13 · L2 官方文档级 · 未锁定源码 commit · 未运行部署验证

## 定位与已核实边界

核心 Sandbox CRD 面向有状态单例工作负载；扩展提供 SandboxClaim、SandboxTemplate 和 SandboxWarmPool，便于 Kubernetes 原生管理。

## 后续验证计划

在测试集群验证 claim、预热、节点驱逐与 PVC 回收；核对 RuntimeClass 的安全边界。

## 未知项

具体版本的依赖、性能、安全配置与生产成熟度尚未验证。不要将官方功能描述等同于独立测量。

## 一手来源

- [官方资料](https://github.com/kubernetes-sigs/agent-sandbox)
