"""Генерация двух графиков для README: воронка по группам и forest-plot эффекта."""
import sqlite3
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib import font_manager

plt.rcParams.update({
    "figure.dpi": 130,
    "font.size": 11,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
})

C_CTRL, C_TREAT = "#8896a6", "#2e6cff"
conn = sqlite3.connect("data/ab_test.db")

# ---- 1. Воронка по группам --------------------------------------------------
funnel = pd.read_sql("""
WITH steps AS (SELECT DISTINCT user_id, step FROM funnel_events),
g AS (SELECT u.ab_group, COUNT(DISTINCT u.user_id) total,
 COUNT(DISTINCT CASE WHEN s.step='started_form' THEN u.user_id END) started,
 COUNT(DISTINCT CASE WHEN s.step='submitted_form' THEN u.user_id END) submitted,
 COUNT(DISTINCT CASE WHEN s.step='verified' THEN u.user_id END) verified,
 COUNT(DISTINCT CASE WHEN s.step='activated' THEN u.user_id END) activated
 FROM users u LEFT JOIN steps s ON s.user_id=u.user_id GROUP BY u.ab_group)
SELECT ab_group,
 100.0*started/total started, 100.0*submitted/total submitted,
 100.0*verified/total verified, 100.0*activated/total activated FROM g
""", conn)

stages = ["Начал\nформу", "Отправил\nформу", "Верифи-\nцирован", "Активация\n(1-я транз.)"]
cols = ["started", "submitted", "verified", "activated"]
ctrl = funnel[funnel.ab_group=="control"][cols].values.flatten()
treat = funnel[funnel.ab_group=="treatment"][cols].values.flatten()

fig, ax = plt.subplots(figsize=(8, 4.5))
x = np.arange(len(stages)); w = 0.38
b1 = ax.bar(x-w/2, ctrl, w, label="Control (старый онбординг)", color=C_CTRL)
b2 = ax.bar(x+w/2, treat, w, label="Treatment (новый онбординг)", color=C_TREAT)
for b in list(b1)+list(b2):
    ax.text(b.get_x()+b.get_width()/2, b.get_height()+0.6,
            f"{b.get_height():.0f}%", ha="center", va="bottom", fontsize=9)
ax.set_xticks(x); ax.set_xticklabels(stages)
ax.set_ylabel("Конверсия от всех пользователей, %")
ax.set_title("Воронка онбординга: эффект концентрируется на шаге отправки формы",
             fontsize=12, fontweight="bold")
ax.legend(frameon=False, loc="upper right")
ax.set_ylim(0, 95)
plt.tight_layout()
plt.savefig("images/funnel.png", bbox_inches="tight")
plt.close()

# ---- 2. Forest-plot эффекта по сегментам ------------------------------------
# значения из stats.py (абс. lift и 95% ДИ, п.п.)
segments = [
    ("Overall",  3.02, 2.09, 3.94, True),
    ("Mobile",   4.57, 3.43, 5.72, True),
    ("Desktop",  0.00, -1.57, 1.57, False),
]
fig, ax = plt.subplots(figsize=(8, 3.2))
ypos = np.arange(len(segments))[::-1]
for y, (name, lift, lo, hi, sig) in zip(ypos, segments):
    color = C_TREAT if sig else "#c0392b"
    ax.plot([lo, hi], [y, y], color=color, lw=2.2, zorder=2)
    ax.plot([lo, lo], [y-0.08, y+0.08], color=color, lw=2.2)
    ax.plot([hi, hi], [y-0.08, y+0.08], color=color, lw=2.2)
    ax.scatter([lift], [y], color=color, s=70, zorder=3)
    tag = "значимо" if sig else "не значимо"
    ax.text(hi+0.35, y, f"{lift:+.1f} п.п. ({tag})", va="center", fontsize=9.5, color=color)
ax.axvline(0, color="#333", lw=1, ls="--", alpha=0.6)
ax.set_yticks(ypos); ax.set_yticklabels([s[0] for s in segments], fontweight="bold")
ax.set_xlabel("Абсолютный прирост activation rate, п.п. (95% ДИ)")
ax.set_title("Эффект по сегментам: весь прирост даёт mobile, на desktop — ноль",
             fontsize=12, fontweight="bold")
ax.set_xlim(-3, 8.5)
plt.tight_layout()
plt.savefig("images/effect_by_segment.png", bbox_inches="tight")
plt.close()
conn.close()
print("charts saved: funnel.png, effect_by_segment.png")
