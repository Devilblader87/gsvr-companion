#!/bin/sh
# Builds the optional Rust PCM kernel (tools/native/rust/gsvr_pcm) next to this script as a plain C-ABI shared library that
# companion/unitygame.py loads with ctypes (no PyO3 / maturin, no Python ABI): gsvr_pcm.dylib | gsvr_pcm.so (host) and gsvr_pcm.dll
# (Windows x64, cross-compiled with the x86_64-pc-windows-gnu target; its linker is the same mingw-w64 gcc CT171 already has for gstrace.dll).
# Never fatal for the app build: without the library the converter runs numpy (same bytes). Rust is opt-in at run time: GSVR_RUST_PCM=1.
#   tools/native/build_rust.sh [host|dll|all]      default: all
# Toolchain: rustup (stable, minimal profile) + for the DLL `rustup target add x86_64-pc-windows-gnu` and mingw-w64 (x86_64-w64-mingw32-gcc).
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
WHAT=${1:-all}
CRATE="$HERE/rust/gsvr_pcm"
[ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-${TMPDIR:-/tmp}/gsvr_pcm_target}"   # outside the source tree: staged trees are tarred whole
rc=0
if ! command -v cargo >/dev/null 2>&1; then echo "gsvr_pcm not built (no cargo)"; exit 1; fi
if [ "$WHAT" = host ] || [ "$WHAT" = all ]; then
  if (cd "$CRATE" && cargo build --release --locked 2>&1 | tail -2); then
    case "$(uname -s)" in
      Darwin) SRC=libgsvr_pcm.dylib; DST=gsvr_pcm.dylib ;;
      *) SRC=libgsvr_pcm.so; DST=gsvr_pcm.so ;;
    esac
    if [ -f "$CARGO_TARGET_DIR/release/$SRC" ]; then cp "$CARGO_TARGET_DIR/release/$SRC" "$HERE/$DST" && echo "built $HERE/$DST"; else echo "gsvr_pcm host library missing"; rc=1; fi
  else rc=1; fi
fi
if [ "$WHAT" = dll ] || [ "$WHAT" = all ]; then
  T=x86_64-pc-windows-gnu
  if command -v x86_64-w64-mingw32-gcc >/dev/null 2>&1 && (cd "$CRATE" && rustup target add $T >/dev/null 2>&1; CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=x86_64-w64-mingw32-gcc cargo build --release --locked --target $T 2>&1 | tail -2) \
     && [ -f "$CARGO_TARGET_DIR/$T/release/gsvr_pcm.dll" ]; then
    cp "$CARGO_TARGET_DIR/$T/release/gsvr_pcm.dll" "$HERE/gsvr_pcm.dll" && echo "built $HERE/gsvr_pcm.dll"
  else echo "gsvr_pcm.dll not built (needs cargo + target $T + x86_64-w64-mingw32-gcc)"; [ "$WHAT" = dll ] && rc=1; fi
fi
exit $rc
