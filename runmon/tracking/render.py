"""Matplotlib pictures of single tracking frames for the hand check of the state geometry (experiment 004).

Raw court coordinates (94 x 50 ft). Offence in blue, defence in red, ball in orange (size grows with height)."""
from __future__ import annotations

import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import Arc, Circle, Rectangle  # noqa: E402

OFF, DEF, BALL, MARK = "#2a78c2", "#c8553d", "#e08a00", "#111111"


def draw_court(ax) -> None:
    ax.add_patch(Rectangle((0, 0), 94, 50, fill=False, lw=1.0, color="#777"))
    ax.plot([47, 47], [0, 50], color="#777", lw=0.8)
    for hx, sgn in ((5.25, 1), (88.75, -1)):
        ax.add_patch(Circle((hx, 25), 0.75, fill=False, color="#777", lw=0.8))
        base = 0 if sgn == 1 else 94
        ax.plot([base, base + sgn * 14], [3, 3], color="#777", lw=0.8)
        ax.plot([base, base + sgn * 14], [47, 47], color="#777", lw=0.8)
        th = np.degrees(np.arccos((14 - 5.25) / 23.75))
        ax.add_patch(Arc((hx, 25), 47.5, 47.5, theta1=-th if sgn == 1 else 180 - th, theta2=th if sgn == 1 else 180 + th,
                         color="#777", lw=0.8))
        ax.add_patch(Rectangle((base if sgn == 1 else base - 19, 17), 19, 16, fill=False, color="#777", lw=0.8))
    ax.set_xlim(-2, 96); ax.set_ylim(-2, 52); ax.set_aspect("equal"); ax.axis("off")


def draw_frame(ax, xy: np.ndarray, ball: np.ndarray, offence_home: bool, mark: int | None = None,
               link: int | None = None, title: str = "", small: bool = False) -> None:
    """xy [10,2] (home five first), ball [3]. `mark` is a player row to ring; `link` a row to join to it."""
    draw_court(ax)
    off = slice(0, 5) if offence_home else slice(5, 10)
    de = slice(5, 10) if offence_home else slice(0, 5)
    s = 40 if small else 110
    ax.scatter(xy[off, 0], xy[off, 1], s=s, color=OFF, zorder=3, label="offence")
    ax.scatter(xy[de, 0], xy[de, 1], s=s, color=DEF, zorder=3, label="defence")
    if not np.isnan(ball[0]):
        ax.scatter([ball[0]], [ball[1]], s=(s * 0.35) * (1 + min(float(ball[2]), 12.0) / 6.0), color=BALL,
                   edgecolors="k", linewidths=0.5, zorder=4)
    if mark is not None:
        ax.add_patch(Circle(tuple(xy[mark]), 2.2, fill=False, color=MARK, lw=1.5, zorder=5))
        if link is not None:
            ax.plot([xy[mark, 0], xy[link, 0]], [xy[mark, 1], xy[link, 1]], color=MARK, lw=1.0, ls="--", zorder=2)
            d = float(np.linalg.norm(xy[mark] - xy[link]))
            ax.text(*(xy[mark] + xy[link]) / 2, f"{d:.1f} ft", fontsize=6 if small else 9, color=MARK, zorder=6)
    ax.set_title(title, fontsize=6 if small else 10)


def save_examples(items: list[dict], out_dir: str, name: str) -> list[str]:
    """items: dict(xy, ball, offence_home, mark, link, title). One PNG each plus a contact sheet."""
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for i, it in enumerate(items):
        fig, ax = plt.subplots(figsize=(7.5, 4.3), dpi=100)
        draw_frame(ax, it["xy"], it["ball"], it["offence_home"], it.get("mark"), it.get("link"), it["title"])
        ax.legend(loc="lower center", ncol=2, fontsize=7, frameon=False, bbox_to_anchor=(0.5, -0.08))
        pth = os.path.join(out_dir, f"{name}_{i + 1:02d}.png")
        fig.savefig(pth, bbox_inches="tight"); plt.close(fig)
        paths.append(pth)
    for part in range(0, len(items), 15):
        chunk = items[part:part + 15]
        fig, axes = plt.subplots(5, 3, figsize=(15, 15), dpi=100)
        for k, (ax, it) in enumerate(zip(axes.ravel(), chunk)):
            draw_frame(ax, it["xy"], it["ball"], it["offence_home"], it.get("mark"), it.get("link"),
                       f"{part + k + 1}. " + it["title"], small=True)
        for ax in axes.ravel()[len(chunk):]:
            ax.axis("off")
        pth = os.path.join(out_dir, f"{name}_sheet{part // 15 + 1}.png")
        fig.savefig(pth, bbox_inches="tight"); plt.close(fig)
        paths.append(pth)
    return paths
