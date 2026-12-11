#!/bin/sh
# Builds the optional collision trace kernel next to this script: gstrace.so (host gcc/cc) and, when a mingw-w64 cross compiler
# is on PATH (CT171 has one), gstrace.dll for the frozen Windows build. Never fatal: without the library the converter uses the
# Python reference (tools/gstrace.py), with the same output bytes.
#   tools/native/build.sh [so|dll|all]      default: all
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
WHAT=${1:-all}
FLAGS="-O2 -ffp-contract=off -fno-fast-math"
rc=0
if [ "$WHAT" = so ] || [ "$WHAT" = all ]; then
  CC_=${CC:-cc}
  if command -v "$CC_" >/dev/null 2>&1 && "$CC_" $FLAGS -fPIC -shared -o "$HERE/gstrace.so" "$HERE/gstrace.c"; then echo "built $HERE/gstrace.so"; else echo "gstrace.so not built (no C compiler)"; rc=1; fi
fi
if [ "$WHAT" = dll ] || [ "$WHAT" = all ]; then
  MG=${MINGW_CC:-x86_64-w64-mingw32-gcc}
  if command -v "$MG" >/dev/null 2>&1 && "$MG" $FLAGS -shared -static-libgcc -o "$HERE/gstrace.dll" "$HERE/gstrace.c"; then echo "built $HERE/gstrace.dll"; else echo "gstrace.dll not built (no $MG)"; [ "$WHAT" = dll ] && rc=1; fi
fi
exit $rc
