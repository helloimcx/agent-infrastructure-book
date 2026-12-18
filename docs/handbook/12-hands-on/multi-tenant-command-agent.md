# 12.24 多租户 Cloud Agent：从 Run 隔离到 Cell 调度

上一节完成了 LLM 驱动的用户项目交付。单用户服务的 Run ID 和幂等键不是授权凭证；当多个用户共享 API 时，需要明确谁能读取源码、日志和制品，谁可以批准和取消任务，以及谁消耗模型和 Sandbox 容量。本节提供一个静态 Cell 化参考实现，而不是把所有用户放进一份共享的全局队列。

## 1. 为什么选择 Cell

```mermaid
flowchart TD
  U1[Alpha / Alice / repo] --> G[共享 API Gateway]
  U2[Alpha / Bob / repo] --> G
  U3[Beta / Alice / repo] --> G
  G --> D[认证后解析不可变 scope]
  D --> A[Alpha Cell]
  D --> B[Beta Cell]
  subgraph AC[Alpha 信任域]
    A --> AP[(PG schema alpha)]
    AP --> AW[Runtime Pool A / Profile A]
    AW --> AM[Model endpoint A]
    AW --> AS[CAS A / Provider A]
  end
  subgraph BC[Beta 信任域]
    B --> BP[(PG schema beta)]
    BP --> BW[Runtime Pool B / Profile B]
    BW --> BM[Model endpoint B]
    BW --> BS[CAS B / Provider B]
  end
```

Cell 是部署和故障域：固定一套模型 Profile、Run 队列、Workspace、Usage Ledger、Sandbox 调度器和 Provider 绑定。共享 Gateway 只解析已认证 scope 并路由到对应 Cell，每个 Cell 的 Worker 多副本独立领取和执行，不跨 Cell 抢占任务。

相比在每张表加 tenant_id 的共享池方案，Cell 减少漏写过滤条件的风险，也便于不同模型端点和密钥。但代价是闲置容量不能借给其他 Cell，运维实例增多，热点租户不能自动扩容。此处两个 Cell 各绑定一个独立 Provider；同一宿主机不代表两个物理故障域。

## 2. Tenant、User、Project 与 Run

运营方静态下发 Grant，内容是 tenant/user/project 和高熵 Bearer token 的 SHA-256 摘要。API 验证 token 后构造不可变 Principal，用户不能通过请求体指定租户、用户、项目、模型、Provider 或 schema。GitHub 仓库、文件上传、大项目和身份生命周期尚未接入；Project 在这里是一个授权命名空间，不是持久 Git 仓库。

| 资源 | 作用域 | 约束 |
| --- | --- | --- |
| Tenant | Cell | 独立 schema 和固定 Profile |
| User / Project | Grant | 一个 Bearer 绑定一个精确 scope；同项目的不同用户不自动互享 Run |
| Run | tenant / user / project | 持久 owner；读取、SSE、审批、取消都验证 owner |
| Workspace / Artifact | Run | 沿用 revision、manifest、回执验证；API 仅从授权 Run 返回 |
| Idempotency-Key | tenant / user / project | 对四元组哈希；不同 scope 可使用相同原始 key |

不能仅凭 UUID 复杂度保护资源。越权和不存在统一返回 404；错误 token 返回 401。已认证用户即使知道另一个 Run 的 ID 和 approval ID 也不能操作它。

## 3. 封闭的资源池与目录注册

全局 tenant directory 记录 tenant、cluster ID、profile version、配额和 Provider identity/origin。注册在目录事务内通过 advisory lock 和唯一约束拒绝跨 Cell 重复 Provider（既检查 identity，也检查 URL）。重复注册要求完全相同的不可变配置。先提交资源预留，再初始化 Cell，成功后标记 ready；中途失败保留不可路由的预留，禁止自动转租，操作者只能使用相同配置重试。

这是防止两个独立 Scheduler 各自认为拥有同一 Provider 容量的必要条件。目录只能约束本服务注册的资源；不同地址伪装成不同身份、其他集群或旧的单租户服务仍属于运营方信任边界。

本实验每个 Worker 容器仅配置该 Cell 的模型 key、Provider worker token 和本地 CAS volume；Control、Monitor 和 Gateway 不持有模型 key。Gateway 不具有 Provider token 或 CAS 挂载。密钥不进入工作区、命令镜像、Profile 或用户 API。

## 4. 两层配额

**Outstanding Run quota。** 提交事务锁住 Cell policy 行。先用 scoped key 判断是否为幂等重放；只有新 Run 才检查 outstanding 数。等待审批、排队、运行、取消中、待人工核对全部占用配额；即使 Run 已终止，只要 Sandbox 尚未确认 destroyed，也继续占用。达到上限返回 HTTP 429。取消等待审批的 Run 或完成确认回收后释放 slot。目录中的配额是静态配置，不允许普通 API 客户修改。

**Lifetime model request quota。** Worker 每次模型请求先锁同一 Cell policy，检查现有 Usage Ledger，再执行上一节的 fenced reserve。跨 Worker 的并发请求在数据库事务内序列化，不会同时使用最后一个 slot。pending、已确认、未知响应都算一次已预留的模型请求；未知状态继续按既有流程停放，不自动退款或重试。此限制是累计请求次数，而不是费用、token、每秒速率或周期预算。每 Run 仍保留独立的最大调用数和累计已报告 token 阈值。

## 5. 双 Cell 集成实验

在 Linux Docker 宿主机按 12.22 启动两个独立的 Provider，节点 A/B 各容量 1，端口 8781/8782。使用相同受信 command image ID，但必须有独立的 Provider registry。配置 PostgreSQL 密码、node control/worker token、模型端点/名称/key。仅本地实验可使用仓库提供的假凭据和协议替身：

```bash
export AGENT_TENANT_GRANTS="$(python reference/tenant_fixture_grants.py)"
export AGENT_MODEL_A_BASE_URL=http://127.0.0.1:8791/v1
export AGENT_MODEL_B_BASE_URL=http://127.0.0.1:8792/v1
export AGENT_MODEL_A_NAME=fixture-alpha AGENT_MODEL_B_NAME=fixture-beta
export AGENT_MODEL_A_KEY=ci-model-alpha-token AGENT_MODEL_B_KEY=ci-model-beta-token
export AGENT_TENANT_A_MAX_OUTSTANDING=1 AGENT_TENANT_B_MAX_OUTSTANDING=2
export AGENT_TENANT_A_MAX_MODEL_REQUESTS=6 AGENT_TENANT_B_MAX_MODEL_REQUESTS=7
# 在各自终端启动（下列两个命令为测试替身）
AGENT_FIXTURE_MODEL=fixture-alpha AGENT_FIXTURE_TOKEN="$AGENT_MODEL_A_KEY" python reference/llm_http_fixture.py --port 8791
AGENT_FIXTURE_MODEL=fixture-beta AGENT_FIXTURE_TOKEN="$AGENT_MODEL_B_KEY" python reference/llm_http_fixture.py --port 8792
# 新 Compose project / 独立卷；不可与 12.23 同时占用相同端口
docker compose -p agent-tenant -f reference/compose.tenant-cluster.yaml up --build -d --scale worker-a=2 --scale worker-b=2
python reference/smoke_tenant_cluster.py
docker compose -p agent-tenant -f reference/compose.tenant-cluster.yaml exec -T gateway python -m unittest discover -s /app/reference -p 'test_tenant_pg.py' -v
```

CI 使用上述 Compose 和真实 PostgreSQL、Docker；两个模型服务都是本机 HTTP fixture，使用不同名称与假 key。实验断言：

- 两个并发 alpha 提交竞争一个 outstanding slot，只获一个 202、另一个 429；满额时同 scope 的幂等重放仍返回 200。
- 跨租户、同租户跨用户、同用户跨项目的 GET、SSE、approve、cancel 均拒绝。
- 两个 Cell 同时修复各自的用户导入项目，分别路由到 node-a / node-b，各 6 次 HTTP 模型协议调用、两个真实命令回执，生成通过当前回执门禁的项目交付，随后确认回收。
- Alpha 6 次请求额度耗尽，后续 Run 在 HTTP 调用前失败。Beta 剩下一个额度时，两次并发 Run 只允许一个获得最后的请求预留。
- PG 目录拒绝 Provider 重复 ID、重复 URL 或修改 Cell 配额；数据库没有缺 owner 的 Run，两个独立 CAS 卷、Worker key 和容器回收通过检查。

这些是有限的 L4 实验，不是吞吐量或多租户生产 SLA 指标。

## 6. 尚未完成的安全边界

本实现是应用层隔离与静态 Cell 分区，**不是数据库强隔离或恶意租户生产安全认证**。实验共用一个 PostgreSQL 实例、同一数据库账号和 Docker 宿主机。受信 Gateway 能访问多个 schema，任何拥有数据库管理账号或宿主机权限的组件也可以绕过边界；容器网络同宿主机，不提供租户网络 ACL。未实现 OIDC、令牌撤销服务、RLS/独立数据库角色、KMS、租户级对象存储 ACL、在线迁移、周期预算、动态多模型共享调度与公平排队。真实 LLM 和跨物理机器故障仍待验证。

下一步应将 Cell 的应用层边界下沉到数据库角色、制品存储凭据和独立控制面身份，并将授权、生命周期与配额观测统一为运营接口。
