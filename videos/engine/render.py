"""Render the event reader in Bob, optionally sampling key poses."""

from pathlib import Path
import subprocess, sys

src = Path(__file__).with_name("timeline.pipe").read_text()
lamps = []
for i in range(4):
    lamps.append(
        f'lamp{i}=lightbar({i}) | mat(color=mint if applied(0)>{i+.5} else "#2e456a",emissive=mint,emission=1.6 if applied(0)>{i+.5} else 0)'
    )
src = src.replace("# lamps", "\n".join(lamps))
out = Path("build")
out.mkdir(exist_ok=True)
for key in ([] if sys.argv[1:] == ["more"] else sys.argv[1:] or [None]):
    pipe = out / ("reader.pipe" if key is None else f"test{key}.pipe")
    pipe.write_text(
        src
        if key is None
        else src.replace("p=frame/60", f"p={key}").replace("frames=780", "frames=1")
    )
    subprocess.run(
        ["bob", "eval", str(pipe), "--render", str(pipe.with_suffix(".png"))],
        check=True,
    )
if not sys.argv[1:] or sys.argv[1] == "more":
    from cues import MID

    def sequence(name, source, count, expr):
        pipe = out / (name + ".pipe")
        pipe.write_text(
            source.replace("p=frame/60", "p=" + expr).replace(
                "frames=780", f"frames={count}"
            )
        )
        subprocess.run(
            ["bob", "eval", str(pipe), "--render", str(pipe.with_suffix(".png"))],
            check=True,
        )

    sequence("mid", src, len(MID), f"({list(MID)}[frame]+0.5)/60")
    partial = src.replace(
        "def fall(i)=keys",
        "def fall(i)=keys(p,[(0,4.5),(11.39,4.5),(11.59,0)]) if i==3 else keys",
    )
    sequence("partial", partial, 144, "11+frame/180")
