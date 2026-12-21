# 12.29 灾备与恢复验收：从数据库可读到 Agent 可恢复

前一章处理单次 Run 的不确定结果。本章讨论更大的故障边界：整个 Cell 的数据库、计算节点或存储丢失后，怎样恢复持久事实，怎样防止旧执行者继续写入，以及怎样判断恢复出的任务是否可以继续。数据库恢复成功不等于 Agent 服务恢复成功。

## 1. 恢复对象与各自的权威来源

| 状态 | 权威来源 | 恢复验收 |
|---|---|---|
| Run、Checkpoint、Operation、Usage、对账决策 | Cell PostgreSQL | 一致数据库快照、事件序号、身份和回执对应关系 |
| Workspace 与验证交付 | 持久 Workspace 版本、manifest、verified delivery | 内容摘要、文件版本、最终测试证据 |
| Sandbox 与命令 | Provider 自己的资源/执行账本 | 同一资源代际和 operation ID 的查询回执 |
| 已发布制品 | Catalog 与对象存储 | 版本、对象 key、摘要、保留状态及授权 |
| 权限与运行配置 | 可信身份、租户目录、Profile 与秘密管理 | 角色边界、配置版本、重新签发与撤销 |
| 指标和 Trace | 遥测后端 | 用于诊断，不作为执行事实 |

恢复点不是只记录 PostgreSQL 的一个时间戳。设数据库恢复到 t0，Provider 已在 t1 完成命令，t2 的数据库结果没有保留。即使数据库中仍存在 planned 或 dispatching 记录，也不能仅凭旧状态再次提交命令。尤其当备份早于 intent 提交时，本地甚至可能完全不知道已发生的外部动作。必须先切断旧执行者与外部供应商的访问，再核对 t0 之后的外部效果。没有足够的供应商审计记录时，恢复应停放而非猜测。

## 2. 恢复分为三个门禁

```text
故障隔离 / 撤销旧执行者访问
               |
               v
  G1  恢复持久数据到隔离副本
      DB 结构 / 事件连续性 / 元数据摘要
               |
               v
  G2  恢复外部证据与授权
      Provider receipt / Workspace / CAS / S3
      Profile / Secret / RLS / Generation
               |
               v
  G3  人工审核与受控服务放行
      lookup only / 新 Run / 拒绝不确定操作
```

G1 验收备份内容，G2 验收外部一致性，G3 决定执行资格。三者不能合并为一个“数据库正常”健康检查。只允许在隔离副本上进行数据恢复验证；禁止让旧 Worker 和恢复副本同时连接相同业务供应商。如果旧数据库可能重新上线，单纯将数据库中的 epoch 增加一并不构成跨历史的 fencing，必须通过外部权限撤销、网络隔离和新的可验证部署代际阻止旧实例。

## 3. 冷恢复元数据核查工具

本轮实现 `reference/recovery_readiness.py`。它复用第 12.28 章已限制列访问权限的 Observer principal，不需要 Runtime、Recovery Operator、模型或 Provider 密钥。连接单一 Cell 的 schema，在只读 repeatable-read 事务中读取固定的 13 张表，按稳定主键排序、UTC 时间表示及长度分帧计算每张表 SHA-256 摘要。每表最多 10,000 行；超限直接失败，不截断后声称校验成功。

摘要覆盖 Run、事件、Checkpoint Profile、模型用量和能力代际、命令 intent digest 与回执标识、Sandbox 资源及节点、传输退避、对账案件与 revision 标识。**不覆盖** goal、history、Workspace 内容、模型响应正文、原始日志、完整对账 evidence 或制品字节。文件只输出摘要与聚合计数，不输出明细。

保守静默检查：

| 检查 | 含义 |
|---|---|
| nonterminal_runs / active_leases | 仍有任务未终止或持有租约 |
| unsettled_usage / live_capabilities | 仍有模型用量未确定或能力正在使用 |
| unresolved_operations / live_resources | 外部命令或环境仍未闭合 |
| open_cases | 有待处理的对账案件 |
| missing_checkpoints | Run 缺少 Checkpoint |
| event_sequence_mismatch | 事件序号缺口、计数不符或超前 epoch |
| missing_case_revision | 案件当前 revision 缺少历史快照 |

元数据完全匹配但仍有未决模型费用，也是合法的备份结果。工具分别输出 metadata_match 和 metadata_quiescent；前者表示所选字段相同，后者只表示上述十类计数为零。历史 unknown 费用即使对应 Run 已终止也会使后者为 false。工具绝不自动放行 Worker，也不修改数据、发出命令或重试模型。

## 4. PostgreSQL 冷逻辑备份的验收实验

PostgreSQL 的 [pg_dump](https://www.postgresql.org/docs/16/app-pgdump.html) 可为单数据库生成一致的逻辑快照；[pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html) 可恢复 custom-format archive。角色和 tablespace 是集群级对象，不随普通单库 dump 自动备份，详见[备份说明](https://www.postgresql.org/docs/16/backup-dump.html)。本实验用同一 PG 集群中新建的隔离数据库验证业务表、函数与 schema 权限恢复；因此不能验证独立集群角色重建、WAL PITR、跨主机容灾或密钥恢复。

CI 在 Stage 32 双 Cell 合成数据故障实验完成后停止应用进程，再单独启动数据库：

1. 使用 Observer 身份导出 alpha、beta 元数据 manifest。
2. 通过 pg_dump -Fc 生成受限临时文件。
3. 用 template0 创建 agent_restore_ci；撤销 PUBLIC 数据库访问。
4. pg_restore --exit-on-error --single-transaction 到隔离库，授予对应 Observer CONNECT，不启动恢复库上的 Worker。
5. 分别比较两个 Cell 的 manifest；允许未决用量等保守静默检查保持非零，但不允许摘要或计数偏离。
6. 仅在隔离库故意增加 alpha 的一个 Run seq 而不追加事件，验证比较退出码为 2，明确报告 runs 与 event_sequence_mismatch 变化。该负向控制证明检查不是仅验证连接成功。

CI 工作流为 `.github/workflows/reference.yml` 的 observability-reconciliation-e2e Job。实际验收以该 Job 结果为准。实验使用合成数据，不上传数据库 dump；临时文件退出时删除。不能将生产数据放入 GitHub Actions。

手动运行只读核查时，在已配置的 Observer 环境使用：

```bash
# AGENT_TENANT / AGENT_PG_DSN / PGPASSWORD 由安全环境提供
PYTHONPATH=examples:reference python reference/recovery_readiness.py > source.json
# 在隔离恢复库上配置对应 Observer 的连接信息，且保持相同 Cell
PYTHONPATH=examples:reference python reference/recovery_readiness.py --compare source.json
```

比较返回 0 表示覆盖字段匹配，2 表示不匹配，1 表示无法完成审计；退出 0 不代表安全放行。manifest 自身需在可信位置完整保存并绑定备份标识、代码 commit、镜像版本和生成时间。SHA-256 摘要不是签名，不能防止攻击者同时篡改备份和 manifest。生产应采用加密、不可变备份与独立签名证据。实验仅用于专用合成数据数据库，不能对生产库执行上述故意破坏操作。

## 5. RPO 与 RTO 的计算

假设数据库最后可用恢复点是 10:00，外部命令在 10:03 完成，10:05 遭遇节点永久故障。数据库的潜在状态损失时间为五分钟，但命令实际效果不随数据库回退；如果供应商回执无法跨节点查询，Agent 端无法安全宣称五分钟 RPO 意味着完整任务可恢复。

RTO 也至少包含故障确认、隔离、数据恢复、证据核查、权限重建、资源对账及受控放行。按阶段记录 wall-clock，先测出最慢阶段，再决定优化备份频率、快照、并行恢复或独立控制面。真实系统还应分别定义“可接受新 Run”与“原 Run 可安全续跑”的 RTO，后者通常更严格。

## 6. 从演练到生产

本轮只提供第一道数据恢复门禁与合成数据库演练。后续增加跨独立 PostgreSQL 集群恢复、角色及 Secret 重建、WAL 连续归档、CAS/S3 manifest 核验、Provider 查询的外部证据水位、跨物理节点接管与放行审批。优先验证不可重复的外部操作，而非单纯追求自动恢复率。对于无法确定的动作，应延续[对账协议](./observability-reconciliation.md)，保留原事实并仅查询已知 operation；对于已验证的文件交付，可以选择[从交付创建新 Run](./production-lifecycle.md)而不是假装恢复原进程。

第 [12.30 章](./postgres-disaster-recovery.md) 接续独立实例的逻辑恢复与物理备份/PITR 机制演练。
