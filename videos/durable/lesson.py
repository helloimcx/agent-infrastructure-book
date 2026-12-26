"""The visual narrative outside the event-reader close-ups."""

from math import cos
from engine.studio import Studio, span, ease, BLUE, RULE, CORAL
from engine.reader import TEXT, GOLD, AQUA, MUTED
from experiment import trace

rows = trace()


def storage(v, x, y, h, openness):
    v.obj(f"open_{round(120*openness):04}", x, y, h)


def depot(v, x, y, h, travel=0):
    v.obj(f"dispatch_{round(95*travel):04}", x, y, h)


def overview(v, i, u, t):
    if i == 0:
        v.header("Agent 基础设施", "03   /   AGENT RUNTIME")
        v.text(77, 258, "DURABLE EXECUTION", 39, AQUA, "lm", True)
        v.text(70, 381, "Agent 持久执行", 98, TEXT, "lm")
        v.text(75, 504, "如何在故障后恢复任务", 66, TEXT, "lm")
        v.rule(80, 800, 580, RULE)
        v.text(79, 647, "事件重放    /    检查点    /    幂等重试", 36, GOLD, "lm")
        storage(v, 1260, 441, 733, 0.65 + 0.35 * ease(u))
        return
    if i == 1:
        v.header("进程可以更换，任务进度可以保留", "DURABLE EXECUTION")
        v.worker(230, 385, 297, u > 0.38)
        storage(v, 800, 385, 440, span(u, 0.12, 0.6))
        v.worker(1370, 385, 297)
        v.flow(417, 397, 568, "保存", span(u, 0.04, 0.32), BLUE)
        if u > 0.44:
            v.flow(1031, 397, 1180, "读取", span(u, 0.48, 0.84))
        for x, s, c in [
            (230, "原进程" if u <= 0.38 else "进程崩溃", TEXT if u <= 0.38 else CORAL),
            (800, "已保存的进度", AQUA),
            (1370, "新进程接手", TEXT),
        ]:
            v.text(x, 642, s, 37, c)
        return
    if i in (2, 3, 4):
        v.header("恢复任务时，要回答两个问题", "RECOVERY")
        v.obj(
            f"reader_{round(294+166*ease(u)) if i==3 else (470 if i==4 else 245):04}",
            427,
            362,
            241,
        )
        depot(v, 1160, 345, 518, span(u, 0.18, 0.8) if i == 4 else 0)
        for n, (s, method) in enumerate(
            [
                ("任务执行到了哪一步？", "事件日志  +  检查点"),
                ("哪些操作可以安全重试？", "操作账本  +  幂等键"),
            ]
        ):
            x = 427 + 733 * n
            c = AQUA if n == 0 else GOLD
            v.text(x, 565, s, 41, TEXT)
            v.rule(x - 275, x + 275, 621, RULE)
            if i >= n + 3:
                v.rule(
                    x - 275,
                    x - 275 + 550 * (ease(u * 1.6) if i == n + 3 else 1),
                    621,
                    c,
                    3,
                )
                v.text(x, 686, method, 34, c)
        return
    topics = {
        5: "让 Agent 寄书并回复单号",
        6: "谁在执行任务？",
        7: "内存保存当前进度",
        8: "已提交的记录能跨越进程故障",
        9: "仓库独立处理发货",
        78: "日志还原状态，检查点缩短重放路径",
        79: "能否安全重试，取决于下游保证",
    }
    if i in topics:
        v.header(topics[i], "R7   /   SYSTEM" if i < 78 else "RECAP")
        if i == 7:
            v.worker(265, 397, 330)
            v.obj("memory", 785, 395, 215, True)
            for k, s in enumerate(["配送计划", "收件地址", "下一步动作"]):
                v.label(1300, 283 + k * 112, s, AQUA if u > k * 0.28 else MUTED)
            v.note("进程内存   /   RAM")
            return
        a, b = {
            5: (96, 48),
            6: (48, 16),
            8: (16, 48),
            9: (48, 94),
            78: (94, 48),
            79: (48, 8),
        }[i]
        v.obj(f"stage_{round(a+(b-a)*ease(u)):04}", 800, 383, 630)
        for n, (x, s) in enumerate(
            zip([363, 800, 1237], ["执行进程", "持久存储", "外部仓库"])
        ):
            active = {6: 0, 8: 1, 9: 2, 78: 1, 79: 2}.get(i) == n
            c = GOLD if n == 2 else AQUA
            v.rule(x - 139, x + 139, 610, c if active else RULE, 4 if active else 2)
            v.text(x, 666, s, 37, c if active else TEXT)
        return
    v.header(
        [
            "进程消失后，什么还在？",
            "第一层   启动新进程",
            "第二层   恢复会话",
            "知道目标，能推断出结果吗？",
            "第三层   恢复任务",
            "任务标识贯穿多次执行",
        ][i - 10],
        "R7   /   RUNTIME",
    )
    v.worker(307, 398, 360, i == 10)
    if i == 10:
        v.obj("memory", 795, 392, 189 * (1 - span(u, 0.13, 0.63)))
        if u > 0.62:
            v.text(800, 392, "内存已清空", 42, CORAL)
        storage(v, 1278, 380, 460, 0.2 + ease(u) * 0.78)
        v.note("持久存储中的记录仍然可用")
    elif i == 15:
        v.text(1040, 247, "Run ID   /   R7", 52, BLUE, mono=True)
        v.flow(777, 419, 1320, "R7", span(u, 0.23, 0.75), GOLD)
        v.text(777, 527, "执行 A", 35, MUTED)
        v.text(1320, 527, "执行 B", 35, AQUA)
        v.note("同一任务，不同执行进程")
    else:
        v.fields(
            655,
            254,
            810,
            [
                ("进程   /  Process", "可以执行代码"),
                ("会话   /  Session", "用户要求寄一本书" if i >= 12 else "尚未恢复"),
                ("任务   /  Run", "发货结果未知" if i >= 13 else "尚未恢复"),
            ],
            min(i - 11, 2),
            140,
            GOLD if i == 13 else AQUA,
        )
        v.note(
            [
                "进程恢复了执行代码的能力",
                "会话保留了用户的目标",
                "准备发货 ≠ 已经发货",
                "下一步取决于已确认的动作结果",
            ][i - 11],
            GOLD if i == 13 else AQUA,
        )


def record(v, i, u, t):
    v.header(
        [
            "让模型选定一个方案",
            "进程退出，原决定也丢了",
            "再次推理可能改变决定",
            "把已选方案提交到持久存储",
            "给逻辑动作分配稳定标识",
            "意图和参数一起保存",
            "意图记录了打算执行的动作",
            "先提交意图，再调用工具",
            "回执入账，动作完成",
            "复用已保存的单号",
        ][i - 16],
        "R7   /   " + ("MODEL" if i < 20 else "LEDGER"),
    )
    if i <= 19:
        v.worker(298, 395, 378, i == 17 and u > 0.4)
        if i == 17:
            v.obj("memory", 1134, 404, 240 * (1 - span(u, 0.2, 0.7)))
            if u > 0.68:
                v.text(1134, 404, "方案丢失", 46, CORAL)
        elif i == 19:
            storage(v, 1242, 396, 536, ease(u))
            v.flow(524, 392, 937, "保存方案", span(u, 0.18, 0.79), AQUA)
        else:
            changed = i == 18 and u > 0.47
            v.fields(
                671,
                249,
                785,
                [
                    ("地址", "东街 12 号"),
                    ("配送方式", "加急" if changed else "普通快递"),
                    ("模型调用", "第 2 次" if i == 18 else "第 1 次"),
                ],
                1,
                140,
                GOLD if changed else AQUA,
            )
        v.note(
            [
                "决策   /   东街 12 号，普通快递",
                "内存随进程消失",
                "同一个问题，可能得到不同的方案",
                "恢复时直接读取原方案",
            ][i - 16]
        )
    elif i in (23, 25):
        storage(v, 285, 392, 515, 1 - span(u, 0.05, 0.56) * 0.7)
        if i == 23:
            depot(v, 1267, 380, 551)
        else:
            v.worker(1274, 391, 357)
        v.flow(
            557, 395, 986, "发货  #07" if i == 23 else "单号  S42", span(u, 0.13, 0.83)
        )
        v.note(
            "已提交  →  允许发送"
            if i == 23
            else "读取 result  →  回复用户，无需再次发货"
        )
    else:
        fraction = {20: ease(u), 21: 1, 22: 1, 24: 1 - ease(u) * 0.75}[i]
        storage(v, 336, 388, 578, fraction)
        done = i == 24 and u > 0.44
        v.fields(
            690,
            217,
            780,
            [
                ("操作号", "T1 / R7 / 07"),
                ("参数摘要", "基于地址、方式和数量"),
                ("状态", "completed" if done else "pending"),
                ("发货单号", "S42" if done else "尚未确认"),
            ],
            {20: 0, 21: 1, 22: 2, 24: 3}[i],
            114,
            GOLD if i == 22 else AQUA,
        )
        v.note(
            {
                20: "租户 T1   /   任务 R7   /   发货动作 07",
                21: "更换进程时保留原操作号",
                22: "Intent   /   本地只有意图，外部结果仍未知",
                24: "Result   /   确认结果后持久化",
            }[i],
            GOLD if i == 22 else AQUA,
        )


def effects(v, i, u, t):
    v.header(
        [
            "可能一   请求还没有发出",
            "可能二   包裹已出库，回执丢失",
            "同一个 pending，两种外部状态",
            "外部副作用  /  Side Effect",
            "换用新号，可能重复发货",
            "仓库怎样认出同一次发货？",
            "去重需要下游保存处理结果",
            "第一次请求   处理并记录",
            "相同的键和参数   复用结果",
            "幂等  /  Idempotency",
            "去重由下游执行",
        ][i - 41],
        "R7   /   " + ("SIDE EFFECT" if i <= 45 else "IDEMPOTENCY"),
    )
    if i <= 44:
        storage(v, 287, 384, 436, 0.45)
        v.text(277, 613, "#07  pending", 33, GOLD, mono=True)
        for k, y in enumerate([267, 523]):
            if i == 41 and k or i == 42 and not k:
                continue
            c = AQUA if k else BLUE
            v.d.line((479, 395, 639, y, 974, y), c, 4)
            v.label(780, y, ["请求未发出", "已出库"][k], c)
            travel = span(u, 0.1, 0.76) if i == 42 else 1
            depot(v, 1130, y, 347, travel if k else 0)
            v.text(
                1419,
                y,
                "0 件" if not k else "1 件" if travel > 0.7 else "出库中",
                37,
                c,
            )
        v.note(
            [
                "意图已提交，尚未调用仓库",
                "仓库已有结果，本地还没保存",
                "仅凭本地账本，无法区分这两种情况",
                "重建本地状态，无法撤回已经发出的包裹",
            ][i - 41],
            GOLD,
        )
    elif i in (45, 46, 48, 49):
        v.worker(241, 392, 330)
        travel = 1 if i == 49 else span(u, 0.46, 0.91) if i in (45, 48) else 0
        depot(v, 1278, 369, 560, travel)
        if i == 45:
            v.obj("parcel", 1455, 549, 150, True)
            v.flow(470, 358, 950, "新号  #08", span(u, 0.02, 0.49), CORAL)
            v.note(
                "同一次发货，两个操作号   /   "
                + (
                    "已发 2 件"
                    if travel > 0.78
                    else "第 2 件出库中" if travel > 0.05 else "已发 1 件"
                ),
                CORAL,
            )
        else:
            if i == 49 and u > 0.49:
                v.flow(950, 361, 467, "单号 S42", span(u, 0.5, 0.9))
            else:
                v.flow(
                    470, 361, 950, "原号  #07", span(u, 0.04, 0.43 if i != 46 else 0.81)
                )
            if i in (48, 49):
                known = i == 49 or travel > 0.78
                v.text(
                    707,
                    452,
                    (
                        "return saved[key]"
                        if i == 49
                        else "save(key, result)" if known else "lookup(key)"
                    ),
                    30,
                    MUTED,
                    mono=True,
                )
                v.text(
                    707,
                    513,
                    "#07  →  S42" if known else "#07  →  pending",
                    33,
                    AQUA if known else GOLD,
                    mono=True,
                )
            v.note(
                {
                    46: "同一次逻辑动作，始终使用同一个键",
                    48: "首次登记，保存处理结果",
                    49: "再次命中 #07，仍返回 S42，不再出库",
                }[i]
            )
    elif i == 50:
        depot(v, 315, 370, 548, 1)
        for j, (n, label) in enumerate([(2, "调用次数"), (1, "实际发货")]):
            x = 868 + 401 * j
            v.text(
                x,
                362,
                str(n),
                round(115 + 35 * span(u, 0.26 * j, 0.26 * j + 0.27)),
                BLUE if not j else AQUA,
                mono=True,
            )
            v.text(x, 526, label, 39)
        v.note("同一个单号，只有一个包裹")
    else:
        depot(v, 315, 370, 548, int(i == 51))
        v.fields(
            693,
            249,
            785,
            [
                ("去重范围", "租户 T1"),
                ("操作键", "R7 / 07"),
                ("已保存结果", "单号 S42" if i == 51 else "首次处理后写入"),
            ],
            min(2, int(u * 3)),
            145,
        )
        v.note("下游必须在约定范围和有效期内保留结果")


def restore(v, i, u, t):
    v.header(
        {
            52: "谁来接管 R7？",
            53: "领取任务，更新执行代次",
            54: "每次提交都要核对代次",
            55: "本地隔离的边界",
            57: "按原号查询仓库",
            59: "带着已确认的单号继续",
            60: "没查到，可能只是在路上",
            61: "重试前，逐项核对",
            62: "确认下游仍能去重",
            63: "不能确认安全，就暂停核对",
        }[i],
        "R7   /   RECOVERY",
    )
    if i <= 54:
        v.worker(241, 351, 280, i != 54)
        v.worker(1359, 351, 280)
        q = 0 if i == 52 else 1 if i == 54 else span(u, 0.12, 0.69)
        v.obj(f"lease_{round(q*95):04}", 800, 347, 294)
        new = q == 1
        for j, x in enumerate([240, 1360]):
            v.text(
                x,
                564,
                ["进程 A   /   1", "进程 B   /   2" if new else "进程 B"][j],
                33,
                CORAL if not j else AQUA,
            )
        if i == 54:
            v.label(556, 549, "拒绝提交", CORAL)
            if u > 0.34:
                v.label(1047, 549, "接受提交", AQUA)
            v.note("代次校验    worker.epoch == run.epoch")
        else:
            v.text(800, 564, "epoch = 2" if new else "epoch = 1", 36, GOLD, mono=True)
            v.note(
                (
                    "新租约已生效   /   当前执行者 B"
                    if new
                    else "租约已过期   /   等待新进程领取"
                ),
                AQUA if new else GOLD,
            )
    elif i < 61:
        v.worker(260, 386, 337)
        if i == 59:
            v.obj("letter", 1275, 385, 227, True)
            v.flow(503, 385, 1006, "单号 S42", span(u, 0.14, 0.82))
            v.note("结果已提交   →   回复用户")
        else:
            depot(v, 1267, 378, 560, int(i in (55, 57)))
            if i == 60:
                v.flow(493, 385, 984, "请求在途", span(u, 0, 0.9) * 0.67, GOLD)
                v.note("查询无结果，仍不能确认请求失败", GOLD)
            elif i == 55:
                v.text(732, 383, "请求已到达", 47, CORAL)
                v.note("本地代次检查无法撤回远端操作", CORAL)
            else:
                v.flow(500, 385, 960, "查询  #07", span(u, 0.1, 0.8))
                v.note("查询不产生新的发货动作")
    else:
        storage(v, 315, 389, 560, 0.65 + 0.25 * cos(t))
        v.fields(
            665,
            245,
            813,
            [
                ("参数摘要", "与原请求一致"),
                ("去重范围", "相同租户和操作键"),
                ("有效期", "无法确认" if i == 63 else "仍在保留期内"),
            ],
            min(2, int(u * 3)) if i == 61 else 2,
            145,
            GOLD if i == 63 else AQUA,
        )
        v.note(
            [
                "先判断操作是否仍可安全重试",
                "允许重试   /   原键 + 原参数",
                "needs_reconciliation   /   保留证据，人工核对",
            ][i - 61],
            GOLD if i == 63 else AQUA,
        )


def transactions(v, i, u, t):
    v.header(
        [
            "两笔本地事务，一次外部调用",
            "事务一   把意图和待办一起提交",
            "发件箱保留待办，投递可能重复",
            "事务二   把结果和完成事件一起提交",
            "本地事务覆盖不了仓库",
        ][i - 64],
        "R7   /   OUTBOX",
    )
    for k, (x, ops) in enumerate(
        [
            (
                102,
                [
                    "BEGIN",
                    "  append(intent)",
                    "  save(pending)",
                    "  outbox.add(op)",
                    "COMMIT",
                ],
            ),
            (
                1081,
                [
                    "BEGIN",
                    "  save(result)",
                    "  append(done)",
                    "  update(run)",
                    "COMMIT",
                ],
            ),
        ]
    ):
        active = i == 65 + k * 2
        v.text(x, 227, f"事务 0{k+1}", 36, AQUA if active else TEXT, "lm")
        v.rule(x, x + 398, 292, AQUA if active else RULE)
        v.code(x, 349, ops, min(4, int(5 * u)) if active else -1, 415, 32, 59)
    depot(v, 796, 333, 400, span(u, 0.2, 0.85) if i == 66 else int(i >= 67))
    v.text(800, 535, "send(op)", 32, GOLD, mono=True)
    v.text(800, 588, "await receipt", 31, GOLD, mono=True)
    for x in [558, 1035]:
        v.text(x, 375, "→", 49, GOLD if i in (66, 68) else MUTED)
    v.note(
        [
            "简化伪代码   /   省略租约和并发校验",
            "发件箱 Outbox 与操作账本在同一事务中",
            "即使待办没有丢失，仍要处理重复发送",
            "回执已确认，状态和事件共同推进",
            "请求已送达，结果尚未保存",
        ][i - 64],
        GOLD if i == 68 else AQUA,
    )


def lab(v, i, u, t):
    v.header(
        [
            "本地实验   /   SQLite 操作账本",
            "注入故障   /   远端已执行，本地未提交",
            "重新打开账本，同键重试",
            "调用两次，生效一次",
            "同键改参数，拒绝执行",
            "实验的边界",
        ][i - 69],
        "R7   /   SQLITE",
    )
    if i in (69, 74):
        storage(v, 306, 384, 539, ease(u) if i == 69 else 1 - ease(u))
        v.fields(
            684,
            245,
            794,
            [
                ("本地账本", "SQLite 文件"),
                ("模拟服务", "进程内字典"),
                ("未模拟", "真实网络与并发接管"),
            ],
            0 if i == 69 else 2,
            142,
            AQUA if i == 69 else GOLD,
        )
        v.note("examples/durable_recovery.py", BLUE)
        return
    j = 0 if i == 70 else 2 if i == 73 else 1
    change = [0.51, 0.42, 0.0, 0.27][i - 70]
    seen = j - int(u < change)
    value, calls, hits = rows[seen] if seen >= 0 else ("", 0, 0)
    v.text(95, 213, "ledger.run", 34, MUTED, "lm", True)
    v.rule(94, 873, 263)
    v.code(
        95,
        324,
        [
            "ledger.run(",
            f'    "t1/R7/07", "{"other" if j==2 else "book"}", service,',
            "    retry_safe=True,",
            "    crash=" + ("True" if j == 0 else "False"),
            ")",
        ],
        1 if j == 2 else 3,
        762,
        32,
        62,
        GOLD if j == 2 else AQUA,
    )
    for k, (val, key) in enumerate([(calls, "调用次数"), (hits, "生效次数")]):
        x = 1088 + 288 * k
        v.text(x, 390, str(val), 130, BLUE if not k else AQUA, mono=True)
        v.text(x, 537, key, 34)
    v.note(
        "执行中…" if seen != j else ("返回   " if j == 1 else "异常   ") + value,
        AQUA if j == 1 else GOLD,
    )


def quiz(v, i, u, t):
    v.header(
        ["练习   /   邮件发出后，回执丢了", "你会自动重发吗？", "结果未知，暂停核对"][
            i - 75
        ],
        "EXERCISE",
    )
    v.worker(275, 389, 363)
    v.obj("letter", 1297, 390, 240, True)
    if i == 75:
        v.flow(511, 395, 984, "发送邮件", span(u, 0.11, 0.7))
        v.note("本地状态   /   pending", GOLD)
    elif i == 76:
        v.label(776, 307, "不能查询", GOLD)
        v.label(776, 460, "无法去重", GOLD)
        v.note("先想一想，重发可能造成什么后果？")
    else:
        v.label(776, 387, "人工核对", AQUA)
        v.note("记录未决操作和证据，避免重复发送")


def draw(i, u, t, caption, progress, cover):
    view = Studio(u, t)
    if i < 16 or i >= 78:
        fn = overview
    elif i < 26:
        fn = record
    elif i < 52:
        fn = effects
    elif i < 64:
        fn = restore
    elif i < 69:
        fn = transactions
    elif i < 75:
        fn = lab
    else:
        fn = quiz
    fn(view, i, u, t)
    if not cover:
        view.footer(caption, progress)
    return view.image
