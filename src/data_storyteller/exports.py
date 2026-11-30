"""Rich exports for Data Storyteller: Excel workbook (.xlsx) and standalone HTML report."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import pandas as pd

from data_storyteller.models import Chart, DataStorytellerOutput

_MAX_EXCEL_ROWS = 200_000


def write_excel(
    out: Path,
    stem: str,
    frame: pd.DataFrame,
    data: DataStorytellerOutput,
) -> Path:
    """Write a formatted Excel workbook with Cleaned Data and Summary sheets."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    xlsx_path = out / f"{stem}.clean.xlsx"
    if xlsx_path.resolve().parent != out.resolve():
        raise ValueError(f"Refusing to write {stem!r} outside {out}")

    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Cleaned Data"

    headers = [str(c) for c in frame.columns]
    ws.append(headers)
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="18181B", end_color="18181B", fill_type="solid")
    for idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center")

    rows_written = 0
    for row in frame.itertuples(index=False, name=None):
        if rows_written >= _MAX_EXCEL_ROWS:
            break
        cleaned_row = [None if pd.isna(v) else _excel_scalar(v) for v in row]
        ws.append(cleaned_row)
        rows_written += 1

    ws.freeze_panes = "A2"
    if headers and rows_written > 0:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{rows_written + 1}"

    # Auto-size columns from headers + first 200 rows
    sample = frame.head(200)
    for idx, col in enumerate(headers, start=1):
        max_len = len(col)
        if col in sample.columns:
            for val in sample[col].dropna().astype(str):
                max_len = max(max_len, len(val))
        ws.column_dimensions[get_column_letter(idx)].width = min(max(max_len + 3, 10), 42)

    # Sheet 2: Summary, story takeaways, cleaning log, and column profiles
    summary_ws = wb.create_sheet("Summary")
    bold = Font(bold=True)
    title_font = Font(bold=True, size=14)
    summary_ws.append([data.story.title if data.story else f"Cleaning Summary: {data.source.file}"])
    summary_ws["A1"].font = title_font
    summary_ws.append(
        [
            f"Source: {data.source.file}",
            f"Rows: {data.cleaning.rows_in:,} → {data.cleaning.rows_out:,}",
            f"Columns: {data.cleaning.columns_in} → {data.cleaning.columns_out}",
        ]
    )
    summary_ws.append([])

    if data.story:
        summary_ws.append(["Story Takeaways"])
        summary_ws.cell(row=summary_ws.max_row, column=1).font = bold
        for page in data.story.pages:
            summary_ws.append([page.title, page.headline.text])
        summary_ws.append([])

    summary_ws.append(["Cleaning Steps", "Decided by", "Details"])
    for col_i in range(1, 4):
        summary_ws.cell(row=summary_ws.max_row, column=col_i).font = bold
    for step in data.cleaning.steps:
        summary_ws.append([step.kind, step.decided_by, step.summary])
    summary_ws.append([])

    summary_ws.append(["Column", "Type", "Role", "Aggregation", "Missing", "Distinct", "Notes"])
    for col_i in range(1, 8):
        summary_ws.cell(row=summary_ws.max_row, column=col_i).font = bold
    for prof in data.columns:
        summary_ws.append(
            [
                prof.name,
                prof.type,
                prof.role,
                prof.aggregation,
                prof.missing,
                prof.distinct,
                " ".join(prof.notes) or prof.reason,
            ]
        )

    for col_i, width in ((1, 28), (2, 16), (3, 46), (4, 16), (5, 12), (6, 12), (7, 44)):
        summary_ws.column_dimensions[get_column_letter(col_i)].width = width

    wb.save(xlsx_path)
    return xlsx_path


def _excel_scalar(value: Any) -> Any:
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:  # noqa: BLE001
            pass
    return value


def _fmt_value(value: float | None, fmt: str, unit: str | None = None) -> str:
    if value is None:
        return "—"
    if fmt == "percent":
        return f"{value * 100:.1f}%"
    if fmt == "change":
        sign = "+" if value > 0 else ""
        return f"{sign}{value * 100:.1f}%"
    if fmt == "count":
        return f"{round(value):,}"
    if fmt == "ratio":
        return f"{value:.2f}×"
    abs_v = abs(value)
    if abs_v >= 1_000_000:
        num = f"{value / 1_000_000:,.2f}M"
    elif abs_v >= 1_000:
        num = f"{value:,.0f}"
    else:
        num = f"{value:,.2f}".rstrip("0").rstrip(".")
    if unit and unit not in ("%"):
        return f"{unit}{num}" if len(unit) == 1 else f"{num} {unit}"
    return num


def _render_svg_chart(chart: Chart) -> str:
    """Render a crisp standalone inline SVG for HTML/print reports."""
    pts = chart.points
    if not pts:
        return ""
    esc = html.escape

    if chart.kind == "meter":
        p = pts[0]
        share = max(0.0, min(1.0, p.value))
        pct = f"{share * 100:.1f}%"
        return (
            '<div class="meter-box">'
            f'<div class="meter-val">{esc(pct)}</div>'
            '<div class="meter-track">'
            f'<div class="meter-fill" style="width:{share * 100:.1f}%"></div>'
            "</div>"
            f'<div class="meter-label">{esc(p.label)}</div>'
            "</div>"
        )

    if chart.kind == "bars":
        w, row_h, label_w, val_w = 640, 30, 170, 84
        h = len(pts) * row_h + 12
        max_v = max((abs(p.value) for p in pts), default=1.0) or 1.0
        bar_max = w - label_w - val_w
        parts = [
            f'<svg viewBox="0 0 {w} {h}" class="chart-svg" '
            f'role="img" aria-label="{esc(chart.title)}">'
        ]
        for i, p in enumerate(pts):
            y = i * row_h + 6
            bw = max(6.0, (abs(p.value) / max_v) * bar_max)
            fill = "#1f5eff" if p.highlight else "#a1a1aa"
            label = p.label if len(p.label) <= 22 else p.label[:21] + "…"
            val_txt = _fmt_value(p.value, chart.format, chart.unit)
            parts.append(
                f'<text x="{label_w - 10}" y="{y + 13}" text-anchor="end" '
                f'class="lbl">{esc(label)}</text>'
                f'<rect x="{label_w}" y="{y + 2}" width="{bw:.1f}" '
                f'height="18" rx="2" fill="{fill}"/>'
                f'<text x="{label_w + bw + 8:.1f}" y="{y + 13}" class="val">{esc(val_txt)}</text>'
            )
        parts.append("</svg>")
        return "".join(parts)

    if chart.kind == "line":
        w, h = 640, 220
        pl, pr, pt, pb = 54, 68, 22, 32
        vals = [p.value for p in pts]
        lo = min(0.0, *vals)
        hi = max(*vals) * 1.08 if max(*vals) > 0 else 1.0
        span = (hi - lo) or 1.0

        def sx(i: int) -> float:
            return pl + (0.0 if len(pts) < 2 else (i / (len(pts) - 1)) * (w - pl - pr))

        def sy(v: float) -> float:
            return pt + (1.0 - (v - lo) / span) * (h - pt - pb)

        d = " ".join(f"{'L' if i else 'M'}{sx(i):.1f},{sy(p.value):.1f}" for i, p in enumerate(pts))
        parts = [
            f'<svg viewBox="0 0 {w} {h}" class="chart-svg" '
            f'role="img" aria-label="{esc(chart.title)}">'
        ]
        for t in (0.0, 0.5, 1.0):
            tv = lo + t * span
            yy = sy(tv)
            tick_txt = esc(_fmt_value(tv, chart.format, chart.unit))
            parts.append(
                f'<line x1="{pl}" x2="{w - pr}" y1="{yy:.1f}" y2="{yy:.1f}" '
                'stroke="#e4e4e7" stroke-width="1"/>'
                f'<text x="{pl - 8}" y="{yy + 4:.1f}" text-anchor="end" '
                f'class="tick">{tick_txt}</text>'
            )
        parts.append(f'<path d="{d}" fill="none" stroke="#18181b" stroke-width="2"/>')
        step = max(1, len(pts) // 6)
        for i, p in enumerate(pts):
            if i == 0 or i == len(pts) - 1 or i % step == 0 or p.highlight:
                parts.append(
                    f'<text x="{sx(i):.1f}" y="{h - 8}" text-anchor="middle" '
                    f'class="tick">{esc(p.label)}</text>'
                )
            if p.highlight:
                parts.append(
                    f'<circle cx="{sx(i):.1f}" cy="{sy(p.value):.1f}" r="4.5" fill="#d93829"/>'
                )
        last = pts[-1]
        parts.append(
            f'<circle cx="{sx(len(pts) - 1):.1f}" cy="{sy(last.value):.1f}" r="4" fill="#1f5eff"/>'
            f'<text x="{sx(len(pts) - 1) + 8:.1f}" y="{sy(last.value) + 4:.1f}" class="val">'
            f"{esc(_fmt_value(last.value, chart.format, chart.unit))}</text>"
        )
        parts.append("</svg>")
        return "".join(parts)

    # dumbbell
    w, row_h, label_w, pad = 640, 34, 150, 74
    h = len(pts) * row_h + 28
    all_v = [v for p in pts for v in (p.value, p.before if p.before is not None else p.value)]
    lo = min(0.0, *all_v)
    hi = max(*all_v) * 1.05 if max(*all_v) > 0 else 1.0
    span = (hi - lo) or 1.0

    def dx(v: float) -> float:
        return label_w + pad + ((v - lo) / span) * (w - label_w - 2 * pad)

    before_lbl = esc(chart.before_label or "Before")
    after_lbl = esc(chart.after_label or "After")
    parts = [
        f'<div class="legend">○ {before_lbl} &nbsp;&nbsp; ● {after_lbl}</div>',
        f'<svg viewBox="0 0 {w} {h}" class="chart-svg" role="img" aria-label="{esc(chart.title)}">',
    ]
    for i, p in enumerate(pts):
        cy = i * row_h + 20
        frm = p.before if p.before is not None else p.value
        color = "#1f5eff" if p.highlight else "#52525b"
        anchor = "start" if p.value >= frm else "end"
        vx = dx(p.value) + (10 if p.value >= frm else -10)
        parts.append(
            f'<text x="{label_w - 10}" y="{cy + 4}" text-anchor="end" '
            f'class="lbl">{esc(p.label[:20])}</text>'
            f'<line x1="{dx(frm):.1f}" x2="{dx(p.value):.1f}" y1="{cy}" y2="{cy}" '
            f'stroke="{color}" stroke-width="2"/>'
            f'<circle cx="{dx(frm):.1f}" cy="{cy}" r="4.5" fill="#fff" '
            f'stroke="{color}" stroke-width="2"/>'
            f'<circle cx="{dx(p.value):.1f}" cy="{cy}" r="5" fill="{color}"/>'
            f'<text x="{vx:.1f}" y="{cy + 4}" text-anchor="{anchor}" class="val">'
            f"{esc(_fmt_value(p.value, chart.format, chart.unit))}</text>"
        )
    parts.append("</svg>")
    return "".join(parts)


_REPORT_CSS = """
  :root { color-scheme: light; --ink:#111; --muted:#71717a; --rule:#e4e4e7; --accent:#1f5eff; }
  body {
    margin:0; padding:40px 24px 72px;
    font-family:system-ui,-apple-system,Segoe UI,sans-serif;
    color:var(--ink); background:#fff; line-height:1.55;
  }
  main { max-width:860px; margin:0 auto; }
  header { border-bottom:2px solid var(--ink); padding-bottom:20px; margin-bottom:32px; }
  h1 { margin:0 0 8px; font-size:30px; letter-spacing:-0.02em; }
  .meta {
    color:var(--muted); font-size:13px; display:flex; flex-wrap:wrap; gap:14px;
    font-family:ui-monospace,Consolas,monospace;
  }
  .page { padding:24px 0; border-bottom:1px solid var(--rule); break-inside:avoid; }
  .eyebrow {
    font-family:ui-monospace,Consolas,monospace; font-size:11.5px;
    color:var(--muted); margin-bottom:4px;
  }
  h2 { margin:0 0 8px; font-size:21px; }
  .headline { font-family:Georgia,serif; font-size:18px; margin:0 0 18px; color:var(--ink); }
  .fig { margin:18px 0; padding:14px 16px; border:1px solid var(--rule); border-radius:2px; }
  figcaption { font-weight:600; font-size:14px; margin-bottom:10px; }
  .chart-svg { width:100%; height:auto; display:block; }
  .lbl { font-size:12px; fill:#27272a; }
  .val { font-size:12px; font-family:ui-monospace,Consolas,monospace; fill:#111; font-weight:600; }
  .tick { font-size:11px; font-family:ui-monospace,Consolas,monospace; fill:#71717a; }
  .legend { font-size:12px; color:var(--muted); margin-bottom:6px; }
  .meter-val { font-size:28px; font-weight:700; font-family:ui-monospace,Consolas,monospace; }
  .meter-track { height:8px; background:#e4e4e7; border-radius:2px; margin:8px 0; overflow:hidden; }
  .meter-fill { height:100%; background:var(--accent); }
  .meter-label, .note, .muted { font-size:13px; color:var(--muted); }
  table { width:100%; border-collapse:collapse; font-size:13px; margin-top:12px; }
  th, td { text-align:left; padding:8px 10px; border-bottom:1px solid var(--rule); }
  th { font-size:12px; color:var(--muted); text-transform:uppercase; letter-spacing:0.03em; }
  .print-btn {
    float:right; padding:6px 12px; border:1px solid var(--ink);
    background:#fff; cursor:pointer; font-size:12.5px; border-radius:2px;
  }
  @media print { .print-btn { display:none; } body { padding:12px; } }
"""


def write_html_report(out: Path, stem: str, data: DataStorytellerOutput) -> Path:
    """Write a standalone, printable HTML report with inline SVG charts."""
    html_path = out / f"{stem}.report.html"
    if html_path.resolve().parent != out.resolve():
        raise ValueError(f"Refusing to write {stem!r} outside {out}")

    esc = html.escape
    title = data.story.title if data.story else f"Data Report: {data.source.file}"
    sections: list[str] = []

    if data.story:
        for idx, page in enumerate(data.story.pages, start=1):
            charts_html = "".join(
                f'<figure class="fig"><figcaption>{esc(c.title)}</figcaption>'
                f"{_render_svg_chart(c)}"
                + (f'<p class="note">{esc(c.note)}</p>' if c.note else "")
                + "</figure>"
                for c in page.charts
            )
            body_html = (
                "<ul>" + "".join(f"<li>{esc(s.text)}</li>" for s in page.body) + "</ul>"
                if page.body
                else ""
            )
            actions_html = (
                '<ol class="actions">'
                + "".join(
                    f"<li><strong>{esc(a.text)}</strong><br>"
                    f'<span class="muted">How to test: {esc(a.check)}</span></li>'
                    for a in page.actions
                )
                + "</ol>"
                if page.actions
                else ""
            )
            sections.append(
                '<section class="page">'
                f'<div class="eyebrow">{idx} / {len(data.story.pages)} · {esc(page.role)}</div>'
                f"<h2>{esc(page.title)}</h2>"
                f'<p class="headline">{esc(page.headline.text)}</p>'
                f"{charts_html}{body_html}{actions_html}"
                "</section>"
            )

    steps_html = (
        "<ul>"
        + "".join(
            f"<li><code>{esc(s.decided_by)}</code> — {esc(s.summary)}.</li>"
            for s in data.cleaning.steps
        )
        + "</ul>"
        if data.cleaning.steps
        else '<p class="muted">Nothing needed changing.</p>'
    )
    cols_rows = "".join(
        f"<tr><td><strong>{esc(c.name)}</strong></td><td>{esc(c.type)} ({esc(c.role)})</td>"
        f"<td>{esc(c.aggregation)}</td><td>{c.missing:,}</td><td>{c.distinct:,}</td></tr>"
        for c in data.columns
    )

    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title>
<style>{_REPORT_CSS}</style>
</head>
<body>
<main>
  <header>
    <button class="print-btn" onclick="window.print()">Print / Save PDF</button>
    <h1>{esc(title)}</h1>
    <div class="meta">
      <span>source: {esc(data.source.file)}</span>
      <span>rows: {data.cleaning.rows_in:,} &rarr; {data.cleaning.rows_out:,}</span>
      <span>columns: {data.cleaning.columns_in} &rarr; {data.cleaning.columns_out}</span>
    </div>
  </header>
  {"".join(sections)}
  <section class="page">
    <h2>Cleaning log</h2>
    {steps_html}
  </section>
  <section class="page">
    <h2>Columns ({len(data.columns)})</h2>
    <table>
      <thead><tr>
        <th>Column</th><th>Type</th><th>Aggregation</th><th>Missing</th><th>Distinct</th>
      </tr></thead>
      <tbody>{cols_rows}</tbody>
    </table>
  </section>
</main>
</body>
</html>
"""
    html_path.write_text(doc, encoding="utf-8")
    return html_path
