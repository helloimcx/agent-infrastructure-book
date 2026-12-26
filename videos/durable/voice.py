"""Offline Mandarin narration. Pass the unpacked Kokoro v1.1-zh directory."""

from pathlib import Path
import sys, wave
import numpy as np
import sherpa_onnx as s


def engine(root):
    def path(name):
        return str(Path(root) / name)

    model = s.OfflineTtsKokoroModelConfig(
        model=path("model.onnx"),
        voices=path("voices.bin"),
        tokens=path("tokens.txt"),
        data_dir=path("espeak-ng-data"),
        lexicon=path("lexicon-zh.txt"),
        lang="zh",
    )
    return s.OfflineTts(
        s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(kokoro=model, num_threads=4))
    )


def save(path, samples, rate):
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", "NONE"))
        f.writeframes(np.clip(samples * 32767, -32768, 32767).astype("<i2").tobytes())


if __name__ == "__main__":
    e = engine(sys.argv[1])
    Path("build").mkdir(exist_ok=True)
    lines = [line for line in Path("script.txt").read_text().splitlines() if line]
    for i, line in enumerate(lines):
        if len(sys.argv) > 2 and not int(sys.argv[2]) <= i < int(sys.argv[3]):
            continue
        target = Path("build") / f"line{i:02}.wav"
        # Force chóng in the speech input only. Captions retain the original spelling.
        spoken = (
            line.replace("很长", "很常")
            .replace("重放", "虫放")
            .replace("重做", "虫做")
            .replace("重复", "虫复")
            .replace("重启", "虫启")
            .replace("重新", "虫新")
            .replace("重试", "虫试")
            .replace("重建", "虫建")
            .replace("去重", "去虫")
        )
        audio = e.generate(spoken, sid=5, speed=1.16)
        a = np.array(audio.samples)
        hits = np.where(abs(a) > 0.004)[0]
        a = a[max(0, hits[0] - 1800) : hits[-1] + 3000]
        a *= min(0.87 / abs(a).max(), 0.12 / np.std(a))
        save(target, a, audio.sample_rate)
        print(i, round(len(a) / audio.sample_rate, 2), line, flush=True)
