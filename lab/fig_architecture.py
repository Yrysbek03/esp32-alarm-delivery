"""Fig. 1: жүйе архитектурасы (ақ-қара, IEEE бір баған)."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Times", "DejaVu Serif"]})
INK = "#222222"
fig, ax = plt.subplots(figsize=(3.5, 2.3))
ax.set_xlim(-2, 102); ax.set_ylim(-2, 66); ax.axis("off")

def box(x, y, w, h, title, lines=(), fill="white"):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.5", fc=fill, ec=INK, lw=0.7))
    ax.text(x + w / 2, y + h - 2.5, title, ha="center", va="top", fontsize=6.2, fontweight="bold")
    for i, l in enumerate(lines):
        ax.text(x + w / 2, y + h - 8.0 - i * 4.4, l, ha="center", va="top", fontsize=5.4)

def arrow(x1, y1, x2, y2):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                arrowprops=dict(arrowstyle="-|>", color=INK, lw=0.7, mutation_scale=6, shrinkA=0, shrinkB=0))

box(0, 36, 20, 28, "Sensors", ["PIR motion", "door reed", "tilt/shock", "(wired)"])
box(30, 36, 28, 28, "ESP32 node", ["debounce, arming", "queue (64 events)", "resend until ACK", "heartbeat every H"], fill="#eeeeee")
box(70, 36, 30, 28, "Monitoring centre", ["MQTT broker", "ACK, de-duplication", "watchdog k\u00b7H", "SQLite log"], fill="#eeeeee")
arrow(20, 50, 30, 50)
arrow(58, 56, 70, 56); ax.text(64, 57.5, "alarm, HB", ha="center", va="bottom", fontsize=5.2)
arrow(70, 44, 58, 44); ax.text(64, 42.5, "ACK", ha="center", va="top", fontsize=5.2)
box(70, 2, 30, 20, "Operator console", ["accept \u2192 dispatch", "\u2192 close (true/false)"])
box(30, 2, 28, 20, "Response team", ["on-site check"])
arrow(85, 36, 85, 22)
arrow(70, 12, 58, 12); ax.text(64, 13.5, "dispatch", ha="center", va="bottom", fontsize=5.2)
ax.plot([30, 30, 100, 100], [32.5, 31, 31, 32.5], color=INK, lw=0.5)
ax.text(57, 26.5, "EN 50136 timing scope", ha="center", fontsize=5.2, style="italic")
for ext in ("png", "pdf"):
    fig.savefig(f"lab/results/fig_architecture.{ext}", dpi=300, bbox_inches="tight")
