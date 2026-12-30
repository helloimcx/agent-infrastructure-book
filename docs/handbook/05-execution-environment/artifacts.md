# 5.4 Artifact：从可变工作树到可验证交付

> V3 正文 · L3 固定 ArtifactObjects、Broker、LifecycleBroker/Collector；L4 实际本地两文件测试及报告导入，标准库条件发布、回执丢失、损坏与票据测试（对象客户端为合成替身）。没有在本轮运行 PostgreSQL/MinIO integration 或真实公有云。

R1 最后得到 4/4 passed。把 Sandbox 目录压缩并直接发给用户，似乎就完成了任务。但如果用户的下一轮任务已经修改了同一目录、日志出现敏感信息、或临时容器已销毁，下载可能拿到不同的输入甚至意外包含凭据。另一种错误是文件已上传，但写 Catalog 前进程退出，下一次尝试又覆盖相同名字。

因此 Artifact 不只是文件。它是一次对**明确、不可变、经业务验收且可授权读取**的交付记录。内容寻址用来证明拿到的字节是否一致；不能单独证明所有权、任务成功、内容可信或保留期。

## 1. 四种对象的状态所有权

| 对象 | 权威 | 生命周期 |
|---|---|---|
| Workspace current head | Workspace 控制面 | 可由新编辑、合并或导入推进 |
| Execution stdout/report | 执行监督器、执行账本 | 绑定 manifest、suite 与执行身份 |
| Verified delivery | Run/交付账本 | 只在满足验收条件时建立不可变记录 |
| Artifact | 交付服务的 Catalog+对象存储 | 可下载、可过期/回收，与计算资源解耦 |

在前章的本地 smoke 中，`publish_head` → `submit_head` → `execute_one` → `import_execution_report` 对实际报告检查输入版本，并原子导入；从 1/4 到 4/4，最终报告版本 2。已有回归拒绝旧 head 的报告。这个证据说明**带版本的结果如何成为新 Workspace 内容**，还不是把真实 R1 文件上传至 S3。下一层交付实验以数据库中的 `verified_deliveries` 为独立权威起点（独立 fixture，需要重新 seed；完整集成见 12 篇）。

最小交付记录至少应含 `tenant, run_id, workspace_ref, execution_id, suite, bundle_digest, size_bytes`，并能回指真实所有者与版本。具体 reference 的 Catalog 仅保存 tenant/run/digest/size，运行与验收信息在 verified delivery 中，不要从 Catalog 单独重建任务证明。

任何执行器出产的内容仍是不可信输入。监督器只收集明确允许的输出路径、大小、类型和固定摘要，拒绝绝对路径、越界链接、完整宿主环境、模型密钥或把任意 log 作为 HTML 展示。打包必须基于不可变版本或冻结的输入，不能边遍历活目录边许诺精确版本。

## 2. 发布协议：对象存在不等于交付已经授权

固定 [artifact_broker.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/artifact_broker.py) 的 `owned_bundle` 从受信 tenant 连接查询 succeeded Run、owner 和 verified delivery，验证 bundle digest。客户端仅提供 run_id，而非任意 bucket key 或另一个租户的地址。

[artifact_objects.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/artifact_objects.py) 使用以下确定性地址：

```text
deliveries/<tenant>/<run_id>/<bundle_digest>.json
```

构建 key 前先验证租户、run id 与 digest 格式。完整 canonical JSON 的 SHA-256 与字节长度必须匹配。核心是条件创建，不是普通覆盖：

```python
client.put_object(Bucket=bucket, Key=key, Body=data,
                  ContentType="application/json", IfNoneMatch="*")
# 412: 已存在，仅回读核验；409: 有限重试；其他未知错误向上报告
# 无论新建或已存在，读回至 size+1，核对长度、摘要及数据
```

图中的基本 Broker 顺序是先对象回读，再 Catalog 写入，再授权票据。两存储无共同事务：

![交付发布与不确定窗口](/diagrams/v3-artifact-publication.svg)

图 5-6：对象写入已发生但响应丢失，不能无条件覆盖；相同身份条件重试、验证对象并补齐 Catalog，之后才能签发读取票据。[查看原图](/diagrams/v3-artifact-publication.svg)。

| 中断点 | 允许的恢复 |
|---|---|
| 验收前/提交前 | 没有 verified delivery，不得发布 |
| 对象写入后，回执未知 | 保留原地址，条件重试或读回完整字节；不以新 key 制造另一个交付 |
| 对象已核验，Catalog 尚无记录 | 按同一 owner/run/digest 补 Catalog；冲突身份拒绝 |
| Catalog 已存在，票据响应丢失 | 重新核对当前授权与对象，签发新的短期凭证 |
| 对象字节错误或缺失 | 不发票据或拒绝读取；不能覆盖损坏对象来掩盖异常 |

这样协议可以恢复，但条件写不意味着存储 WORM。若受信 Broker 的存储凭据能无条件 Put，则它本身有破坏能力；需要将凭据、角色、服务信任与云存储原生锁定策略分别设计。不能给 Sandbox 同一份存储写入凭据。

## 3. 实验：同地址二次请求只得到一份对象

在 Darwin/arm64 Python 3.12.15 中实际运行：

```bash
python3 -m unittest discover -s reference -p 'test_artifact_contract.py' -v
```

4 项通过。其中新增 `test_lost_put_ack_reuses_verified_object` 使用已有内存对象客户端作为协议替身：首次条件 Put 已将数据写入字典后抛 TimeoutError，观察到对象数 1；第二次同 key 触发 412、核验相同 17 字节 payload（`{"test":"passed"}` 的精确字节长度由 len(data) 断言），两次 Put 请求、1 个对象；任何一次都不得退化为无条件覆盖。已有测试将合成内容替换为 corrupt，随后 publish/read 都拒绝且不修改损坏字节；不同租户的相同 digest 得到不同 key。

这些断言是在真实 Python 调用路径上运行，但对象端是字典与 BytesIO 合成 fixture，不是 S3 网络、真实云原子性或跨租户 ACL 测试。Mac 本机无 Docker CLI，本轮并未运行 `test_artifact_storage.py` 中 PostgreSQL RLS 与 MinIO 对象策略；最终 PR CI 需区分标准库协议测试和真实集成。真实实验配置见 [安全与制品基础设施](../12-hands-on/secure-artifact-infrastructure.md)。

本章本地文件与交付接缝可复演：

```bash
python3 reference/smoke_sandbox_pool.py
python3 -m unittest discover -s reference -p 'test_sandbox_pool.py' -k test_head_conflict_and_import_transaction_rollback -v
```

上述测试演示的是 Workspace 版本与报告导入，下一步的内存对象协议单测重新创建一份合成 payload；不宣称 smoke 中的报告已上传到对象服务。这是最终统一读者实验路线中需要明示的接缝。

## 4. 有权限下载和有完整摘要是不同证明

给用户一个裸 SHA-256 或 S3 key 不等于授权。最简单的受信 Broker 代用户读对象，每次请求都认证当前用户，并把短期能力绑定 tenant/user/project/run_id/digest/audience。

[artifact_ticket.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/artifact_ticket.py) 用 HMAC-SHA256 保护 canonical claims，检查签名、scope、run、digest 和 `iat <= now < exp`。已有合成时钟测试在 t=100 签发 60 秒票据，t=160 拒绝；跨租户、用户、project 或不同 signing key 都拒绝。用户 Bearer 仍须认证，读时再检查 owner 与 Catalog，不把短期票据当成独立不可撤销的用户身份。

这不是单次票据，也不是云 STS 或预签名 URL；签名服务信任、密钥轮换、撤销、缓存与日志泄漏需要另外设计。真实云预签名链接能减轻下载代理负载，却通常在失效前可被转发，必须结合有效期、范围、审计与实际存储授权，不能承诺应用层撤销立即终止已发链接。

## 5. 保留与回收：不能根据对象列表猜测业务状态

如果用户凭票据读文件，GC 恰在此刻删除对象，就会产生可重复但不可用的下载。固定 [lifecycle_artifacts.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/lifecycle_artifacts.py) 的扩展将基本 Broker 推进为持久生命周期账本。先提交 publishing 意图，再调用对象存储，在核验成功后置 ready：

```text
publishing → ready → retiring → deleted
    ↑                  |        （不可复活 tombstone）
    └ 未知发布不可直接视作 GC 的无主对象
```

grant 在锁住同一账本行后检查 retain_until、签发票据，并推进 protected_until=max(已有保护, ticket expiry)。Collector 只领取 retiring 或 ready 且 retain_until、protected_until 均已过期的行，先持久置 retiring，之后才能执行对象删除。删除 ACK 丢失会保持 retiring，后续根据固定身份再完成；不是收到删除意图就已确认消失。read 等到行锁后重新检查票据时效，并核对 ready 状态。实现以 PostgreSQL 时钟及行锁协调合作式访问；单条长 IO 持锁会降低并发，生产需设计超时、续租/短事务与清理对账。

以示范数据推导：业务保留至 t=200，t=190 签发至 t=250 的票据，则已发票据保护延迟至 t=250；t=220 不应 GC。t>=250 且无其他保护才允许进入 retiring，新 grant 已不能复活它。对于需要多个 Artifact 版本、跨区域副本或法规留存的生产系统，还要设计代际、引用根、法律保留、回收证明与成本预算。

发布/GC 的真实 PostgreSQL 并发与对象 IO 回执测试需在专用 CI 栈运行；本章没有模拟这些集成测试成功。

## 6. 练习

1. 客户端提供某个已知 SHA 而非 run ID，请说明为什么 Broker 不能据此直接读取对象。指出必须查询哪一条权威身份记录。
2. 对象存在且字节正确，Catalog 未写入；如果下一次请求提供相同 run 但 digest 不同，为什么必须拒绝冲突而不能覆盖旧地址？
3. 票据签发后用户撤销权限。比较 Broker 每次重验 owner 和直接短期预签名 URL 的撤销语义与吞吐取舍。假设生产上限放宽至超过 reference 的 256 KiB，若每秒 50 个下载、单个 bundle 2 MiB，忽略协议开销，代理至少承担约 100 MiB/s 出站，这会怎样影响你的设计？

至此，Run 的完成有明确输入、真实执行结果和可独立取回的交付。进入 [Cloud Agent](../06-cloud-agent/) 前还需确保资源回收不影响交付保留，也不能让 Artifact 的访问权限等同任意执行环境访问权限。
