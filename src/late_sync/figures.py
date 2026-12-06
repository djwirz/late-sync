"""Two pictures for the README, drawn as plain SVG from the stored tables and the archive.

No plotting library: the shapes are simple and the files stay small and diffable. Both pictures
carry their own white background so they read the same on a light or a dark page, and both say
they are synthetic and not a medical device (CLAUDE.md).
"""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

import psycopg

from late_sync import archive, report
from late_sync.config import NOT_MEDICAL, PERIOD_END, PERIOD_START

FONT = "font-family='-apple-system,Segoe UI,Helvetica,Arial,sans-serif'"
INK = "#24292f"
MUTED = "#57606a"
FULL, PARTIAL, NONE, UNPROVEN = "#08519c", "#6baed6", "#f0a030", "#d0d7de"


@dataclass(frozen=True)
class Cell:
    status: str
    taken: int | None
    scheduled: int | None


def _cell_colour(c: Cell | None) -> str:
    if c is None or c.status != "confirmed" or c.taken is None or c.scheduled is None:
        return "url(#unproven)"  # silence is not zero: hatched, never the "none" colour
    if c.taken >= c.scheduled:
        return FULL
    return NONE if c.taken == 0 else PARTIAL


def _text(
    x: float, y: float, s: str, size: int = 12, anchor: str = "start", fill: str = INK
) -> str:
    return (
        f"<text x='{x:.1f}' y='{y:.1f}' font-size='{size}' text-anchor='{anchor}' fill='{fill}' "
        f"{FONT}>{escape(s)}</text>"
    )


def heatmap_svg(patients: dict[str, dict[date, Cell]], first: date, last: date) -> str:
    """One row per patient, one column per day, ordered by doses taken (most at the top)."""
    days = [date.fromordinal(o) for o in range(first.toordinal(), last.toordinal() + 1)]

    def share(p: str) -> float:
        cells = [c for c in patients[p].values() if c.status == "confirmed" and c.scheduled]
        return sum(c.taken or 0 for c in cells) / max(sum(c.scheduled or 0 for c in cells), 1)

    order = sorted(patients, key=share, reverse=True)
    cw, ch, left, top = 8, 16, 96, 64
    width = left + cw * len(days) + 64
    height = top + ch * len(order) + 74
    out = [
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {width} {height}' "
        f"width='{width}' height='{height}' role='img' "
        "aria-label='Controller doses taken, by patient and day'>",
        "<defs><pattern id='unproven' width='4' height='4' patternUnits='userSpaceOnUse' "
        "patternTransform='rotate(45)'>"
        f"<rect width='4' height='4' fill='#fff'/><rect width='1.6' height='4' fill='{UNPROVEN}'/>"
        "</pattern></defs>",
        f"<rect width='{width}' height='{height}' rx='8' fill='#fff' stroke='#d0d7de'/>",
        _text(16, 26, "Controller doses taken, patient by day", 15),
        _text(16, 44, "Synthetic seed 1. Every missed-dose rate is invented.", 11, fill=MUTED),
    ]
    for i, d in enumerate(days):
        if d.day == 1:
            out.append(_text(left + i * cw, top - 6, d.strftime("%b"), 11, fill=MUTED))
    for r, p in enumerate(order):
        y = top + r * ch
        out.append(_text(left - 8, y + 12, p[:8], 11, "end", MUTED))
        for i, d in enumerate(days):
            cell = patients[p].get(d)
            out.append(
                f"<rect x='{left + i * cw}' y='{y}' width='{cw - 1}' height='{ch - 1}' "
                f"fill='{_cell_colour(cell)}'/>"
            )
        out.append(_text(left + len(days) * cw + 8, y + 12, f"{share(p):.0%}", 11, fill=INK))
    ly = top + ch * len(order) + 22
    x = left
    for colour, label, w in (
        (FULL, "all doses", 70),
        (PARTIAL, "some doses", 80),
        (NONE, "none, proven (a true zero)", 170),
        ("url(#unproven)", "not yet proven complete", 150),
    ):
        out.append(f"<rect x='{x}' y='{ly - 10}' width='12' height='12' fill='{colour}'/>")
        out.append(_text(x + 18, ly, label, 11, fill=MUTED))
        x += w + 18
    out.append(_text(left, ly + 26, NOT_MEDICAL, 11, fill=MUTED))
    out.append("</svg>")
    return "\n".join(out)


def delay_svg(delays_seconds: list[float]) -> str:
    """Share of puffs that had arrived, against days since the puff."""
    ds = sorted(max(s, 0.0) / 86400 for s in delays_seconds)  # a fast sensor clock reads as 0
    n = len(ds)
    longest = max(ds[-1], 1.0) if ds else 1.0
    x_max = float(int(longest) + 1)
    left, top, w, h = 64, 64, 640, 280
    width, height = left + w + 40, top + h + 96

    def px(days: float) -> float:
        return left + w * days / x_max

    def py(share: float) -> float:
        return top + h * (1 - share)

    pts = [(px(0), py(0))]
    pts += [(px(d), py((i + 1) / n)) for i, d in enumerate(ds)]
    # keep the file small: at most about 300 points, always the last one
    step = max(len(pts) // 300, 1)
    pts = [*pts[::step], pts[-1]]
    out = [
        f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {width} {height}' "
        f"width='{width}' height='{height}' role='img' "
        "aria-label='How long puffs took to arrive after they happened'>",
        f"<rect width='{width}' height='{height}' rx='8' fill='#fff' stroke='#d0d7de'/>",
        _text(16, 26, "How late the puffs arrived", 15),
        _text(
            16,
            44,
            "Share of puffs that had reached the pipeline, by days since the puff, "
            "by the sensor's clock. Synthetic seed 1.",
            11,
            fill=MUTED,
        ),
    ]
    for pct in (0, 25, 50, 75, 100):
        y = py(pct / 100)
        out.append(
            f"<line x1='{left}' x2='{left + w}' y1='{y:.1f}' y2='{y:.1f}' stroke='#eaeef2'/>"
        )
        out.append(_text(left - 8, y + 4, f"{pct}%", 11, "end", MUTED))
    step_days = 5 if x_max > 20 else 2
    for d in range(0, int(x_max) + 1, step_days):
        out.append(_text(px(d), top + h + 18, str(d), 11, "middle", MUTED))
    out.append(
        _text(left + w / 2, top + h + 38, "days after the puff happened", 11, "middle", MUTED)
    )
    if ds:
        out.append(
            "<polyline fill='none' stroke='#08519c' stroke-width='2' points='"
            + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
            + "'/>"
        )
        for share, label in ((0.5, "half"), (0.9, "nine in ten"), (0.99, "99 in 100")):
            at = ds[min(int(share * n), n - 1)]
            out.append(f"<circle cx='{px(at):.1f}' cy='{py(share):.1f}' r='4' fill='#f0a030'/>")
            out.append(_text(px(at) + 8, py(share) + 16, f"{label}: {at:.1f} days", 11))
    out.append(_text(left, height - 16, NOT_MEDICAL, 11, fill=MUTED))
    out.append("</svg>")
    return "\n".join(out)


def controller_cells(conn: psycopg.Connection) -> dict[str, dict[date, Cell]]:
    rows = conn.execute(
        "SELECT patient_id, day, status, doses_taken, doses_scheduled FROM adherence_days"
        " WHERE role = 'controller'"
    ).fetchall()
    out: dict[str, dict[date, Cell]] = {}
    for patient, day, status, taken, scheduled in rows:
        out.setdefault(patient, {})[day] = Cell(status, taken, scheduled)
    return out


def build(conn: psycopg.Connection, out_dir: Path) -> list[Path]:
    stored = {
        (r[0], r[1]): r[2]
        for r in conn.execute("SELECT sensor_id, seq, sensor_time FROM actuations").fetchall()
    }
    delays = report.arrival_delays(archive.read_unique(), stored)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "controller-days.svg": heatmap_svg(controller_cells(conn), PERIOD_START, PERIOD_END),
        "arrival-delay.svg": delay_svg(delays),
    }
    for name, svg in files.items():
        (out_dir / name).write_text(svg + "\n")
    return [out_dir / n for n in files]


__all__ = ["Cell", "build", "delay_svg", "heatmap_svg"]
