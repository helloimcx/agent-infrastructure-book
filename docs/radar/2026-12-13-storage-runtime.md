# 2026-12-13 · Sandbox 与 Workspace 研究更新

这是一份定向研究记录，不是全面的每日新闻扫描。

## CubeSandbox：2026-12-11 v0.9.0

[固定版本发布记录](https://github.com/TencentCloud/CubeSandbox/blob/80159effc33e324dc3aa73ec0c33d7208331d1b3/docs/changelog/v0.9.0.md) 已记录 Cubestor、本地恢复与跨节点故障恢复、创建时资源扩展、灰度升级、可选 cube-envd 与可观测性改进。旧 CubeS3lvol 与 Terraform deployer 标记弃用。工程意义在于将 local ready 与 remote ready 分开；源码阅读见 [CubeSandbox](../projects/cubesandbox.md)。

## LayerFS 2.0.0：版本边界核查

[固定版本 README](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/README.md) 记录 2.0.0 source-only 发布和未运行的发布门禁；[限制](https://github.com/Ephemeral-AI-Lab/layerfs/blob/ccdf52584ed8f3e73a9d65fdee910a068a78d007/docs/versioned/2.0.0/limitations.md) 说明 SQLite 持久性、平台支持、实时输出与 MCP 传输限制。这里记录研究发现日期，不将 2.0.0 发布日期推定为今天。

## OpenSandbox：异构后端研究

固定 commit 核实 CompositeSandboxService 的后端选择、ID 路由、列表聚合；这些是本次研究发现，未宣称均为近日新增能力。见 [OpenSandbox](../projects/opensandbox.md)。

抽象总结：[状态所有权与分阶段检查点发布](../architecture/state-and-checkpoints.md)。
