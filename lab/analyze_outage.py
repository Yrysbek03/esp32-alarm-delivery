"""1-тәжірибенің талдауы: кесте + екі сурет (IEEE, бір баған, ақ-қара).

Қолданылуы:
  .venv/bin/python lab/analyze_outage.py [--csv lab/results/outage_wifi.csv]
Шығатыны: lab/results/fig_delivery.png/.pdf, fig_delay.png/.pdf, summary_outage.csv
"""
import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

p = argparse.ArgumentParser()
p.add_argument("--csv", default="lab/results/outage_wifi.csv")
a = p.parse_args()
out = os.path.dirname(a.csv)

df = pd.read_csv(a.csv)
MODES = [("sf1", "Store-and-forward + ACK"), ("qos1p", "QoS 1, persistent session"), ("qos1", "QoS 1, clean session"), ("sf0", "QoS 0")]
modes = [m for m, _ in MODES if m in df["mode"].unique()]
label = dict(MODES)

# --- жүгіріс деңгейі ---
run = (df.groupby(["mode", "outage_s", "rep"])
         .agg(n=("delivered", "size"), got=("delivered", "sum"),
              max_delay_s=("delay_ms", lambda s: s.max() / 1000),
              tries_max=("tries_at_rx", "max"))
         .reset_index())
run["ratio"] = run["got"] / run["n"] * 100
# үзіліс кезінде шығарылған дабылдар (pre = 10 с, gap = 1 с): idx 10 .. 10+D-1
def lost_during(g):
    D = g.name[1]
    w = g[(g["idx"] >= 10) & (g["idx"] < 10 + D)]
    return pd.Series({"in_outage": len(w), "in_outage_got": int(w["delivered"].sum())})
lo = df.groupby(["mode", "outage_s", "rep"]).apply(lost_during, include_groups=False).reset_index()
run = run.merge(lo, on=["mode", "outage_s", "rep"])

summ = (run.groupby(["mode", "outage_s"])
          .agg(reps=("rep", "count"), alarms=("n", "sum"), delivered=("got", "sum"),
               ratio_mean=("ratio", "mean"), ratio_min=("ratio", "min"), ratio_max=("ratio", "max"),
               in_outage=("in_outage", "sum"), in_outage_got=("in_outage_got", "sum"),
               max_delay_s=("max_delay_s", "max"))
          .reset_index())
summ["mode"] = pd.Categorical(summ["mode"], modes, ordered=True)
summ = summ.sort_values(["mode", "outage_s"])
summ.to_csv(os.path.join(out, "summary_outage.csv"), index=False, float_format="%.2f")
print(summ.to_string(index=False))

plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
                     "font.size": 8, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.linewidth": 0.6, "xtick.major.width": 0.6, "ytick.major.width": 0.6})
INK = "#222222"

# --- 1-сурет: жеткізу үлесі ---
fills = {"sf1": ("#333333", ""), "qos1p": ("#ffffff", "xxxx"), "qos1": ("#ffffff", "////"), "sf0": ("#bbbbbb", "")}
Ds = sorted(summ["outage_s"].unique())
fig, ax = plt.subplots(figsize=(3.5, 2.1))
w = 0.8 / len(modes)
for i, m in enumerate(modes):
    s = summ[summ["mode"] == m].set_index("outage_s").reindex(Ds)
    x = [j + (i - (len(modes) - 1) / 2) * w for j in range(len(Ds))]
    fc, h = fills[m]
    ax.bar(x, s["ratio_mean"], w * 0.92, color=fc, edgecolor=INK, linewidth=0.6, hatch=h, label=label[m])
    ax.errorbar(x, s["ratio_mean"], yerr=[s["ratio_mean"] - s["ratio_min"], s["ratio_max"] - s["ratio_mean"]],
                fmt="none", ecolor=INK, elinewidth=0.6, capsize=1.5)
    for xi, v in zip(x, s["ratio_mean"]):
        ax.text(xi, v + 2, f"{v:.0f}", ha="center", va="bottom", fontsize=5.5, color=INK)
ax.set_xticks(range(len(Ds)), [f"{d} s" for d in Ds])
ax.set_xlabel("Wi-Fi outage duration")
ax.set_ylabel("Alarms delivered (%)")
ax.set_ylim(0, 112)
ax.yaxis.grid(True, linewidth=0.3, color="#cccccc"); ax.set_axisbelow(True)
ax.legend(frameon=False, fontsize=6.5, loc="upper center", bbox_to_anchor=(0.5, 1.28), ncol=2,
          handlelength=1.4, columnspacing=0.8)
fig.tight_layout()
for ext in ("png", "pdf"):
    fig.savefig(os.path.join(out, f"fig_delivery.{ext}"), dpi=300, bbox_inches="tight")

# --- 2-сурет: sf1 режимінде әр дабылдың кешігуі (rep 1) ---
fig, ax = plt.subplots(figsize=(3.5, 2.0))
styles = {10: "-", 30: "--", 60: ":"}
r1 = df[(df["mode"] == "sf1") & (df["rep"] == df[df["mode"] == "sf1"]["rep"].min())]
for D in Ds:
    g = r1[r1["outage_s"] == D].sort_values("idx")
    ax.plot(g["idx"], g["delay_ms"] / 1000, styles.get(D, "-"), color=INK, linewidth=1.0, label=f"{D} s outage")
ax.set_xlabel("Alarm index (one test alarm per second)")
ax.set_ylabel("Delivery delay (s)")
ax.yaxis.grid(True, linewidth=0.3, color="#cccccc"); ax.set_axisbelow(True)
ax.legend(frameon=False, fontsize=6.5)
fig.tight_layout()
for ext in ("png", "pdf"):
    fig.savefig(os.path.join(out, f"fig_delay.{ext}"), dpi=300, bbox_inches="tight")
print("суреттер сақталды:", out)
