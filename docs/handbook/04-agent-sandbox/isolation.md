# 4.1 Sandbox 隔离：从系统调用到虚拟机边界

> V3 正文 · L1 威胁模型与配置推导；L2 Linux 5.15 文档及 gVisor / Firecracker 官方资料（2026-12-29 查阅）；L3 固定 reference DockerBackend；L4 本机 Darwin POSIX 子进程反例。Linux 容器与 VM 隔离尚未在本机实跑。

R1 的 Harness 已经能够执行固定补丁并验证测试；远端执行也有独立 operation ID、回执和接管机制。如果我们现在把测试工具扩展为运行用户仓库中的任意测试文件，模型生成的代码就不再是可信程序。即使工具只能执行 unittest，测试文件本身仍可读文件、访问网络或产生子进程。

假设为每个用户创建一个目录，并将子进程的 cwd 设为该目录。我们可以声称不同租户互相隔离了吗？

## 1. 从一个安全、可复现的反例出发

创建两个合成文件：workspace/input.txt 与同一临时目录下的 neighbor.txt。只启动一个普通 Python 子进程，cwd 指向 workspace。该子进程使用相对路径 ../neighbor.txt，能读取我们自己明确创建的邻居文件。没有涉及任何真实用户文件。

运行：

```bash
python examples/v3_isolation_probe.py
python -m unittest discover -s examples -p test_v3_isolation_probe.py -v
```

本机 Darwin 27.0.0 arm64、Python 3.12.15 实跑。第一组仅显式传入合成环境变量 MINIAGENT_EXAMPLE，第二组传入空环境，第三组还将子进程自身的文件描述符 hard/soft limit 设为 32，尝试最多 64 次打开 /dev/null，所有描述符在 finally 关闭。

实际输出的核心数据：

| 配置 | 工作区文件可读 | 邻居 fixture 可读 | 合成环境变量可读 | 描述符限制 |
|---|---|---|---|---|
| cwd + 显式环境 | true | true | true | 未测 |
| cwd + 空环境 | true | true | false | 未测 |
| cwd + 空环境 + RLIMIT_NOFILE | true | true | false | EMFILE，成功打开 22 个，新描述符上限设为 32 |

打开次数会随进程已有描述符和平台配置变化；断言只要求在 64 次有限尝试内受到限制，不要求精确 22 次。这里改变的仅是合成子进程资源限制，不修改宿主设置，也不启动网络或容器。

我们由此得到三个互不替代的结论：

1. cwd 决定相对路径起点，不是文件访问安全边界。
2. 清除环境变量不代表不能访问其他资源，也不代表真实秘密不曾通过文件、已打开的 FD、网络代理传递。
3. 限制文件描述符数量并不约束进程可以打开哪一个文件。

![图 4-1：三个独立约束与同一进程访问路径](/diagrams/v3-isolation-probe.svg)

图 4-1：所有文件都由实验临时生成。空环境移除合成变量，描述符数量限制产生 EMFILE，但文件路径仍然可达。[查看原图](/diagrams/v3-isolation-probe.svg)。

这不是以攻击性探测验证生产租户隔离，而是一个控制实验，反驳「子进程 + cwd 就是 Sandbox」这一足够普遍的错误假设。

## 2. Linux 是如何对每次系统调用实施约束的？

一个进程执行 openat、connect、clone 等系统调用时，内核为当前调用者解析资源身份、检查权限并分配对象。所谓 Sandbox，是把进程实际可获得的能力约束为某个明确的集合，而不是在 Harness 的 prompt 中要求进程自律。

假设运行 R1 的测试需要读取 /workspace/src、写 /tmp、执行 Python，但不需要访问平台私钥、Docker daemon 或任何外部网络。我们必须分别限制：

| 约束 | Linux 机制 | 该机制不自动保证 |
|---|---|---|
| 进程能看到什么 | mount、PID、network 等 namespace | 已继承的 FD 自动失效，或新 mount namespace 自动隐藏所有宿主挂载 |
| 进程身份与特权 | UID/GID、user namespace、capabilities、no_new_privs | rootless 即绝对安全 |
| 可调用的内核接口 | seccomp filter | 自动理解任意文件路径的访问策略 |
| 能访问哪些对象 | 文件权限、只读挂载、LSM、网络策略 | CPU、内存、进程数量足够 |
| 消耗多少计算 | cgroup v2 的 cpu、memory、pids 等 controller | 读到的对象都经过业务授权 |

各 namespace 具有独立语义。mount namespace 隔离挂载树视图，需要实际构造可见根文件系统及挂载传播策略。PID namespace 改变进程编号和可见关系，要配套正确的 /proc 视图；network namespace 提供独立网络栈，仍可能通过配置的网卡、路由或代理访问外部。user namespace 将 namespace 内 UID/GID 映射到外部身份，不授予全局 root 权力，但内核仍必须处理系统调用。

capabilities 把特权分开；no_new_privs 限制 execve 带来的新增权限，并非移除当前已有权限。seccomp 可按系统调用及其直接参数进行过滤，但不能简单按用户态指针所指的任意路径内容实现文件授权。还要处理进程已经持有的对象：仅改变路径视图，打开过的文件描述符仍可能提供访问。环境、继承 FD、挂载、网络和身份必须同时检查。

cgroup v2 在树状资源边界中进行约束和计量。例如 cpu.max 的配额按周期控制 CPU 时间，memory.max 限定内存用量，pids.max 限定任务数量；资源耗尽的实际返回和 OOM 行为仍需依据目标配置确认。这里的文件和参数由宿主可信管理进程负责，不能让租户代码任意修改自己的约束。

可查阅 [Linux namespaces 手册](https://man7.org/linux/man-pages/man7/namespaces.7.html)、[Linux 5.15 cgroup v2 内核文档](https://www.kernel.org/doc/html/v5.15/admin-guide/cgroup-v2.html)、[seccomp 系统调用](https://man7.org/linux/man-pages/man2/seccomp.2.html)。这些是定义机制的资料，不能替代实际部署检查。

## 3. 容器、用户态内核、VM 的调用路径有何区别？

![图 4-2：三类隔离机制的系统调用路径](/diagrams/isolation-boundaries.svg)

图 4-2：普通容器应用的系统调用进入宿主内核；用户态内核为应用提供 Linux 系统调用语义；VM 中应用的系统调用进入独立 guest kernel。三者都还需要受信任的宿主实现。

### 3.1 普通容器：共享宿主内核

普通容器不是一个独立内核；namespace、cgroup、mount、权限与 seccomp 等组合成进程的实际约束。容器内 root 是否对应宿主 root 取决于 user namespace 和运行配置。在默认隔离策略之外开放特权、宿主设备、敏感挂载或 daemon socket，会引入不受原文件路径模型控制的强大能力。因此决定隔离结果的是最终配置，而不是 Docker 这个名称。

### 3.2 gVisor：应用系统调用语义由用户态内核提供

gVisor 的 Sentry 实现应用所需的 Linux 内核语义，缩小用户程序直接暴露给宿主系统调用接口的范围。Sentry 自身仍使用并受宿主机制约束，Gofer 等组件处理允许的宿主资源访问，具体路径取决于配置及版本。兼容性和性能不能由普通容器推导；Coding Agent 的 PTY、编译、包管理、文件监听、浏览器及特殊系统调用需要实测。

参考 [gVisor Security Model](https://gvisor.dev/docs/architecture_guide/security/) 与 [Introduction](https://gvisor.dev/docs/architecture_guide/intro/)。这里讨论它的安全目标，不是任意配置下的安全认证。

### 3.3 MicroVM：独立 guest kernel 与虚拟设备

Firecracker 等 VMM 使用 KVM 运行独立 guest kernel。用户代码的系统调用通常由 guest kernel 处理，宿主侧还需要信任虚拟化层、VMM、设备实现、宿主内核与控制面。虚拟磁盘、网络和其他允许的接口是跨边界通道，外部管理 API 不能暴露给运行用户代码的实例。Firecracker 的设计文档明确将出站流量过滤留给宿主网络层，VMM 不是完整防火墙。

一个实际 MicroVM 至少需要 guest kernel、rootfs、虚拟设备、网络配置、资源约束和受控管理接口。独立 kernel 并不自动解决 side channel、凭证代理、镜像来源、网络授权与数据删除。应按威胁模型验证，而不是把隔离级别当作品牌排名。

进一步参阅 [Firecracker Design](https://github.com/firecracker-microvm/firecracker/blob/main/docs/design.md)。快照还会将 guest memory、设备状态、磁盘关系纳入恢复边界，下一节 [Snapshot](./snapshots.md) 继续展开。

## 4. 把隔离决策落实到一份真实配置

本书 [reference/docker_backend.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/docker_backend.py) 的 DockerBackend 是可信宿主进程中的适配器，创建固定命令容器。它要求本地不可变 image ID，拒绝默认拉取其他镜像。源码 create() 的关键配置包括：

```text
--pull never
--network none
--read-only
--cap-drop ALL
--security-opt no-new-privileges:true
--pids-limit 32
--memory 128m --memory-swap 128m
--cpus 0.5
--user 10001:10001
--tmpfs /tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777
--mount type=bind,source=<trusted-input>,target=/workspace,readonly
```

这种约束属于特定工作负载：测试输入只读、程序输出走受控日志，命令由 allowlist 决定。它不支持在容器内随意安装依赖、控制浏览器或持久修改源码；这些需要另行设计授权文件路径、网络和可写版本。tmpfs 不是唯一可写内核资源，noexec 也不是阻止任意代码执行的万能开关。

关键观察是 Docker daemon socket 只在可信 Host adapter 中使用，不被挂载给执行容器。若把管理面 socket 直接作为用户工具文件交给不可信程序，调用者就可能对宿主 daemon 发出管理请求；只读 rootfs 不会自动限制该 RPC 的真实权限。

在实际 Docker 环境中，[test_docker_commands.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/test_docker_commands.py) 的 test_actual_unittest_output_and_isolation 同时检查容器程序内的实际行为和宿主 inspect 的有效配置：非 root UID、缺少 daemon socket、只读 workspace、无指定敏感变量、固定挂载列表、资源限制和 NetworkMode。它不是「配置参数存在所以测试通过」的替代品。另有真实 supervisor 退出、命令输出续接、超时与取消等验证。

在专用已授权 Linux/Docker 实验宿主中，按 [Docker command provider 实验](../12-hands-on/production-command-provider.md) 先构建本书固定镜像并取得不可变本地 image ID，再运行相应测试。**本次 Mac 环境没有 Docker CLI，也未接触真正 Linux 5.15、gVisor、KVM 或其他供应商；本机只完成了第 1 节 POSIX 对照实验。** 仓库 CI 具备 Docker 测试步骤，最终 PR 需实际观察这些检查是否成功。

## 5. 面向生产的验收矩阵

| 目标 | 应证据化的实际结果 | 不能用来代替 |
|---|---|---|
| 文件范围 | 使用合成独立目录、读写应许/拒绝路径 | cwd 等于 workspace |
| 凭证不可见 | 只用合成 token，多种暴露渠道均不可读 | 环境变量列表里没有指定名称 |
| 网络边界 | 授权测试目标可达，明确禁止的合成目标不可达 | DNS 查询失败或网络名称 |
| 资源公平 | 受控 CPU/内存/进程边界与退出结果有实际记录 | 仅声明 limits |
| 生命周期清理 | 退出后进程、挂载、路由、权限、产物符合保留策略 | create/delete HTTP 成功 |

针对 Linux 5.15，应记录实际 kernel、发行版补丁、架构、cgroup 模式、KVM 可用性、文件系统及所选固定运行时版本。逐条校验系统调用、网络、资源上限、设备、快照兼容性。不能由 /dev/kvm 存在推断 VM 一定能启动，也不能用一个冷启动时间作为安全结论。

## 6. 练习

1. 运行本章的三组 POSIX 对照，解释哪项观测可以证明资源限制奏效、哪项反驳文件隔离。不要拿真实其他用户目录作为输入。
2. 给 R1 增加依赖安装步骤，设计最小网络代理与写入目录。分别列出允许、禁止、仍需实跑的行为。
3. 对固定 Docker 配置设计两组正/负路径：允许读取合成输入、允许写临时目录；不允许读取未挂载的合成邻居。解释为什么宿主 inspect 和容器内部行为缺一不可。
4. 对相同 R1 工作负载选择普通容器、gVisor、MicroVM。分别列出信任边界、兼容性门禁和实际性能测量计划，不把理论隔离模型替代生产验证。

现在我们已经能问清执行进程究竟拥有什么权限。下一章将解决环境和租约怎样被创建、认领及安全回收，而不把某个 Pod ID 混同于长期任务身份。

[下一章：Sandbox 生命周期](./lifecycle.md) · [快照与恢复](./snapshots.md)
