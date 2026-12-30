# 10.2 多租户能力授权：身份、资源、世代与审批

> V3 正文：L1 权限集合、授权时序及撤回范围推导；L2 RFC 8707/9068/7009（2026-12-29 复核）；L3 固定 tenant / managed / HTTP provider 源码；L4 本机真实 SQLite 授权事务与 loopback HTTP 角色边界。不存在真实 GitHub 外部写入或生产级 OAuth 实现。

R1 的模型提议发 PR，用户批准了 repo-A 的指定 branch 和 title。随后用户撤回写权限，或者 Worker A 的 lease 到期被 B 接管。A 仍持有原本合法的审批记录；如果它在半分钟后才调用工具，系统可能在“每一层单独检查都通过”的情况下执行已经不该执行的操作。

模型不会因为用户曾经授予某个动作，就获得未来的无限权力。我们要构造的不是新的提示词，而是确定性的**授权判定点**，让权限变化、参数更改、执行者接管及批准重放不能越过边界，并让已发生的效果仍可追溯。

## 1. 威胁模型：程序应该信任谁

| 输入/证据 | 可以信任什么 | 不能信任什么 |
|---|---|---|
| 用户会话的认证凭据 | 权威认证服务确认的 principal 与接入条件 | 将 user 提供的 tenant_id 直接视为归属 |
| 模型工具调用 | 可分析的动作与参数 | 作为授权签名或提权决定 |
| 用户批准记录 | 给定范围、有效期内的指定动作 | 未来不同参数、不同目标、不同政策版本 |
| Worker lease/token | 经可信服务验证的当前执行身份 | 已过期 epoch 或任意自称当前 Worker 的请求 |
| 外部工具响应/网页/文件 | 作为数据及受限定的结果证据 | 直接作为系统指令或新的批准 |

即使模型输出完全遵守 JSON Schema，也无法区分下面两种同名 repo-A：T1 的仓库与 T2 的仓库。名字不是资源身份。服务端必须从认证上下文解析稳定 tenant/project/resource ID，在权威目录中确认资源归属；不能用名字、客户端携带的目录前缀或模型写出的“admin”替代认证。不可猜测 ID 能降低偶然撞见的概率，不能单独充当访问控制。

![能力授权链](/diagrams/capability-authorization.svg)

图 10-1：用户 principal、Run 委派、执行身份均经可信服务关联。批准与当前 policy/resource 同时构成网关判定的输入，任何一个不能替代其它条件。[查看原图](/diagrams/capability-authorization.svg)。

令 A(u) 为用户当前权限集合，D(r) 为本次 Run 获得的委派，E(w) 为执行身份许可，S(resource) 为当前资源策略，则一个候选动作 a 必须属于 A∩D∩E∩S，若为高风险动作还需对应批准。委派给子 Agent 或工具代理时，取上级委派和子任务要求的交集，再应用更窄的资源/预算/时间范围；不是简单继承用户全部权限。授权之外仍有 Sandbox、网络、费用和数据最小化边界，详见 [隔离机制](../04-agent-sandbox/isolation.md) 与 [凭据安全](./credentials.md)。

## 2. 能力票据、身份与当前状态

一种参考票据结构：

```text
capability_id, issuer, subject(workload), audience(tool-gateway),
principal(tenant,user), run_id, allowed_resources, allowed_actions,
policy_generation, lease_epoch, expiry, token_id
```

短期签名 token 或服务端保存的随机句柄都可以携带/引用相应信息。验证签名只证明 token 来自指定发行者，并不意味着 issuer 对目标资源仍有权限，也不意味着 token 仅能给其当初持有者使用。对 JWT access token，按 [RFC 9068](https://www.rfc-editor.org/rfc/rfc9068.html) 确认允许的签名算法、issuer、audience、expiry 等必需检查；不能让 token 自身指定可信公钥/算法。OAuth 资源标识 [RFC 8707](https://www.rfc-editor.org/rfc/rfc8707.html) 让客户端明确请求针对的资源服务器，避免不同受众混用。Run、policy generation、epoch 属于本系统额外约束，并不是这两份标准强制字段。

| 方案 | 优点 | 撤回的代价/限制 |
|---|---|---|
| 自包含短期签名票据 | 本地检查，减少每次访问认证服务 | 若不查询撤回状态，仍有有效期窗口 |
| opaque capability + authority lookup | 服务端可核对单次使用、当前策略与撤回 | 增加查询延迟及权威服务依赖 |
| proof-of-possession / mTLS 等发送者约束 | 限制单纯 bearer 被复制后的使用 | 额外密钥生命周期、信道与绑定验证；仍需业务授权 |

假设某系统仅凭有效签名检查 TTL=30min 的 token，策略在签发后1分钟撤回，则剩余有效期近29分钟。即使把 TTL 缩短为60s，也不是即时撤回：在剩余时间内仍可能发生新动作。若每次写操作由网关线性化检查 policy revision，则决定点之前的撤回可以阻止它；如果使用缓存，必须定义失效边界。仅靠异步通知，网络分区时不能承诺严格撤回。对于敏感写操作优先同步权威检查或拒绝；可容忍有限陈旧的低风险只读是否允许，须由资源所有者的策略明确规定。撤回 endpoint 与实际资源服务器的作用域详见 [RFC 7009](https://www.rfc-editor.org/rfc/rfc7009.html)。

两个相似但独立的版本：

- policy_generation：权限/委派规则变化。allow(g1)→deny(g2)→allow(g3) 后，旧 g1 批准不应自动恢复有效。
- lease_epoch：Run 的执行者 ownership。A(e1)→B(e2) 后，A 的长期签名或未到期 approval 不代表其仍能 admission。批准的是动作；当前执行者重新获得 lease 后是否可以继续，要依据批准契约，不必把批准与某台机器永久绑定。

前者保护授权变更 ABA，后者保护旧执行者。把两者混为一个 TTL 会丢掉撤回语义。已有 [Runtime Pool](../03-agent-runtime/pool.md) 的 lease 谓词仍需要独立验证：running、有效 worker、epoch 对应、未过期，即使没有新 Worker 接管。

## 3. 为什么审批要与 admission 一起提交

假设用户看见发布分支 fix 的计划：

```text
A1 = approval(user=alice, tenant=T1, resource=repo-A,
              run=R1, op=O1, action=publish, schema=v1,
              canonical_args_hash=h1, policy_generation=7,
              expires_at=t)
```

参数 title 或 branch 变化后，旧批准不再匹配。scope、op ID、schema 与 action 同样应纳入绑定，不只对 args 哈希。审批界面还要把真正会执行的目标、参数摘要和可见后果展示出来，而不是只显示“允许工具”。

![审批和策略的一致性切点](/diagrams/v3-authorization-admission.svg)

图 10-2：相同 approval 的两种真实排序：先撤回，拒绝 admission；先 admission，撤回阻止新调用但保留已受理操作证据。批准消费与持久 intent 在同一事务。[查看原图](/diagrams/v3-authorization-admission.svg)。

在同一个权威数据库内，可以取行锁（SQLite 教学使用 BEGIN IMMEDIATE，PostgreSQL 可按确定的 lock 顺序锁定 policy/Run/approval 行），重验：

```text
BEGIN
  check authentic principal and resource binding
  check policy.enabled and policy.generation == approval.generation
  check active lease worker/epoch/expiry, Run state
  check operation identity, approval id, digest, expiry, not_consumed
  mark approval consumed
  INSERT admission(run_id, operation_id, binding, epoch, state='admitted')
    -- unique (run_id, operation_id)
COMMIT
```

不变量：任何 admission 都对应在其线性化事务内满足所有判定的批准；每个 Run/operation 至多有一个 admission。只检查一次后在另一个事务中消费 token，或先插入 outbox、再另行标记 approval，会制造竞态或不一致：撤回已提交但迟来的消费还成功，或批准耗尽却没有可恢复 intent。事务失败必须回滚消费和 intent。唯一约束不是外部 GitHub exactly-once；它只保证这一个数据库中最多一次受理。

如果 policy 与资源执行分属两个服务，数据库锁并不自动跨网络延伸。对无法在同一事务判断的外部调用，选择关键资源上有权执行的 broker 作最终判定点，绑定短期可消费的授权、资源 generation、完整参数和唯一操作身份；目标如果支持 fencing，需要验证其实际执行点。若目标不支持撤回/原子 fence，不得承诺跨系统瞬时取消：明确 admission 与外部接受之间的窗口，取消后停止新增动作、可安全取消则发请求、对已可能发生的操作查询并保留事实。权限撤销不是抹掉历史，旧 lease 也不应该获准任意查询；对账由新的受授权执行/审计身份完成，不能以恢复为由提升权限。

## 4. 可复验实验：同一 RuntimeStore 的授权侧

新增 `examples/v3_authorization.py`，复用已有 [persistent_runtime.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/persistent_runtime.py) 的 SQLite Run、lease、事务和 _owned 检查。新增 scope、policy、approval、admission 四张表；固定动作 `publish_fixture` 的入参只有 branch/title 两个有界字符串。create_run 将 scope 和首事件原子写入，approve 由可信用户端口签发 ID 与绑定，admit 在一个事务内重验、消费并写入 admission。

```bash
python3 -m unittest discover -s examples -p test_v3_authorization.py -v
```

Darwin arm64/Python 3.12.15，真实 SQLite 连接的 7 项回归：

| 输入/顺序 | 真实结果 |
|---|---|
| T2 同名 user/repo、不同 branch、随机 approval ID | 全部拒绝，ledger 空；键顺序互换的合法参数仍能受理，重复被拒 |
| allow g1 → 已批准 → deny g2 → allow g3 | 旧 ID 拒绝两次；新批准才有1条 admission |
| 已受理 → 撤回、取消 | ledger 仍是 (O1,admitted,1)，不能继续消费 |
| W1 epoch1 expiry=110，时钟推进110，W2 claim epoch2 | 旧 W1 拒绝；新 W2 可用仍有效的动作批准受理，ledger=(O1,admitted,2) |
| approval expiry=105，时钟到105；或 Run 被取消 | 均拒绝，取消后也不能新批准 |
| 更新 consumed 与 INSERT 后提交前故障 | 两者回滚；另开连接用原批准可正确受理 |
| 两独立连接同时消费同一批准 | 1 admitted，1 denied，ledger 只有1行 |

这里 epoch、principal 和 clock 是教学 fixture 已由可信入口注入的值，不是网络认证协议；实验没有可签名/可转发 bearer、真实策略引擎、GitHub PR、远程执行或 DB 集群。admitted 只是本地持久意图，**没有发送外部请求，不能写成“用户取消后仍发布了 PR”**。示例 ledger 是内部审计读口，非暴露给任意租户的 API；实际服务必须将审批/撤回/审计/claim 端口与不可信工具分开认证授权，自身代码和数据库连接也应隔离。示例允许可信 operator 显式增加策略代，并允许用户重新批准未受理操作；生产需对 operator 请求本身加授权、审计及防重放。

## 5. 向远端执行层再验一次

固定参考 [tenant_contract.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/tenant_contract.py) 将 bearer 授权映射为 Principal(tenant,user,project)，幂等键也包含这些稳定 scope；不同租户同名资源的幂等键不同。该参考 Grants 是 operator 配置的静态摘要映射，并非自助角色管理、动态撤销 JWT 或对所有 SQL 查询自动隔离。

固定 [sandbox_http_service.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/sandbox_http_service.py) 与 [test_remote_sandbox.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/test_remote_sandbox.py) 分离 control/worker 角色：生命周期操作只能由 control 进入，worker 操作还需 resource、Run 关联、generation/epoch 等。该服务使用本地 synthetic token 和固定工作区执行，不是通用多租户云。在实际受控 HTTP 端点测试无效 token→401、错误角色→403、错误 operation scope→400，并检查拒绝时不存在对应资源/操作记录。另有旧 epoch、重启、identity 替换、回执丢失及固定执行报告测试。

本机实际重跑 tenant contract 3 项、remote Sandbox 9 项、Agent lifecycle 8 项，均通过。除 401/403/400 拒绝，HTTP fixture 中固定执行回执被新 epoch 找回，旧 epoch 拒绝，取消后的 submit 返回原取消状态，替换服务身份拒绝；真实 TLS 测试验证受信测试证书与未信证书拒绝。单用户 lifecycle 覆盖重复批准、等待时取消后迟到批准及运行中取消 fence。复验命令：

```bash
PYTHONPATH=examples:reference python3 -m unittest discover -s reference -p test_tenant_contract.py -v
PYTHONPATH=examples:reference python3 -m unittest discover -s reference -p test_remote_sandbox.py -v
python3 -m unittest discover -s examples -p test_agent_lifecycle.py -v
```

参考 [test_managed_control.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/test_managed_control.py) 另有 PostgreSQL managed control 中真实 lease 丧失、provider fence 与查询恢复的集成入口，需要相应环境。本机未运行该 PostgreSQL 套件，不用阅读源码冒充集成验证。

多租户 DB 拓扑的权衡：独立 cell/schema 容易使容量与资源范围显式化，但迁移/运维成本高；共享表减少运维单元，却要求每个索引、join、缓存 key、连接池上下文都遵守 scope。数据库 RLS 可作为独立防线，但要检查表所有者/超级用户/特权角色的绕过能力、连接池上下文清理和策略覆盖，不能仅靠应用构造 WHERE 子句或设置一次 search_path 就宣称安全。读端同样需要授权，特别是 artifact 下载、向量召回、审计和跨设备事件。

## 6. 失败策略与审计

判断权限的服务暂不可用时，对于外部写、密钥访问、跨租户读取等关键动作应 fail closed，任务可进入明确的等待/阻塞；不要从旧模型提示、已经被撤销的缓存或历史批准得出新的授权。区分拒绝（明确没有权限）、暂不可判断（权威不可用）、已受理但结果未知。面向用户展示需说明当前 blocker，后台不得把拒绝记为执行成功。

记录 audit 的最小结构包括 scope、principal/workload、run/operation、resource、schema/args digest、policy generation、epoch、approval ID、decision/reason、authority time、外部回执引用。敏感参数正文不要默认落到日志；使用范围明确、受控的引用。日志应授权访问，避免跨租户泄漏或让低权限访问者读到密钥、全量提示/文件。统计按资源与拒绝原因聚合有助于发现异常，但真正的保护目标是在权威边界拒绝未授权效果而非减少错误码。

## 7. 读者练习

1. 将 approval 检查从事务移出，复演审查后撤回、消费前崩溃，说明原子 admission 怎样消除这一窗口；继续区分 DB 受理与外部接受之间不能消除的窗口。
2. 对相同 policy enabled 状态设计 generation 测试（允许→禁止→允许）；加入新 Worker 接管，证明策略撤回与 lease fence 是两个独立条件。
3. 给 Run 添加子委派，表达子任务权限必须是上级委派、当前主体权限与目标策略的交集。测试不同租户、旧 generation、未授权读/写/审计路径。
4. 在真实部署对应版本和专用测试租户中，测试错误受众/发行者/撤回状态、经真实网关的权限失效、操作 receipt 查询、模型日志/Workspace/快照访问边界。把本机逻辑契约、真实服务、生产隔离审计分别列入验收，不作“已经安全”的一揽子结论。

权限和执行已经分开，下一章将研究[凭据安全](./credentials.md)：即使模型永远能提出合法的候选调用，为什么还不应把长期供应商密钥注入不可信执行环境。
