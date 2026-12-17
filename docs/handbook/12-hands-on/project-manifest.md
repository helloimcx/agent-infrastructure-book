# 12.16 Workspace Manifest 与多文件执行、产物回收

前一章的真实测试只绑定单个文件。现实中的 Coding Agent 修改一个项目时，需要证明测试所依赖的其他文件同样来自确定的版本，并且可以将执行环境生成的产物交还给持久 Workspace。本章实现有界多文件 Manifest、统一 Provider 提交/查询/取消接口、实际双模块组合测试与可审计的报告回收。默认仍是独立无网络容器与固定测试，不是通用 shell。

## 1. Workspace Manifest：从文件 version 到项目版本

一份清单由按路径排序的条目构成，每个条目包含 path、version、sha256。manifest_id 是规范化清单的 SHA-256；提交给 Provider 的完整 payload 另外包含实际文件内容和 suite 标识，并计算独立的 payload digest，用于 Operation 绑定。

```text
Run Workspace (PostgreSQL)
 ├─ src/adjustment.py v1    sha256 A
 ├─ src/calculator.py v2    sha256 B
 └─ reports/test-results.json v1    sha256 C
                  │
                  ▼
         immutable manifest + payload digest
                  │
            Operation Ledger
                  │
         Provider submit/lookup/cancel
                  │
         fresh directory / exact UTF-8 bytes
                  │
           trusted composed test suite
                  │
         report bytes + digest + receipt
                  │
       manifest CAS + atomic import / event
```

在一个 Run 内不可变文件历史已经由 PostgreSQL 保存，清单提供的是整个当前文件树的版本身份。两个不同版本即使内容一样，由于 version 不同也得到不同清单；它不是单纯的内容去重键。当前实现仅在 Operation 的 execution_inputs 中持久保存被执行的清单与内容，普通 workspace_manifest 读取的是当前投影；不声称拥有跨 Run 的持久 Git commit 图。

`reference/project_manifest.py` 校验完整条目：最多 16 个 UTF-8 文件，单文件不超过 2048 字节，版本与内容摘要必须匹配；路径为有限 ASCII 相对路径，拒绝遍历、绝对路径、重复路径及文件/目录冲突。物化仅在新建的空目录进行，逐文件验证并按原字节写入，不跟随模型提供的 symlink，也不解包外部归档。旧 Manifest 用于 workspace_test_project 时必须与当前投影一致，否则返回 manifest_conflict，不发起新的执行。

## 2. 从单测试到真实多文件组合

新 Run 有两个源文件：src/calculator.py 初始 add 返回减法，src/adjustment.py 的 add 正确相加。可信测试将两个独立解析并执行的函数组合，检查 adjustment.add(calculator.add(a,b), c) 的四组输入。测试不允许模型提供测试脚本或命令，源文件仍受上一章限定的算术 AST 子集约束。其他 Workspace 文本文件可物化，但不会被任意 import、执行或加载为依赖。

默认脚本模型执行六次请求：读取清单和两个文件、测试初始清单、根据失败修改 calculator、重新读取清单、测试新清单、总结实际结果。修复前实际为 1/4 通过，修复后 4/4 通过；Smoke 断言真实 exit code、结果日志和产物版本，而非模型生成的摘要。

## 3. Provider：控制面不要依赖具体 Sandbox SDK

| 契约 | 作用 |
|---|---|
| submit(operation_id, digest, payload) | 幂等接受已提交快照，返回 execution_id |
| lookup(operation_id) | 查询同一接受记录和结果 |
| cancel(operation_id, digest, payload) | 确认取消或返回已经发生的真实效果 |
| identity | 绑定 Provider 与独立账本身份 |

本地实现 ProjectJournal 使用独立 SQLite 文件，复用上一章的接受、取消 tombstone 和未知结果保护。Runner 仍是单实例，使用 flock 和持久命名卷，与 Agent 控制面之间没有共享 PostgreSQL 事务。Runner 失联后已领取任务被标记 unknown，不能仅因为新 Runner 可用就自动重放。

可选 E2BProjectProvider 使用此前固定 E2B 探测实验相同的 Sandbox.connect 与 commands.run 调用方式，发送固定的 project_rpc.py 命令以及 base64 编码的结构化请求。它将 Sandbox ID 和 Journal ID 共同固定为 Provider identity，校验响应身份，不执行模型提供的 shell 字符串，不隐式初始化丢失的账本。CI 中 SDK 形态替身实际调用同一个 RPC handler 验证接受、查询、取消、身份错配和输入绑定；没有真实 E2B 网络调用，SDK 版本/命令长度、网络与文件系统生命周期等仍待 live 验证。

部署远端时，操作员须预先建立可信 Sandbox，配置网络和资源策略，将 `Dockerfile.project` 中列出的同一批 Python 源文件安装到 /opt/agent-book（固定 RPC 路径），在可持久写入的 /var/lib/agent-book-project 中启动并监督 project_runner.py --directory /var/lib/agent-book-project。记录该目录 project.sqlite3 中 identity 表的实际 value。不能将控制面凭据传进 Sandbox，也不能把此目录暴露给任意代码。使用同一固定版本代码、独立运行身份和专用项目环境；本章没有 E2B 自动建机、暂停、续租、回收或安全策略配置能力。

在拥有真实 E2B 账号、已配置的 SDK 和环境后，操作员可在控制面安装与其环境验证兼容的 E2B SDK，再设置 AGENT_PROJECT_PROVIDER=e2b、AGENT_E2B_SANDBOX_ID、AGENT_E2B_JOURNAL_ID 与 SDK 所需凭据，并给 init/worker 显式添加 --confirm-live。此入口不是默认 Compose 路线，不会自动创建付费 Sandbox。若远端账本丢失或身份不符，拒绝继续。参考接口依据本仓库 examples/e2b_operation_provider.py 的既有 SDK 调用形态，不宣称对未来 SDK 版本兼容。

## 4. 文件回收是一种新的持久副作用

Runner 的可信 supervisor 在独立 outputs 目录创建 reports/test-results.json，再读取其真实字节。只允许这个固定报告，不扫描或自动同步任意子进程目录，不允许模型直接写报告路径或与它冲突的路径。报告内容是实际测试状态、日志、退出码、suite 和输入 manifest_id。Worker 在收到完成回执时：

1. 校验 Operation ID、payload digest、execution_id、manifest_id 与 suite。
2. 校验结果状态/退出码、报告路径、报告内容及摘要；不接受任意报告。
3. 在 Run 行锁和有效 epoch 下重新读取当前 Manifest。如果它已变化，不覆盖新 Workspace；保留确定的历史测试结果，报告 import conflict。
4. 若 Run 正在取消，不产生新的文件修订；仍保留已完成的外部结果。
5. 如果条件一致，对报告路径按原版本 CAS 写入下一修订，并在同一 PostgreSQL 事务写入 Operation 结果、事件和 checkpoint。事务失败后由接管 Worker 查询原回执，不重新执行测试也不留下半提交报告。

第一次失败测试同样导入真实报告 version 1；修复后第二次测试导入 version 2。导入本身改变当前清单，因此测试记录中的输入 manifest_id 不等于导入报告后的当前 manifest_id。这不是版本错误：两者分别标识测试输入与交付状态。当前回收策略只针对确定性报告，未实现任意多文件修改的 three-way merge、删除、二进制文件、内容寻址外部 Blob 或跨 Run Session 冲突策略。

## 5. 真实模型的可选入口

ProjectChatModel 继承上一章的 Chat Completions HTTP 适配器，将 manifest、read/write、固定 syntax 和 project test 工具暴露给模型，使用同一请求级 Usage Ledger 与已应用标记。配置 AGENT_MODEL_MODE=chat、AGENT_MODEL_BASE_URL、AGENT_MODEL_NAME、AGENT_MODEL_CREDENTIAL_REF，以及仅在 Worker 中设置的 AGENT_MODEL_API_KEY；运行 init 和 Worker 时需要 --confirm-live。工具仍严格校验，执行工具必须单独成批。凭据不写入 Profile、Workspace 或执行快照。

本次 CI 使用本机 HTTP fixture 验证真实 HTTP 请求的工具定义、Manifest 结果回传和用量，不联系付费 LLM，不能将脚本化修复或 HTTP fixture 宣称为真实模型自主编码成功。E2B 与外部 LLM 入口还需在明确授权的真实服务环境中分别验收。

## 6. 可复现实验

在仓库根目录使用独立实验凭据运行：

```bash
export AGENT_PG_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
export AGENT_DEMO_TOKEN=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
docker compose -p agent-project -f reference/compose.project.yaml up --build -d --scale worker=2
docker compose -p agent-project -f reference/compose.project.yaml exec -T api \
  python /app/reference/smoke_project.py
docker compose -p agent-project -f reference/compose.project.yaml exec -T api \
  python -m unittest discover -s /app/reference -p 'test_project*.py' -v
```

独立 schema agent_project，宿主 API 默认仅绑定 127.0.0.1:8770。真实端到端 Smoke 查询两个执行回执、三份当前文件、报告 version 2、输入清单 ID、连续 SSE 与幂等提交。Executor 配置检查网络 none、非 root、read-only root、cap_drop ALL、PID/内存限制、无数据库/模型凭据及宿主 bind mount。它仍共享容器宿主内核，安全限制不能视为通用隔离认证。

额外单元与 PostgreSQL 测试覆盖清单完整性、路径、真实物化、真实组合测试、SDK 替身 RPC、报告篡改、Worker 接管、事务回滚、旧清单冲突、取消与过期租约。原始日志见 PostgreSQL reference integration 工作流。只用 Python 标准库也可运行：

```bash
PYTHONPATH=reference python -m unittest discover -s reference -p 'test_project_runner.py' -v
```

清理本次独立实验（删除数据卷会丢失实验数据）：

```bash
docker compose -p agent-project -f reference/compose.project.yaml down -v
```

## 7. 下一步：从固定 Suite 到受控通用项目

本阶段将执行身份提升到项目清单，也验证了跨执行边界产物回收的原子性。下一阶段需要支持真实 Sandbox 生命周期、内容寻址 Blob 与元数据事务、不同可信镜像/受控测试命令、任意项目文件差分和人工核对后的安全恢复，再以真实远端 LLM 执行完整任务。不可直接移除算术限制、共享账本和容器安全边界，把教学执行器开放为任意代码服务。

[上一章：Real Sandbox Execution](./real-execution.md) · [工程实践目录](./)
