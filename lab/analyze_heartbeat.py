"""2-тәжірибенің талдауы: heartbeat (k = 2, 3) және Last Will бойынша анықтау уақыты.

Кіріс: lab/results/heartbeat.csv. Шығыс: summary_heartbeat.csv, fig_heartbeat.{png,pdf}.
Іске қосу (prototype папкасынан): .venv/bin/python lab/analyze_heartbeat.py
"""
import os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

src = "lab/results/heartbeat.csv"
out = "lab/results"
df = pd.read_csv(src)
SP6, SP5 = 20, 90

rows = []
for H, g in df.groupby("hb_s"):
    for name, col, lo, hi in (("k=2", "center_k2_after_fail_s", H, 2 * H),
                              ("k=3", "center_k3_after_fail_s", 2 * H, 3 * H),
                              ("LWT", "lwt_after_fail_s", None, 15)):
        v = g[col]
        rows.append({"H_s": H, "method": name, "n": len(v), "mean_s": round(v.mean(), 2),
                     "min_s": round(v.min(), 2), "max_s": round(v.max(), 2),
                     "predicted": f"({lo}, {hi}]" if lo is not None else "<= 15 (approx.)",
                     "within_prediction": int(((v > (lo or 0)) & (v <= hi + 0.2)).sum()),
                     "meets_SP6_20s": int((v <= SP6).sum()), "meets_SP5_90s": int((v <= SP5).sum())})
    rows.append({"H_s": H, "method": "recovery", "n": len(g), "mean_s": round(g.recover_s.mean(), 2),
                 "min_s": round(g.recover_s.min(), 2), "max_s": round(g.recover_s.max(), 2)})
s = pd.DataFrame(rows)
s.to_csv(os.path.join(out, "summary_heartbeat.csv"), index=False)
print(s.to_string(index=False))

plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
                     "font.size": 8, "axes.spines.top": False, "axes.spines.right": False})
INK = "#222222"
fig, ax = plt.subplots(figsize=(3.5, 2.2))
Hs = sorted(df.hb_s.unique())
off = {"k=2": -0.22, "k=3": 0.0, "LWT": 0.22}
mk = {"k=2": "o", "k=3": "s", "LWT": "^"}
col = {"k=2": "center_k2_after_fail_s", "k=3": "center_k3_after_fail_s", "LWT": "lwt_after_fail_s"}
for i, H in enumerate(Hs):
    g = df[df.hb_s == H]
    for m in ("k=2", "k=3"):
        k = 2 if m == "k=2" else 3
        ax.add_patch(plt.Rectangle((i + off[m] - 0.08, (k - 1) * H), 0.16, H, color="#dddddd", lw=0, zorder=0))
    for m in off:
        ax.scatter([i + off[m]] * len(g), g[col[m]], marker=mk[m], s=12, facecolors="white" if m == "LWT" else INK,
                   edgecolors=INK, linewidths=0.7, zorder=3, label=m if i == 0 else None)
for y, t in ((SP6, "SP6 (20 s)"), (SP5, "SP5 (90 s)")):
    ax.axhline(y, color=INK, ls="--", lw=0.6)
    ax.text(len(Hs) - 0.5, y + 1.5, t, ha="right", va="bottom", fontsize=6.5)
ax.set_xticks(range(len(Hs)))
ax.set_xticklabels([f"H = {h} s" for h in Hs])
ax.set_ylabel("Detection time after failure (s)")
ax.set_ylim(0, 100)
ax.legend(frameon=False, fontsize=6.5, loc="upper left")
for ext in ("png", "pdf"):
    fig.savefig(os.path.join(out, f"fig_heartbeat.{ext}"), dpi=300, bbox_inches="tight")
print("сурет сақталды:", out)
