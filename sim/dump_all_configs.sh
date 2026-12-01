#!/bin/bash
#
# Build and run --enable-buffer-dump binaries for many configurations and keep
# the dumps, e.g. to check that a code change leaves every packed/unpacked
# value and the final particle state bitwise unchanged.
#
# Configurations: particle access x loop split x particle layout x buffer
# layout. By default all access types with AoS buffers plus global-var with
# SoA buffers (3 x 5 x 10 + 50 = 200).
#
# Usage:
#   ./dump_all_configs.sh -o <outdir> [options]
# Options:
#   -o, --outdir <dir>     where dumps, logs and the summary go (required)
#   -r, --compare <dir>    after each run, compare with <dir>/dumps/<config>.bin
#                          (byte-identical dump, final particle state separately)
#   -n, --workers <n>      parallel build/run workers (default 8)
#   -d, --data <dir>       test log (default ../data/IntelXeonGold5218_Gresho64_4threads)
#   -s, --steps <n>        steps to replay (default 1)
#   -a, --access "<..>"    access types (default: part-struct global-var explicit-var)
#   -p, --splits "<..>"    loop splits (default: all 5)
#   -l, --layouts "<..>"   particle layouts (default: all 10)
#   -g, --debug            also --enable-debugging-checks
#   -c, --cuda <path>      CUDA installation (default: $CUDA_HOME if set,
#                          otherwise configure looks for nvcc on PATH)
#
# Output in <outdir>:
#   dumps/<access>_<split>_<layout>_<buffer>.bin   the dump (a hard link into
#                                                  store/: identical dumps are
#                                                  stored once, ~1.9 GB each)
#   store/<sha256>.bin                             distinct dump contents
#   sha256.txt                                     hashes of all dumps
#   logs/<config>.{build,run}.log
#   summary.txt    one line per config: status [compare result]
# Exit status 1 if any build/run failed or (with -r) any comparison differed
# or had no reference dump.

set -u

SIMDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUTDIR=""
REFDIR=""
NWORKERS=8
DATA="$SIMDIR/../data/IntelXeonGold5218_Gresho64_4threads"
STEPS=1
ACCESS="part-struct global-var explicit-var"
SPLITS="none by-struct by-element by-type by-struct-and-type"
LAYOUTS="aos soa upstream pack-gradient pack-gradient-type pack-force pack-force-type pack-shared pack-shared-type random-order"
EXTRA_CONFFLAGS="--enable-no-cuda-mallochost"
CUDA="${CUDA_HOME:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
  -o | --outdir) OUTDIR="$2"; shift ;;
  -r | --compare) REFDIR="$2"; shift ;;
  -n | --workers) NWORKERS="$2"; shift ;;
  -d | --data) DATA="$2"; shift ;;
  -s | --steps) STEPS="$2"; shift ;;
  -a | --access) ACCESS="$2"; shift ;;
  -p | --splits) SPLITS="$2"; shift ;;
  -l | --layouts) LAYOUTS="$2"; shift ;;
  -g | --debug) EXTRA_CONFFLAGS="$EXTRA_CONFFLAGS --enable-debugging-checks" ;;
  -c | --cuda) CUDA="$2"; shift ;;
  *) echo "unknown option '$1'"; exit 2 ;;
  esac
  shift
done
[[ -n "$OUTDIR" ]] || { echo "need -o <outdir>"; exit 2; }
CUDA_FLAG=""
[[ -z "$CUDA" ]] || CUDA_FLAG="--with-cuda=$CUDA"
DATA="$(cd "$DATA" && pwd)" || { echo "data dir not found"; exit 2; }
mkdir -p "$OUTDIR"/{dumps,store,logs,work}
OUTDIR="$(cd "$OUTDIR" && pwd)"
# the workers copy sim/ into OUTDIR, so OUTDIR must not be inside sim/
case "$OUTDIR/" in
"$SIMDIR"/*) echo "outdir must not be inside $SIMDIR"; exit 2 ;;
esac
if [[ -n "$REFDIR" ]]; then
  REFDIR="$(cd "$REFDIR" && pwd)" || { echo "reference dir not found"; exit 2; }
fi

CONFIGS=()
for access in $ACCESS; do
  buffers="aos"
  [[ "$access" == "global-var" ]] && buffers="aos soa"
  for buffer in $buffers; do
    for split in $SPLITS; do
      for layout in $LAYOUTS; do
        CONFIGS+=("${access}_${split}_${layout}_${buffer}")
      done
    done
  done
done

{
  echo "# dump_all_configs: $(date)"
  echo "# git: $(git -C "$SIMDIR" rev-parse HEAD) ($(git -C "$SIMDIR" rev-parse --abbrev-ref HEAD))$(git -C "$SIMDIR" diff --quiet HEAD -- . || echo ' +uncommitted changes')"
  echo "# host: $(hostname), data: $DATA, steps: $STEPS, flags: $EXTRA_CONFFLAGS"
  echo "# compare with: ${REFDIR:-none}"
  echo "# configs: ${#CONFIGS[@]}"
} > "$OUTDIR/header.txt"

# Python helper: is the final particle record of two dumps identical?
FINAL_STATE_PY="$OUTDIR/work/final_state.py"
cat > "$FINAL_STATE_PY" << 'EOF'
import struct, sys
SIZES = {(1, 1): 10, (1, 2): 17, (1, 3): 20, (2, 1): 8, (2, 2): 3, (2, 3): 6}
def last_record(fn):
    with open(fn, "rb") as fp:
        data = fp.read()
    pos = 0
    while pos < len(data):
        tag, sub, ind, count = struct.unpack_from("4i", data, pos)
        if tag == 3:
            return data[pos:]
        pos += 16 + SIZES[(tag, sub)] * 4 * count
    return None
a, b = (last_record(f) for f in sys.argv[1:3])
print("SAME" if a is not None and a == b else "DIFFER")
EOF

# store_dump <new file> <dumps/cfg.bin>: keep identical contents only once
store_dump() {
  local new=$1 dst=$2 h
  h=$(sha256sum "$new" | cut -d' ' -f1)
  (
    flock 9
    if [[ -e "$OUTDIR/store/$h.bin" ]]; then
      cmp -s "$new" "$OUTDIR/store/$h.bin" || { echo "hash collision?! $new"; exit 1; }
      rm -f "$new"
    else
      mv "$new" "$OUTDIR/store/$h.bin"
    fi
    ln -f "$OUTDIR/store/$h.bin" "$dst"
  ) 9> "$OUTDIR/work/store.lock"
}

worker() {
  # worker <id>: handles configs id, id+N, id+2N, ...
  local wid=$1 i cfg access split layout buffer bin dump log res
  local tree="$OUTDIR/work/sim_$wid"
  rsync -a --delete --exclude '/swiftgpupack' --exclude '/swiftgpupack_*' \
    --exclude '/buffer_check' "$SIMDIR/" "$tree/"
  (cd "$tree" && ./autogen.sh > "$OUTDIR/logs/autogen_$wid.log" 2>&1) ||
    { echo "worker $wid: autogen failed"; return 1; }
  for ((i = wid; i < ${#CONFIGS[@]}; i += NWORKERS)); do
    cfg=${CONFIGS[$i]}
    IFS=_ read -r access split layout buffer <<< "$cfg"
    log="$OUTDIR/logs/$cfg"
    dump="$OUTDIR/dumps/$cfg.bin"
    if [[ -s "$dump" ]]; then
      res="OK (existing)"
    elif ! (cd "$tree" && CFLAGS="-march=native" ./configure \
      --with-particle-memory-layout="$layout" --with-particle-access="$access" \
      --with-loop-split="$split" --with-buffer-layout="$buffer" \
      $CUDA_FLAG --enable-buffer-dump $EXTRA_CONFFLAGS &&
      make clean && make -j 8) > "$log.build.log" 2>&1; then
      res="BUILD_FAIL"
    else
      bin="$OUTDIR/work/bin_$cfg"
      mv "$tree/swiftgpupack" "$bin"
      mkdir -p "$OUTDIR/work/run_$cfg"
      if (cd "$OUTDIR/work/run_$cfg" && "$bin" -s "$STEPS" --noflush "$DATA") > "$log.run.log" 2>&1 &&
        [[ -s "$OUTDIR/work/run_$cfg/gpu_buffer_dump.bin" ]]; then
        res="OK"
      else
        res="RUN_FAIL"
      fi
      rm -f "$bin"
    fi
    if [[ "$res" == OK* && -n "$REFDIR" ]]; then
      local ref="$REFDIR/dumps/$cfg.bin" new="$OUTDIR/work/run_$cfg/gpu_buffer_dump.bin"
      # an existing dump (from an earlier, interrupted call) is compared too
      [[ "$res" == "OK (existing)" ]] && new="$dump"
      if [[ ! -s "$ref" ]]; then
        res="$res NO_REFERENCE"
      elif cmp -s "$new" "$ref"; then
        res="$res IDENTICAL final:SAME"
      else
        res="$res DIFFER($(cmp "$new" "$ref" 2>&1 | head -1 | grep -o 'byte [0-9]*')) final:$(python3 "$FINAL_STATE_PY" "$new" "$ref")"
      fi
    fi
    if [[ "$res" == OK* && "$res" != "OK (existing)"* ]]; then
      store_dump "$OUTDIR/work/run_$cfg/gpu_buffer_dump.bin" "$dump" || res="STORE_FAIL"
    fi
    echo "$cfg $res" >> "$OUTDIR/work/summary_$wid.txt"
    echo "[$(date +%T)] worker $wid: $cfg $res"
  done
}

rm -f "$OUTDIR"/work/summary_*.txt
for ((w = 0; w < NWORKERS; w++)); do worker "$w" & done
wait

sort "$OUTDIR"/work/summary_*.txt > "$OUTDIR/summary.txt"
# hashes: the store file names are the sha256 of their contents
for f in "$OUTDIR"/dumps/*.bin; do
  for s in "$OUTDIR"/store/*.bin; do
    if [[ "$f" -ef "$s" ]]; then echo "$(basename "$s" .bin)  $(basename "$f")"; break; fi
  done
done > "$OUTDIR/sha256.txt"
ndone=$(wc -l < "$OUTDIR/summary.txt")
nfail=$(grep -c -v -E ' OK( \(existing\))?( IDENTICAL final:SAME)?$' "$OUTDIR/summary.txt")
{
  cat "$OUTDIR/header.txt"
  echo "# finished: $(date)"
  echo "# results: $ndone of ${#CONFIGS[@]}, not OK${REFDIR:+ or not identical}: $nfail"
} > "$OUTDIR/summary_header.txt"
cat "$OUTDIR/summary_header.txt"
grep -v -E ' OK( \(existing\))?( IDENTICAL final:SAME)?$' "$OUTDIR/summary.txt" | head -20
[[ $ndone -eq ${#CONFIGS[@]} && $nfail -eq 0 ]]
