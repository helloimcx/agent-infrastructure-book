"""Lay out the lesson in video frames, leaving longer pauses for predictions."""

from pathlib import Path
import subprocess, sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.cues import sounds
import numpy as np
from voice import save


def pcm(path, speed=1):
    samples = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-af",
            f"atempo={speed}",
            "-ar",
            "24000",
            "-ac",
            "1",
            "-f",
            "f32le",
            "-",
        ]
    )
    return np.frombuffer(samples, np.float32)


parts = []
timing = []
for i, line in enumerate(Path("script.txt").read_text().splitlines()):
    if not line:
        continue
    j = len(timing)
    samples = pcm(f"build/line{j:02}.wav", 1.05 if 26 <= j <= 38 else 1.11)
    lead = 10 if j in [0, 6, 16, 26, 39, 52, 64, 75] else 4
    pause = 38 if j in [13, 40, 76, 79] else (10 if j < 5 else 11 if j == 5 else 5)
    if 26 <= j <= 38:
        pause = 16 if j in (30, 34, 38) else 8
    n = int(np.ceil(len(samples) / 1000)) + lead + pause
    parts.append(np.pad(samples, (lead * 1000, n * 1000 - lead * 1000 - len(samples))))
    timing.append(n)
voice = np.concatenate(parts)
hardware = pcm("../engine/hardware.flac")
sounds(voice[sum(timing[:26]) * 1000 :], hardware, timing[26:39])
# Position short mechanical cues on commits, handoff, and the return of the receipt.
for scene, offset in [
    (1, 0.32),
    (1, 0.84),
    (19, 0.79),
    (24, 0.44),
    (42, 0.76),
    (45, 0.91),
    (48, 0.91),
    (49, 0.90),
    (53, 0.69),
    (56, 0.73),
    (58, 0.52),
    (65, 0.86),
    (67, 0.86),
    (71, 0.42),
    (73, 0.27),
]:
    at = round((sum(timing[:scene]) + timing[scene] * offset) * 1000)
    clip = (
        hardware[115200:121200] if scene in (42, 45, 48, 53) else hardware[16920:22520]
    )
    voice[at : at + len(clip)] += clip * 0.066 / abs(clip).max()
score = pcm("score.flac")
for pos, clip in [
    (0, score[: 30 * 24000]),
    (len(voice) - 32 * 24000, score[-32 * 24000 :]),
]:
    edge = np.minimum(np.arange(len(clip)), np.arange(len(clip))[::-1])
    voice[pos : pos + len(clip)] += (
        np.clip(edge / 72000, 0, 1) * clip * 0.017 / clip.std()
    )
save("build/mix.wav", voice, 24000)
Path("frames.txt").write_text("\n".join(map(str, timing)) + "\n")
for i in [0, 6, 16, 26, 39, 52, 64, 69, 75, 80]:
    print(i, sum(timing[:i]) / 24)
