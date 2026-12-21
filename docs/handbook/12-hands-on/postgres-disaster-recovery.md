# 12.30 独立 PostgreSQL 恢复与 PITR：验证恢复点，而不是恢复执行资格

上一章将灾备验收分成 G1 数据恢复、G2 外部证据与授权核对、G3 人工审核三道门禁。本章深入 G1：当原数据库实例完全不可用时，如何在独立实例恢复 Cell 的对象、角色权限和元数据，如何利用 WAL 将数据库回到误操作之前的恢复点。

## 1. 两条恢复路线承担不同责任

| 维度 | 逻辑恢复 | 物理备份 + WAL PITR |
|---|---|---|
| 恢复对象 | 单数据库逻辑对象及数据 | PostgreSQL 集群数据目录和 WAL |
| 时间粒度 | dump 一致快照 | 连续 WAL 中指定恢复目标 |
| 角色 | 需另行重建集群级角色 | 角色目录随物理数据恢复 |
| 兼容性 | 可用于版本迁移，仍需逐项验证 | 需匹配物理格式、版本与平台 |
| 本章实验 | 双 Cell 完整数据库冷逻辑备份 | 独立合成 Operation Ledger |

逻辑迁移不能仅用 `--no-acl` 或 `--no-owner` 让恢复成功：这样可能悄悄删掉安全契约。物理备份也不能自动成为安全部署：恢复后的角色密码、旧 lease、旧能力和原 deployment identity 可能仍然有效。生产必须在新网络与权限边界内恢复，在任何执行者连接外部服务前撤销旧身份。

## 2. 恢复没有共享角色的全新数据库

沿用 12.29 的双 Cell 合成数据与停写备份，CI 增加第二个完全独立 PostgreSQL 容器，使用与源容器相同的实际镜像 ID，隔离数据卷，动态绑定本机回环端口。它不复制源实例角色密码或数据目录。

先构造 alpha、beta 各八类固定角色（Runtime、Artifact、GC、Model、Identity、Observer、Reconciler、Recovery），全部先设 NOLOGIN、非超级用户、禁止 BYPASSRLS、禁止继承。以专用管理员恢复原 dump，保留 schema、表、函数、所有权与 ACL。只给两位 Observer 设置新的随机实验密码并授予目标数据库 CONNECT，Runtime 等十四个角色继续禁止登录。

验收不仅是可以读取数据：

- 使用上一章的只读审核工具分别比较 13 张表的元数据摘要与十项检查计数，必须完全匹配原始备份。
- Observer 仅能访问本 Cell 允许的列；不能获取另一个 Cell 的 schema USAGE，不能更改 Run，也不能读取 goal。实际跨 Cell SELECT 必须失败。
- 未放行的角色继续 NOLOGIN，不启动任何恢复 Worker。

这些检查针对两 Cell 的实际参考工程；不代表每条 RLS policy、对象存储 ACL、外部供应商密钥均已验证，也不是通用角色迁移工具。CI 使用明确的角色 allowlist，生产应按经过审核的权限清单重建角色、成员关系、扩展、tablespace 和配置，并独立生成新凭证。不要将源集群的密码散列导入可访问的恢复系统。

## 3. 用 WAL 回到一次明确的业务边界

另一个 Docker lab 独立于上面的完整 Cell 恢复，使用小型 `operation_ledger` 表演示 PostgreSQL 16 物理恢复机制：

| 阶段 | O1 | O2 | O3 |
|---|---|---|---|
| Base backup | dispatching | 不存在 | 不存在 |
| 命名恢复点 | completed | dispatching | 不存在 |
| 源库继续提交 | completed | completed | completed |
| 预期恢复库 | completed | dispatching | 不存在 |

先使用 `pg_basebackup -X stream` 获取物理备份并以 `pg_verifybackup` 校验其 manifest 与 WAL。然后提交 O1 完成、O2 派发记录，创建 `pg_create_restore_point('agent_lab_cut')`；在恢复点以后继续提交 O2 完成和 O3，再切 WAL 并等待包含恢复点的 segment 出现在归档卷。源容器停止后，新容器使用独立的 base backup 数据卷、只读归档卷以及 `recovery.signal`，不与源库联网。

关键配置：

```text
restore_command = 'cp /archive/%f %p'
recovery_target_name = 'agent_lab_cut'
recovery_target_action = 'pause'
recovery_target_timeline = 'current'
```

恢复容器没有发布端口也没有网络；通过容器内 Unix socket 检查 `pg_is_in_recovery()`、`pg_get_wal_replay_pause_state()`、实际 ledger 结果与写入拒绝，最后清理所有临时卷。不使用 promote 或 replay resume。实验限定同一初始 timeline，未覆盖多 timeline failover。

如果归档 WAL 连续性中断，即使 base backup 校验成功，也无法保证目标可达；如果目标到达但停在错误状态，业务断言会失败。运行超时或任一断言失败都不是可恢复认证。

## 4. 复现实验与证据

在专用 Docker Linux 测试主机运行：

```bash
bash -n reference/pitr_lab.sh
bash reference/pitr_lab.sh
```

脚本只创建随机命名的实验容器和卷，不接收生产 DSN；本机 PostgreSQL 不受影响。实验需要拉取 postgres:16，打印实际镜像 ID、恢复点 LSN、归档 WAL segment、恢复状态及两条合成记录。预期最后两条记录为 `o1:completed` 与 `o2:dispatching`。证据以 reference.yml 的 pitr-recovery-lab Job 实际执行结果为准。完整 Cell 独立逻辑恢复仍运行于 observability-reconciliation-e2e。未实测的 CI 不记为 L4。

## 5. 业务恢复仍不能自动放行

如果 O2 在数据库恢复点之后已经在 Provider 完成，目标端显示 dispatching 是正确的数据库历史，却不是正确的外部世界现状。O3 更危险：目标数据库中没有任何记录，但外部仍可能存在其效果。故恢复水位需要包含外部 effect journal 的可审计时间窗、不可变 operation identity 与资源 generation。在恢复期间保留网络隔离，查原回执并核对确认后的操作，不可因为 WAL 回放成功而重做命令或重新计费。

下一步需要把 CAS、S3 Catalog 与 Provider Journal 纳入同一恢复证明。生产还要验证 WAL 归档上传的持久性、保留窗口、丢失 segment、异地存储、密钥轮换、时间线切换及 RTO/RPO。这里的本机 Docker 实验不是跨物理主机容灾，也不证明完整 Agent Cell 的物理 PITR 或生产恢复放行。

## 参考资料（L2）

PostgreSQL 16 官方文档：[连续归档与 PITR](https://www.postgresql.org/docs/16/continuous-archiving.html)、[pg_basebackup](https://www.postgresql.org/docs/16/app-pgbasebackup.html)、[WAL 配置](https://www.postgresql.org/docs/16/runtime-config-wal.html)。访问日期：2026-12-21。
