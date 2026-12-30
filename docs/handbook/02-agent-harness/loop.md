# 从零实现 Agent Loop：模型提出动作，软件决定它能否发生

> V3 样章 · 本章的最小循环由仓库的 `examples/minimal_harness.py` 实现，R1 教学实验复用该循环。设计推演为 L1；固定基线源码为 L3；本机实际运行的确定性教学测试为 L4。它不衡量真实模型的修复成功率。

一次用户请求可以被普通函数处理，也可以变成一个持续工作的 Agent。区别不在于函数内是否调用过 LLM，而在于**下一步的程序行为是否需要根据执行中的观察重新决定**。

本章从一个失败的加法测试出发。我们不使用真实模型服务，也不搭建复杂的框架；先构造一个有明确语义、可通过测试反驳的循环。后面将把同一个 R1 任务服务化、持久化、隔离并调度。

## 1. 一次返回无法解决的问题

假设你向程序提交目标 R1：「修复项目的测试失败，交付一个可验证的补丁。」工作区有两个文件：

```python
# add.py
def add(a, b):
    return a - b
```

```python
# test_add.py
import unittest
from add import add

class AddTest(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)
```

如果模型只收到用户描述而没看到代码，它可以猜测错误是加减号反了，但这不是事实。它必须通过工具观察项目。即使修改了代码，模型说「修复完成」也没有证明测试真的运行过。

这里有三个不同层次的对象：

| 层次 | 实例 | 可信程度 |
|---|---|---|
| 目标 | 修复测试 | 用户想要的结果，不是执行状态 |
| 决策 | `test()`、`read()`、`patch(...)` | 模型提出的下一步行动候选 |
| 观察 | 退出码、实际文件、已保存结果 | 由可信执行器产生，在其契约范围内可以查证 |

我们可以把一次推理抽象成函数 `reply = M(context, tool_specs)`。M 不是业务逻辑本身：它可能产生错误的工具名、错误参数，甚至不完整结果。Harness 必须把它变成软件能正确解释的数据。

## 2. 最小协议：先定义消息，再写循环

用 `Reply` 统一每个模型供应商的输出，用 `Call` 描述待执行的请求：

```python
@dataclass(frozen=True)
class Call:
    name: str
    arguments: dict
    call_id: str = ""

@dataclass(frozen=True)
class Reply:
    text: str = ""
    calls: tuple[Call, ...] = ()
    stop: str = "complete"
```

这段代码来自本书固定基线的 [minimal_harness.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/minimal_harness.py)。`Reply.stop == "complete"` 表示供应商适配层已得到完整响应，不代表用户任务已成功。它可以仍然携带工具调用。具体供应商的 stop reason 不是这一字段的通用同义词；适配器必须明确转换。

`call_id` 将一条工具结果绑定到请求。教学模型用 c1、c2 等显式 ID；历史示例允许空 ID，因此还不是完整的协议实现。生产中应要求 ID 在相应调用批次内唯一，并明确结果的去重与关联范围。它也不是跨尝试的持久外部操作 ID，后者将在持久执行章定义。

对于 R1，一次模型往返的请求和结果可以表达为：

```text
assistant: {calls: [{id: c1, name: test, args: {}}]}
tool:      {call_id: c1, result: {exit_code: 1}}
```

exit_code=1 是用户命令的结果，不是 Harness 崩溃。如果把两者合并为「工具出错 → Run 失败」，Agent 就无法在失败的测试基础上继续修复。

## 3. 循环的实现：五个决策边界

下面是教学实现的核心结构（节选，完整实现保留事件记录和异常处理）：

```python
for _ in range(self.max_steps):
    reply = self.model(tuple(messages))
    if not isinstance(reply, Reply) or reply.stop != "complete":
        raise HarnessError("incomplete model reply")
    messages.append({"role": "assistant", "reply": reply})
    if not reply.calls:
        return reply.text
    for call in reply.calls:
        tool = self.tools.get(call.name)
        if tool is None:
            raise HarnessError("unknown tool")
        validate = tool[0]
        if not validate(call.arguments):
            raise HarnessError("invalid arguments")
    for call in reply.calls:
        execute = self.tools[call.name][1]
        result = execute(call.arguments)
        messages.append({
            "role": "tool", "name": call.name,
            "result": result, "call_id": call.call_id,
        })
raise HarnessError("step budget exhausted")
```

这并不是把 `while true` 改成 `for` 就完成了 Agent：

1. **输入投影。** 每次请求获得当前消息序列。这个示例用完整历史；生产系统应从权威历史构建受预算且可追查的上下文投影。
2. **响应完整性。** 不完整响应被拒绝，尤其不能执行流式片段中暂时碰巧可解析的 JSON。发布意图应与模型响应的逻辑提交边界关联。
3. **决策分支。** 没有工具调用表示循环自然结束；它还没有判断用户验收标准是否达成。
4. **执行前校验。** 此处先校验完整一批调用，再执行任何一个。避免第二个工具参数不合法时第一个已经产生副作用。校验完整批次不等于事务原子性；执行中第二个工具失败仍可能留下第一个的效果。
5. **反馈与预算。** 执行器把结果反馈回模型；轮数上限约束模型往返，而非约束所有资源。一个回复可能含多个调用，所以还需要单独的调用数、字节、token、时间和成本额度。

![图 2-1：R1 的真实工具结果如何成为下一轮模型输入](/diagrams/v3-loop-feedback.svg)

图 2-1：所有副作用都穿过执行边界，模型提出候选动作，可信代码先读取 stop reason 并校验整批调用。绿色的正常完成是协议终点，不等于业务完成。

### 为什么验证整个批次？

令第 k 批工具调用为 B，校验谓词为 `valid(c)`。我们的教学契约是：

- 如果 B 中任一个调用在执行前违反结构契约，则该批实际工具调用次数必须为 0。
- 如果响应的完整性未确认，该回复产生的实际工具调用次数必须为 0。
- 一个已完成的工具调用的结果必须与正确的请求关联。

对于第一条，采用先验证后执行两个循环，就可以从控制流直接推出不变量。若把校验和执行合在一个循环中，构造 `[write(valid), write(invalid)]`，第一个 write 已经发生，契约立即失效。读者可以在 `test_minimal_harness.py` 中定位此反例。

然而批次校验无法保证授权，也不能保证多工具 all-or-nothing。两个写操作即使都满足 schema，也可能违反租户权限；即使都已获准，网络中断后仍可能只完成一个。后续章节将引入授权检查与外部操作账本，而不是假设「先校验」解决一切。

## 4. 工具是执行能力，不是提示词

最小工具注册表把参数验证函数与执行函数配成一对。以 R1 中的固定补丁为例：

```python
tools = {
    "test": (lambda a: a == {}, test),
    "read": (lambda a: a == {}, read),
    "patch": (lambda a: a == {"source": FIXED}, patch),
}
```

这里故意只允许固定的合成补丁。实际 Coding Agent 必须允许经过授权的任意工作区操作，但不能把模型生成的路径或 shell 命令当作权限凭据。工具注册表是声明，权限策略与 Sandbox 是强制执行边界。不能因为模型看不到某工具描述就认为它无法触发该工具。

同样，工具执行失败可以分几类：

| 观察 | 例子 | Harness 应如何处理 |
|---|---|---|
| 合法业务结果 | 测试退出码 1 | 反馈给模型，允许下一轮 |
| 协议错误 | 未登记的工具、缺失字段 | 执行前拒绝 |
| 基础设施错误 | 子进程无法创建、连接失败 | 按可恢复契约处理，不伪造结果 |
| 未知外部结果 | 写请求超时，无法证明远端有没有执行 | 不擅自重试非幂等写；持久化后对账 |

错误分类的目的是保留真实信息。并不是所有失败都该抛出异常，也不是所有异常都适合让模型自行决定重试。

## 5. R1 的完整轨迹

我们在 `examples/v3_loop_demo.py` 中创建临时目录、写入仅供实验的两个文件，调用真正的 Python unittest 子进程。模型是读取上一轮结果的脚本。工具不会读用户目录或者执行任意模型提供的代码。

| 轮数 | 模型选择 | 执行结果 | 为什么下一轮需要它 |
|---|---|---|---|
| 1 | c1 test | exit=1 | 首次观察证明测试失败 |
| 2 | c2 read | 源码为 a - b | 将失败追至具体代码 |
| 3 | c3 patch | 固定补丁写入临时文件 | 获得待验证版本 |
| 4 | c4 test | exit=0 | 该合成项目的测试已通过 |
| 5 | 无工具，返回完成 | 终态 run_completed | 循环不再继续 |

重要的是，这个故事有一个明确的次序：先测试失败，再修改，再通过真实测试。我们没有让脚本化模型直接返回「已修复」。

在仓库根目录执行：

```bash
python examples/v3_loop_demo.py
python -m unittest discover -s examples -p 'test_v3_loop_demo.py' -v
```

一次本机运行的原始输出如下（临时文件内容固定）：

```json
{
  "run_id": "R1",
  "test_exit_codes": [1, 0],
  "tools": ["test", "read", "patch", "test"],
  "patched": true,
  "artifact_sha256": "ba1a531f581d2e6094e978ed6f7aca7a8d92eeb62c6e7ad73ee692f7f18bc772",
  "final": "tests passed; patch ready",
  "terminal": "run_completed"
}
```

试着将预算设为 2（自动化回归已覆盖），只允许第一次测试与读文件；此时任务还未完成，临时项目未被修改，终态为 run_failed。必须保留这次失败，而不是悄悄多跑一轮。

这些观察仅说明执行路径和有限的确定性软件契约。补丁是脚本预知的，测试是真正执行的合成测试；没有实际调用模型、没有向 GitHub 发布 PR，也没有验证任意代码在 Sandbox 内的安全性。模型质量评估必须额外给出未知任务、评判准则、真实模型配置与样本范围。

## 6. 一个看似正确的循环为什么还不够？

考虑下面两条轨迹：

- 实现 A：调用 write 成功，然后模型返回「完成」。程序把整个循环结果标为 success。用户要求的测试却从未执行。
- 实现 B：本次运行的真实测试退出码为 0，模型仍说「我不确定」，但系统保留已经验证的工作区版本。

如果把自然语言作为唯一完成判定，A 可能被误报为成功，B 可能遗漏重要证据。工程上至少需要将模型的结束条件（Loop ended）与任务验收条件（Goal fulfilled）区分。R1 的最低验收条件应该是「指定测试通过，且测试对应所交付的文件版本」。当测试后文件被再次修改时，旧测试绿灯自动失效。

示例只在同一个临时目录串行执行，不具备多租户、版本控制、跨进程持久化或权限控制。它显示的是一个**可测试的程序边界**，而非完整生产 Agent。

实际工程扩展应以失效场景为驱动：

| 缺失能力 | 第一个能将它区分出来的反例 | 接下来负责的组件 |
|---|---|---|
| 持久运行 | 模型返回后进程退出，历史只在内存 | Runtime、Run Store |
| 独立执行权 | 两个 Worker 同时处理同一个 Session | 原子领取、租约、fencing |
| 工具效果恢复 | 提交 PR 成功但响应丢失 | Operation ledger 与 provider 契约 |
| 隔离 | 模型要求读取其他用户文件 | Sandbox 与能力授权 |
| 上下文预算 | 工具返回一个巨大的测试日志 | 历史、Artifact Store 与 Context Builder |

这张表不是功能清单，而是后续每个系统机制存在的理由。

## 7. 对照实际 Harness：Pi 的双层循环

本书的 [Pi 源码研究](../../projects/pi.md) 固定了具体提交、模块和边界。相较于上面的教学循环，Pi 需要同时处理用户新消息、工具调用批次以及事件流。可以把其双层循环理解为外层承接新的用户输入，内层处理模型与工具的反馈，steering 与 follow-up 的处理位置则影响消息如何进入正在运行的会话。不要把本书的伪代码当作 Pi 完整实现。

两个重要区分仍然成立：

- 进程内串行不能自动转化为跨 Worker 的互斥；多租户调度需要独立的状态所有权。
- 流式工具参数不是已执行的动作；截断后的参数不能仅因碰巧结构合法就被执行。

对于从教学实现进入工业系统的读者，应重点读调用链中模型适配、工具调度和事件落盘三个位置，而不只是比较产品有哪些工具。深入阅读：[工具系统执行契约](./tools.md) · [上下文工程](./context.md) · [Pi 固定版本源码](../../projects/pi.md)。

## 8. 思考与练习

1. 将两个循环合成一个。用 `test_minimal_harness.py` 的非法批次样例证明它破坏了什么不变量，再恢复正确实现。
2. 为模型回复增加独立的工具调用总数预算：一个合法回复携带十个工具时预算只剩三个，应该执行几项？先明确「整批拒绝」还是「部分执行」的协议，再写测试。不能把 max_steps 当作工具预算。
3. 为工具请求补充非空唯一 ID，并测试重复 ID。需要保留教学兼容路径还是修改所有现有 fixture？解释你的选择。
4. 执行 R1 测试通过后修改源码，但不要重跑测试。设计一个版本绑定的验收记录，让旧结果无法批准新版本。参考后文 [Workspace 版本与交付](../05-execution-environment/workspace-versions.md)。
5. 假想新增 `publish_pr` 工具：PR 发出后进程崩溃。这次修改还在内存中、外部结果却可能存在，重新执行整个 Harness 是否安全？下一章的持久执行将给出可运行的反例。

**本章要建立的直觉：Harness 不是模型的包装，而是模型决策与软件执行之间的可验证协议。** 接下来的 Runtime 与 Sandbox 都从这个协议出发，而不是用更多概念替代它。

[继续：工具系统](./tools.md) · [持久执行的本质](../03-agent-runtime/durable-execution.md)
