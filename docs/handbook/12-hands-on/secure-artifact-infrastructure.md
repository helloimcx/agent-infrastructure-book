# 12.25 安全与制品基础设施：数据库角色、RLS 与短期交付票据

第 12.24 节的 Cell 方案已经区分租户队列、模型及 Sandbox，但各组件仍使用同一 PostgreSQL 管理账号。普通应用错误甚至 Runtime 被攻破时，单凭逻辑 schema 不足以隔离数据。本节将 Cell 边界下沉到数据库登录身份与对象存储策略，并把已验证的交付 bundle 从 Run API 的调试视图中独立为可授权获取的 Artifact。

## 1. 分离信任域

```mermaid
flowchart TD
  U[用户 Bearer + scope] --> G[Run Gateway]
  U --> A[Artifact Broker]
  G --> RA[Runtime DB role alpha]
  G --> RB[Runtime DB role beta]
  WA[Worker / Control A] --> RA
  WB[Worker / Control B] --> RB
  RA --> DA[(Cell alpha schema)]
  RB --> DB[(Cell beta schema)]
  A --> BA[Artifact DB role alpha]
  A --> BB[Artifact DB role beta]
  BA --> DA
  BB --> DB
  BA --> C[(共享 Catalog / RLS)]
  BB --> C
  A --> SA[S3 principal alpha]
  A --> SB[S3 principal beta]
  SA --> S[(私有 S3 bucket)]
  SB --> S
  A --> T[短期、scope-bound 下载票据]
```

管理员只参与离线初始化。每个 Cell 的 Runtime、Control、Monitor 使用该 Cell 独立非所有者登录。共享 Gateway 受信，持有两个 Runtime 角色的登录凭据，但不拥有管理员账号或对象存储凭据。独立 Artifact Broker 受信，只持有两套制品只读数据库身份、各自 S3 前缀凭据以及票据签名密钥。用户代码的 Docker 容器不持有这些凭据，仍然断网。

| 身份 | 权限 | 不持有 |
| --- | --- | --- |
| Bootstrap admin | 注册 Cell、建表和角色、配置 S3 策略 | 不作为长生命周期 Worker |
| Runtime Cell role | 本 Cell 的 Run、Checkpoint、Usage、Workspace、Sandbox 事务 | 其他 Cell schema、全局目录、Artifact Catalog、对象存储 key |
| Artifact Cell role | 本 Cell 的 runs / owner / verified_deliveries 三表 SELECT，共享 Catalog 仅 SELECT/INSERT | 修改 Run、写源码、访问其他 Cell |
| Artifact S3 principal | 同租户前缀 GetObject/PutObject | 其他租户对象、ListBucket、DeleteObject |

PostgreSQL 角色由管理员创建：LOGIN、NOSUPERUSER、NOCREATEROLE、NOCREATEDB、NOREPLICATION、NOBYPASSRLS、NOINHERIT，且不能是其他角色成员。运行时非 schema/table owner，不授予 CREATE 或 DELETE；Run owner、导入和交付记录只有 INSERT/SELECT，不允许 UPDATE。singleton policy/config 行锁只授予 id 列 UPDATE，不能修改实际配额或容量字段。

这里撤销 PUBLIC 数据库和 schema 默认权限，**仅允许在新的专用实验数据库上显式初始化**，不得对共用生产数据库直接执行。旧单租户与应用层 Cell lab 不改变行为。

## 2. RLS 防止遗漏 tenant filter

每个 Cell 的 Run 数据仍位于独立 schema，由 PostgreSQL schema/table 权限强制隔离；制品索引则共享一张 `agent_artifacts.catalog`。启用并强制 Row-Level Security，策略不依赖客户端可篡改的 GUC，而直接比较实际的数据库角色：

```sql
CREATE POLICY artifact_cell ON agent_artifacts.catalog
  USING (current_user::text = 'agent_artifact_' || tenant)
  WITH CHECK (current_user::text = 'agent_artifact_' || tenant);
```

即使查询没有 WHERE tenant 条件，也只能得到当前制品角色所属租户的行。试图以 alpha 登录插入 beta 的 Catalog 元数据会被拒绝。数据库管理员本身仍是受信特权身份，不能声称 RLS 能抵抗管理员。

用户和项目作用域继续由 Gateway/Broker 应用层 owner 检查；一个租户内被攻破的 Runtime 登录仍可读取该租户其他用户的运行数据。更细权限应使用独立服务角色、可信身份映射与资源级策略，不应仅依赖用户可设置的会话变量。

## 3. 对象寻址、发布与恢复

Artifact 只来源于已成功的 Run 的 verified_deliveries，不接受任意 S3 key、文件路径、客户端传来的摘要或待验证的 Workspace。对象键由系统计算：

```text
deliveries/<tenant>/<run_id>/<bundle_digest>.json
```

bundle 使用 canonical JSON，SHA-256 与上一阶段的交付摘要一致。发布顺序为：

1. 在租户制品数据库身份下，查询 Run 的 user/project 归属以及成功交付记录，校验摘要。
2. 向该租户前缀执行条件 PutObject（If-None-Match: *）。冲突后只读取已存在对象，不降级为无条件覆盖。
3. 回读对象，核对字节长度和 SHA-256。成功后在 Catalog 中写入不可变租户、Run ID、digest、size。
4. 生成有时限的下载票据。若步骤 2 后服务崩溃，下一次授权发布复用同一对象地址，重新验完整性并补 Catalog；没有跨数据库和 S3 的原子事务。如果存储不可用，返回 503，原 Run 交付状态不被篡改。

S3 principal 的 IAM 策略只允许所在租户前缀 GetObject/PutObject，私有 bucket 未开放匿名访问，不授予 ListBucket/DeleteObject。具有 PutObject 权限的受信代理理论上仍可无条件覆盖自己的对象；本实现依赖条件写及读回摘要，**不等同于 WORM/Object Lock**。损坏对象一律拒绝发布或返回。已验证 bundle 仍保留于 PostgreSQL，S3 制品是惰性发布的第二份副本；尚无清理孤儿、版本化保留策略或跨区域复制。

## 4. Secret Broker 的最小实现：scope-bound ticket

两个 API 都需原用户 Bearer，短期票据不替代身份认证：

- `POST /artifacts/grant` body 为 run_id。只有授权 scope 的已验证交付才返回 ticket、digest、size_bytes、expires_at。
- `POST /artifacts/read` body 为 ticket。验证 HMAC-SHA256、audience、签发和过期时间、tenant/user/project、run_id 和 bundle digest；再次核对原始 owner 及 Catalog 记录，然后读回并校验完整性。
- 错误身份、越权、过期或篡改票据均无制品内容；不在 URL/query、日志、工具调用或模型上下文传递票据和存储凭据。

默认有效期 60 秒，最大 120 秒；有效期内同 scope 可以重复获取。不是单次票据、不是 OAuth/OIDC、不是 AWS STS、不是预签名 URL，也不是模型 API Key 临时代理。这里的短期凭据是**应用层只读制品访问能力**；生产应进一步接入可轮换签名密钥、撤销与审计服务、无密钥 workload identity、STS/KMS 以及模型 Secret Broker。

## 5. 真实集成实验与运行

复用 12.24 两个 Node Provider 和本地不同模型 HTTP fixture，使用全新的 Compose project 和 PG volume。新增环境变量：AGENT_RUNTIME_A/B_DB_PASSWORD、AGENT_ARTIFACT_A/B_DB_PASSWORD、AGENT_S3_ROOT_USER/PASSWORD、AGENT_S3_A/B_ACCESS 与 SECRET、AGENT_ARTIFACT_SIGNING_KEY（至少 32 字节随机密钥的 base64url 无 padding 编码）。凭据由操作者在本地设置，不提交源码。实验脚本只使用合成项目和测试凭据。

```bash
export AGENT_ARTIFACT_SIGNING_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export AGENT_ARTIFACT_TTL=10  # CI 为过期测试缩短有效期
python reference/fetch_artifact_store.py --output /tmp/agent-artifact-binaries
docker build -t agent-artifact-store-lab -f reference/Dockerfile.artifact-store /tmp/agent-artifact-binaries
export AGENT_ARTIFACT_STORE_IMAGE=agent-artifact-store-lab
docker compose -p agent-secure -f reference/compose.tenant-cluster.yaml \
  -f reference/compose.secure-tenant-cluster.yaml up --build -d --scale worker-a=2 --scale worker-b=2
python reference/smoke_secure_tenant_cluster.py
```

实验镜像：PostgreSQL 16、MinIO `RELEASE.2025-09-07T16-13-09Z`、mc `RELEASE.2025-08-13T08-35-41Z`、boto3 1.37.38。这些是固定实验版本，不是生产安全版本推荐。公开镜像仓库拉取失败时不使用来源不明的镜像：实验下载官方 GitHub Release 的 Linux amd64 asset，校验发布的 SHA-256 和字节长度后构建本地镜像。MinIO 的发布标签与客户端政策命令可参见 [Server release](https://github.com/minio/minio/releases/tag/RELEASE.2025-09-07T16-13-09Z)、[Client release](https://github.com/minio/mc/releases/tag/RELEASE.2025-08-13T08-35-41Z)、[Policy CLI](https://docs.min.io/aistor/reference/cli/admin/mc-admin-policy/)（访问日期 2026-12-18）。

CI 断言：两个真实 Docker 交付在受限 PG 登录下成功；直接 SQL 跨 schema 读写、SET ROLE、读全局目录、篡改 owner/配额/Profile、删除交付及在业务 schema 创建表全部失败；共享 Catalog 无过滤查询只能看见本租户，跨租户 INSERT 拒绝；真实 S3 跨前缀 GET/PUT、删除及桶列表请求返回 403；两个租户各自发布、重复发布和摘要校验成功；跨 scope、过期和篡改票据拒绝；合成的损坏对象不能被覆盖为有效交付。所有命令容器确认回收。

## 6. 边界与下一步

这一实验将跨 Cell 的数据隔离从应用层扩展到 PostgreSQL 的实际角色和 S3 的真实授权策略，但共用数据库实例、同一宿主机、受信共享 Gateway/Artifact Broker 和静态角色密码。HTTP 仅用于本地实验，生产需要 TLS、独立网络、密钥托管与轮换、运行时 per-service 权限、审计和安全回收。两个模型端点仍为协议替身；尚无真实云、跨物理机、负载及攻击者控制宿主机的验证。下一步应推进生产化 Artifact lifecycle、真实云 Provider/STS 与跨节点恢复。
