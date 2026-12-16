# 12.15 Real Sandbox Execution：版本绑定的真实代码测试

第 12.14 章实现了文件版本和原子本地工具，但 Python 语法通过并不代表函数行为正确。现在从一条真实测试闭环出发：先执行有缺陷的 calculator.py，确认测试失败，再写入修正版并重新执行。与远程模拟探测不同，本章确实启动 Python 子进程，并在独立容器中运行固定的四个测试用例。它是单机、限定算术源代码的执行实验，不是开放任意命令的通用云 Sandbox。

## 1. 控制面和执行面的边界

```text
                         PostgreSQL
API ← HTTP/SSE → Run / Checkpoint / Workspace Revisions
                         ↑        │
                         │        ▼
                    Worker A / Worker B
                         │  持久 dispatch intent
                         │  submit / lookup / cancel
                         ▼
                    SQLite Job Journal       (named volume)
                         │
          ┌──────────────┴───────────────────────────┐
          │ 独立 Executor 容器：无网络、无数据库密钥 │
          │  固定 suite + UTF-8 输入快照 → tmpfs     │
          │                          ↓              │
          │                   Python 子进程         │
          │                 exit code / log         │
          └──────────────────────────────────────────┘
```

Worker 无需将模型 API Key、Bearer token 或 PostgreSQL DSN 传给执行环境。Executor 不连接 Compose 网络，没有 Docker socket 或宿主目录 bind mount，只与可信 Worker 共享本机持久 Volume 上的 SQLite Journal。API 不挂载这个 Volume，只读 PostgreSQL 投影。SQLite 不使用 PostgreSQL 事务，也不应部署到未经验证的网络文件系统。单点 Executor 使用本机文件锁禁止多个 Runner 同时启动，当前并非多节点调度系统。

Compose 配置包括：非 root UID 10001、只读根文件系统、独立 tmpfs、cap_drop ALL、no-new-privileges、内存 128 MiB、CPU 0.5、PID 上限 32 和 network_mode none。初始化 Volume 的短命 root 容器只能在该命名卷上设置权限，没有网络或业务密钥。CI 检查运行时容器配置，不将其等同于对所有容器逃逸、共享内核攻击或资源耗尽的形式化安全证明。

## 2. 执行能力比命令字符串更容易约束

新增工具 workspace_test_calculator 只接受 expected_version，不接受任意 path、shell、命令、测试脚本或环境变量；固定 suite 为 calculator-add-v1，固定源码为 src/calculator.py。工具必须独立成批，避免同批写入与测试之间出现隐式依赖。

Runner 将输入的 UTF-8 字节物化为临时 calculator.py，使用可信的固定测试程序。子进程采用 Python -I -B -u、清理后的环境、隔离临时工作目录，不把父进程凭据传入。为进一步限制输入，可信程序先解析 AST，要求一个无装饰器、默认参数或注解的 def add(a,b)，函数体只能含单个 return，表达式只允许 a、b、范围有限的整数和有界加减运算。拒绝导入、调用、属性、循环、乘方、额外函数或语句。它编译已经解析并验证的 AST，传入空 builtins，并实际调用四次函数。拒绝不合规代码与测试失败是不同结果。

这个设计有意只执行极小的子集：仅靠 AST 黑名单、固定 shell 命令、Python -I 或清空 builtins 都不足以构建通用不可信 Python 执行环境。真实项目需要专门设计隔离、依赖供应链、网络出口、文件系统权限及资源控制。不要删除这些限制后宣称已有安全沙箱。

## 3. 文件版本就是测试输入

上一章 workspace_revisions 保存每个不可变版本。测试工具进入 dispatching 前，先在持有 Run 行锁的 PostgreSQL 事务里检查 expected_version，若有冲突返回确定的 version_conflict（不提交 Job）。否则写入 execution_inputs：

| 字段 | 意义 |
|---|---|
| operation_id | Run ID、模型请求序号、调用位置形成的稳定标识 |
| path / version / sha256 | 本次执行固定的文件版本与内容摘要 |
| suite | 可信测试集标识 |
| content | 此次执行的确切字节内容，受 Workspace 文本上限约束 |
| digest | 完整规范化快照的摘要，用于跨存储操作绑定 |

模型给出的工具参数摘要仍保存在 harness_operations；快照单独计算摘要。Worker 向 SQLite Journal 提交同一 Operation ID、digest 和快照。Journal 对同 ID 的重复提交返回原 execution_id，若参数或内容不一致则拒绝。Worker 查询时核对服务回执中的 Operation ID、digest、execution_id 及测试结果版本/内容摘要，不用当前文件的内容猜测历史测试结论。

测试结果包含 status、ok、exit_code、version、sha256 与有界 log。完成时不论测试通过还是失败，Operation 都是 completed，因为已获得确定的执行结果。模型应读取 ok 和 status，而不是把 completed 当作业务成功。执行结果与具体版本绑定；其他版本即使拥有相同文件名，也不能继承旧测试的通过结论。

## 4. 真实失败到通过

固定教学源文件 version 1：

```python
def add(a, b):
    return a - b
```

可信测试集使用四组正数、负数和零输入。脚本化模型首先读取源码、执行 version 1 测试，观察 exit code 1，再使用 CAS 写入 version 2：

```python
def add(a, b):
    return a + b
```

随后重新执行同一 suite。若收到 version 2 与写入摘要一致的 passed/exit code 0，模型才报告修复成功。初始版本必须真实得到失败结果；模型不能凭静态猜测跳过测试。实际进程日志（完整结果由 Smoke 输出）可区分失败项与最终 4/4 passed。这个闭环默认使用确定性的脚本化模型，不联系外部 LLM，也不试图修复任意用户代码。

## 5. 跨存储窗口和取消

本地文件写入仍保持上一章的同事务提交，但外部执行再次出现不确定窗口：

| 故障窗口 | 处理 |
|---|---|
| intent 已提交，Job 未接受，Worker 退出 | 查询原 ID；无可靠回执即停放，不自动重新提交 |
| Job 已接受，Worker 未记录回执 | 新 Worker 查询原 ID，继续原 execution_id |
| Job pending | Runner 可以领取，客户端可以先取消 |
| Job running，Executor 退出 | 新 Runner 在持有单例锁时将残留 running 标记 unknown，绝不自动重放 |
| Job 已完成，Worker 退出 | SQLite 保留真实结果，接管者核对并推进 checkpoint |
| 收到取消但执行先完成 | 保留真实结果；不伪造已撤销效果 |

SQLite 的 cancel 对未提交 Operation 也可创建同摘要的取消 tombstone，防止迟到提交复活。运行中取消由 Runner 在轮询中发现并杀死子进程；超时同样结束子进程。固定测试输出写入临时日志，Runner 按增量保存最多 2048 字符到 Journal，Worker 轮询时可将观察投影至 Run；最终完整有界输出随最终结果提交。这不是任意长输出的 WebSocket 实时日志协议，也没有独立日志游标。临时工作目录在进程结束后清理，不将 Sandbox 内文件变更自动写回 Workspace：模型的可交付修改仍通过 CAS 工具。

外部结果未知时依然需要人工核对。为避免把未知外部效果伪装成确认取消，本阶段禁止对含 unknown/dispatching/running 的外部测试任务使用上一章的人工终止命令。当前仅支持对没有未确认外部操作的停放任务进行原有审计终止；没有安全恢复、重新授权重放或真实跨集群迁移流程。

## 6. 复现实验

在仓库根目录：

```bash
export AGENT_PG_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
export AGENT_DEMO_TOKEN=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
docker compose -p agent-execution -f reference/compose.execution.yaml up --build -d --scale worker=2
docker compose -p agent-execution -f reference/compose.execution.yaml exec -T api \
  python /app/reference/smoke_execution.py
docker compose -p agent-execution -f reference/compose.execution.yaml exec -T api \
  python -m unittest discover -s /app/reference -p 'test_execution*.py' -v
```

服务默认绑定宿主 127.0.0.1:8769，独立 schema 为 agent_execution。Smoke 通过 HTTP 提交 Run、等待成功、核对两个真实执行 ID、version 1 的 failed/exit 1、version 2 的 passed/exit 0、最终文件 SHA-256、五个模型请求、幂等提交及 SSE 连续序号。输出包括实际测试日志。标准库测试也可在未安装 PostgreSQL 时独立运行：

```bash
PYTHONPATH=reference python -m unittest discover -s reference -p 'test_execution_runner.py' -v
```

PostgreSQL 测试额外使用独立临时 SQLite Journal，注入 Worker 丢失、未确认提交、过期租约、取消、版本冲突、回执错配和 Runner 状态恢复。注入恢复测试不能替代真实宿主机故障演练。原始结果见仓库 PostgreSQL reference integration 工作流。

删除本次实验的容器和数据卷（会丢弃实验数据）：

```bash
docker compose -p agent-execution -f reference/compose.execution.yaml down -v
```

## 7. 下一步：通用执行器与远端环境

本章只验证了教学任务上的真实测试失败、修改、再测试，以及执行结果与版本的持久关联。下一步应把小型文本版本扩展为 Workspace manifest，支持可信镜像和真实 Sandbox SDK 的文件树物化、独立运行身份、受控测试任务、变更回收、日志续接与生命周期管理。之后再引入真实 LLM、多 Profile 路由、授权政策以及跨节点故障实验。单机 SQLite 账本和固定函数不等于 E2B、gVisor 或微虚拟机级的生产隔离。

[上一章：Durable Workspace](./durable-workspace.md) · [工程实践目录](./)
