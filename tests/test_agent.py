"""The agent end to end: questions in one batch, answers up front, files, and the result."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import openpyxl
from data_storyteller import DataStorytellerAgent
from margin_core import QuestionBatch, RunContext


class Scripted:
    """Answers questions from a script and remembers what it was asked."""

    def __init__(self, **reply: Any) -> None:
        self.reply = reply
        self.batches: list[QuestionBatch] = []

    async def __call__(self, batch: QuestionBatch) -> Mapping[str, Any]:
        self.batches.append(batch)
        return {k: v for k, v in self.reply.items() if any(q.id == k for q in batch.questions)}


async def run(dataset: Path, responder: Scripted | None = None, **fields: Any):  # type: ignore[no-untyped-def]
    ctx = RunContext(responder=responder)
    return await DataStorytellerAgent().execute({"dataset": str(dataset), **fields}, ctx)


async def test_asks_every_question_at_once_and_uses_the_answers(messy: dict[str, Path]) -> None:
    responder = Scripted(**{"decimal:amount": "comma"})
    result = await run(messy["currency_symbols"], responder, stop_after="clean")
    assert result.status == "ok", result.error
    (batch,) = responder.batches
    assert batch.title == "Check the data" and [q.id for q in batch.questions] == ["decimal:amount"]
    assert batch.questions[0].evidence  # the values that made it ask

    data = result.data
    steps = {s["id"]: s for s in data["cleaning"]["steps"]}
    assert steps["numbers:amount"]["decided_by"] == "user"
    assert [a.source for a in result.metadata.answers] == ["user"]
    assert result.warnings == []
    finding = next(f for f in result.findings if f.title == "amount: read as numbers")
    assert finding.evidence[0].kind == "decision" and "You chose" in finding.evidence[0].detail


async def test_nothing_to_ask_means_no_questions(messy: dict[str, Path]) -> None:
    responder = Scripted()
    result = await run(messy["semicolon_eu"], responder, stop_after="clean")
    assert result.status == "ok" and responder.batches == []
    assert result.summary.startswith("Cleaned semicolon_eu.csv: 3 rows and 3 columns.")
    assert result.findings[-1].title == "Every value is accounted for"


async def test_answers_given_up_front_are_not_asked(messy: dict[str, Path]) -> None:
    responder = Scripted()
    answers = {"date_order:date_str": "dmy"}
    result = await run(messy["ambiguous_dates"], responder, stop_after="clean", answers=answers)
    assert responder.batches == []
    assert result.metadata.answers[0].source == "preset"


async def test_without_anyone_to_ask_defaults_are_marked(messy: dict[str, Path]) -> None:
    result = await run(messy["ambiguous_dates"], stop_after="clean")
    assert result.status == "ok"
    assert "1 decision was assumed, not confirmed" in result.summary
    assert result.warnings and result.warnings[0].startswith("Not confirmed:")


async def test_writes_the_clean_file_and_the_report(messy: dict[str, Path], tmp_path: Path) -> None:
    result = await run(messy["markers"], stop_after="clean", output_dir=str(tmp_path))
    written = [Path(p).name for p in result.data["files"]]
    assert written == ["markers.clean.csv", "markers.cleaning.json", "markers.clean.xlsx"]
    text = (tmp_path / "markers.clean.csv").read_text(encoding="utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["id", "score", "checked_on"]
    assert rows[1] == ["1", "", "2024-01-01"] and rows[3] == ["3", "42", "2024-01-03"]
    report = json.loads((tmp_path / "markers.cleaning.json").read_text(encoding="utf-8"))
    assert report["cleaning"]["rows_out"] == 5 and "answers" in report
    wb = openpyxl.load_workbook(tmp_path / "markers.clean.xlsx")
    assert wb.sheetnames == ["Cleaned Data", "Summary"]


async def test_a_spreadsheet_cannot_run_cells_of_the_clean_file(tmp_path: Path) -> None:
    path = tmp_path / "people.csv"
    path.write_text(
        'name,note,=SUM(1)\nann,"=HYPERLINK(""http://evil.example"",""click"")",a\n'
        "bob,=cmd|' /C calc'!A0,b\ncy,@SUM(1),c\ndee,+1+1,d\neve,+1 (555) 010-0100,e\nfay,-5,f\n",
        encoding="utf-8",
    )
    result = await run(path, stop_after="clean", output_dir=str(tmp_path / "out"))
    text = (tmp_path / "out" / "people.clean.csv").read_text(encoding="utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0][2] == "'=SUM(1)"
    notes = [r[1] for r in rows[1:]]
    assert notes[:4] == [
        '\'=HYPERLINK("http://evil.example","click")', "'=cmd|' /C calc'!A0", "'@SUM(1)", "'+1+1",
    ]  # fmt: skip
    assert notes[4:] == ["+1 (555) 010-0100", "-5"]  # phone numbers and negatives are left alone
    # it says so: in the run's warnings, and in the report next to the file
    assert any("5 values in the cleaned CSV" in w for w in result.warnings)
    report = json.loads((tmp_path / "out" / "people.cleaning.json").read_text(encoding="utf-8"))
    assert any("spreadsheet formula" in n for n in report["source"]["notes"])


async def test_a_table_name_cannot_lead_out_of_the_output_folder(tmp_path: Path) -> None:
    path = tmp_path / "sales.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE dummy (a INT)")
        connection.execute('CREATE TABLE "/../../../escaped" (name TEXT, amount INT)')
        connection.executemany(
            'INSERT INTO "/../../../escaped" VALUES (?, ?)', [(f"r{i}", i) for i in range(5)]
        )
    connection.close()
    out = tmp_path / "a" / "b" / "out"
    result = await run(path, stop_after="clean", output_dir=str(out))
    assert result.status == "ok", result.error
    written = [Path(p) for p in result.data["files"]]
    assert all(p.parent == out.resolve() for p in written)
    stem = "sales._.._.._.._escaped"
    assert [p.name for p in written] == [
        f"{stem}.clean.csv",
        f"{stem}.cleaning.json",
        f"{stem}.clean.xlsx",
    ]
    assert files_under(tmp_path) == sorted(["sales.sqlite", *(p.name for p in written)])


def files_under(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.rglob("*") if p.is_file())


async def test_story_mode_is_default_and_sets_up_story_and_exports(
    messy: dict[str, Path], tmp_path: Path
) -> None:
    responder = Scripted(grain="one department per row", audience="executive")
    result = await run(messy["no_date_data"], responder, output_dir=str(tmp_path))
    assert result.status == "ok", result.error
    assert "written from a template" in result.warnings[-1]  # no model in this test
    assert result.data["facts"]["facts"] and "all agree" in result.data["facts"]["check"][0]
    assert result.data["story"]["written_by"] == "template"
    check, story_q = responder.batches
    assert "grain" in {q.id for q in check.questions}
    assert story_q.title == "Choose the story"
    assert {"audience", "context"} <= {q.id for q in story_q.questions}
    setup_data = result.data["setup"]
    assert setup_data["north_star"] == "budget" and setup_data["grain"] == "one department per row"
    assert setup_data["aggregations"]["headcount"] == "last"
    assert setup_data["audience"] == "executive"
    written = [Path(p).name for p in result.data["files"]]
    assert any(name.endswith(".clean.xlsx") for name in written)
    assert any(name.endswith(".report.html") for name in written)
    assert any(name.endswith(".pbip.zip") for name in written)
    html_text = (tmp_path / "no_date_data.report.html").read_text(encoding="utf-8")
    assert "<!doctype html>" in html_text and "Cleaning log" in html_text


async def test_cleaning_options_fill_missing_drop_columns_and_cap_outliers(tmp_path: Path) -> None:
    rows = ["id,region,segment,junk,revenue"]
    for i in range(1, 26):
        rev = "999999" if i == 25 else ("" if i == 2 else str(100 + i * 5))
        reg = "" if i == 3 else ("North" if i % 2 else "South")
        seg = "Retail" if i % 3 else "Online"
        rows.append(f"{i},{reg},{seg},x,{rev}")
    path = tmp_path / "sales.csv"
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    responder = Scripted(
        missing_values="fill_defaults",
        outliers="cap",
        exclude_columns=["junk"],
    )
    result = await run(path, responder)
    assert result.status == "ok", result.error
    check_ids = {q.id for q in responder.batches[0].questions}
    assert {
        "missing_values",
        "outliers",
        "exclude_columns",
        "dimensions",
        "chart_styles",
    } <= check_ids
    col_names = [c["name"] for c in result.data["columns"]]
    assert "junk" not in col_names
    step_kinds = {s["kind"] for s in result.data["cleaning"]["steps"]}
    assert {"exclude_columns", "missing_values", "outliers"} <= step_kinds
    # Every filled missing value is now non-null
    rev_col = next(c for c in result.data["columns"] if c["name"] == "revenue")
    assert rev_col["missing"] == 0 and rev_col["max"] < 999999


async def test_a_workbook_with_several_sheets_asks_which(tmp_path: Path) -> None:
    workbook = openpyxl.Workbook()
    first = workbook.active
    assert first is not None
    first.title = "Small"
    first.append(["a"])
    first.append([1])
    big = workbook.create_sheet("Big")
    for row in (["b"], [1], [2], [3]):
        big.append(row)
    path = tmp_path / "two.xlsx"
    workbook.save(path)

    responder = Scripted(table="Small")
    result = await run(path, responder)
    assert responder.batches[0].questions[0].default == "Big"
    assert result.data["source"]["table"] == "Small"

    named = await run(path, table="Big")
    assert named.data["cleaning"]["rows_out"] == 3
    missing = await run(path, table="Nope")
    assert missing.status == "error" and "has no table 'Nope'" in (missing.error or "")


async def test_personal_data_never_reaches_the_result(tmp_path: Path) -> None:
    path = tmp_path / "people.csv"
    path.write_text(
        "customer_name,email,city,spend\n"
        "Ann Lee,ann@x.com,Cairo,10\n"
        "Bob Stone,bob@y.org,Riyadh,20\n",
        encoding="utf-8",
    )
    result = await run(path)
    text = json.dumps(result.model_dump(mode="json"))
    for secret in ("Ann Lee", "Bob Stone", "ann@x.com", "bob@y.org"):
        assert secret not in text
    assert "Cairo" in text  # ordinary values still show
    personal = {c["name"] for c in result.data["columns"] if c["personal"]}
    assert personal == {"customer_name", "email"}


async def test_unreadable_files_fail_clearly(tmp_path: Path) -> None:
    result = await run(tmp_path / "nope.csv")
    assert result.status == "error" and "No file" in (result.error or "")


def test_listing_the_agent_does_not_load_the_data_libraries() -> None:
    # margin list and GET /agents import every agent; pandas, scipy and duckdb wait for a run
    code = (
        "import sys, data_storyteller\n"
        "print(sorted({'pandas', 'scipy', 'duckdb'} & set(sys.modules)))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
