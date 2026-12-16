# 12.14 Durable Workspace：版本化文件、工具注册表与人工终止

第 12.13 章让 Agent 的多轮历史和工具批次可以恢复，但执行环境仍是固定探测替身。对于 Coding Agent，真正的交付物往往不是最终 Assistant 文本，而是经过修改和验证的文件。若 Worker A 修改的是自己容器里的文件，Worker B 接管 Run 后即使能恢复消息，也未必能获取相同版本的代码。

本章实现一个小型但真实持久化的 **Run-scoped text Workspace**：模型可以从 PostgreSQL 读取不可变文件版本、使用比较并交换（CAS）写入下一版、读取历史版本并检查 Python 语法。区别于上一章的模拟远端执行，本章的文件和更新记录是真实存入数据库的；它不是 POSIX 文件系统，也不执行 Python 程序。

## 1. 先决定什么是工作现场

```text
Run / epoch
    │
    ├─ Checkpoint：模型决策、工具结果
    ├─ Usage Ledger：已调用模型与用量
    └─ Operation Ledger ── Workspace Intent
                              │
                              ├─ read(path, version)
                              ├─ write(path, expected_version, content)
                              └─ check_python(path, expected_version)
                                      │
                                      ▼
                              Workspace Revisions
                              (run_id, path, version)
                                      │
                              GET /runs/{id}：当前文件与结果
```

| 数据 | 权威记录 | 作用 |
|---|---|---|
| Run 及租约 | runs | 哪位 Worker 有权写入 |
| 模型消息及操作意图 | checkpoints、harness_operations、workspace_intents | 确定要做什么、操作标识和参数摘要 |
| 文件版本 | workspace_revisions | 一条记录保存一个不可变文本版本、SHA-256、创建该版本的 Operation ID |
| 人工处理 | workspace_reconciliations | 停放任务的显式终止理由与 epoch |
| 模型费用 | usage_ledger | 已知与未确认请求，独立于文件版本 |

Workspace 与 Run 一一对应，用 Run ID 作为逻辑作用域，路径仅是数据库主键的一部分，不传递给宿主文件 API。新 Run 与初始教学文件 `src/calculator.py` 的 version 1 在同一事务中创建；重复提交相同幂等键不会再次初始化。两个 Run 即使使用相同路径，版本历史也相互独立。它还不是跨 Run 的 Session Workspace，更不是数据库级多租户访问控制。

这里使用按版本查询最新值代替独立 head 指针，因为实验文件很小、历史有界。生产可以将大内容迁移到内容寻址对象存储，再以版本清单指向 Blob；跨存储提交需要处理写入对象后、提交清单前的孤儿对象，以及 Session 并发和回收策略。不能直接把本章单数据库事务的结论套到 S3 或 Sandbox 卷。

## 2. Tool Registry：不要相信模型提供的名称与参数

| 工具 | 输入 | 结果 |
|---|---|---|
| workspace_read | path，可选 version | 文本、版本和 SHA-256；无文件返回 not_found |
| workspace_write | path、expected_version、content | 创建/更新版本，或返回 version_conflict |
| workspace_check_python | path、expected_version | 指定当前版本的语法检查结果与 SHA-256 |

工具注册表将模型可见的 JSON Schema、实际参数校验器与执行函数绑定在同一 ToolSpec。运行时仍执行严格校验，不能只信任模型遵循 Schema。未知工具、额外参数、重复 JSON 键、非整数版本号和非法路径都不接受。路径仅允许有限 ASCII 相对路径段，拒绝绝对路径、空段、遍历和反斜杠；文本 UTF-8 上限 2048 字节，每 Run 最多 16 个文件，版本上限 129。批次最多四个调用，模型请求默认六次。

代码入口是 `reference/workspace_tools.py`。它只向模型暴露明确注册的三个工具，不包含 shell、网络访问、宿主文件、任意 Python 执行或动态工具安装。这里的语法工具使用标准库 `ast.parse`，只检查源码语法，**不执行函数、不运行单元测试、不证明业务语义正确**。

Tool Call ID 用于模型历史相关性，Operation ID 用于持久操作身份。参数规范化后，将工具名称及完整参数计算摘要，作为 Operation 绑定；相同路径的不同 expected_version 或 content 产生不同摘要。只有数据库中持久意图与摘要、Provider identity 一致，才进入执行函数。

## 3. Compare-and-swap：避免静默覆盖

假设模型看到 calculator.py 的 version 1：

```python
def add(a, b):
    return a - b
```

准备修复时，模型发送 expected_version=1，写入修正版源码。Workspace 当前版本仍为 1 才能生成 version 2，返回内容摘要；第二个使用旧 version 1 的写入则得到结构化 version_conflict。新文件以 expected_version=0 创建。

同一个 Run 的本地工具按批次位置串行执行，不声称支持并行的文件写入。即使两个同批次工具都企图用 version 1 写入，后一个也会看到前一个的已提交 version 2，而不是覆盖。工具“completed”仅表示该工具调用得到了确定结果，CAS 冲突、语法错误等业务失败仍应通过结果里的 ok=false 告知模型，由模型决定下一轮，而不是自动伪造成功。

## 4. 将效果与确认放进同一事务

上一章远端 Provider 的调用跨越数据库边界，存在无法确认的外部副作用窗口。本章特意把文本文件效果限制在同一个 PostgreSQL 事务中：

1. 领取 Run、检查 epoch 与 lease expiry，锁定 Run 行。
2. 加载已提交的 planned Operation 与参数意图，验证绑定。
3. 通过注册表执行一个本地工具；写入时比较版本并追加不可变修订。
4. 同事务记录确定的工具结果、completed Operation、Run event，并在批次全部完成时推进 checkpoint。
5. 提交后释放 Worker；新 Worker 从数据库继续，不依赖新的容器里是否存在旧文件。

如果 Worker 在第 3 步之后、第 5 步之前崩溃，事务回滚，文件版本、Operation 完成标记以及事件都不会留下半提交结果。若事务实际已提交但 Worker 没收到确认，后继 Worker 查询已提交状态便可从下一步继续。过期 Worker 无法获取新的写入权限，锁住 Run 行时的提交顺序也确保接管者不能在旧事务中途推进。

数据库测试注入写入后异常、事件约束失败和过期 Lease，分别验证这些不变量。注入不代表真实多节点断网或数据库主从切换实验；对外部文件系统、对象存储和真实命令的副作用，仍需要独立账本和恢复策略。

## 5. 人工核对：先提供有限可审计的终止入口

外部模型请求无法纳入数据库事务；模型已经计费但消息未被应用、模型返回不合规工具等情况仍会进入 needs_reconciliation。本实验不自动重发。操作员可以根据 API 观察到的 Run ID 和 epoch，显式终止一个停放的 Workspace Run。

```bash
docker compose -p agent-workspace -f reference/compose.workspace.yaml exec -T api \
  python /app/reference/unified_service.py --workspace --role reconcile \
  --run-id RUN_ID --expected-epoch EPOCH --reason "reviewed uncertain model result"
```

RUN_ID 和 EPOCH 必须替换为实际停放记录。该命令直接使用实验数据库权限，不暴露为普通 HTTP 客户端接口；仅允许当前状态是 needs_reconciliation 且 epoch 匹配的 Run，记录原因并终止，未派发操作标记 canceled，已提交文件和用量保持不变。同一 epoch 和理由的重复请求幂等，其他重复或过期操作拒绝。若发现不应存在的活跃外部操作，则拒绝终止。未知用量仍可能有迟到结算；不会凭“已取消”推断退款或回滚。现在没有“恢复后继续运行”的人工决策入口，也不具备生产级操作员身份认证与审计链。

## 6. Compose 复现实验

默认运行一个固定、可重复的教学修复，而非依据任意用户意图自动编码。脚本化模型执行四轮：读取初始文件、用版本 1 写入修复、检查 version 2 的 Python 语法并再次读取、根据实际结果生成摘要。四个 Operation 独立持久记录；脚本模型的用量是合成零值。可选 Chat Completions HTTP 适配会暴露三个工具；CI 使用本机 HTTP fixture，不联系外部模型。

在仓库根目录运行：

```bash
export AGENT_PG_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
export AGENT_DEMO_TOKEN=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
docker compose -p agent-workspace -f reference/compose.workspace.yaml up --build -d --scale worker=2
docker compose -p agent-workspace -f reference/compose.workspace.yaml exec -T api \
  python /app/reference/smoke_workspace.py
docker compose -p agent-workspace -f reference/compose.workspace.yaml exec -T api \
  python -m unittest discover -s /app/reference -p 'test_workspace*.py' -v
```

独立 schema 为 agent_workspace，宿主 API 默认绑定 127.0.0.1:8768。需要使用同一随机 Bearer token。GET /runs/{id} 返回 workspace.files 的当前版本、内容及 SHA-256，以及独立 Operations 和事件序号。教学 API 会展示小型文本文件，生产应增加授权、内容分类、结果引用、访问审计和留存策略。旧实验仍可独立运行，不能原地混用 Profile 或 schema。

Smoke 验证四次模型请求、四个已完成 Operation、版本 2 的实际内容、幂等提交和连续 SSE；另外的标准库与 PostgreSQL 测试验证严格工具参数、历史版本、CAS 冲突、跨 Worker 接管、事务回滚、Run 隔离、人工终止和 HTTP 模型工具协议。原始测试记录由 PostgreSQL reference integration workflow 提供。

实验完成后可删除本次 Compose 项目的数据卷（会丢弃全部实验数据）：

```bash
docker compose -p agent-workspace -f reference/compose.workspace.yaml down -v
```

## 7. 通往真正 Coding Agent

本章证明小范围文件编辑、版本身份与本地工具效果可以纳入同一事务边界；它不等价于任意代码编辑器或真正 Sandbox。下一阶段应在固定版本的 Workspace 上物化受控文件树，使用独立执行身份与受限命令集合启动真实测试；记录输入版本和输出快照，再将可验证的测试结果与改动报告关联。跨系统不确定窗口则重新出现，需要可靠的 operation lookup、取消和人工核对，而不是简单地继续使用本章事务内写入。

[上一章：Durable Agent Harness](./durable-harness.md) · [工程实践目录](./)
