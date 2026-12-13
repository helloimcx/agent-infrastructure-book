# Pi SessionManager：树状历史与上下文重建

> 2026-12-13 · L3，固定 [631b8b1af330](https://github.com/earendil-works/pi/commit/631b8b1af33061a565d0775076ba8642c79322ad)，与 [Pi Agent core](./pi.md) 采用同一版本。仅核实 SessionManager 静态源码，不代表跨进程恢复实验。

## 1. Session 不是普通消息数组

Pi 使用 JSONL 存储 Session。第一类记录是 SessionHeader，包含 id、version、cwd、timestamp，以及可选 parentSession。其余 SessionEntry 各有 id、parentId 和 timestamp，构成可分叉的历史树。消息、模型变化、思考级别、用量、compaction、branch summary、label 和 context edit 等均可成为记录。见 [类型定义](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/coding-agent/src/core/session-manager.ts#L43-L110) 及同文件其他 Entry 类型。

区别在于：文件中的 append 顺序是记录产生顺序，某条分支的对话顺序则由 parentId 链确定。两者不应混淆。

![Session 历史与投影视图](/diagrams/pi-session-tree.svg)

例如 U1 → A1 → U2 → A2。把 leaf 移到 A1 后追加 U3 → A3，旧 U2/A2 仍然存在。选择 A3 时，模型看到 U1/A1/U3/A3 所在路径，而非文件中的全部历史。

## 2. 持久化路径与失败窗口

[SessionManager._persist / _appendEntry](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/coding-agent/src/core/session-manager.ts#L1190-L1258)：

- 开启持久化时，只有出现 user 或 assistant 消息才建立文件。建立文件使用 wx（排他创建），写入当时已有的记录；此后使用 appendFileSync 追加 JSONL。
- _appendEntry 先更新内存 fileEntries、byId、leaf，再持久化。如果写入抛错，则回滚本次内存记录、缓存和 leaf，防止后续记录指向未成功写入的父节点。
- [parseSessionEntries](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/coding-agent/src/core/session-manager.ts#L355-L371) 遇到不可解析的 JSON 行会跳过。它有利于读取部分损坏的文件，但不应解释为所有历史链损坏均可自动修复。

这里的同步文件调用只说明 JavaScript 调用等待文件写操作；没有证据表明这一段提供了 fsync 级断电持久性、多进程 CAS、跨节点写入排序，或对外部工具的事务保障。尤其若写入部分成功但调用报错，内存回滚不等于磁盘回滚。面向多租户服务时需额外定义损坏记录处理及单写者机制。

## 3. Projection：原始历史不等于模型上下文

[buildContextEntries / buildSessionProjection](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/coding-agent/src/core/session-manager.ts#L476-L590) 从指定 leaf 取得路径，找到该路径中最新的 compaction；保留摘要边界、firstKeptEntryId 之后的必要记录和 compaction 后的记录。较旧 compaction 即使位于保留范围内也不重复产生摘要。

Projection 还按目标 entry ID 收集 context_edit，以最后一次编辑生成模型可见消息：replacement 为 null 时该消息不进入投影。ProjectedSessionEntry 保留 sourceEntry 及派生 messages，最后 buildSessionContext 返回 messages、thinkingLevel 和 model。

这比直接覆盖 messages 的方案更适合审计和调试：来源记录、上下文压缩和模型输入是三个层次。它也提醒我们不要把 context edit 当成数据删除；原始历史仍可能存在，需要独立的数据保留与删除策略。

## 4. Branch 与 Fork 的不同语义

[branch / branchWithSummary / createBranchedSession](https://github.com/earendil-works/pi/blob/631b8b1af33061a565d0775076ba8642c79322ad/packages/coding-agent/src/core/session-manager.ts#L1620-L1750)：

| 操作 | 对历史的影响 |
|---|---|
| branch | 调整 leaf，后续追加形成新分支，不修改旧节点 |
| branchWithSummary | 切换分支后追加包含原路径摘要的记录 |
| createBranchedSession | 从选定 leaf 提取路径，重新连接父子关系，生成新 Session ID 与 JSONL 路径 |

Fork 还需要处理 LabelEntry 和 compaction firstKeptEntryId 的引用。这说明复制历史不能只复制内容字符串：引用关系与上下文边界都必须保留。本文未核查交互模式重启时 leaf 的全部选择逻辑。

## 5. 面向 Agent Server 的扩展（L1）

数据库设计建议分离 session_entries、session_heads、run_attempts、tool_operations。entries 使用不可变记录与 parent_id；每次推进 head 时检查 expected_head 与有效 fencing token；一次 Run 对应确定的 session leaf 和 workspace version。把压缩视作一个派生记录而不是历史覆盖，把模型输出和工具结果的最终记录与临时流式事件分开。

当 Worker 崩溃，先恢复历史分支和模型投影，再检查未完成 tool operation。若文件已被修改而结果未持久化，不能仅通过重新读取 JSONL 就确定操作未发生；需要下游查询、幂等键或人工对账。分支回退也不能撤销真实世界副作用。

## 6. 待验证

使用固定版本 Pi 验证长对话压缩后 fork、context edit 保留原始记录、JSONL 尾部损坏和 append 故障。服务化另测两个 Worker 竞争 head、恢复时历史与 Workspace 不匹配等情形。未执行这些测试。

关联：[Agent Loop](./pi.md)、[Session 持久化](../handbook/03-agent-runtime/session.md)、[恢复语义对比](../architecture/recovery-semantics.md)。
