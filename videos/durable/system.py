"""Place the reusable Bob parts on a shared stage and orbit the camera."""

from pathlib import Path
import subprocess


def scene(name, transform):
    lines = []
    for line in Path(name + ".pipe").read_text().splitlines():
        if line.startswith("camera"):
            continue
        if " | mat(" in line:
            line = name + "_" + line.replace(" | mat(", f" | {transform} | mat(")
        lines.append(line)
    return "\n".join(lines) + "\n"


def render(name, pipe):
    file = Path("build", name + ".pipe")
    file.write_text(pipe)
    subprocess.run(
        ["bob", "eval", str(file), "--render", str(file.with_suffix(".png"))],
        check=True,
    )


for name in ["store", "memory", "book", "letter"]:
    render(name, Path(name + ".pipe").read_text() + Path("studio.pipe").read_text())
stage = scene("worker", "rot(0,0,19) | move(-4.9,0,0.32)")
stage += scene("store", "rot(0,0,-12) | move(0,0,0.32)")
stage += scene("depot", "rot(0,0,-19) | move(4.9,0,0.32)")
stage += """
def deck(w,d,h,z,r)=box(w,d,h,at=(0,0,z)) | bevel(all,r,segs=5)
bases=deck(4.02,4.08,0.32,0.16,0.15) | move(-4.9,0,0) | array(3,(4.9,0,0)) | mat(color="#4b7396")
toes=deck(3.87,3.97,0.24,-0.1,0.10) | move(-4.9,0,0) | array(3,(4.9,0,0)) | mat(color="#112741")
rails=cyl(0.1,1,axis=x,at=(2.45,0.32,0.12)) | mirror(y) | mirror(x) | mat("steel")
link=cyl(0.14,0.93,axis=x,at=(2.45,0,0.12)) | mirror(x) | mat(color="#04b69e")
angle=radians(24-0.5*frame)
camera((40*sin(angle),-40*cos(angle),15.8),(0,0,1.77),ortho=false,fov=11.7)
world(color="#bddaff",strength=0.60)
light("area",at=(-5,-7,10),look=(0,0,0),size=9,power=2100)
light("area",at=(6,4,8),look=(0,0,0),size=6,power=2040,color="#88cfff")
render(size=(1600,840),transparent=true,spp=12,bounces=4,exposure=0,frames=97)
"""
render("stage", stage)

# Keep the same silhouettes while opening the storage unit and turning the camera.
studio = Path("studio.pipe").read_text().replace("spp=24", "spp=12,frames=121")
opened = (
    Path("store.pipe")
    .read_text()
    .replace("gap=0.65", "p=frame/120\ngap=0.65+0.54*ease(p)")
)
opened = (
    opened.split("camera(")[0]
    + """
a=radians(27-41*ease(p))
camera((12*sin(a),-12*cos(a),6.8+1.45*p),(0,0,1.5+0.81*ease(p)),fov=30)
"""
)
render("open", opened + studio.replace("960,960", "720,720"))

# A parcel travels through the warehouse door onto the rollers.
dispatch = scene("depot", "move(0,0,0)")
dispatch += """
travel=ease(frame/95)
"""
dispatch += scene("parcel", "scale(0.67) | move(0,0.05-2.25*travel,1.18)").replace(
    "a=360*frame/48", "a=0"
)
dispatch = (
    dispatch.replace(
        "1.92,(0,-1.2,1.32)",
        "1.92-1.86*ease(frame/27),(0,-1.2,1.32+0.93*ease(frame/27))",
    )
    .replace("2.32,0.12,1.92-", "2.32,0.12,1.94-")
    .replace("0.93*ease(frame/27)),0.05", "0.93*ease(frame/27)),0.03")
)
dispatch = dispatch.replace(
    "wall=block(3.36,2.16,2.77,(0,0,1.73),0.21)",
    "wall=block(3.36,2.16,2.77,(0,0,1.73),0.21) | cut(box(2.14,2.4,1.34,at=(0,-0.4,1.15)))",
)
dispatch = dispatch.replace(
    "trim=block(2.71,0.26,2.2,(0,-1.09,1.39),0.11)",
    "trim=block(2.71,0.26,2.2,(0,-1.09,1.39),0.11) | cut(box(2.11,0.6,1.41,at=(0,-1.09,1.10)))",
)
dispatch += """
camera((4+1.9*travel,-11,6),(0,-0.5,1.75),ortho=true,fov=25)
"""
render(
    "dispatch",
    dispatch + studio.replace("960,960", "840,840").replace("frames=121", "frames=96"),
)
