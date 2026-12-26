#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p build
for name in worker depot parcel; do
  cat "$name.pipe" studio.pipe > "build/$name.pipe"
  bob eval "build/$name.pipe" --render "build/$name.png"
done
sed "s/blink=1/blink=0.12/" build/worker.pipe > build/sleep.pipe
bob eval build/sleep.pipe --render build/sleep.png
# Orbit from the warehouse toward the viewer.
sed 's/(-4,-10,5)/(-10.77*sin(0.38-frame*0.02),-10.77*cos(0.38-frame*0.02),5)/;s/960,960/768,768/;s/spp=24/frames=39,spp=16/' build/worker.pipe > build/turn.pipe
bob eval build/turn.pipe --render build/turn.png
python3 system.py
python3 ../engine/render.py
bob eval lease.pipe --render build/lease.png
