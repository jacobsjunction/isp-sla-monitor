"""Small, recessive matplotlib charts for the report and README.

Style rules: one y-axis per chart, thin 2px lines, light grid, text in neutral
inks (never series colour), a legend whenever there are >= 2 series, and the
SLA floor drawn as a labelled neutral dashed reference line.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

SERIES_1 = "#257de0"  # blue
SERIES_2 = "#f47230"  # orange
BAND = "#257de0"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
REF = "#8a8a8a"
CRIT = "#d03b3b"

plt.rcParams.update(
    {
        "figure.dpi": 100,
        "savefig.dpi": 110,
        "font.size": 9.5,
        "axes.edgecolor": GRID,
        "axes.labelcolor": TEXT_2,
        "axes.titlecolor": TEXT,
        "axes.titlesize": 11,
        "axes.titleweight": "bold",
        "axes.titlelocation": "left",
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "xtick.color": TEXT_2,
        "ytick.color": TEXT_2,
        "legend.frameon": False,
        "lines.linewidth": 2,
    }
)


def _save(fig, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path


def _ref_line(ax, y: float, label: str, below: bool = False, left: bool = False) -> None:
    ax.axhline(y, color=REF, lw=1.2, ls=(0, (4, 3)), zorder=1)
    ax.annotate(
        label,
        (0 if left else 1, y),
        xycoords=("axes fraction", "data"),
        xytext=(4 if left else -4, -4 if below else 4),
        textcoords="offset points",
        ha="left" if left else "right",
        va="top" if below else "bottom",
        color=TEXT_2,
        fontsize=8.5,
    )


def _date_axis(ax) -> None:
    loc = mdates.AutoDateLocator(minticks=4, maxticks=8)
    ax.xaxis.set_major_locator(loc)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))


def tests_over_time(
    raw: pd.DataFrame, segments: list[dict], floor: float, advertised: float, title: str, path: Path
) -> Path:
    """Every test as a dot, the changepoint segments as a step line, SLA floor."""
    ok = raw[raw["status"] == "ok"]
    fig, ax = plt.subplots(figsize=(8.4, 3.6))
    t = ok["measured_at"].dt.tz_convert(None)
    below = ok["download_mbps"] < floor
    ax.scatter(
        t[~below],
        ok.loc[~below, "download_mbps"],
        s=14,
        color=SERIES_1,
        alpha=0.55,
        lw=0,
        label="test ≥ floor",
        zorder=3,
    )
    ax.scatter(
        t[below],
        ok.loc[below, "download_mbps"],
        s=18,
        color=CRIT,
        lw=0,
        label="test < floor",
        zorder=3,
        marker="v",
    )
    for i, seg in enumerate(segments):
        s = pd.Timestamp(seg["start"]).tz_localize(None)
        e = pd.Timestamp(seg["end"]).tz_localize(None) + pd.Timedelta(days=1)
        ax.plot(
            [s, e],
            [seg["median"]] * 2,
            color=TEXT,
            lw=2,
            solid_capstyle="round",
            label="segment median (PELT)" if i == 0 else None,
            zorder=4,
        )
    _ref_line(ax, floor, f"SLA floor {floor:.0f} Mbit/s")
    ax.set_ylim(0, advertised * 1.3)
    ax.set_ylabel("download (Mbit/s)")
    ax.set_title(title)
    _date_axis(ax)
    ax.legend(loc="upper left", ncol=3, fontsize=8.5)
    return _save(fig, path)


def ecdf(raw: pd.DataFrame, floor_down: float, floor_up: float, title: str, path: Path) -> Path:
    """Empirical CDF of throughput relative to the plan, download vs upload."""
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    for col, floor, color, name in (
        ("download_mbps", floor_down, SERIES_1, "download"),
        ("upload_mbps", floor_up, SERIES_2, "upload"),
    ):
        v = np.sort(raw[col].dropna().to_numpy() / (floor / 0.8))
        if not len(v):
            continue
        y = np.arange(1, len(v) + 1) / len(v)
        share = (v < 0.8).mean() * 100
        ax.step(
            v * 100,
            y * 100,
            where="post",
            color=color,
            label=f"{name}: {share:.0f}% of tests below floor",
        )
        ax.plot(80, share, "o", color=color, ms=8, mec="white", mew=2, zorder=5)
    ax.axvline(80, color=REF, lw=1.2, ls=(0, (4, 3)))
    ax.annotate(
        "SLA floor (80%)",
        (80, 2),
        xytext=(-4, 0),
        textcoords="offset points",
        ha="right",
        color=TEXT_2,
        fontsize=8.5,
    )
    ax.set_xlabel("% of advertised speed")
    ax.set_ylabel("% of tests at or below")
    ax.set_xlim(0, 120)
    ax.set_ylim(0, 100)
    ax.set_title(title)
    ax.legend(loc="upper left")
    return _save(fig, path)


def pass_rate_ci(sla: dict, target: float, title: str, path: Path) -> Path:
    """Dot-and-whisker pass rates with confidence intervals against the target."""
    metrics = [m for m in ("download_pass_rate", "upload_pass_rate") if m in sla]
    fig, ax = plt.subplots(figsize=(6.4, 2.2))
    for i, m in enumerate(metrics):
        e = sla[m]
        ax.plot(
            [e["ci_low"] * 100, e["ci_high"] * 100],
            [i, i],
            color=SERIES_1,
            lw=2,
            solid_capstyle="round",
        )
        ax.plot(e["estimate"] * 100, i, "o", color=SERIES_1, ms=8, mec="white", mew=2)
        ax.annotate(
            f"{e['estimate'] * 100:.0f}% ({e['ci_low'] * 100:.0f}–{e['ci_high'] * 100:.0f}%)"
            f" · {e['verdict']}",
            (e["ci_high"] * 100, i),
            xytext=(8, 0),
            textcoords="offset points",
            va="center",
            color=TEXT,
            fontsize=8.5,
        )
    ax.axvline(target * 100, color=REF, lw=1.2, ls=(0, (4, 3)))
    ax.annotate(
        f"target {target * 100:.0f}%",
        (target * 100, len(metrics) - 0.45),
        xytext=(-4, 0),
        textcoords="offset points",
        ha="right",
        color=TEXT_2,
        fontsize=8.5,
    )
    ax.set_yticks(range(len(metrics)), [m.split("_")[0] for m in metrics])
    ax.set_xlim(0, 135)
    ax.set_xticks([0, 20, 40, 60, 80, 100])
    ax.set_ylim(-0.6, len(metrics) - 0.3)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("% of tests ≥ 80% of advertised (95% CI)")
    ax.set_title(title)
    return _save(fig, path)


def daily_bands(
    daily: pd.DataFrame,
    outages: list[dict],
    changepoints: list[str],
    floor: float,
    title: str,
    path: Path,
) -> Path:
    """Daily p5–p95 band with the median, outage ticks and changepoints."""
    d = daily.sort_values("measured_date_local")
    x = pd.to_datetime(d["measured_date_local"])
    fig, ax = plt.subplots(figsize=(8.4, 3.6))
    ax.fill_between(
        x, d["download_p5"], d["download_p95"], color=BAND, alpha=0.18, lw=0, label="p5–p95"
    )
    ax.plot(x, d["download_p50"], color=SERIES_1, label="median")
    for i, cp in enumerate(changepoints):
        ax.axvline(
            pd.Timestamp(cp).tz_localize(None),
            color=TEXT,
            lw=1.2,
            label="changepoint" if i == 0 else None,
        )
    for i, o in enumerate(outages):
        ax.plot(
            pd.Timestamp(o["started_at"]).tz_localize(None),
            4,
            marker="|",
            ms=12,
            mew=2,
            color=CRIT,
            ls="none",
            label="outage" if i == 0 else None,
        )
    _ref_line(ax, floor, f"SLA floor {floor:.0f} Mbit/s")
    ax.set_ylabel("download (Mbit/s)")
    ax.set_title(title)
    _date_axis(ax)
    ax.legend(loc="upper right", ncol=4, fontsize=8.5)
    ax.set_ylim(0, max(d["download_p95"].max() * 1.22, floor * 1.3))
    return _save(fig, path)


def congestion_profile(profile: pd.DataFrame, floor: float, title: str, path: Path) -> Path:
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    for day_type, color in (("weekday", SERIES_1), ("weekend", SERIES_2)):
        p = profile[profile["day_type"] == day_type].sort_values("hour_of_day")
        if p.empty:
            continue
        ax.plot(
            p["hour_of_day"],
            p["download_p50"],
            color=color,
            label=f"{day_type} median",
            marker="o",
            ms=4,
        )
    _ref_line(ax, floor, f"SLA floor {floor:.0f} Mbit/s", below=True, left=True)
    ax.set_xticks(range(0, 24, 3), [f"{h:02d}:00" for h in range(0, 24, 3)])
    ax.set_xlim(0, 23)
    ax.set_ylim(0, None)
    ax.set_ylabel("download (Mbit/s)")
    ax.set_xlabel("local hour")
    ax.set_title(title)
    ax.legend(loc="lower left")
    return _save(fig, path)
