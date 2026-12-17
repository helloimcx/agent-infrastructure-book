# 12.23 从 LLM 工具调用到可验证项目交付

上一节验证了固定脚本驱动的 Cloud Coding Agent。这里把脚本换成受限的 Chat Completions HTTP 适配器，并让提交者显式提供项目，而不是由服务自动种入计算器代码。**模型回复成功与系统验证成功不是同一事件。**

## 1. 两条相互独立的链路

```mermaid
flowchart TD
    U[用户提交目标和项目] --> A[Run API: 检查授权和幂等键]
    A --> P[(PostgreSQL: Run / Workspace / Checkpoint)]
    P --> W[Runtime Worker: 领取 / 预留用量]
    W --> M[Chat Completions endpoint]
    M --> W
    W --> T{工具调用}
    T -->|读写 / manifest| P
    T -->|独立命令| S[Scheduler / Command CAS]
    S --> C[远程 Provider / Docker 容器]
    C --> R[归一化退出状态和日志]
    R --> P
    W -->|最终回复| G[交付证据门禁]
    P --> G
    G -->|当前版本通过| B[Verified bundle]
    G -->|证据缺失或过期| F[Failed / no verified delivery]
```

- **控制链路**仍然由 PostgreSQL 的租约、epoch、Operation 与 Checkpoint 控制。HTTP 模型调用在 Worker 中发生，模型不能直接操作 Provider。
- **数据链路**以显式导入的文件为起点，工具通过版本 CAS 写入源码，命令以 manifest 摘要固定输入。
- **验证链路**只接受最新命令的独立归一化回执。模型的自然语言总结不能覆盖系统状态；成功事务同时写入交付清单、事件和 Run 终态。

## 2. 项目导入与工具边界

`POST /runs` 使用自身 API Bearer token 和 `Idempotency-Key`。请求示例：

```json
{
  "goal": "修复 multiply 函数并通过测试",
  "project": {
    "files": [
      {"path": "src/multiplier.py", "content": "def multiply(a,b):\n    return a+b\n"},
      {"path": "tests/test_multiplier.py", "content": "import unittest\nfrom src.multiplier import multiply\nclass T(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual(multiply(2,3),6)\n"}
    ]
  },
  "require_approval": false
}
```

提交的数据以路径排序后生成摘要。相同幂等键、目标、审批参数和项目内容返回同一 Run，项目内容变更返回 409。路径仅为逻辑相对路径；不允许目录穿越、重名、文件与目录冲突、覆盖系统报告。文件最多 15 个，每个最多 2048 UTF-8 字节，为系统报告保留第 16 个槽位。必须有 `tests/test_*.py`。导入、初始 revision 和 Run 创建同事务提交。

| 工具 | 执行位置 | 约束 |
| --- | --- | --- |
| workspace_manifest | Worker/PG | 获取当前文件版本和 manifest ID |
| workspace_read | Worker/PG | 当前或历史版本 |
| workspace_write | Worker/PG | 只写非 tests/ 的 Python 文件，expected_version CAS |
| workspace_check_python | Worker | 只解析 AST，不执行 |
| workspace_run_command | Provider/Docker | 单独调用，精确 manifest，python-check 或 python-unittest |

测试目录和非 Python 文件只读，系统报告仅能由受信的回执导入路径写入。输入文件及工具输出仍是不可信数据；提示词不是安全边界。

## 3. Profile 和模型用量

新的 `llm-command-cluster-v1` 使用独立 schema `agent_llm_command_cluster`。Profile 持久化模型 base URL、model、凭据引用（非密钥）、请求次数、已报告 token 阈值、单次 max_tokens、请求 JSON 字节上限和受信镜像 ID。HTTPS 或 loopback HTTP；不跟随重定向、不使用环境代理、不自动重复模型调用。

每次请求先预留 Usage Ledger；响应即使格式不符合工具协议也先结算能够确认的用量。缺失/不确定用量停放为 `needs_reconciliation`，不盲目重试。默认最多 12 次请求、累计已报告 token 阈值 20000、单次 max_tokens 1024、请求 JSON 128 KiB。阈值是下一次调用的准入条件，不是硬 token 或费用上限；单次模型响应可能使累计值超过阈值。API key 仅由 Worker 环境注入；不会进入命令快照、工具定义、PostgreSQL Profile 或执行容器。

## 4. 交付判定

收到无工具调用的模型最终回复后，Worker 在原有的持久 checkpoint 事务中：

1. 取最新外部命令（不能跳过失败或缺失回执的最新调用），核对 operation、execution、输入摘要。
2. 要求命令为 python-unittest，Provider 已确认 completed，退出码为 0，非 OOM，并有容器 ID。
3. 对比当前非报告文件与执行快照的路径、版本和内容摘要；确认测试目录摘要与初始导入相同。
4. 核对回执产生的报告内容、版本和摘要与当前工作区及 artifact_import 一致。
5. 写入有摘要的交付 bundle：初始 manifest、通过验证的执行 manifest、当前项目 manifest、文件内容、报告和执行证据。任一条件不满足，Run 失败，delivery.status 为 not_verified。

`GET /runs/{id}` 同时返回 workspace 调试视图和 delivery。只有 verified 的不可变 bundle 是经过此门禁的交付。即使模型声称完成、仅通过语法检查、或者测试通过后再编辑源码，都不能生成 verified bundle。

## 5. 运行和 CI

复用上一节的两节点宿主机 Provider lab、镜像构建与环境变量设置，使用新的 Compose project 名称和数据库卷。CI 使用本地 HTTP fixture，fixture 根据实际工具结果返回多轮 Chat Completions 格式响应。

```bash
export AGENT_MODEL_BASE_URL=http://127.0.0.1:8791/v1
export AGENT_MODEL_NAME=local-fixture
export AGENT_MODEL_API_KEY=ci-model-token
# 仅在本地测试时：另一个终端启动协议替身
python reference/llm_http_fixture.py
# 已按 12.22 启动两台 Provider 后
docker compose -p agent-llm -f reference/compose.command-cluster.yaml \
  -f reference/compose.llm-command-cluster.yaml up --build -d
docker compose -p agent-llm -f reference/compose.command-cluster.yaml \
  -f reference/compose.llm-command-cluster.yaml exec -T api \
  python /app/reference/smoke_llm_command_cluster.py
```

fixture 场景包括修复用户项目（失败→编辑→真实测试通过）、提前声称成功、尝试写测试、通过后再次修改、用量缺失。CI 还检查导入幂等性、报告快照绑定、容器回收和模型凭据只出现在 Worker。使用真实兼容模型时，由操作者改为受信 HTTPS 地址、真实 model 和 Worker key，并设置 `AGENT_CONFIRM_LIVE=1`；文件内容会按工具调用传给该模型服务。不得上传无权发送的项目或秘密。

## 6. 证据边界与后续

- HTTP fixture 是协议替身，不代表真实 LLM 已成功理解任务；本节没有提供 live 模型性能数据或真实费用数据。
- 真实 Docker unittest 退出状态与不可变测试文件是有限的交付证据，不等于程序语义正确或对抗性测试防篡改证明。被测 Python 本身不可信，可能影响测试过程；生产级验证应独立构建测试环境、限制测试影响、增加独立验证器。
- 单 Bearer token 是教学 API 授权，不是生产级租户隔离；没有用户身份、细粒度制品 ACL、Git/ZIP 工作区、大文件、依赖安装、流式模型输出、交互式终端或真实云 Provider。
- 下一步应做租户/Run 级授权及凭据隔离、可信独立验收、对象存储制品、真实云供应商和跨物理节点故障实验。
