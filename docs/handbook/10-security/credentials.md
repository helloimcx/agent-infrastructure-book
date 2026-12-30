# 10.3 API Key 与凭证安全：把秘密变成有限能力

> V3 正文：L1 威胁模型、受理不变量、额度与故障推导；L2 RFC 6750/9700（2026-12-29 复核）；L3 固定 reference broker 与身份测试；L4 独立 SQLite 连接和真实 loopback HTTP 合成模型。未执行真实 OAuth、供应商 API、PostgreSQL 身份集群或生产隔离认证。

R1 的代码修复 Agent 既要读取仓库、运行任意测试程序，又要调用模型。最省事的部署是把模型供应商的长期 Key 注入每个 Sandbox 的环境变量，将整个 Coding CLI 放在里面。现在测试程序由陌生仓库提供；项目中既有测试也有任意 subprocess。模型本身即使从未接触 Key，这些同一执行权限下的程序仍可能接触该变量及其派生配置。

[隔离实验](../04-agent-sandbox/isolation.md) 已经展示：清空合成环境变量可以改变子进程看见的值，却不能隔离同一 UID 可读的文件。把 Key 从 env 挪到文件、隐藏进程名或本地 sidecar，不能直接证明秘密已离开攻击者的信任域。如果第三方 Sandbox 控制宿主，则宿主本身也在威胁模型内。

## 1. 先定义允许发生的事情

这里有三个不同目标，不能用“没有看到明文”一项替代：

1. **长期秘密不越界**：外部 provider 的 API Key 仅由可信服务持有，不能进入 Workspace、镜像、模型上下文、工具输出、trace、快照或 CLI 进程。
2. **调用能力受限**：即便不可信代码接触其执行凭据，最多能申请本租户当前 Run 合法的、预算内的推理。不可将代理变成为任意 URL、任意模型或任意账户代付的通用转发器。
3. **合法输入最小化**：推理需要发送部分业务数据；Key 不泄漏不代表 Prompt、文件或结果没有跨越用户允许的边界。数据许可和模型调用许可分别检查。

| 拓扑 | Sandbox 得到什么 | 剩余风险和用途 |
|---|---|---|
| Harness/Runtime 在可信域，Sandbox 只运行工具 | 有界执行/文件能力，无模型调用能力 | 最小暴露；需要跨域工具协议和持久状态，适合可控制 Harness 的平台 |
| 整个 CLI 在 Sandbox，base_url 指向受控 Gateway | 仅受限 workload 凭据，可提交 CLI 自选消息 | 兼容通用 Chat/Responses CLI，但仍能滥用允许的提示、额度和模型；不能假设 CLI 的 checkpoint 可信 |
| 可信 Checkpoint + Reservation-bound Broker | 受限的请求身份和一次性句柄；Broker 重读权威输入 | 更强请求约束，需要自有 Runtime/适配器；不是任意 CLI 的无修改代理 |
| Runtime 与 sidecar 同置于不可信供应商控制的宿主 | 取决于真正隔离的秘密载体 | 若宿主可读取可信进程内存或替换服务，容器内隐藏 Key 没有独立可信边界 |

[Runtime/执行分离](../03-agent-runtime/separation.md) 是第一类。后两类需独立部署可信 Gateway/Broker，并保护它的配置与数据库。不能把图中的服务名当成物理隔离证明。

![模型凭据与预算代理的信任边界](/diagrams/v3-model-capability.svg)

图 10-3：虚线左侧为不可信执行环境。请求预留、票据的一次性消费，以及 provider 用量观察是三个不同的事实。右侧是可信 Broker 使用外部 Key 的位置；上游请求与本地提交不在同一事务。[查看原图](/diagrams/v3-model-capability.svg)。

## 2. 票据不是新的长期 Key

Bearer 凭据的基本风险是持有者可以使用它（[RFC 6750](https://www.rfc-editor.org/rfc/rfc6750.html)）。TLS 保护传输而非已被控制的端点。OAuth 安全最佳实践 [RFC 9700 §2.2、§2.3、§4.10](https://www.rfc-editor.org/rfc/rfc9700.html#section-4.10) 提倡限制受众和权限、采用发送者约束等措施。它们可减少复制凭据后的滥用，但 mTLS/DPoP 也不能阻止已取得客户端私钥或合法客户端全部控制权的主体。

对于可改造的 Harness，我们进一步限定到一次确定请求。示意结构如下：

```text
Reservation(request_id, tenant, run_id, lease_epoch,
            profile_version, state, usage...)
Capability(request_id UNIQUE, workload, run_id, lease_epoch,
           profile_version, policy_generation, phase, history_digest,
           token_digest UNIQUE, expires_at, state)
```

实际身份由服务端认证，而不是相信客户端在 JSON 中声明的 tenant/worker。Run 当前 ownership、policy generation、profile version、输入版本及 reservation 必须在 grant 时核对，redeem 时再核对；[模型协议层](../08-capabilities-and-protocols/gateways.md) 的消息与工具语义仍单独校验。随机句柄采用足够熵的密码学随机数，权威表存摘要，不存可直接重放的原始值；令牌摘要也作为敏感审计数据处理。

Profile 由可信控制面固定模型名、账号引用、endpoint、最大输入及输出预算等。允许模型调用的能力不是允许主机任意改写 endpoint；拒绝来自 workload 的任意 URL 或上游 Authorization；生产网络层还要保护 DNS 解析、私网与云元数据地址、重定向和代理配置。生命周期上，按租户/用途隔离供应商密钥和 workload 身份，允许轮换与失效；新旧凭据重叠必须限时。不要在代理访问日志、异常栈、请求头 dump、环境快照或 tracing 中记录原始凭据。

## 3. 消费发生在外部请求之前

以下是设计目标，而不是任何第三方 provider 的承诺。一个已认证请求可在当前权威事务内 admission，当且仅当：

```text
run.running && run.worker == authenticated_workload
&& run.epoch == reservation.epoch == cap.epoch
&& expiry(run) > now && expiry(cap) > now
&& reservation.state == pending
&& cap.state == issued
&& cap.policy_generation == policy.generation && policy.enabled
&& cap.profile_version == active_profile.version
&& cap.input_digest == digest(authoritative_input)

在同一事务：issued -> consumed
提交后：向固定 provider 发送一次，不因断连恢复 consumed 为 issued。
```

唯一 reservation 防止同一预留发多张票据；锁或 CAS 确保两个并发 redeem 只有一个成功。所有参与严格撤回的权威写入必须与 admission 采用相容的锁定/串行化方案。若只在一个 SELECT 读到 running 再更新另一张表，而 cancel 在不同事务可同时提交，就不能宣称“以整个 redeem 事务提交为切点、先提交的 cancel 必然阻止调用”。需明确快照判定点，或对 Run/预留等权威行采用一致的锁序并重新检查，避免死锁并通过真实并发测试证实。详见[授权受理](./capability-authorization.md)。

为什么要先 consumed 再发，而不是收到响应之后标 consumed？如果两个代理线程都读到 issued，先发再修改，两条请求可能已被供应商计费。反过来先 consume 仍有两个不可凭本地状态区分的世界：

| 故障切点 | Capability | 本地用量 | 上游可能发生什么 | 恢复策略 |
|---|---|---|---|---|
| 消费事务提交前失败并回滚 | issued | pending | 未由本次 admission 发出 | 仍有效时重试 redeem |
| 消费提交后、发出前故障 | consumed | pending | 无请求 | 不盲目重发 |
| 上游已响应但本地尚未记录时故障 | consumed | pending | 已推理、可能计费 | 不盲目重发 |
| 已观察可验证用量、结果不合法 | consumed / unusable | known | 已计费的可能性 | 保留用量，拒绝结果 |
| 正常完成 | returned | known 或 unknown | 有回执但未必含可验证用量 | 用量缺失不作零处理 |

这与[持久执行的不可区分故障](../03-agent-runtime/durable-execution.md)同源。一次性消费保障的是本地不重复准入，不保证 provider 对网络层重传、中间代理重试或它自己的故障只计费一次。Grant 自身回执丢失也会牺牲可用性：表中已存在票据而客户端不知句柄，应查询权威状态或停止该预留；不能仅因 TTL 过去就把可能已 consumed 的授权重新发放。

已受理调用即使在取消或 policy 变更之后返回，也可能要记录该次观察，但不得继续修改已失去 lease 的 Run。后台对账只有在可信的 provider 账单/查询/回执及明确请求关联支持时，才可把未知用量修正为确定事实。缺乏证据时保持 unknown，由预算与人工处理策略决定下一步。

## 4. 额度：不把未知当成免费

假设某租户预算 B，以最小货币单位计。每次调用预留上界 c_i，例如在计费规则有可信输入 token 上界 I_i、输出上界 O_i、固定费 f_i 时，保守估算：

```text
c_i = ceil(I_i * price_in + O_i * price_out + f_i)
spent_known + pending_reserved + unknown_reserved + c_i <= B
```

所有价格与 token 单位必须一致（若每百万 token 报价应先换算）；只在定价及输入输出上界确实涵盖额外计费项时才称为硬上界。两个并发请求若分别读到剩余额度 10，每个预留 7，就可能共同消耗 14；预留与余额检查要同一权威事务，层级额度按租户、Run、账户等明确锁序，不能分别由 UI 与代理更新。

如果回执为实际成本 4，原预留 7，可以对账释放 3。如果未知，则 7 仍占用。未知既不能作为 0，也不能自动释放后让相同请求重新执行。真正严格的额度还必须覆盖 provider 自动重试、工具和额外 token 类别、缓存或批处理计费、浮动价格。普通计数阈值、速率限制、最大并发分别解决不同的问题。若每次检查历史报告总量尚未达到 4，但新请求报告5，则会超过阈值1；这正是 `examples/test_metered_agent.py` 的真实测试。它是**下次调用的预检**，不是本次 token 硬上限，更不是账单核算。

## 5. 从源码到可复验反例

本书 reference 已有独立 model identity 与 broker 模式。固定源码：仓库提交 [05967c1](https://github.com/helloimcx/agent-infrastructure-book/tree/05967c18d58b6612b13a3ae85fba062483d4065f)（本轮改前），相关路径如下。

| 源码 | 观察到的实现事实 |
|---|---|
| `reference/model_proxy_client.py` · `BrokerModel.complete_reserved` | grant 只发送 run_id/worker/epoch/request_id；complete 只发送 capability；不会转发 history 或上游 Key；禁用重定向与环境代理 |
| `reference/model_secret_broker.py` · `grant` / `redeem` | 每 cell 单独 bootstrap 摘要验证，锁 policy、读取 pending ledger 和 checkpoint、绑定 phase/history digest、短期随机 token 摘要、唯一 request；消费先提交再调用 provider；拒绝包含字面 Key 的结果。该检查不证明所有编码变换或间接泄露都能被检测 |
| `reference/test_identity_pg.py` | 需要真实合成 PG cell/Docker fixture；源码覆盖角色表权限、跨 cell 拒绝、并发消费、checkpoint 更改、过期、撤回、故障注入、字面 Key echo。Runtime 状态检查读取权威表；不能仅凭这些串行取消用例证明全部 cancel/consume 竞争的严格提交序 |
| `examples/metered_agent.py` | 本机 SQLite 预留在 ownership 事务；usage 独立存储；旧 lease 迟到 accounting 仍可记但不能完成 Run；pending/unknown 阻止新预留 |

本轮没启动 PostgreSQL 集群，不把源码中的测试断言当作本轮运行结果。为让读者先理解最难的提交点，补充 `examples/v3_model_capability.py`，复用 MeteredStore、Profile 与 ChatAdapter，使用真实文件数据库、独立连接和固定合成 HTTP provider。Broker 只接收已经可信绑定的 Lease 参数、request ID、capability，不接受 Prompt 或 endpoint；从 requests 表重读固定 goal，演示 first-model input digest。没有真实工作负载认证：

```bash
cd examples
python3 -m unittest -v test_v3_model_capability test_metered_agent
```

两个同步故障分别注入 consume 提交之后、上游响应之后，使用各自新建的 fixture。输出：

```text
after_response provider_calls 1 ledger ('consumed', 'unknown')
after_consume provider_calls 0 ledger ('consumed', 'unknown')
```

本地重新打开数据库时两者原本都是 consumed/pending；测试确认同步调用已经退出，可信 resolver 标为 unknown，接管 Worker 仍不能预留。外部观察者确实分别记录 1、0 次请求，并不是从本地状态计算的次数；故障为异常注入而非实际 kill。正常路径两个线程分别打开数据库竞争，只一方 returned、另一方 denied，上游收到一次。成功请求使用固定 test-model、权威 goal「one two」，用量为 3+2=5；当前测试检查 SQLite 文件没有合成 Key 或原始票据字节，不是对日志/磁盘/内存全面扫描的安全证明。另有错 request/worker、修改输入、policy 世代、过期、接管、取消和事务回滚测试。

Cloud Linux x86_64 / Python 3.12.16；仅订立合成模型回执，没有读取生产密钥或调用真正模型。真实 loopback HTTP 的客户端协议另由 `cd reference && PYTHONPATH=../examples python3 -m unittest -v test_model_proxy_contract` 验证；其服务器是 fixture，不能与 SQLite Broker 冒充完整远端集群。示范中的 SQLite 应在可信域、不能让 workload 直接打开；reference 的 PostgreSQL cell 及角色最小权限需要单独部署验证。

## 6. 留给上线前的验收

- 给同一租户和不同租户的测试 workload 受限身份，验证它们无法修改 model/profile、endpoint、预算、输入版本或其他租户的 request；通过真正认证入口验证，不只是更改 JSON ID。
- 让 grant、redeem、cancel、generation rotation、expiry、lease takeover 在真实数据库同时竞争，注入进程终止和网络断开；验证每条 admission 与相应权威快照或串行顺序一致，观察上游实际请求及对账。
- 使用合成凭据检查镜像、Workspace、快照、工具输出、状态数据库、trace、代理访问记录及异常错误；限制出站网络和 secret provider 的访问面。对真实第三方供应商，要单独确认可信 Broker 与宿主的边界。
- 对缺失用量、重复账单、迟到响应、超额输入、上游重试、Key 轮换以及代理容量做故障验收。账单、结果与授权日志各有权威来源，不用一条成功 trace 代替三者。

练习：某租户剩余 20 单位，有 3 个并发 Run，每次请求最坏成本 9。写出余额事务的判定和两个成功预留后第三个请求的状态；如果其中一个已消费票据却失联，能否立即释放 9？再结合 [Runtime Pool](../03-agent-runtime/pool.md) 说明对账可接受旧 epoch 的用量观察，却不能用相同规则接受旧 epoch 的完成结果。

[上一篇：能力授权](./capability-authorization.md) · [下一篇：生产工程](../11-production-engineering/)
