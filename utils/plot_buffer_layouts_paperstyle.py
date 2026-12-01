#!/usr/bin/env python3

import os
import re
import argparse
import statistics
import matplotlib
from matplotlib import pyplot as plt
import numpy as np

matplotlib.use("Agg")

from resultdata import ResultData
from plotting_utils import get_result_fname, mymplparams, mydpi, markers, linestyles

matplotlib.rcParams.update(mymplparams)

parser = argparse.ArgumentParser(
    formatter_class=argparse.RawDescriptionHelpFormatter,
    description="""
GPU transfer buffer layouts in the style of the swiftgpupacksim paper, one buffer
layout at a time (global-var access only).

References (always within the same buffer layout):
  layout comparison: total(layout, split) / total(aos particles, by-particle)
      (the paper normalises to part-struct access + AoS; we only have global-var)
  loop splitting:    total(layout, split) / total(layout, by-particle)
  per task:          task(layout, split) / same task(aos particles, by-particle)

"by-particle" is the unsplit loop (configure: --with-loop-split=none).

Some layout/split combinations compile the same pack code (see
src/gpu_part_pack_functions.h): for aos, upstream and random-order particles
by-struct runs the by-particle code and by-struct-and-type the by-type code; for
soa particles by-struct and by-struct-and-type run the by-element code. Their
ratios measure run-to-run noise.

Reads <prefix>_buffer-<aos|soa>/<EXP>_<N>threads_global-var_<split>_noflush/results_<layout>.csv
Writes <outdir>/<name>_<exp>_<buffer>-buffers_{layouts,splits,tasks}.{png,pdf}
and <name>_<exp>_<buffer>-buffers_summary.txt
""",
)
parser.add_argument("prefix", help="results prefix, e.g. <results dir>/dine2_5steps")
parser.add_argument("-e", "--experiments", nargs="+",
                    default=["EAGLE25_64threads", "Gresho256_64threads"],
                    help="experiments as <EXPERIMENT>_<N>threads (default: the dine2 ones; "
                    "for gn003 e.g. EAGLE25_72threads Gresho256_72threads)")
parser.add_argument("-o", "--outdir", default=".")
parser.add_argument("-n", "--name", default=None, help="output prefix (default: basename of prefix)")
parser.add_argument("-l", "--label", default=None, help="machine label for titles")
parser.add_argument("--png", action="store_true")
parser.add_argument("--no-tex", action="store_true")

SPLITS = ["none", "by-struct", "by-element", "by-type", "by-struct-and-type"]
SPLIT_LABEL = {"none": "by-particle", "by-struct": "by-struct", "by-element": "by-element",
               "by-type": "by-type", "by-struct-and-type": "by-struct-and-type"}
LAYOUTS = ["aos", "soa", "upstream", "random-order", "pack-gradient", "pack-gradient-type",
           "pack-force", "pack-force-type", "pack-shared", "pack-shared-type"]
TASKS = ["pack/density", "pack/gradient", "pack/force",
         "unpack/density", "unpack/gradient", "unpack/force"]
REF_LAYOUT, REF_SPLIT = "aos", "none"
BUF_LABEL = {"aos": "AoS", "soa": "SoA"}


def tex_safe(text):
    """escape characters that LaTeX text rendering (text.usetex) would reject"""
    if matplotlib.rcParams["text.usetex"]:
        return text.replace("_", r"\_")
    return text

# (layout, split) -> split whose code it actually runs (gpu_part_pack_functions.h)
SAME_CODE = {}
for _l in ["aos", "upstream", "random-order"]:
    SAME_CODE[(_l, "by-struct")] = "none"
    SAME_CODE[(_l, "by-struct-and-type")] = "by-type"
SAME_CODE[("soa", "by-struct")] = "by-element"
SAME_CODE[("soa", "by-struct-and-type")] = "by-element"
SAME_CODE_NOTE = ("same code (gpu_part_pack_functions.h): aos/upstream/random-order by-struct = "
                  "by-particle, by-struct-and-type = by-type;\nsoa by-struct and "
                  "by-struct-and-type = by-element")


def read_buffer(prefix, buffer, experiment, nthreads):
    """res[split][layout] = per-task times (ms); also the commit(s) of the executables"""
    bufdir = f"{prefix}_buffer-{buffer}"
    res, commits = {}, set()
    for split in SPLITS:
        res[split] = {}
        for layout in LAYOUTS:
            try:
                fname = get_result_fname(bufdir, experiment, nthreads, "global-var", split,
                                         "noflush", layout)
            except FileNotFoundError:
                print("WARNING: no results folder for", buffer, split, layout)
                continue
            if not os.path.exists(fname):
                print("WARNING: missing", fname)
                continue
            r = ResultData(fname)
            assert list(r.tasks) == TASKS, r.tasks
            res[split][layout] = np.array(r.timings, dtype=float)
            gc = os.path.join(os.path.dirname(fname), "git_commit.txt")
            if os.path.exists(gc):
                for sha, rest in re.findall(r"commit: (\w+)(.*)", open(gc).read()):
                    commits.add(sha[:7] + ("+changes" if "uncommitted" in rest else ""))
    return res, commits


def series_style(i):
    """same colour/marker/linestyle for series i in every figure"""
    return dict(color=plt.get_cmap("tab10")(i % 10), marker=markers[i % len(markers)],
                linestyle=linestyles[i % len(linestyles)], alpha=0.85)


def plot_layouts(res, title, fname):
    ref = res[REF_SPLIT][REF_LAYOUT].sum()
    x = np.arange(len(LAYOUTS))
    fig, ax = plt.subplots(figsize=(12, 5))
    for i, split in enumerate(SPLITS):
        y = [res[split][l].sum() / ref if l in res[split] else np.nan for l in LAYOUTS]
        ax.plot(x, y, label=SPLIT_LABEL[split], **series_style(i))
    ax.axhline(1.0, color="k", lw=0.8, ls="--")
    ax.set_xticks(x)
    ax.set_xticklabels(LAYOUTS, rotation=30, ha="right")
    ax.set_xlabel("particle memory layout")
    ax.set_ylabel(r"$t_{\rm total} / t_{\rm total}$(AoS particles, by-particle)")
    ax.grid(alpha=0.3)
    ax.legend(title="loop split", ncol=5, fontsize=9, loc="lower left", bbox_to_anchor=(0, 1.0))
    ax.set_title(title + "\nreference: AoS particles, by-particle loop, same buffer layout",
                 fontsize=10, pad=40)
    fig.tight_layout()
    fig.savefig(fname, dpi=mydpi, bbox_inches="tight")
    plt.close(fig)
    print("written", fname)


def plot_splits(res, title, fname):
    x = np.arange(len(LAYOUTS))
    fig, ax = plt.subplots(figsize=(12, 5))
    for i, split in enumerate(SPLITS[1:], 1):
        y, same = [], []
        for k, l in enumerate(LAYOUTS):
            if l in res[split] and l in res["none"]:
                y.append(res[split][l].sum() / res["none"][l].sum())
                if (l, split) in SAME_CODE:
                    same.append(k)
            else:
                y.append(np.nan)
        st = series_style(i)
        line, = ax.plot(x, y, label=SPLIT_LABEL[split], **st)
        # identical-code points: open markers
        ax.plot([x[k] for k in same], [y[k] for k in same], linestyle="none",
                marker=st["marker"], markerfacecolor="white", markeredgecolor=line.get_color(),
                markersize=9)
    ax.axhline(1.0, color="k", lw=0.8, ls="--")
    ax.set_xticks(x)
    ax.set_xticklabels(LAYOUTS, rotation=30, ha="right")
    ax.set_xlabel("particle memory layout")
    ax.set_ylabel(r"$t_{\rm total}$(split) / $t_{\rm total}$(by-particle)")
    ax.grid(alpha=0.3)
    ax.legend(title="loop split", ncol=4, fontsize=9, loc="lower left", bbox_to_anchor=(0, 1.0))
    ax.set_title(title + "\nreference: same particle layout, by-particle loop, same buffer layout"
                 "\nopen markers: " + tex_safe(SAME_CODE_NOTE) + " (i.e. run-to-run noise)",
                 fontsize=9, pad=40)
    fig.tight_layout()
    fig.savefig(fname, dpi=mydpi, bbox_inches="tight")
    plt.close(fig)
    print("written", fname)


def plot_tasks(res, title, fname):
    ref = res[REF_SPLIT][REF_LAYOUT]
    x = np.arange(len(TASKS))
    fig, axes = plt.subplots(len(SPLITS), 1, figsize=(11, 3.0 * len(SPLITS)), sharex=True)
    for r, split in enumerate(SPLITS):
        ax = axes[r]
        for i, l in enumerate(LAYOUTS):
            if l in res[split]:
                ax.plot(x, res[split][l] / ref, label=l, **series_style(i))
        ax.axhline(1.0, color="k", lw=0.8, ls="--")
        ax.set_ylabel(f"{SPLIT_LABEL[split]}\n" + r"$t_{\rm task} / t_{\rm task}$(AoS, by-particle)",
                      fontsize=9)
        ax.grid(alpha=0.3)
    axes[-1].set_xticks(x)
    axes[-1].set_xticklabels(TASKS, rotation=30, ha="right")
    axes[0].legend(ncol=5, fontsize=8, loc="lower left", bbox_to_anchor=(0, 1.02))
    fig.suptitle(title + "\nper task, reference: same task for AoS particles, by-particle loop, "
                 "same buffer layout", fontsize=10, y=1.0)
    fig.tight_layout()
    fig.savefig(fname, dpi=mydpi, bbox_inches="tight")
    plt.close(fig)
    print("written", fname)


def noise_pairs(res):
    out = []
    for (l, split), other in SAME_CODE.items():
        if l in res[split] and l in res[other]:
            out.append((l, split, other, res[split][l].sum() / res[other][l].sum()))
    return out


def write_summary(res, title, fname):
    ref = res[REF_SPLIT][REF_LAYOUT].sum()
    L = [f"# {title}",
         "# total = pack+unpack summed over the 6 tasks and all threads [s]",
         "# rel_aos_bp = total / total(aos particles, by-particle)    (layout comparison)",
         "# rel_split  = total / total(same layout, by-particle)       (loop splitting)",
         "# references are within this buffer layout; " + SAME_CODE_NOTE.replace("\n", " "), ""]
    L.append(f"{'split':20s}{'layout':20s}{'total[s]':>10s}{'rel_aos_bp':>12s}{'rel_split':>11s}  note")
    for split in SPLITS:
        if not res[split]:
            continue
        best = min(res[split], key=lambda l: res[split][l].sum())
        for l in LAYOUTS:
            if l not in res[split]:
                continue
            t = res[split][l].sum()
            rs = t / res["none"][l].sum() if l in res["none"] else float("nan")
            note = []
            if l == best:
                note.append("fastest in this split")
            if (l, split) in SAME_CODE:
                note.append(f"same code as {SPLIT_LABEL[SAME_CODE[(l, split)]]}")
            L.append(f"{SPLIT_LABEL[split]:20s}{l:20s}{t / 1e3:10.1f}{t / ref:12.3f}{rs:11.3f}  {'; '.join(note)}")
        L.append("")
    allcfg = [(s, l) for s in SPLITS for l in res[s]]
    bs, bl = min(allcfg, key=lambda c: res[c[0]][c[1]].sum())
    L.append(f"# best overall: {bl}, {SPLIT_LABEL[bs]}: {res[bs][bl].sum() / 1e3:.1f} s, "
             f"rel_aos_bp {res[bs][bl].sum() / ref:.3f}")
    # best split vs by-particle (ignoring identical-code points)
    cand = [(res[s][l].sum() / res["none"][l].sum(), l, s) for s in SPLITS[1:] for l in res[s]
            if l in res["none"] and (l, s) not in SAME_CODE]
    if cand:
        r, l, s = min(cand)
        L.append(f"# largest gain from splitting: {l} {SPLIT_LABEL[s]}: rel_split {r:.3f}")
        r, l, s = max(cand)
        L.append(f"# largest loss from splitting: {l} {SPLIT_LABEL[s]}: rel_split {r:.3f}")
    pairs = noise_pairs(res)
    dev = [abs(p[3] - 1) for p in pairs]
    L.append("")
    L.append("# run-to-run noise from identical-code pairs (ratio of totals):")
    for l, s, o, r in pairs:
        L.append(f"#   {l:14s} {SPLIT_LABEL[s]:20s} vs {SPLIT_LABEL[o]:12s} {r:.4f}")
    if dev:
        L.append(f"# noise |ratio-1|: median {statistics.median(dev):.4f}, max {max(dev):.4f} "
                 f"({len(dev)} pairs)")
    with open(fname, "w") as fp:
        fp.write("\n".join(L) + "\n")
    print("written", fname)
    return dev


if __name__ == "__main__":
    args = parser.parse_args()
    if args.no_tex:
        matplotlib.rcParams["text.usetex"] = False
    os.makedirs(args.outdir, exist_ok=True)
    name = args.name or os.path.basename(args.prefix.rstrip("/"))
    label = args.label or name
    ext = "png" if args.png else "pdf"
    for exp in args.experiments:
        experiment, nthr = exp.rsplit("_", 1)
        nthreads = int(nthr[: -len("threads")])
        for buffer in ["aos", "soa"]:
            res, commits = read_buffer(args.prefix, buffer, experiment, nthreads)
            n = sum(len(v) for v in res.values())
            if n == 0 or REF_LAYOUT not in res[REF_SPLIT]:
                print(f"skipping {exp} {buffer}: no results / no reference")
                continue
            title = (f"{label}, {experiment}, {nthreads} threads, {BUF_LABEL[buffer]} buffers, "
                     f"commit {','.join(sorted(commits)) or 'unknown'} ({n} runs)")
            base = os.path.join(args.outdir, f"{name}_{exp}_{buffer}-buffers")
            plot_layouts(res, tex_safe(title), f"{base}_layouts.{ext}")
            plot_splits(res, tex_safe(title), f"{base}_splits.{ext}")
            plot_tasks(res, tex_safe(title), f"{base}_tasks.{ext}")
            write_summary(res, title, f"{base}_summary.txt")
