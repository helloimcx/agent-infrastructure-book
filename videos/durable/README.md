# Agent 持久执行：如何在故障后恢复任务

[课程正文](../../docs/handbook/03-agent-runtime/durable-execution.md) · [旁白稿](script.txt) · [操作账本实验](../../docs/labs/durable-recovery.md)

本片长约 6 分 58 秒，共 10,025 帧。前半段用四条事件演示重放，再遮住最后一条，让读者根据剩下的证据判断仓库是否发货。后半段分别演示按号查询、同键重试和人工核对。结尾将同一个判断迁移到邮件服务。

## 读图与镜头设计

全片使用同一组颜色和组件。青色表示当前读取或确认的内容，金色强调检查点、租约归属或待确认的条件，珊瑚色标记冲突和拒绝。存储分层、事件槽与租约滑块都是教学示意，不能据此推断数据库的物理布局或调度器内部实现。

- [lesson.py](lesson.py) 负责系统全景、操作账本、出库、接管、事务、实验和邮件练习。[replay_scene.py](replay_scene.py) 负责事件流的特写及缺少回执时的分支。
- [studio.py](../engine/studio.py) 共用模型、排版、状态字段、操作路径和代码高亮。[system.py](system.py) 让 Bob 渲染系统环绕、存储分层和包裹出库序列。[lease.pipe](lease.pipe) 中的金色滑块指向本次执行者，只有新租约生效后才能按新代次提交。
- [film.py](film.py) 负责章节、时间码、字幕和编码。[mix.py](mix.py) 沿用同一套镜头时长，在保存、交接、出库和回执提交处加入机械提示音。

## 单独生成 80 秒样片

从本目录执行以下命令。已有完整课程 MP4 时，无需下载语音模型。默认从 02:06 取音频，样片使用独立进度条，在 build/replay.mp4 输出。此文件用于审片，站点只发布一份完整课程。

```sh
python3 ../engine/render.py
python3 film.py sample
```

[共用渲染目录](../engine/) 中，timeline.pipe 描述事件槽、读头、灯和快照标记，render.py 调用 Bob 生成 780 帧基础镜头、282 帧快速动作补帧及 144 帧缺少回执的分支。cues.py 以旁白句子为单位安排提示音和状态更新。hardware.flac 是 Sound 生成的机械点击声。reader.py 负责相机帧采样、背景、标题和字幕。

[重放逻辑](replay.py) 使用纯函数更新内存，不连接仓库。运行 `python3 replay.py` 对比完整历史、检查点和从检查点恢复的结果。教学代码只做基本版本、任务标识和序号校验，假设有可信的完整日志可回退。2026-12-26 在本地 Python 3.9.6 环境得到以下结果。

```text
State(seq=4, run='R7', plan='普通快递', operation='#07', receipt='S42')
State(seq=2, run='R7', plan='普通快递', operation='', receipt='')
State(seq=4, run='R7', plan='普通快递', operation='#07', receipt='S42')
```

运行 `python3 -m unittest test_replay -v` 检查重放路径、未决状态、事件序号、快照回退和网页时间轴。

## 复核实验

在本目录执行 `python3 experiment.py`。脚本直接导入仓库的 `examples/durable_recovery.py`，在临时目录创建 SQLite 数据库。每次关闭账本再打开，始终复用同一个模拟服务。2026-12-26 本地运行原始输出如下，每行记录返回值或异常类型、累计调用数、去重后操作数。

```json
[["SimulatedCrash", 1, 1], ["accepted:book", 2, 1], ["ValueError", 2, 1]]
```

参数依次为同键 `t1/R7/07` 配 `book` 并注入中断、同键配 `book` 正常重试、同键配 `other`。三次都设 `retry_safe=True`。影片读取脚本的运行结果。真实网络、并发接管、仓库查询和两笔事务均为教学示意，未被本实验验证。

## 用现有音轨重建

制作环境为 Apple Silicon、macOS、Bob 1.3.1（Metal）、Python 3.9.6、Pillow 11.3.0、FFmpeg 7.1（libx264）。字体使用系统的 Hiragino Sans GB和 Menlo。仓库全量测试另用 CI 对应的 Python 3.12。

从本目录执行以下命令。临时文件放在被忽略的 build 目录中。

```sh
sh render.sh
python3 film.py preview
python3 check_layout.py
python3 film.py
```

1. Bob 以 studio.pipe 的灯光渲染物体和旋转序列。system.py 将 Worker、存储和仓库放在同一个三维场景，渲染 97 帧相机环绕镜头、121 帧存储分层镜头、96 帧出库镜头。lease.pipe 另生成 96 帧交接镜头。
2. film.py 用 Pillow 合成模型、时间线、伪代码和字幕。preview 输出四张分镜表 build/check0.jpg 至 build/check3.jpg，同时更新封面和两份 WebVTT。check_layout.py 在每句开头、中间及结尾共取五帧，核查文字边界、重叠和接管后的状态。
3. 完整模式写入八个 MP4 章节。如果 build/mix.wav 不存在，会从仓库原有的 durable-execution.mp4 复制音轨。确认新视频编码成功后才覆盖原片。产物位于 docs/public/videos。

## 重新制作中文旁白

在隔离环境里使用 numpy 2.0.2 和 sherpa-onnx 2.0.4。模型为 [Kokoro v1.1-zh 的 ONNX 包](https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_1.tar.bz2)，归档 SHA-256 为 `b78e1ac42b852e839cceaafbe88f66806bf5860992d1d7b9a3f2ad1198427aed`。模型文件不入库。片头、片尾使用 Sound 为本课程生成的原创器乐，score.flac 保存单声道混音素材。

```sh
python3 voice.py /path/to/kokoro-multi-lang-v1_1
python3 mix.py
python3 film.py preview
python3 film.py
```

script.txt 每个非空行对应一个镜头。voice.py 对多音字单独处理发音，mix.py 按句长生成 frames.txt，给预测题留出思考时间。调整句长后需同步正文播放器的跳转时间。调整句数还要对齐 film.py 中的镜头编号。视频本身含中文字幕，播放器另提供可选的 WebVTT 字幕轨。
