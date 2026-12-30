#!/usr/bin/env bash
# Smoke test of dist/rustremesher.exe under Wine (needs ./build.sh first). Wine older than 7 lacks
# bcryptprimitives.dll (Windows 10+ has it), so a test-only stand-in DLL is built and put next to a COPY of the exe.
set -euo pipefail
cd "$(dirname "$0")"
WINE=${WINE:-wine64}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
export WINEDEBUG=-all WINEPREFIX="$work/prefix"

(cd tools/bcryptprimitives_shim && RUSTFLAGS="-C target-feature=+crt-static" \
  cargo xwin build --release --target x86_64-pc-windows-msvc >/dev/null 2>&1)
cp ../dist/rustremesher.exe tools/bcryptprimitives_shim/target/x86_64-pc-windows-msvc/release/bcryptprimitives.dll "$work/"
exe="$WINE $work/rustremesher.exe"

printf 'v -1 -1 -1\nv 1 -1 -1\nv 1 1 -1\nv -1 1 -1\nv -1 -1 1\nv 1 -1 1\nv 1 1 1\nv -1 1 1\nf 1 4 3 2\nf 5 6 7 8\nf 1 2 6 5\nf 3 4 8 7\nf 2 3 7 6\nf 4 1 5 8\n' > "$work/cube.obj"
$exe --convert "Z:$work/cube.obj" "Z:$work/cube.rrm"
printf 'FileIn="Z:%s/cube.rrm"\r\nFileOut="Z:%s/out.rrm"\r\nProgressFile="Z:%s/progress.txt"\r\nTargetQuadCount=100\r\n' "$work" "$work" "$work" > "$work/s.txt"
$exe -s "Z:$work/s.txt"
[ "$(cat "$work/progress.txt")" = "2" ] || { echo "FAIL: progress is not 2"; exit 1; }
[ "$(head -c 8 "$work/out.rrm")" = "RRMO0001" ] || { echo "FAIL: bad output"; exit 1; }
$exe --info "Z:$work/out.rrm" > "$work/info.txt"
grep -q " 0 tris" "$work/info.txt" && grep -q "euler 2" "$work/info.txt" && grep -q "0 boundary, 0 non-manifold, 0 flipped, 1 components" "$work/info.txt" || { echo "FAIL: the remeshed cube is not a closed all-quad mesh"; cat "$work/info.txt"; exit 1; }
# the proxy stage (BVH + threads via rayon) on a closed mesh
$exe --proxy "Z:$work/cube.rrm" "Z:$work/proxy.rrm" 200 > "$work/proxy.txt"
grep -q "0 boundary, 0 non-manifold, 0 flipped, 1 components, euler 2" "$work/proxy.txt" || { echo "FAIL: proxy is not a closed sphere"; cat "$work/proxy.txt"; exit 1; }
# curvature + cross field (multigrid solver, rayon): the indices of a cube's field add up to 8 = 4 x Euler characteristic
$exe --field "Z:$work/cube.rrm" "Z:$work/field.rrm" 200 > "$work/field.txt"
grep -q "index sum 8" "$work/field.txt" || { echo "FAIL: cross field index sum is not 8"; cat "$work/field.txt"; exit 1; }
# the memory ceiling: far too little for the job must end with code 6 and a message, not take the machine down
printf 'FileIn="Z:%s/cube.rrm"\r\nFileOut="Z:%s/big.rrm"\r\nProgressFile="Z:%s/mem.txt"\r\nTargetQuadCount=20000\r\nMaxMemoryMB=24\r\n' "$work" "$work" "$work" > "$work/m.txt"
code=0; $exe -s "Z:$work/m.txt" >/dev/null 2>&1 || code=$?
[ "$code" = 6 ] && grep -q "Sin memoria" "$work/mem.txt" || { echo "FAIL: the memory limit gave code $code"; cat "$work/mem.txt"; exit 1; }
echo "OK: rustremesher.exe works under $WINE"
