"""Compose Bob's transparent renders. Run from this directory on macOS."""

from bisect import bisect_right
from itertools import accumulate
from pathlib import Path
import subprocess, sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import replay_scene
import lesson
from PIL import Image

W, H, FPS = 1600, 900, 24
base = Path("../../docs/public/videos/durable-execution")
lines = [line for line in Path("script.txt").read_text().splitlines() if line]
starts = list(accumulate(map(int, Path("frames.txt").read_text().split()), initial=0))
assert len(lines) == 80 == len(starts) - 1
chapters = {
    0: "什么是持久执行？",
    6: "进程、会话与任务",
    16: "把进度写下来",
    26: "事件重放与检查点",
    39: "外部副作用与幂等",
    52: "接管与恢复",
    64: "事务边界与实验",
    75: "换个场景试一试",
}


def stamp(f):
    ms = round(1000 * f / FPS)
    return f"00:{ms//60000:02}:{ms//1000%60:02}.{ms%1000:03}"


def subtitles():
    for suffix, keys, words in [
        ("vtt", range(80), lines),
        ("chapters.vtt", chapters, chapters),
    ]:
        ids = list(keys) + [80]
        data = "WEBVTT\n\n"
        for i, j in zip(ids, ids[1:]):
            data += f"{stamp(starts[i])} --> {stamp(starts[j])}\n{words[i]}\n\n"
        base.with_suffix("." + suffix).write_text(data.rstrip("\n") + "\n")


def render(f, cover=False, sample=False):
    i = bisect_right(starts, f) - 1
    u = (f - starts[i]) / (starts[i + 1] - starts[i])
    if 26 <= i < 39:
        progress = (
            (f - starts[26]) / (starts[39] - starts[26]) if sample else f / starts[-1]
        )
        return replay_scene.render(i - 26 + u, lines[i], progress)
    if i in (39, 40, 56, 58):
        return replay_scene.recovery(i, u, lines[i], f / starts[-1])
    return lesson.draw(i, u, f / FPS, lines[i], f / starts[-1], cover)


def movie(sample=False):
    meta = Path("build/sample-meta.txt" if sample else "build/chapters.txt")
    meta.write_text(
        ";FFMETADATA1\ntitle=Agent 持久执行：如何在故障后恢复任务\n"
        + "".join(
            f"[CHAPTER]\nTIMEBASE=1/24\nSTART={starts[k]}\nEND={starts[end]}\ntitle={chapters[k]}\n"
            for k, end in zip(chapters, list(chapters)[1:] + [80])
        )
    )
    if sample:
        meta.write_text(";FFMETADATA1\ntitle=Agent 持久执行：事件日志、重放与检查点\n")
    audio = Path("build/mix.wav")
    output = base.with_suffix(".mp4")
    if not audio.exists():
        audio = output
    if sample:
        output = Path("build/replay.mp4")
    temp = Path("build/sample-tmp.mp4" if sample else "build/out.mp4")
    p = subprocess.Popen(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "1600x900",
            "-r",
            str(FPS),
            "-i",
            "-",
            *(
                [
                    "-ss",
                    str(starts[26] / FPS),
                    "-t",
                    str((starts[39] - starts[26]) / FPS),
                ]
                if sample
                else []
            ),
            "-i",
            str(audio),
            "-i",
            str(meta),
            "-map_metadata",
            "2",
            "-map_chapters",
            "2",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac" if audio != output else "copy",
            "-b:a",
            "96k",
            "-metadata:s:a",
            "language=zho",
            "-movflags",
            "+faststart",
            str(temp),
        ],
        stdin=subprocess.PIPE,
    )
    for f in (range(starts[26], starts[39]) if sample else range(starts[-1])):
        if f % 480 == 0:
            print(f, flush=True)
        p.stdin.write(render(f, sample=sample).tobytes())
    p.stdin.close()
    if p.wait():
        sys.exit(1)
    temp.replace(output)


if __name__ == "__main__":
    if "sample" not in sys.argv:
        subtitles()
        render(72, True).save(base.with_suffix(".jpg"), quality=94)
    if "preview" in sys.argv:
        for page in range(4):
            sheet = Image.new("RGB", (1600, 1125))
            for j in range(20):
                i = page * 20 + j
                pic = render(int(0.28 * starts[i] + 0.72 * starts[i + 1]))
                sheet.paste(pic.resize((400, 225)), (j % 4 * 400, j // 4 * 225))
            sheet.save(f"build/check{page}.jpg", quality=95)
    else:
        movie("sample" in sys.argv)
