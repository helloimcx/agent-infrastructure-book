# Harness、Runtime 与 Sandbox

> 初版研究笔记 · 2026-12-13 · 参考设计或文档级证据，尚非源码/实验审计。

这三个术语常被产品交叉使用。本书采用工作定义：Harness 是将模型能力组织为工具调用和上下文循环的逻辑；Runtime 是承载 Harness 运行、调度、恢复和事件输出的执行机制；Sandbox 是对不可信执行施加权限与资源约束的环境。三者不是三个必然独立的进程。

| 概念 | 关键问题 | 典型状态 |
|---|---|---|
| Harness | 下一步做什么？ | messages、tool calls、context budget |
| Runtime | 谁来执行、何时暂停、如何继续？ | lease、run status、checkpoint |
| Sandbox | 在什么边界内执行？ | processes、filesystem、network |

## 如何阅读一个陌生项目

先找到入口：CLI、HTTP 服务或队列消费者。再沿着一次用户请求追踪模型调用、工具分发、远程执行和事件持久化。检查密钥在什么进程中可见、用户输入是否能访问宿主文件、Worker 崩溃是否丢失会话。最后确定架构边界，而不是按 README 中的产品分类归类。

## 示例

Codex CLI 是本地 Coding Agent 的公开实现入口；E2B 提供云端隔离执行。二者可以组合，但 E2B 本身并不等价于 Agent Harness。Cloudflare Agents 的 Durable Object 承载 Agent 运行逻辑，也可以为其连接独立容器执行环境。

参考：[Codex](https://github.com/openai/codex) · [E2B](https://github.com/e2b-dev/E2B) · [Cloudflare Sandbox](https://developers.cloudflare.com/agents/tools/sandbox/)。上述项目定位依据官方说明，尚未固定 commit 深读源码。
