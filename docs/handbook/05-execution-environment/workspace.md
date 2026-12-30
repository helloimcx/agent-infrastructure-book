# 5.1 Workspace：名字、文件接口与共享文件树

> V3 正文 · L2 Linux 文件系统与路径解析文档；L3 固定 WorkspaceStore、ProjectRunner、LayerFS 2.0；L4 POSIX 临时树真实符号链接反例及有界读取实验。没有运行 OverlayFS 挂载、生产跨节点文件系统或 PostgreSQL 集成测试。

在 R1 修复任务中，Agent 先读取 `src/calculator.py`，然后修改两个字节，把减法变成加法。若实际执行的 Sandbox 删除后，这次修改也随之消失，Runtime 对 Run 的持久化就失去了一半意义。反过来，一味保留 Sandbox 会造成资源不可回收，也不能解释其他节点或另一个 Agent 如何访问同一份成果。

还有一个更隐蔽的问题：如果 Agent 能打开任意路径，校验 `/workspace/` 前缀并不意味着实际读写发生在 Workspace 内。文件系统中的名字并不是文件对象本身。我们先区分逻辑资源与文件访问能力，再讨论如何组织这些数据。

## 1. 三个命名空间而非一个目录

一次操作可表示为：

```text
(tenant, workspace_id, base_ref, relative_path, operation_id)
```

前三项由可信 Runtime 绑定，不能让模型任意选择其他租户或替换当前版本；path 是文件树中的逻辑名字，operation_id 是本次修改的身份。物理路径（例如某节点上的 `/mnt/run-42/src/calculator.py`）只是当前执行环境对逻辑资源的映射。节点换掉后，前三项和 path 仍应可解析，不应把机器本地目录当成跨实例的权威资源。

需要分别处理：

| 解引用对象 | 示例 | 由谁控制 |
|---|---|---|
| 逻辑资源名 | W1、V1、src/calculator.py | Workspace 服务与授权 |
| 挂载布局 | 容器 /work 映射哪一个卷 | Sandbox 控制面 |
| 打开的文件对象 | 内核返回的 fd | 文件系统及进程权限 |
| 可交付的历史 | 已提交 manifest 和报告 | 版本服务及产物服务 |

文件 API 至少区分 list/stat、read、write、rename/delete、upload/download。read 指定历史版本时应返回该版本的字节、长度与摘要，而非最新文件；写入需明确预期版本（新建=不存在）以及是否允许覆盖。分页 list 也需要稳定视图，否则遍历一半时并发重命名会产生漏项或重复项。上传归档时限制解包总量、文件数、类型和目标路径，不能只有压缩文件大小限制。

对 R1 的简单教学系统，我们先选择有界的逻辑文本文件 API，而非给模型整个宿主 POSIX 空间。待需要编译、Git、交互应用等完整文件语义时，再引入受限挂载和远程执行。

## 2. 字符串合法不等于访问合法

假设 W1 的根目录与一个合成的相邻目录均由同一个实验用户拥有。W1 下的 `linked` 是指向相邻目录的符号链接：

![逻辑路径与对象解析](/diagrams/v3-workspace-path.svg)

图 5-1：字符串前缀通过，普通 open 的路径仍可跳到另一个目录；有界目录描述符逐级解析拒绝这个链接。这里的相邻文件完全由实验创建。[查看原图](/diagrams/v3-workspace-path.svg)。

路径语法是第一道约束，例如拒绝绝对路径、空段、`..` 和平台相关分隔符。但即使 path 每一段都合法，内核仍会解析符号链接。在校验后再 open 也存在竞态：另一执行者可以在两次操作之间更换目录项（TOCTOU）。只对最后一段加 `O_NOFOLLOW` 同样不够，中间目录就可能是链接。

[实验源码](https://github.com/helloimcx/agent-infrastructure-book/blob/500735eac477c029c3c28b2e0ee988e8fc306c5b/reference/v3_workspace_path.py) 用可信、稳定根目录的描述符逐级读取，注意每级都需要确保目录且不跟随链接：

```python
flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
fd = os.open(root, flags)
for part in parts[:-1]:
    fd = os.open(part, flags, dir_fd=fd)
leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
               dir_fd=fd)
```

以上节选省略描述符关闭和路径验证，完整实现用 ExitStack 管理生命周期、fstat 确保是普通文件、循环读取至限额+1，超限即拒绝而非返回不完整内容。这里特意没有把它称作安全 Sandbox：根及其父目录由监督器创建并保持稳定，不允许不可信的目录搬移、挂载替换、硬链接或任意设备文件。不可信用户若有更大的文件系统变更权限，直接沿描述符走访并不自动保证对象从未迁出根。Linux 的 [openat2(2)](https://man7.org/linux/man-pages/man2/openat2.2.html) 提供内核级解析约束（Linux 5.6 起），可按策略选择 RESOLVE_BENEATH、RESOLVE_NO_SYMLINKS 等，仍需配合挂载边界、用户身份和资源限制。禁止所有链接也可能破坏真实工程依赖，因此应由能力策略选择解析语义，而不是盲目复制示例。

实际运行（Linux x86_64，Python 3.12.16，本机临时目录）：

```bash
python3 reference/v3_workspace_path.py
python3 -m unittest discover -s reference -p 'test_v3_workspace_path.py' -v
```

```json
{"lexical_prefix": true, "ordinary_read": "neighbor-fixture", "safe_read": "workspace-fixture", "ancestor_link_refused": true, "leaf_link_refused": true}
```

2 项测试通过，包括非法路径、目录以及超限拒绝。这个实验操作的是真实文件系统，不涉及其他用户文件、并发目录改名或拿到内核隔离权限；没有运行 openat2、mount namespace 或任意代码攻击测试。

## 3. 用数据库表示有界逻辑文件：把写入与操作账本放在一起

对于 R1，存在更简单而且很重要的一种方案：根本不把模型提交的 path 解释成 OS 路径。[固定源码 workspace_store.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/workspace_store.py) 把文本历史建模为：

```text
workspace_revisions(run_id, path, version, sha256, content, operation_id)
主键 = (run_id, path, version)
```

[workspace_tools.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/workspace_tools.py) 定义三种能力，严格校验参数、最大 2048 UTF-8 字节、最多 16 个文件及 129 个版本的教学上限；`workspace_check_python` 只用 AST 做语法检查。这不是能执行 Python 的能力：语法正确的程序运行时仍可能失败。

`WorkspaceContext.read` 在 run_id 与 path 下选择指定 version 或最新版本，write 的关键逻辑为：

```python
current = self.read(path)
version = current["version"] if current else 0
if version != expected:
    return {"ok": False, "error": "version_conflict",
            "path": path, "current_version": version}
# 检查版本和文件数量上限后，为新版本写入不可变历史
```

**限制条件不能省略**：这里的 read→insert 处于 `WorkspaceStore.execute_local` 的外层数据库事务中，且先由 `_owned` 校验并锁定 Run 行。它不是在任意并发条件下都成立的裸 read-then-write。dispatch 插入版本之后，更新操作 output、写入事件、推进 checkpoint，一次事务提交。若打断在 dispatch 与 ledger 之间，事务回滚，替换 Worker 不会把未提交内容误认为已完成。与[外部 Provider 的未知回执](../03-agent-runtime/durable-execution.md)不同，所有权威效果就在同一数据库，不需要远程对账。

已实跑以下标准库测试 4 项（包括路径语法、UTF-8 字节限制、语法检查不执行代码、版本冲突及参数摘要）：

```bash
python3 -m unittest discover -s reference -p 'test_workspace_tools.py' -v
```

真正的 PostgreSQL 事务、旧 lease、两次基于 version=1 的写入只允许第一项成功，见 `test_workspace.py` 与 CI 的 workspace-compose；本轮云环境没有 PostgreSQL 及 Docker CLI，不能把这些断言算作本轮运行结果。读者可按[Workspace 实验](../12-hands-on/durable-workspace.md)的 Workspace 实验配置实际数据库。全树跨文件的 head 提交属于下一章，不要把这里的单文件 version 当成整棵树的版本。

## 4. 为什么还要用分层文件系统？

把 10 GiB 的工程及依赖完整复制给 N=20 个独立 Sandbox，忽略压缩和文件系统去重，需要大约 200 GiB 数据；若共享只读 base 10 GiB，每个 Workspace 实际独占数据 200 MiB，理想数据量约 13.9 GiB。这个量级推导不含元数据、容器镜像、读写缓存和 GC；它不是任何具体产品的基准测试。

Linux [OverlayFS 文档](https://docs.kernel.org/filesystems/overlayfs.html) 描述 lower/upper/work 的合成视图。设 lower 有两个文件 a 和 b，upper 最初为空：

| 操作 | 逻辑结果 | 通常需要维护的 upper 信息 |
|---|---|---|
| read a | 读 lower 中的 a | 无 |
| write a | 私有修改，不改变 lower | copy-up 后的 a |
| delete b | merged 视图中 b 消失 | whiteout 隐藏 lower 中的 b |
| 创建 c | merged 增加 c | 新文件 c |

这里最值得注意的是删除标记也是状态。一份上层目录只有 a 和 c，如果复制时忽略 whiteout，把它在相同 lower 上恢复，b 就会重新出现。Opaque directory 则可隐藏整个 lower 对应目录的子项。真正的 copy-up 粒度取决于实现和挂载选项；首次仅改变一个字节也可能复制整个大文件，200 MiB「逻辑变化」不等于 200 MiB 物理变化。对大小 S 的单文件，若完整 copy-up 的读写吞吐分别为 B_r、B_w，至少需要读取和写入 S 的数据量；无法仅靠减少容器创建操作消除这个成本。

分层布局与历史提交是两个问题：upper 是活的执行状态，不一定是可供其他节点消费的一致版本。LayerFS 2.0 的固定源码[研究](../../projects/layerfs.md)将 capture、publish、install 分开；发布一份已捕获的快照时，不能把捕获之后的写入悄悄归入那个版本。共享 base、独立 upper 和可移植的版本对象彼此正交。

| 方案 | 优势 | 关键代价/边界 |
|---|---|---|
| 数据库逻辑文本 | 与操作账本同事务，历史查询简单 | 不提供 POSIX、二进制依赖或原生工具 |
| 独立目录/卷 | 普通工具无需适配，最直观 | 拷贝、空间、迁移及隔离成本 |
| Git worktree | 源码分支、提交历史和合并成熟 | 不覆盖全部依赖、忽略文件、浏览器状态 |
| OverlayFS/reflink | 快速建立写时复制视图 | copy-up/底层限制、活视图需另行提交 |
| CAS/Manifest | 可校验、可迁移、可重复引用 | 对象 GC、权限、元数据提交复杂度 |

即使在本地文件接口中也须区分原子替换与持久化。先在同一目录写临时文件，再 rename 是避免读到半文件的常见办法；并发修改仍需自己的版本前置条件，且机器掉电后的保证需依据目标文件系统的文件/目录同步契约，不能把 rename 成功当作断电实验通过。

## 5. 练习与下一步

1. 在实验临时树中去掉逐级目录打开，只给最终文件加 O_NOFOLLOW，验证中间级符号链接仍能读取合成邻居。不要在用户实际工程执行。
2. 计算 20 个分支各首次修改同一个 3 GiB 大文件时，假设完整 copy-up，独占增加量为何远超单字节逻辑变更；说明稀疏文件、reflink 会改变哪些假设。
3. 对 R1 的本地编辑说明哪个事务能消除文件版本与操作结果之间的未知窗口；若改成独立文件服务，为何该结论不再成立？

下一章实现 [Workspace 版本与报告交付](./workspace-versions.md)：让每次真实测试看见精确输入，并拒绝将旧结果导入更新后的权威版本。

资料（2026-12-29 查阅）：Linux [openat2](https://man7.org/linux/man-pages/man2/openat2.2.html)、[openat](https://man7.org/linux/man-pages/man2/openat.2.html)、[OverlayFS](https://docs.kernel.org/filesystems/overlayfs.html)；上面的代码路径固定至既有基线 3a8cb5a，新增实验随 V3 分支发布。
