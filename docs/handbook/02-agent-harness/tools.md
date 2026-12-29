# 2.3 Tool System：工具调用不是函数调用，而是一份执行契约

> V3 正文 · L1 契约与调度推演；L3 固定基线的 workspace registry / worker / store；L4 本机 registry 单测与参数绑定实验。PostgreSQL 并发与故障用例是仓库现有集成测试，本文未把源码审查当成本机数据库实跑。

在 [Agent Loop](./loop.md) 中，我们只允许模型在临时工作区执行固定的测试和补丁。一个可供其他任务使用的 Coding Agent 不能只接受固定补丁，但也不能直接把模型生成的 JSON 变成宿主机上的任意函数调用。

本章从一个细小但致命的问题开始：用户要求修改 `src/calculator.py`。模型先读到版本 1。另一条工具调用已经把这个文件变成版本 2。此时模型仍拿着版本 1 的内容，发送一个合法的 `workspace_write` 请求。JSON 格式合法，工具存在，用户也有文件写权限。如果系统直接覆盖文件，仍然会丢掉其他人的变更。

我们的目标不是生产一个更长的工具列表，而是设计一套能从这个反例中拒绝错误行为的契约。

## 1. 工具定义、身份和授权应分开

一个工具至少有三个入口，不能由同一段自由文本替代：

| 属性 | 谁定义、谁验证 | 解决哪类失败 |
|---|---|---|
| Capability schema | 工具注册表定义；适配层、可信执行端验证 | 未知工具、参数缺失、格式错误 |
| Invocation binding | 可信 Runtime 绑定调用和版本，保存参数摘要 | 重复 ID、参数篡改、过期请求 |
| Authority | 用户/租户身份、策略与目标资源的真实所有者 | 越权读取与写入、跨租户访问 |

模型只需要看到工具名称、描述与字段。执行端必须额外获得 runtime 注入的租户 ID、Run、目标 Workspace、当前授权上下文及期限。切勿信任模型自己生成的 `tenant_id` 或 `is_admin=true`。这些是输入数据，不是身份凭据。

为什么不能只把权限写在工具描述里？因为模型行为不是强制安全控制。如果一个未经授权的模型可以输出跟已授权模型完全相同的调用，则接收方无法通过调用文本区分两者。权限检查必须基于模型无法自行签发的信任信息，例如已认证的请求身份、受限 capability token 或可信服务端绑定。

### 1.1 三种 ID

`tool_call_id` 用于将模型消息与其反馈关联；`operation_id` 标识一次持久的逻辑动作；`execution_id` 标识某次具体的远端执行实例。

R1 的 c3 是模型调用 ID。将一份已验证文件版本发布到外部服务的 O1 是持久操作 ID。若底层执行服务创建运行实例，可另有 E1 这样的 execution_id。在事件流中保留这三个字段和关联，不要用同一个随机 ID 替代所有概念。恢复同一操作时应保持 O1 稳定，可能需要重新建立执行者，而不是重新生成业务操作身份。

## 2. JSON 语法合法，并不等于参数合法

实际模型适配器可能交来下列工具参数：

```json
{"path":"src/calculator.py","expected_version":1,"content":"x=1"}
```

这是普通 JSON，但有三个维度尚未验证：

- 路径是否在逻辑工作区内，是否符合该工具支持的格式？相对路径也可能包含 `..`、空段或编码歧义。
- `expected_version` 是否真为整数？Python 的 bool 是 int 的子类，`isinstance(True, int)` 返回 True；版本字段若误接受布尔值，就会把不同语义混为同一值。
- 字节数是否超过策略？1025 个 é 有 2050 个 UTF-8 字节，虽然字符串长度小于 2048 个字符，仍超过本书工具的 2048 字节限制。

本书参考系统 [workspace_tools.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/workspace_tools.py) 的 strict registry 为 `workspace_read`、`workspace_write`、`workspace_check_python` 提供独立的参数验证。它严格校验相对逻辑路径、字段集合、字节上限和版本范围。例如版本校验（源码原样节选）：

```python
def version_arg(value, minimum=1):
    if type(value) is not int or not minimum <= value <= MAX_VERSION:
        raise ValueError("invalid workspace version")
    return value
```

工具 Schema 暴露给模型，内部验证却不能依赖模型遵守 Schema。该工具额外检查重复 JSON 字段：

```python
def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result
```

如果前置授权系统解析重复键时取第一个值，而执行器取最后一个值，就可能授权 A、实际操作 B。这是拒绝歧义输入而不是「猜模型想表达什么」的具体理由。注意路径正则只限制本参考系统的逻辑 Workspace 标识；它不能替其他采用宿主文件系统的适配器解决 symlink、挂载及 TOCTOU 等问题。

### 2.1 参数摘要为何要规范化

原始字符串 `{"a":1,"b":2}` 与 `{"b":2,"a":1}` 的字节不同，但在此工具允许的数据模型中意义相同。如果直接为原始字符串做哈希，就会误报参数变化。

参考实现先严格解析并验证 JSON，再用排序键、固定分隔符的编码生成一致表示，并对结构 `{"tool": name, "arguments": args}` 求 SHA-256。这样字段排列不改变摘要；修改版本、内容或工具名称则应改变摘要。规范化协议必须限制允许的数据类型与版本；这不是对任意语言、任意 Unicode 表示或浮点格式的全球统一 canonicalization 证明。

摘要还必须绑定工具契约版本与真实授权目标：教学的 binding 只对工具名及参数计算摘要，生产审批需额外绑定 tenant、workspace、资源、目标与批准者、时间等字段，不能串用不同授权域下相同字符串的哈希。

## 3. 版本冲突：正确的工具也会有错误的上下文

假设两个模型调用分别生成：

```text
O1: write(calc.py, expected_version=1, a)
O2: write(calc.py, expected_version=1, b)
```

两个请求都合法且获准。若工具只是无条件执行 write，后完成者会覆盖先完成者。如果我们将当前版本与写入放在一个事务中，并要求「仅当 current_version = expected_version 时允许发布新版本」，则一个写者观察到版本 1 并提交版本 2，另一个会发现当前版本不再是 1 而失败。它必须读回新版本、解释变更并重新生成补丁。

![图 2-2：两项写请求不能同时消费同一文件版本](/diagrams/v3-tool-version-race.svg)

图 2-2：冲突是一条可解释的业务结果，不是自动允许重试；不能把另一人的变更不加分析地重新覆盖。[查看原图](/diagrams/v3-tool-version-race.svg)。

这就是 Compare-and-Swap（CAS）的业务语义。简化的关系数据库设计可以写为：

```sql
UPDATE workspace_files
SET version = version + 1, content_ref = :new_content
WHERE workspace_id = :workspace
  AND path = :path
  AND version = :expected_version
RETURNING version;
```

无返回行表示版本冲突或对象不存在，调用者需要区分两类情况；创建新对象需要唯一约束或单独原子插入的契约。该 SQL 是设计推演，不是本书 reference 路径的逐字源码，不包含租户授权、不可变版本或事件写入。实际 `WorkspaceStore` 还需在事务中处理文件 revision、操作状态和事件记录。

固定基线 [workspace_store.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/workspace_store.py)、[test_workspace.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/test_workspace.py) 中的 `test_same_batch_compare_and_swap_conflict` 构造相同预期版本的两次写，期望第一项提交、第二项收到 version_conflict。这是已存在的 PostgreSQL 集成用例的断言，不声称本次在本机运行了该数据库测试。

### 3.1 当多个工具作用于同一资源，能否并行？

为每项操作声明在确定版本上的读集合 R 与写集合 W。对于任意两项 i、j，一个保守的无冲突充分条件是：

- Wi 与 Wj 的交集为空；
- Wi 与 Rj、Wj 与 Ri 的交集均为空；
- 两个调用在剩余资源额度内，授权和生命周期互不依赖。

这里的集合元素是由可信执行端解析出来的资源身份，不能直接信任模型声称的读写范围。若资源范围未知，默认串行，或使用更粗粒度的隔离边界。只读本身也不保证对时间敏感的观察具有一致快照，跨多次查询需要显式版本/事务约束。

例如 read(A), read(B), write(A) 三项，前两者若独立可以并行，而 write(A) 需要与 read(A) 明确排序。反过来，一个 view 由另一个工具刚创建时，资源集合即使不相交也可能有数据依赖，此时需要显式 DAG 或串行步骤。故不能把该充分条件冒充所有业务的完整并行分析器。

Pi 在本书固定版本的 [源码研究](../../projects/pi.md) 中展示了遇到 sequential 工具让整批按串行路径执行的取舍。本文参考 Workspace Worker 则把一批调用验证后持久化为逐个操作。只在测出并行瓶颈且定义清晰的依赖条件后，再让工具并行运行；并行完成的结果依调用 ID 关联，不按抵达顺序猜测。

## 4. 从提出到提交：谁负责各状态？

即使某个工具函数完全正确，也不能绕过生命周期。建议区分如下逻辑状态（L1 参考设计，不是所有产品的统一 API）：

| 状态 | 权威事实 | 下一步 |
|---|---|---|
| proposed | 已得到完整模型响应 | 验证结构与目标身份 |
| waiting_approval | 需要明确批准且操作尚未获准 | 记录审批对象、保持等待 |
| rejected | 当前请求不可执行 | 记录原因并给予正确反馈 |
| accepted | 授权通过，持久意图记于系统 | 调度可信执行器 |
| executing | 可信 provider 接受或执行状态可查 | 查询进度、按契约取消 |
| completed | 结果绑定原始逻辑操作，权威账本已落盘 | 回填结果与审计 |
| unknown | 请求可能完成，证据不足 | 独立对账、禁止盲目重试 |

审批记录应绑定 operation_id、工具版本、参数摘要、真实目标、批准者、有效期限。模型在等待批准期间如果改动目标或输入版本，旧批准即不能继续。恢复不应等价于重新授权。

Run 的状态与 Tool Operation 的状态不能混用：Run 可以因一项未知写入而停放，但无关父任务或同租户其他任务可能仍可推进；若要求人工确认，则把等待原因呈现给用户。发送错误或响应超时不能推出远端操作未发生，参见 [持久执行的不可区分性实验](../03-agent-runtime/durable-execution.md)。

## 5. 实验：用已有 reference 检验工具契约

不需要真实模型、PostgreSQL 或外部网络即可验证 registry 的解析和归一化：

```bash
python -m unittest discover -s reference -p test_workspace_tools.py -v
```

本机 Python 3.12.15 实际运行结果：

```text
test_paths_and_unknown_tools_rejected ... ok
test_registry_and_order_independent_digest ... ok
test_strict_arguments ... ok
test_syntax_check_no_execution ... ok
Ran 4 tests
OK
```

再直接执行现有 binding，比较四种输入：

```python
import sys
sys.path.insert(0, "reference")
from workspace_tools import binding

raws = [
    '{"path":"a.py","expected_version":0,"content":"x=1"}',
    '{"content":"x=1","expected_version":0,"path":"a.py"}',
    '{"path":"a.py","expected_version":1,"content":"x=1"}',
    '{"path":"a.py","path":"b.py","expected_version":0,"content":"x=1"}',
]
for args in raws:
    call = {"id":"c1", "type":"function",
            "function":{"name":"workspace_write","arguments":args}}
    try:
        print(binding(call)[2])
    except ValueError as exc:
        print("REJECTED:", exc)
```

观测结果：

```text
d2591a4d84f6910102d85da2ad49578d1ca0043b149cd730d30c199de751ec84
d2591a4d84f6910102d85da2ad49578d1ca0043b149cd730d30c199de751ec84
9925ce88b6ddeec5faee640d20ece34b1b27d4dfe197b2154e80330021c95b21
REJECTED: duplicate JSON key
```

第一、第二项语义相同，摘要相同。第三项仅改变 expected_version，却必须形成不同的摘要。第四项被拒绝，不能进入执行器。

同一套测试还验证未知工具、路径穿越、类型混淆、超长内容以及一个容易误读的工具：`workspace_check_python` 使用 **ast.parse**，只检查语法，不执行程序。它能对语义错误甚至运行时必定抛异常的 Python 程序报告语法通过。R1 的 v3_loop_demo 则真正运行 unittest；因此两者的验收证据不能互换。

这组实验没有调用 `WorkspaceStore` 的真实 PostgreSQL，也没有检查远端 provider 或跨租户隔离；该部分在 [Durable Workspace 实验](../12-hands-on/durable-workspace.md) 中选读并复现，完整仓库 CI 负责对应集成测试。

## 6. 输出契约：大文本、错误和结果引用

工具的返回不只有成功或异常。真实系统建议将 HTTP 与命令返回映射为可验证的有限结果：

- 已知执行结束：exit code、内容摘要、日志引用、对应输入版本；非零退出是已知事实。
- 可确认拒绝：策略、格式或目标冲突，标明可重新分析的原因。
- 长任务进行中：execution_id 与输出游标、下一次可查询条件。
- 未知外部效果：operation_id、最近一次通信和证据范围，不能谎称完成或失败。

大型标准输出应进入有权限约束的 Artifact Store，而不是不加限制地灌入模型窗口。一个被截断的错误日志必须显式指出截断位置、原始长度与可查证引用。否则模型可能据缺失的最后一行做错误决定。这也是上下文设计为什么必须保留证据索引，而不是一味提高 token 上限。

## 7. 练习

1. 修改版本检查把 `type(value) is not int` 换成 `not isinstance(value, int)`，运行 strict arguments 测试。解释 boolean 为什么会成为合法版本。
2. 随机排列同一个工具的参数键，写一组 property test 验证摘要不变。再改变 tool name 或 expected_version，验证摘要变化。
3. 使用两条基于同一文件版本的写入，并将后写者改为「自动用最新版本重发原补丁」。构造一个丢失更新反例，说明服务器 CAS 的正确性无法掩盖客户端盲目覆盖的错误。
4. 设计一个可允许用户审批的 PR 发布能力。写下 approval 绑定字段、provider 查询契约，以及响应丢失后的状态转换。不能只填工具名称和布尔型 approved。
5. 运行工作区语法检查和 R1 的真实测试，对同一段语法正确但结果错误的逻辑比较二者的可断言范围。

回到本章开始的文件覆盖问题：格式、权限、版本和效果是彼此独立的四条约束。只有当四条都成立时，我们才能认为工具操作被正确接受并提交。下一章将讨论模型如何从长历史中获得足够且不过期的上下文。

[上一章：Agent Loop](./loop.md) · [下一章：上下文工程](./context.md)
