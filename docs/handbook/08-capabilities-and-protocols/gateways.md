# 8.2 能力网关与模型网关：协议转换不是权限转换

一个 Agent 平台通常连接多家模型供应商、多个 MCP Server、远程执行服务与前端协议。网关的作用是统一内部契约并治理跨信任边界的访问，而不是简单转发 HTTP。

## 1. 两类网关

Model Gateway 负责模型适配、路由、额度、身份和用量；Tool Gateway 负责工具发现、schema、授权、审批、执行身份与结果。两者都不能把模型提供的参数直接当作已验证的用户身份。

![模型与能力网关](/diagrams/capability-gateways.svg)

内部工具注册表保存 capability_id、schema_version、provider、execution_target、required_scope、side_effect_policy。模型仅看到当前允许的描述和 schema；真正执行仍重新校验资源归属与授权。

## 2. MCP 接入的版本边界

MCP 的 tools、resources、prompts 以及传输、授权、扩展机制存在规范版本差异。旧版本的会话语义不能硬编码为所有版本的通用要求。官方 [2026-07-28 release candidate](https://blog.modelcontextprotocol.io/posts/2026-07-28-release-candidate/) 已描述无状态核心及扩展方向；这里引用该发布说明，不将候选稿视作所有 SDK 已完成支持的最终能力。

对每个连接明确记录 protocol version、transport、capabilities、认证方式及服务端身份。远程 HTTP 服务校验 token audience、scope 和期限；平台自己的业务授权仍需按目标资源实施。官方 [Python SDK authorization](https://py.sdk.modelcontextprotocol.io/run/authorization/) 和 [MCP 规范](https://modelcontextprotocol.io/specification/) 可用于具体版本核对。

工具发现列表可能变化。Run 应绑定所用 schema digest；恢复时若 schema 变化，旧参数不能被新定义静默解释。工具名称冲突通过 provider namespace 解决；权限撤销后即使工具仍存在于旧上下文，也必须拒绝执行。

## 3. Model Adapter 的内部消息模型

不要将所有供应商强行压成只有 role/content 的字符串。内部消息应表示文本、多模态输入、工具调用 ID、参数、工具结果、停止原因与可用的 usage 字段。无法无损转换的能力通过 capability negotiation 拒绝或明确降级。

以 Responses 与 Chat Completions 风格为例，前者以 output items 表达结果并具有对应事件语义，后者通常以消息及增量组织响应。适配时需要独立跟踪 response/item/tool call ID，聚合参数片段，收到完整且有效的结束条件后才提交工具意图。不同供应商的推理、缓存、并行工具和用量语义需要逐项测试；不能编造不存在的字段。

## 4. 流式转换的失败窗口

假设网关已经接收部分工具参数，随后上游断开。如果将半截 JSON 发送给工具执行器，可能产生错误写入。正确边界是最终模型响应被校验并持久提交，再形成稳定 tool operation。供应商重试发生在此之前；提交之后则从 operation ledger 继续，而不是重放整轮。

模型请求已经被计费但响应丢失的情况也可能发生。usage ledger 记录可获得的请求标识、供应商结果及不确定状态。不要将网络失败一律记作零成本。

## 5. 配额、路由与秘密

每次模型调用依据实际租户和 Run budget 进行额度预留；结果返回后按可确认用量结算。路由需要满足模型能力、数据驻留与用户授权要求，不能为降低价格静默把敏感内容转给未授权供应商。

凭证代理只持有调用所需权限，日志不记录完整密钥。工具网关限制可访问目标，避免任意地址转发和 confused deputy。HTTP 认证与业务资源授权是两层检查。

## 6. 契约测试

固定具体供应商与 MCP SDK 版本，测试工具发现、schema 冲突、参数增量、截断输出、异常结束、授权撤销、超时、未知结果、取消及 usage 缺失。将协议样本保存为脱敏 fixture，用于升级回归；实际模型质量仍需单独评测。

本文不实现完整 MCP 或模型协议转换器。下一篇：[Agent Orchestration](../09-orchestration/)。
