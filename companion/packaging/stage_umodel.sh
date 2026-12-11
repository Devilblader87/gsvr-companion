#!/bin/bash
# Stage UE Viewer (umodel, MIT) for the Windows companion build: copies umodel.exe + SDL2.dll (x86) + LICENSE.txt into tools/umodel (git-ignored),
# and the x64 SDL2.dll (zlib licence, the same SDL2 build) into tools/sdl2 (git-ignored) for the steering wheel -> OSC input of the x64 companion (wheel_osc.py).
#   companion/packaging/stage_umodel.sh [UEViewer source/build dir]     default: /Volumes/Daten/game_src/ut2004/tools/UEViewer
set -e
SRC=${1:-/Volumes/Daten/game_src/ut2004/tools/UEViewer}
DST=$(cd "$(dirname "$0")/../.." && pwd)/tools/umodel
mkdir -p "$DST"
cp "$SRC/umodel.exe" "$DST/umodel.exe"; cp "$SRC/libs/SDL2/x86/SDL2.dll" "$DST/SDL2.dll"; cp "$SRC/LICENSE.txt" "$DST/LICENSE.txt"
SDL=$(cd "$(dirname "$0")/../.." && pwd)/tools/sdl2
mkdir -p "$SDL"; cp "$SRC/libs/SDL2/x64/SDL2.dll" "$SDL/SDL2.dll"
ls -la "$DST" "$SDL"
