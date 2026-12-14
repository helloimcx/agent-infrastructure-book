# 12.10 E2B Provider：从操作意图到 Sandbox 内的持久记录

前一轮的 FixtureProvider 模拟了按 Operation ID 查询和取消的语义，但原生 E2B SDK 的命令句柄并不自动提供这个契约。本章尝试把最小的执行账本放入一个已分配的 Sandbox 内，用固定的纯探测操作验证接入边界。

## 1. 为什么不是直接重试 commands.run

[E2B 的恢复指南](https://e2b.dev/resources/which-sandbox-can-pause-and-resume-a-coding-agent)说明已知 PID 可用于重连仍在运行的命令，结果也可以写入文件供后续连接读取。若首次启动响应丢失，Runtime 可能根本没有 PID；若进程已经结束，仅重连命令不一定能获得其结果。因此需要明确的应用级操作标识和结果保存机制。

本实验的 E2BOperationProvider 使用 Sandbox.connect(sandbox_id) 与 commands.run 调用一个固定 Python 程序。它不创建 Sandbox、不转发模型密钥、不解释用户输入为命令。操作员提前创建专用可信环境，确保 Python 3 与 SQLite 可用，且没有不可信用户代码能够编辑同一操作日志。

## 2. Sandbox-local Journal

Provider identity 由契约版本、Sandbox ID 和操作员生成的 namespace 构成。初始化在 Sandbox 用户 home 下建立 `.agent-book-probe/<namespace>.db`。初始化采用排他创建；后续操作只允许打开既有数据库。缺失或身份不符时立即拒绝，不得在恢复时静默重建。

固定 supervisor 支持 init、check、start、lookup、cancel 五种动作。它接收经格式约束的 Operation ID 和固定动作摘要；用户 goal 不进入命令。start 在 SQLite 写事务内执行无外部副作用的 platform.system() 探测并保存结果，重复 start 返回同一 execution_id。cancel 在未启动时保存 tombstone，迟到的 start 只能得到 canceled；若已完成则返回完成结果。

这个事务内纯探测非常特殊。它不是通用进程 supervisor：编译、网络请求、任意 shell 与数据库写操作不能被简单放进 SQLite 事务并获得恰好一次语义。长命令需要更复杂的持久 admission、进程身份、独立日志与退出记录、取消确认及孤儿回收。即使 Sandbox 内的 SQLite 有事务，也不意味着跨节点、快照回滚或存储丢失后保持历史不变。

## 3. 典型恢复窗口

| 故障 | 处理 |
|---|---|
| start 结果丢失，但日志已提交 | lookup 原 Operation ID 返回已有结果 |
| lookup 返回不存在 | Run 进入 needs_reconciliation，不再次 start |
| 已经完成后取消 | 保留完成结果 |
| 取消先于迟到 start | 同一日志中的 tombstone 拒绝启动 |
| Sandbox 或日志丢失 | 查询失败，停放任务；不自动创建环境 |
| 切换 Sandbox ID 或 namespace | 与 Run 绑定的 Provider identity 不符，停放任务 |

API、Runtime 与 Sandbox 日志仍是分离的状态系统。任何无法确认的结果必须明确标记。操作员不应手动删除日志、恢复旧快照或重用 namespace 来继续同一批 Run。本实验没有人工对账和重新迁移接口。

## 4. 可选真实服务操作

在独立虚拟环境安装官方 E2B Python SDK，并记录实际版本。使用已有的、专门为此实验分配的 Sandbox；本项目不会替你创建或销毁它。操作员负责生命周期、费用、网络限制和清理。Sandbox.connect 可能影响环境激活及费用。需验证目标 SDK 版本实际支持此接口；本仓库尚未使用真实凭据完成该验证。

```bash
python -m pip install e2b
python -m pip show e2b
# 安全注入 E2B_API_KEY，并设置已分配 Sandbox 的 ID
export SANDBOX_ID='your-sandbox-id'
export PROBE_NAMESPACE="$(python -c 'import uuid; print(uuid.uuid4().hex)')"
python examples/e2b_operation_provider.py \
  --sandbox-id "$SANDBOX_ID" --namespace "$PROBE_NAMESPACE" --init-live
```

保存实际生成的 namespace。若初始化响应丢失，不应重新初始化同一 namespace 或为旧 Run 更换 namespace；应先通过原环境检查日志。初始化仅需一次。

API 终端：

```bash
export AGENT_DEMO_TOKEN='local-demo-token'
python examples/remote_agent.py --role api --provider e2b --db e2b-run-demo.db
```

Worker 终端（使用同一 Sandbox ID 与 namespace，并安全注入 E2B_API_KEY）：

```bash
python examples/remote_agent.py --role worker --provider e2b \
  --db e2b-run-demo.db --sandbox-id "$SANDBOX_ID" \
  --namespace "$PROBE_NAMESPACE" --confirm-live
```

使用[原 Run API](../../labs/agent-server.md)提交任务。预期结果以 sandbox-ok: 开头，包含操作系统名称；任意 goal 都只触发该固定探测，不作为 shell 执行。API 及 Worker 使用新数据库；不同 Provider 模式不能混用。部署完成后由操作员检查供应商资源并清理环境。

## 5. 自动化验证与未覆盖范围

```bash
python -m unittest discover -s examples -p 'test_e2b_operation_provider.py' -v
```

六项测试通过注入 SDK 替身，在本机临时目录中以独立 Python 子进程执行仓库内固定 supervisor 程序，验证日志持久性、重复结果、取消 tombstone、丢失日志不重建、输入限制、Run 响应丢失恢复及停放。测试不运行真实 E2B，也没有真实 VM、安全隔离、计费、远程日志流、PID 接管、Linux 5.15 或跨节点恢复实测。该实现仅是固定探测协议，不应作为任意命令平台。

延伸：[远端执行账本](./remote-operations.md) · [远程执行与 PTY](../05-execution-environment/remote-execution.md)。
