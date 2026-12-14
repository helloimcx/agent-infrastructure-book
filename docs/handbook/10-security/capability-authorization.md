# 10.2 多租户能力授权：身份、资源、世代与审批

Agent 能看到某个工具名称，并不意味着它有权执行该工具。权限应由可信服务根据实际身份、目标资源和当前生命周期判断。将授权放在模型提示或工具注册表中是不充分的。

## 1. 三层身份

用户身份决定可以访问哪些业务资源；Run 身份限定本次任务的目标、预算与委派范围；执行身份用于 Runtime、Sandbox 或工具代理的具体请求。三者应能关联审计，但不能将用户主账户令牌传递给所有子组件。

![能力授权链](/diagrams/capability-authorization.svg)

例如用户允许 Agent 在仓库 A 创建分支，不能因此允许它读取仓库 B、删除仓库 A 或访问平台管理接口。服务端从认证上下文获取 tenant_id，查询目标资源归属与权限，拒绝模型传入的身份覆盖。

## 2. Capability Token 的边界

一种参考能力记录包括 issuer、subject、audience、tenant、run_id、resource_id、allowed_actions、expiry、generation 与 token_id。它可由短期签名 token 表示，也可以是服务端保存的不可猜测授权句柄。OAuth 的资源标识与 JWT access token profile 分别参见 [RFC 8707](https://www.rfc-editor.org/rfc/rfc8707.html) 和 [RFC 9068](https://www.rfc-editor.org/rfc/rfc9068.html)。这里的 Run 与 generation 字段是应用层设计，不是上述标准必需字段。

验证不能只检查签名：还需验证 issuer、audience、期限、允许算法、目标资源与动作，并根据需求检查撤销或当前 generation。Bearer token 泄漏后在有效范围内仍可能被滥用；短期 token 只缩小风险窗口，不等于不可转移凭据。

## 3. 过期 Worker 和混淆代理

Worker A 的 lease 到期后，B 接管 Run。如果工具网关只检查 A 的 token 尚未过期，A 仍可能发起新操作。对于需要 fencing 的资源，网关必须核对当前世代或可撤销的执行授权。对已经接受的外部操作仍须查询结果，不能假定撤销 token 就能撤销真实效果。

代理还应避免使用自身高权限替用户访问未经授权资源。每个请求绑定调用者身份、资源、动作与策略决定；代理从可信资源目录解析目标，不允许模型任意指定内部管理地址或代填其他租户凭证。

## 4. Human-in-the-loop 的正确语义

审批记录应绑定 operation_id、目标资源、规范化参数摘要、策略版本、批准主体和到期时间。用户批准的是特定动作，不是无限期授权后续任意动作。执行前再次检查实时权限、参数未变、审批未过期与有效执行者。

若用户批准后权限被撤销，应拒绝执行。若审批过程中 Run 被取消，不能因迟到的批准而重新排队。状态更新使用同一事务或条件写入，以避免重复批准、取消与调度竞争。

## 5. 真实环境验收

验证同名资源跨租户访问、错误 audience、过期 token、撤销、旧 generation、审批参数改变、重放批准以及日志脱敏。独立执行层还要检查用户代码无法读取长期模型密钥、宿主凭证或其他租户 Workspace。

本书的[本机服务生命周期实验](../../labs/agent-lifecycle.md)只验证单用户提交前审批、取消和状态竞争，不实现 OAuth、Capability Token 或多租户授权。它不能作为安全认证。生产实现需另行集成可信身份服务、策略引擎和隔离运行时。

延伸：[凭证安全](./credentials.md) · [能力网关](../08-capabilities-and-protocols/gateways.md)。
