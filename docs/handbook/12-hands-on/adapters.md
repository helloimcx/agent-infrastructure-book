# 12.7 模型适配、远端执行与独立 Worker

前面的 Agent Server 使用脚本化模型。现在保留原有 Run API、SQLite 任务状态机和审批门禁，把供应商调用移入独立 Worker。目标是使同一个任务服务能够使用确定性测试模型或真实 Chat Completions 供应商，而不是为每个模型重新实现任务系统。

![独立 Worker 与适配器](/diagrams/adapter-worker.svg)

## 1. 运行边界

API 进程负责接受、查询、取消和审批；Worker 通过数据库领取运行资格、调用 Harness、提交结果。模型密钥只配置在 Worker，不注入 HTTP API 进程或远端 Sandbox。共享 SQLite 文件适合本机演示，不是跨机器共享数据库。两个进程可以分别退出和启动，待执行任务仍保留。

生产需要进一步将 model/provider 配置版本与 Run 绑定，避免接管时切换到不同能力或价格的模型。本实验尚未实现这一约束，因此每套模型配置应使用独立数据库，不混用不同配置的 Worker。

## 2. 真实模型适配

examples/model_adapter.py 实现非流式 Chat Completions 请求。内部 Call 增加 call_id，用于把工具结果映射到供应商的 tool_call_id；适配器将用户、助手和工具历史映射为 messages。工具列表仅包含纯计算 analyze，执行时仍检查参数是否为当前用户的原始输入。

参考 [Chat Completions API](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)。只接受单个 choice、合法 stop 或 tool_calls 结束原因、唯一的批内调用 ID 与对象参数。length、content_filter、未知工具及错误结构全部拒绝。响应体、调用次数、输出 token 与 socket 超时有界；禁止 HTTP 重定向，HTTPS 为默认要求，只有显式 loopback 地址允许 HTTP。

这不是通用模型网关：不支持 Responses、流式 token、推理块、usage 账本、所有供应商特有字段及自动重试。部分模型要求 max_completion_tokens 而非 max_tokens，本示例可能不兼容。每一轮模型调用与纯计算工具前刷新租约；socket timeout 不等于整个调用的硬截止，过期结果仍须被 fencing 拒绝。真实模型调用可能产生费用，接管后重复推理亦可能重复计费。

## 3. Sandbox Adapter 的最小边界

examples/sandbox_adapter.py 定义最小 smoke 契约，E2B 实现通过官方 SDK 创建临时环境，执行固定命令并在 finally 中请求销毁。参见 [E2B 创建与命令生命周期说明](https://e2b.dev/resources/which-sandbox-can-pause-and-resume-a-coding-agent)。

环境创建和命令执行各有独立超时。命令异常不能证明环境已清理；kill 请求失败仍需通过资源管理器核对。此处没有实现 start/get/attach/cancel 以及执行 ID 的持久映射，因此不向 Run 的模型工具列表暴露任意 Shell，也不将 SDK 替身测试当作真实环境验证。下一步按 [远程执行](../05-execution-environment/remote-execution.md) 的契约接入，先处理未知结果与外部命令生命周期，再实现自动调度。

## 4. 操作与验收

[模型与 Sandbox 适配实验](../../labs/adapters.md) 提供环境变量、独立进程启动、模型 HTTP fixture 与 E2B 手动 smoke 指令。CI 使用本机模拟供应商与 SDK 替身，不访问真实付费 API。实际服务需由使用者明确提供授权凭据并主动发起测试。

本章为工程教学版本，不支持生产多租户部署、任意代码执行或自动恢复外部操作。

后续：[模型配置与 Usage Ledger](./model-usage.md) 使用独立 metered 模式约束模型配置、请求及用量；[E2B Provider](./e2b-provider.md) 实现可选固定探测协议。两种模式不互相混用，真实服务尚待实测。
