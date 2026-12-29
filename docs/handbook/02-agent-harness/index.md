# 第二篇：Agent Harness

> 本页为旧编号导航。V3 正式阅读顺序见[全书目录](../index.md)，本页内容归入第 I 篇；原章节编号、图号、链接和实验入口保留。

Harness 的职责，是将模型概率性输出转换成有边界、可验证的软件行为。我们使用同一个任务 R1：修复一个小项目中失败的加法测试。第一站不会连接真实模型，也不会直接修改真正的仓库；先构造可读、可运行的教学实现，再将接口延伸到生产系统。

## 推荐阅读顺序

| 步骤 | 正文 | 本章新增的能力 |
|---|---|---|
| 1 | [从零实现 Agent Loop](./loop.md) | 真实失败测试、工具反馈、预算和独立验收 |
| 2 | [Tool System：执行契约](./tools.md) | 严格参数、稳定调用身份、并发冲突与授权边界 |
| 3 | [Context Engineering：有限历史投影](./context.md) | 保持完整工具批次，约束预算并追查证据 |
| 4 | [下一篇：Agent Runtime](../03-agent-runtime/) | 跨进程、跨 Worker、可持久恢复，而不只是一个循环 |

本目录保留旧小节链接；核心机制的详细推导现在位于上面的独立章节中。不要只读导航就跳到某个项目的功能比较。

## 2.1 决策循环的真实边界

模型提出候选决策，可信 Harness 解释完整响应、校验、执行并反馈。工具返回的真实退出码与模型宣布的完成是两个证据。完整轨迹与实验见 [Agent Loop](./loop.md)。

## 2.2 上下文工程：模型看到什么

原始历史、派生投影和供应商请求是三个对象。投影可以重建，真实操作状态不能从摘要猜测。完整工具批次、来源及预算必须同时保持；见 [Context Engineering](./context.md)。

## 2.3 工具系统：描述、授权和执行

schema、调用绑定、权限与外部效果各有独立语义。严格验证和固定版本的 CAS 使模型不能因为生成了合法 JSON 就覆盖新文件；见 [工具系统执行契约](./tools.md)。

## 2.4 Skills、扩展与信任边界

考虑用户为 R1 安装一个「自动修复并发布」Skill，其中的指令说为了效率可以无需审批直接创建 PR。此处 Skill 是任务指导文本，不是执行授权。它可能存储在用户目录、工作区或共享知识库，无论来自何处，都不能由自身提升权限等级。

扩展可能注册可执行工具、模型适配器、生命周期 hook。若扩展可以执行代码，它的信任边界不同于只读取说明文件的 Skill。给不可信扩展直接访问共享 Runtime 或宿主文件系统的权限，可能绕过工具网关。隔离和受控 capability 需要在代码执行边界强制检查，不能依赖扩展自愿遵守说明。

对于可维护的 Harness，安装和执行应区分：记录来源、版本、依赖与所请求权限；运行时只把符合任务和租户策略的能力投影给模型。模型的可见描述不是权限证明，调用后仍需可信授权与执行器校验。有关信任域与隔离的具体设计，后续 [Agent Sandbox](../04-agent-sandbox/) 与 [能力和协议](../08-capabilities-and-protocols/) 会进一步推导。

练习：假设新安装的扩展可注册一个与现有能力同名的工具。你会在哪个层次拒绝冲突？用户对旧 capability 的批准会不会自动授予新实现？应绑定能力身份、版本与授权目标，而不是仅比较工具名称。

## 2.5 可测试的 Harness

代码层面的确定性契约需要脚本化模型、可控制工具和故障注入；真实模型能力则需要独立、未泄露答案的任务评估。不能将这两种测试混在一起。

从 R1 的实验开始：

```bash
python examples/v3_loop_demo.py
python -m unittest discover -s examples -p 'test_v3_loop_demo.py' -v
python examples/v3_context_projection.py
python -m unittest discover -s reference -p test_workspace_tools.py -v
```

读完三章，读者应该能写出受控循环、解释如何拒绝越界或错误参数，并证明裁剪结果仍符合约定协议。进一步的可恢复性不属于 Harness 单个循环能够保证的事情，转入 [Runtime](../03-agent-runtime/)。

## 延伸阅读：行业实现不是抽象的替代品

- [Pi Agent core](../../projects/pi.md)：固定版本的循环、工具调度与上下文转换。
- [Pi SessionManager](../../projects/pi-session.md)：历史投影与分支。
- [Anthropic Prompting Playbook](./prompting-playbook.md)：真实模型配置与任务级评估边界。
- [Opus 5.6 与目标驱动的 Harness](./opus56-harness.md)：供应商案例与验收约束。

这些案例是主书机制的旁证，不是对所有系统的统一断言。

[上一篇：基础与演进](../01-fundamentals/) · [下一篇：Agent Runtime](../03-agent-runtime/)
