# E2B

> 2026-12-13 · L2 官方文档级 · 未锁定源码 commit · 未运行部署验证

## 定位与已核实边界

公开 Runtime 将控制面 API、节点编排、VM 内执行服务、边缘路由和模板构建拆分。研究重点是创建请求到 Firecracker 实例就绪的链路，以及远程命令流的恢复语义。

## 后续验证计划

固定 runtime 版本，追踪 create、exec、snapshot、delete；测量冷启动和重连行为。

## 未知项

具体版本的依赖、性能、安全配置与生产成熟度尚未验证。不要将官方功能描述等同于独立测量。

## 一手来源

- [官方资料](https://github.com/e2b-dev/runtime)
