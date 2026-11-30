"""Turning a cleaning into the agent's result: the summary, findings with evidence, files."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
from margin_core import Answer, Evidence, Finding

from data_storyteller.cleaning import Clean
from data_storyteller.columns import StepRecord
from data_storyteller.ingest import Source
from data_storyteller.models import (
    Change,
    CleaningReport,
    ColumnProfile,
    DataStorytellerOutput,
    SourceInfo,
    Step,
    TableInfo,
)
from data_storyteller.names import safe_name

ANSWERED = {
    "user": "You chose",
    "preset": "Given with the run",
    "default": "Assumed, not confirmed",
}
READ_AS = {"number": "numbers", "date": "dates", "text": "text", "empty": "empty"}
TOP_FACTS = 10
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
PLAIN_SIGNED = re.compile(r"^[+-][\d\s().,-]*$")  # -5 or +1 (555) 010-0100: harmless, left alone

TITLES = {
    "header": "Where the data starts",
    "names": "Column names",
    "empty_markers": "{column}: values that mean empty",
    "numbers": "{column}: read as numbers",
    "dates": "{column}: read as dates",
    "trim": "{column}: extra spaces",
    "spellings": "{column}: one spelling per value",
    "currency_split": "{column}: currencies kept apart",
    "empty_columns": "Empty columns",
    "empty_rows": "Empty rows",
    "total_rows": "Total rows",
    "duplicates": "Repeated rows",
    "missing_values": "Missing values",
    "outliers": "Extreme outliers",
    "exclude_columns": "Excluded columns",
}


def step_model(step: StepRecord) -> Step:
    return Step(
        id=step.id,
        kind=step.kind,
        column=step.column,
        summary=step.summary,
        decided_by=step.decided_by,
        question_ids=step.question_ids,
        cells_changed=step.cells_changed,
        cells_emptied=len(step.emptied),
        rows_removed=len(step.removed_rows),
        examples=[Change(row=r, before=str(b), after=a) for r, b, a in step.examples],
        unreadable=[Change(row=r, before=v, after=None) for r, v in step.failures],
    )


def output(
    source: Source, table: str, clean: Clean, columns: list[ColumnProfile]
) -> DataStorytellerOutput:
    raw = source.tables[table]
    return DataStorytellerOutput(
        source=SourceInfo(
            file=source.path.name,
            format=source.format,
            encoding=source.encoding,
            delimiter=source.delimiter,
            tables=[
                TableInfo(name=t.name, rows=len(t.rows), columns=t.width)
                for t in source.tables.values()
            ],
            table=table,
            header_row=clean.header_row,
            title=clean.title_text,
            notes=source.notes,
        ),
        cleaning=CleaningReport(
            rows_in=clean.rows_in,
            rows_out=len(clean.frame),
            columns_in=raw.width,
            columns_out=len(clean.frame.columns),
            steps=[step_model(s) for s in clean.steps],
            check=clean.check,
        ),
        columns=columns,
    )


def findings(data: DataStorytellerOutput, answers: dict[str, Answer]) -> list[Finding]:
    found = []
    for step in data.cleaning.steps:
        evidence = [
            Evidence(
                kind="decision",
                location=answers[q].prompt,
                detail=f"{ANSWERED.get(answers[q].source, answers[q].source)}: {answers[q].label}",
            )
            for q in step.question_ids
            if q in answers
        ]
        evidence += [
            Evidence(
                kind="change",
                location=f"row {c.row}",
                detail=f"{c.before} → {c.after}" if c.after is not None else f"{c.before} → empty",
            )
            for c in step.examples
            if c.before
        ]
        evidence += [
            Evidence(kind="unreadable", location=f"row {c.row}", detail=f"{c.before} → left empty")
            for c in step.unreadable
        ]
        title = TITLES.get(step.kind, step.kind).format(column=step.column)
        found.append(Finding(title=title, summary=step.summary + ".", evidence=evidence))

    for column in data.columns:
        for note in column.notes:
            found.append(
                Finding(
                    title=f"{column.name}: worth knowing",
                    summary=note,
                    evidence=[
                        Evidence(
                            kind="column",
                            location=column.name,
                            detail=f"Read as {READ_AS[column.type]}: "
                            f"{column.role.replace('_', ' ')}, because {column.reason}",
                        )
                    ],
                )
            )

    found.append(
        Finding(
            title="Every value is accounted for",
            summary="The result was checked against the file, independently of the steps: "
            "nothing was lost or changed without a step saying so.",
            evidence=[Evidence(kind="check", detail=line) for line in data.cleaning.check],
        )
    )

    if data.story is not None:
        facts = {f.id: f for f in (data.facts.facts if data.facts else [])}
        pages = []
        for page in data.story.pages:
            evidence = [
                Evidence(
                    kind="fact" if s.fact_ids else "note",
                    location=", ".join(s.fact_ids) or None,
                    detail=s.text,
                )
                for s in page.body
            ]
            evidence += [
                Evidence(
                    kind="to test",
                    location=", ".join(a.fact_ids) or None,
                    detail=f"{a.text} How: {a.check}",
                )  # fmt: skip
                for a in page.actions
            ]
            evidence += [
                Evidence(kind="caveat", location=i, detail=c)
                for i in page.fact_ids
                if i in facts and facts[i].kind not in ("partial_period", "simpsons")
                for c in facts[i].caveats
            ]
            pages.append(Finding(title=page.title, summary=page.headline.text, evidence=evidence))
        return pages + found  # the story first, then how the data was cleaned

    if data.facts is not None and data.facts.facts:
        top = sorted(data.facts.facts, key=lambda f: -f.importance)[:TOP_FACTS]
        found.append(
            Finding(
                title="What the data says",
                summary=f"The {len(top)} most telling of {len(data.facts.facts)} facts, each "
                "computed twice and matched. "
                + (data.facts.check[0] + "." if data.facts.check else ""),
                evidence=[
                    Evidence(
                        kind=f"{f.confidence} confidence",
                        location=f.id,
                        detail=f.statement
                        + (f" Caveat: {' '.join(f.caveats)}" if f.caveats else ""),
                    )
                    for f in top
                ],
            )
        )
    return found


def summary(data: DataStorytellerOutput, assumed: int) -> str:
    c = data.cleaning
    where = data.source.file + (f" ({data.source.table})" if len(data.source.tables) > 1 else "")
    changes = [s for s in c.steps if s.kind not in ("header",)]
    removed = sum(s.rows_removed for s in c.steps)
    emptied = sum(s.cells_emptied for s in c.steps if s.kind in ("numbers", "dates"))
    parts = [
        f"Cleaned {where}: {c.rows_out:,} rows and {c.columns_out:,} columns.",
        f"{len(changes)} change{'s' if len(changes) != 1 else ''}"
        + (f", {removed:,} row{'s' if removed != 1 else ''} removed" if removed else "")
        + (
            f", {emptied:,} unreadable value{'s' if emptied != 1 else ''} left empty"
            if emptied
            else ""
        )
        + "; every value is accounted for."
        if changes
        else "Nothing needed changing; every value is accounted for.",
    ]
    if assumed:
        parts.append(
            f"{assumed} decision{'s were' if assumed != 1 else ' was'} assumed, not confirmed."
        )
    if data.story is not None and data.story.pages:
        lead = data.story.pages[0].headline.text
        by = "a model" if data.story.written_by == "model" else "a template"
        parts = [f"{data.story.title}. {lead}", f"(Story written by {by}.)", *parts]
    return " ".join(parts)


def _quote_formula(value: Any) -> Any:
    """Text a spreadsheet would run as a formula, with a ``'`` in front so it shows as text."""
    if isinstance(value, str) and value[:1] in FORMULA_STARTS and not PLAIN_SIGNED.match(value):
        return "'" + value
    return value


def quote_formulas(frame: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """The table with formula-like text quoted, and how many cells (or names) that changed."""
    quoted = frame.copy()
    count = 0
    for column in frame.select_dtypes(include=["object", "string"]).columns:
        values = frame[column].map(_quote_formula, na_action="ignore")
        count += int((values != frame[column]).where(frame[column].notna(), False).sum())
        quoted[column] = values
    names = [_quote_formula(c) for c in frame.columns]
    count += sum(new != old for new, old in zip(names, frame.columns, strict=True))
    quoted.columns = pd.Index(names)
    return quoted, count


def write(
    folder: str,
    data: DataStorytellerOutput,
    clean: Clean,
    answers: dict[str, Answer],
    warn: Callable[[str], None] | None = None,
) -> tuple[list[str], int]:
    """Write the cleaned table (CSV), the report (JSON), and (when a story is built) a
    Power BI project bundle (.pbip.zip). Returns the paths written and how many cells were
    quoted because a spreadsheet would run them as formulas.

    The Power BI bundle is an extra: if it can't be built, ``warn`` says so and the cleaned
    table and the report are still returned."""
    out = Path(folder).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    stem = _name_part(Path(data.source.file).stem)
    if len(data.source.tables) > 1:
        # a table name comes from the file: "/../../x" must not lead out of the folder
        stem += f".{_name_part(data.source.table)}"
    csv_path = out / f"{stem}.clean.csv"
    report_path = out / f"{stem}.cleaning.json"
    if csv_path.resolve().parent != out or report_path.resolve().parent != out:
        raise ValueError(f"Refusing to write {stem!r} outside {out}")
    frame = clean.frame.copy()
    column_types: dict[str, str] = {}
    for column in clean.frame.columns:
        name = str(column)
        kind = clean.kinds.get(name, "text")
        if kind == "date":
            dates = frame[column]
            midnight = (dates.dropna() == dates.dropna().dt.normalize()).all()
            column_types[name] = "date" if midnight else "dateTime"
            frame[column] = dates.dt.strftime("%Y-%m-%d" if midnight else "%Y-%m-%d %H:%M:%S")
        elif kind == "number":
            dtype_name = str(clean.frame[column].dtype)
            column_types[name] = (
                "int64" if dtype_name.startswith(("int", "Int", "uint", "UInt")) else "double"
            )
        else:
            column_types[name] = "string"
    frame, quoted = quote_formulas(frame)
    if quoted:
        data.source.notes.append(formula_note(quoted))
    # utf-8 with a BOM, so Excel shows accents and Arabic text correctly
    frame.to_csv(csv_path, index=False, encoding="utf-8-sig", float_format="%.15g")
    report = data.model_dump(mode="json", exclude={"files"})
    report["answers"] = [a.model_dump(mode="json") for a in answers.values()]
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    written = [str(csv_path), str(report_path)]

    from data_storyteller.exports import write_excel, write_html_report

    try:
        xlsx_path = write_excel(out, stem, frame, data)
    except Exception as exc:  # noqa: BLE001
        if warn is not None:
            warn(f"The Excel workbook could not be written, so it was left out: {exc}")
    else:
        written.append(str(xlsx_path))

    if data.story is not None:
        try:
            html_path = write_html_report(out, stem, data)
        except Exception as exc:  # noqa: BLE001
            if warn is not None:
                warn(f"The HTML report could not be written, so it was left out: {exc}")
        else:
            written.append(str(html_path))

        from data_storyteller.pbip import write_pbip_zip

        try:
            zip_path = write_pbip_zip(
                out,
                stem,
                data,
                csv_path,
                clean_columns=[str(c) for c in clean.frame.columns],
                csv_columns=[str(c) for c in frame.columns],
                column_types=column_types,
            )
        except Exception as exc:  # noqa: BLE001 - any failure here only loses the extra file
            if warn is not None:
                warn(f"The Power BI project could not be written, so it was left out: {exc}")
        else:
            written.append(str(zip_path))
    return written, quoted


def _name_part(text: str) -> str:
    """Part of a file name: no folders and no characters that mean something to an OS."""
    return safe_name(text, max_len=80)


def formula_note(quoted: int) -> str:
    return (
        f"{quoted:,} value{'s' if quoted != 1 else ''} in the cleaned CSV "
        f"start{'' if quoted != 1 else 's'} like a spreadsheet formula, so a ' was put in front "
        "to stop a spreadsheet running it. Nothing else about them changed."
    )
