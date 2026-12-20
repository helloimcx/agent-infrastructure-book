# Runtime 与 Sandbox 分离

> 初版研究笔记 · 2026-12-13 · 参考设计或文档级证据，尚非源码/实验审计。

![运行时部署模式](/diagrams/runtime.svg)

## 两种边界与一个规模化变体

内置式：将现有 CLI Agent 放入每个 Sandbox，工具直接操作本地文件。优点是兼容性强，缺点是推理密钥与用户执行代码可能共享信任域，长任务依赖环境存活。分离式：可信 Runtime 负责模型、Session 与工具授权，Sandbox 仅执行受限能力。共享 Runtime Pool 是分离式的规模化变体，并非第三种独立安全边界。

## RPC 不能只是远程 shell

定义 execution_id、sandbox_id、tenant_id、deadline、cwd、取消语义、stdout/stderr 序列号和退出状态。文件读写应与命令执行使用相同的权限上下文。断线后必须区分请求未收到、执行中、已结束但响应丢失，避免盲目重试。

## 生命周期拆分

Session 可存活数月，Worker lease 可能只有数十秒，Sandbox 则按任务或 Workspace 分配。三者分别持久化其映射；回收一个资源不能隐式删除另一个资源的状态。长时间工具调用可让 Worker 暂停而不销毁 Sandbox，恢复时按 execution_id 查询结果。

## 取舍

自研平台可优先从分离式、每 Session 串行运行开始。若需要兼容无法替换本地工具的第三方 CLI，先采用内置式并配套短期凭证与网络访问代理，后续再迁移工具抽象。以上属于参考设计而非对某个闭源产品内部结构的断言。

官方案例：[Cloudflare Sandbox](https://developers.cloudflare.com/agents/tools/sandbox/)；[E2B Runtime](https://github.com/e2b-dev/runtime)。

业界对照：[Claude Managed Agents](../06-cloud-agent/claude-managed-agents.md) 展示了会话状态、Agent Loop 与工具执行如何分开部署，以及哪些数据仍会进入模型推理路径。
