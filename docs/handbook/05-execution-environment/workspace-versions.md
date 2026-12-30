# 5.2 Workspace 版本：从并行补丁到可验证交付

> V3 正文 · L1 版本化提交与合并推演；L3 固定 reference ManifestCAS、SandboxPool、ApplyDiff 和 LayerFS 源码；L4 真实本地两文件测试、陈旧 head 冲突及报告提交回滚。未运行 LayerFS 集群、真实云 Sandbox 或断电持久性实验。

R1 修复测试之前，用户又启动了一个更新同一模块的任务。第一个 Agent 在版本 V1 上运行测试，第二个 Agent 提交了 V2。前者过了一会儿返回「测试通过」；但用户现在看到的是 V2 的代码。这个结果能拿来证明当前版本已修复吗？

即使测试执行完全正确，只要结果未绑定输入版本，平台就会把旧证据用于新事实。另一方面，如果两个任务共享一个实时工作目录，A 在读文件，B 同时写入，A 的一次测试甚至可能没有完整、一致的输入快照。

## 1. 从目录到带版本的业务对象

Workspace W1 应有独立于物理 Sandbox 的版本身份，可由三个概念建模：

- Base：本次执行的不可变输入版本。
- Overlay：当前激活生成的尚未提交的变化。
- Published version：经权威 head 提交后可被其他任务引用的历史版本。

Git commit + 独立 worktree 对代码任务非常合适，但 Git 只记录其管理的内容；依赖、忽略文件、外部数据和用户配置需另外定义保存范围，不得默认上传所有运行目录或秘密。内容寻址对象可以保存更通用的文件树，却增加内容验收、合并、授权和 GC 复杂度。VM snapshot 能保留机器态，也不提供共享文件历史的事务语义，见 [Snapshot](../04-agent-sandbox/snapshots.md)。

本书固定示例 `project_manifest.py` 只支持有限文本文件。每个文件包含：

```json
{"path":"src/calculator.py","version":2,"sha256":"<64位内容摘要>","content":"..."}
```

Manifest ID 由有序的 path/version/sha256 元数据求摘要。紧凑的内容寻址 manifest ref 又是存储对象的摘要；二者分别用于执行绑定和对象存储。文件版本改变但字节不变，blob ID 可保持不变，manifest_id 和 ref 则会改变。这样存储去重不会抹掉版本语义。真实系统还须绑定 workspace_id、租户、父版本、模板 digest 和发布状态。本例不是通用文件系统或完整 Git 替代实现。

## 2. 写入冲突：为何只比较一个文件版本还不够？

设 V0 具有两个文件 x=1、y=1。A 修改 x，B 修改 y。每个任务从 V0 产生候选 VA、VB。如果 A 的候选先推进 head，B 仍按 V0 整体覆盖，x 的修改消失。即使 B 只写 y，A 的修改仍可能改变 y 的语义或测试前提。文件不重叠不等于跨文件业务不冲突。

![Workspace 并行分支](/diagrams/workspace-versions.svg)

图 5-2：两个任务基于同一个旧版本构造候选，只有允许条件发布的候选先成为新 head；另一个需要重新分析或合并。

最保守的正确契约是全 snapshot compare-and-swap：

```text
publish(W1, expected_ref=V0, candidate=VA)
  succeeds iff current_head(W1) == V0
```

若 B 的 expected_ref 同样为 V0，读取到当前 head=VA 后必须拒绝。可选择重新基于 VA 计算变更，或进行三方合并；无论哪种，一旦生成最终新版本 VM，旧候选的测试不能自动作为 VM 验收证据。

文件级版本和内容摘要还有独立价值：当 head 已匹配时，可进一步检查改动是否仅涉及允许的路径、是否准确观察到旧内容、每一项是否只推进一个版本。全局版本减少并发时的乐观合并机会，却换来简单可解释的输入语义。文件级合并提高并发性，需要额外考虑 read set、跨文件约束和最终测试。

## 3. 读真实实现：对象准备、权威 head、结果导入

固定基线 [reference/manifest_diff.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/manifest_diff.py) 中 `apply_diff(base,current,changes,allowed_paths)` 先验证完整依据：

```python
validate_manifest(base); validate_manifest(current)
if base["manifest_id"] != current["manifest_id"]:
    raise ValueError("stale input manifest")
```

每项 change 含 path、expected_version、expected_sha256、新 content 和 sha256，拒绝未知路径、重复项、旧版本、错误摘要；最后用新的文件列表生成 manifest。此过程是内存中的全部校验，并不原地修改输入。示例仅允许指定路径的新增/修改，不支持删除或任意递归扫描。

[SandboxPool.publish_head](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/sandbox_pool.py) 则在 SQLite manager 事务内核验有效资源租约和 expected_ref，写入 content-addressed 对象，再核验 owner，推进权威 head。它禁止模型修改保留的报告路径及文件删除，确保已修改文件版本恰好加一。对象写入与 SQLite 不在同一个原子存储域，因而存在一个关键窗口：

| 故障窗口 | 可见事实 | 恢复策略 |
|---|---|---|
| blob/manifest 未完全准备 | 当前 head 不变 | 继续校验同一候选依赖 |
| 新对象存在，head 更新未提交 | 只有未引用对象，旧版仍是权威 | 不当作新版本；核对后可重试条件发布 |
| head 已提交但本地安装失败 | 已发布版本可独立查询 | 重建正确目录，不重复推进历史 |
| 报告取得后 head 已被别人更新 | 报告仍属于旧输入 | 不作为当前版本通过证明 |

因此垃圾回收要保护已提交的历史根、活跃 lease 及在途候选；不能仅凭「未被当前 head 引用」立刻删除对象。发布后的本地物化也应使用临时 staging 与可验证安装，不能将写到一半的目录当作可执行环境。而本例 `materialize` 仅保证输入经校验并要求初始目录为空，不提供崩溃时多文件安装原子性。

### 3.1 为什么执行结果不应成为一条自由 diff？

真实工具返回可能来自不可信执行环境。它不能随意声明「更新所有文件」，更不能把目录中碰巧存在的密钥或者日志整体导入历史。应该限制输出路径、大小、内容格式与执行身份。在参考工程中，固定测试只生成 reports/test-results.json；回执必须绑定原 operation、Journal 身份、输入 digest、完成状态和实际结果。

`import_execution_report` 的核心约束：

1. 校验当前有效 lease。
2. 查 import ledger 是否已提交过 (resource_id, operation_id)；如果是且 base_ref 相同，返回历史已提交 ref，不再推进当前 head。
3. 当前 head 必须等于执行的 base_ref。
4. 查询原 Journal 的完成结果，核对 input digest、manifest_id、suite、exit code 及允许的 artifact 路径。
5. 生成新 manifest，检查所有权后，在同一 SQLite 事务中更新 head 及 import ledger。

![图 5-3：报告绑定输入版本，导入结果不覆盖后来的 head](/diagrams/v3-workspace-report.svg)

图 5-3：V1 测试结果可证实 V1，但不能证明 V2；新的报告仅在执行输入还是当前 head 时可提交。重复导入仅返回原提交记录。[查看原图](/diagrams/v3-workspace-report.svg)。

一个已经导入的报告仍引用执行输入 manifest_id，并非包含该报告之后生成的新 manifest_id。UI 必须能通过此引用追溯实际运行的版本，而不是把当前头（含报告）和测试输入错误地当作同一个不可变对象。

## 4. 真实实验：修复两文件项目，再验证发布

此前 R1 最小循环只修一个 add.py。这里使用现有固定两模块合成项目（calculator.py 和 adjustment.py），让真实执行结果与文件历史一起演化。

```bash
python reference/smoke_sandbox_pool.py
python -m unittest discover -s reference -p test_project_runner.py -v
python -m unittest discover -s reference -p test_sandbox_pool.py -v
```

Darwin arm64、Python 3.12.15 本机实际输出节选：

```text
ready -> leased <random resource_id>
FAIL combine(2, 3, 4): got 3, expected 9
1/4 passed
PASS combine(2, 3, 4): got 9, expected 9
4/4 passed
head report version 2 status passed
old lease fenced; fresh journal verified
```

先发布 V1（calculator 版本 1 错误），执行测试，导入失败报告；在含旧报告的当前版本上发布修复（calculator 版本 2），用新的 operation ID 执行，导入第二份报告。过程的每个业务版本均有独立 manifest_ref。本次 7 项 project runner 与 15 项 SandboxPool 测试实跑通过，包括：

- 完整 materialize 后逐字节校验，非空目录拒绝。
- 文件路径越界、重复、碰撞、摘要不匹配被拒绝；结果中的路径、摘要或输入身份被修改也被拒绝。
- head 已更新时旧报告导入失败，head 保持新值。
- 注入 SQLite trigger 令 import ledger 的 INSERT 失败，验证 head 更新事务回滚；移除触发器后按同一操作和输入成功提交。
- 历史报告重复导入返回原 ref，不修改当前 head；真实固定测试由 1/4 至 4/4。

这是本机真实小项目算术测试子进程，不是任意用户代码执行的内核安全证明。该 LocalProjectDriver、CAS 和 SQLite 事务在同一宿主，尚未验证分布式合并、对象存储条件写入、机器失联或实际 LayerFS 部署。上一章的双目录部分对象恢复实验说明另一个独立的依赖完整性问题。

## 5. 对照 LayerFS 的 Capture / Publish / Install

[LayerFS 固定版本研究](../../projects/layerfs.md)（ccdf52584ed8…）的 workspace commit 路径展示了三段设计：

- Capture 封存当前 generation 的写入边界，同时可以打开下一 generation。
- Publish 在共享历史上核对 head、处理合并，并记录真实提交。如果候选和当前实时变化重叠，则可能拒绝。
- Install 将已发表的历史版本安装为本地工作区的新基线。失败时要保留有待处理的状态，不可假设共享历史未发布。

这比复制整个实时目录更贴近真实并发系统。它不表示所有 LayerFS 后端已完成 crash consistency 或跨机器验证；固定版本的限制包括 source-only 发行、部分门禁未运行，需根据具体平台再确认。

可选实现包括 Git worktree/commit、按目录的不可变快照、CoW 分层文件系统、分布式提交 Store。最简单的方案能在明确 R1 的内容范围内可靠复现时，先不为跨设备持续进程引入完整 VM。规模化后再按读取、写入、分支、合并、保留期与恢复数据量验证收益。

## 6. 练习

1. 构造 A 修改 calculator，B 修改 adjustment 的候选。让 A 发布后尝试 B 的旧 expected head；即使路径不重叠，解释拒绝的正确性，再设计三方合并与最终测试。
2. 改变结果的 manifest_id 或 artifact path，运行现有结果校验测试，观察失败。为什么测试日志字符串「PASS」不是可接受的唯一证据？
3. 注入在对象创建完成、head 更新之前的故障；列出可见对象和当前 head，设计最小保留期与引用保护，使 GC 不与正在进行的发布冲突。
4. 为最终交付生成 manifest_ref、diff、operation/execution ID、输入 manifest_id、退出码及日志引用。用户即使已回收原 Sandbox，也应能获得实际经过验收的版本。

[Workspace 基础](./workspace.md) · [上一章：Snapshot](../04-agent-sandbox/snapshots.md) · [下一章：远程执行](./remote-execution.md)
