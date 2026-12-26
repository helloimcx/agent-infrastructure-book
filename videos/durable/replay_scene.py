"""One time base drives event application, rail motion, projection and audio."""

from functools import reduce

from engine.reader import Reader, TEXT, AQUA, GOLD, MUTED
from engine.cues import position, INSERT, READ
from replay import LOG, State, apply, compare, replay

full, snapshot, restored = compare()
names = ["接收任务", "选定方案", "保存意图", "确认结果"]
titles = [
    "事件日志如何恢复任务？",
    "事件日志按顺序追加",
    "任务与模型决策",
    "发货意图与回执",
    "内存清空，历史仍在",
    "逐条更新状态",
    "复用模型决策",
    "等待确认与已发货",
    "重放只更新本地状态",
    "在第 2 条后保存快照",
    "检查点保存了什么？",
    "从检查点之后继续",
    "同一状态，两条路径",
]


def ramp(value):
    x = max(0, min(1, value))
    return x * x * (3 - 2 * x)


def render(p, caption, progress):
    view = Reader(p)
    text = view.text
    j = int(p)
    u = p - j
    topic = "EVENT LOG" if j < 4 else "REPLAY" if j < 9 else "CHECKPOINT"
    text(71, 60, titles[j], 53, TEXT, "lm")
    text(1529, 55, "R7   /   " + topic, 27, GOLD if j >= 9 else AQUA, "rm", True)
    view.rule(68, 1532, 114)
    step = position(p)
    state = (
        reduce(apply, LOG[:step], State())
        if p < 9.62
        else replay(LOG[:step], snapshot, 1)
    )
    if j == 12:
        # Compare event applications, without implying a wall-time speedup.
        for k, (label, route, target) in enumerate(
            [
                ("从头重放", ["S₀", "E₁", "E₂", "E₃", "E₄"], full),
                ("从快照恢复", ["S₂", "E₃", "E₄"], restored),
            ]
        ):
            y = 250 + k * 202
            color = GOLD if k else AQUA
            text(79, y - 25, label, 36, TEXT, "lm")
            text(79, y + 29, f"应用 {len(route)-1} 条事件", 29, color, "lm")
            for z, s in enumerate(route):
                x = 418 + z * 166
                fill = color if u >= 0.11 * z + 0.05 * k else MUTED
                if z:
                    view.rule(x - 116, x - 51, y, fill, 3)
                view.d.ellipse(
                    (x - 49, y - 49, x + 49, y + 49),
                    fill="#102639",
                    outline=fill,
                    width=3,
                )
                text(x, y - 3, s, 38, fill, mono=True)
            if u >= 0.11 * (len(route) - 1) + 0.05 * k:
                view.rule(x + 50, 1222, y, color, 3)
                text(1381, y - 23, "已发货", 36, color)
                text(1381, y + 24, target.receipt, 32, TEXT, mono=True)
        view.rule(68, 1532, 576)
        text(
            800, 640, "S₄ = reduce(S₀, E₁…E₄) = reduce(S₂, E₃…E₄)", 40, AQUA, mono=True
        )
        text(800, 714, "相同的历史、更新规则和有效快照，得到相同结果", 32, MUTED)
    else:
        view.rail()
        # Stable positions preserve the correspondence as the camera orbits.
        for n, x in enumerate((393, 663, 937, 1207)):
            present = p >= INSERT[n]
            color = AQUA if n < step else TEXT if present else MUTED
            if p >= 9.62 and n < 2:
                color = GOLD
            text(x, 493, f"{n+1:02}  " + names[n], 29, color)
            if present and (j < 4 or n < step):
                v = ramp((p - (INSERT[n] if j < 4 else READ[n])) * 7)
                view.rule(x - 95, x - 95 + 190 * v, 529, color, 4)
        if j <= 3:
            cnt = sum(p >= a for a in INSERT)
            text(82, 601, "Event Log", 37, AQUA, "lm", True)
            text(1516, 601, f"{cnt} / 4  已提交", 32, TEXT, "rm")
            if cnt:
                event = LOG[cnt - 1]
                text(
                    800,
                    682,
                    f"{event.seq:02}    {event.kind}    →    {event.value}",
                    45,
                )
            else:
                text(
                    800,
                    685,
                    (
                        "按序保存事实    →    重建任务状态    →    继续执行"
                        if j == 0
                        else "每一格代表一条已提交的事件"
                    ),
                    36,
                )
        elif j in (4, 5, 6, 7, 11):
            color = GOLD if j == 11 else AQUA
            text(75, 592, "从快照出发" if j == 11 else "重放代码", 29, color, "lm")
            if j == 11 and u > 0.67:
                text(75, 677, "验证失败时，从可信历史重建", 35, TEXT, "lm")
            elif j == 11 and u < 0.24:
                text(75, 675, "state = load_verified(R7, 2)", 35, GOLD, "lm", True)
            elif not step:
                text(75, 675, "state = State()", 39, TEXT, "lm", True)
            else:
                text(75, 651, "state = apply(state, event)", 34, TEXT, "lm", True)
                text(
                    75,
                    710,
                    f"S{step} = apply(S{step-1}, E{step})",
                    32,
                    color,
                    "lm",
                    True,
                )
            view.d.line((745, 578, 745, 731), "#385971", 2)
            text(799, 591, "内存中的任务状态", 29, color, "lm")
            text(1519, 591, f"seq = {step}", 29, color, "rm", True)
            text(799, 654, "任务  " + (state.run or "—"), 32, TEXT, "lm")
            text(1519, 654, "方案  " + (state.plan or "—"), 32, TEXT, "rm")
            text(799, 712, "操作  " + (state.operation or "—"), 32, TEXT, "lm")
            text(
                1519,
                712,
                (
                    ("已发货   " + state.receipt)
                    if state.receipt
                    else "等待确认" if state.operation else "结果  —"
                ),
                32,
                GOLD if step == 3 else TEXT,
                "rm",
            )
        elif j == 8:
            for x, n, label in [
                (325, 4, "应用事件"),
                (800, 0, "重新调用模型"),
                (1275, 0, "重新发货"),
            ]:
                text(x, 623, str(n), 74, AQUA, mono=True)
                text(x, 706, label, 32)
        elif j in (9, 10):
            text(78, 597, "Checkpoint", 36, GOLD, "lm", True)
            text(1520, 596, "快照记录第 2 条之后的状态", 34, TEXT, "rm")
            if p >= 9.62:
                text(
                    800,
                    685,
                    f"R7     /     {snapshot.plan}     /     seq = {snapshot.seq}     /     schema = v1",
                    39,
                    GOLD,
                )
            else:
                text(800, 685, "回看任务刚选定方案的时刻", 36)
    view.footer(caption, progress)
    return view.image


def recovery(i, u, caption, progress):
    """The same reader with an empty slot until the receipt is committed."""
    view = Reader(0)
    text = view.text
    phase = {39: 0.38, 40: 0.38, 56: min(0.38, 0.52 * u), 58: 0.38 + 0.41 * u}[i]
    view.rail(partial=round(180 * phase))
    n = 2 if phase < 0.38 else 3 if phase < 0.59 else 4
    state = replay(LOG[:n], snapshot, 1)
    text(
        71,
        60,
        {
            39: "如果日志停在第三条……",
            40: "书到底有没有寄出？",
            56: "接管任务，从快照继续",
            58: "把查到的回执写回账本",
        }[i],
        51,
        TEXT,
        "lm",
    )
    text(1529, 55, "R7   /   RECOVERY", 27, GOLD, "rm", True)
    view.rule(68, 1532, 114)
    for k, x in enumerate((393, 663, 937, 1207)):
        color = GOLD if k < 2 else AQUA if k < n else MUTED
        text(
            x,
            493,
            f"{k+1:02}  " + ("未提交" if k == 3 and n < 4 else names[k]),
            29,
            color,
        )
        if k < n:
            view.rule(x - 95, x + 95, 529, color, 4)
    text(80, 602, f"本地状态    /    seq = {n}", 35, TEXT, "lm")
    label = (
        "方案已选定"
        if not state.operation
        else "等待确认   #07" if not state.receipt else f"已发货   {state.receipt}"
    )
    text(1516, 602, label, 38, GOLD if n == 3 else AQUA, "rm")
    text(
        800,
        697,
        {
            39: "本地还没有发货结果",
            40: "仅凭这三条事实，能否判断仓库的状态？",
            56: "检查点保留了普通快递的决定",
            58: "查询结果提交后，任务才能继续",
        }[i],
        36,
        MUTED,
    )
    view.footer(caption, progress)
    return view.image
