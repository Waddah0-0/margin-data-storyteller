# Changelog

All notable changes to this agent are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.4] - 2026-12-01

### Changed
- `stop_after` now defaults to `"story"` and is marked prominent in the UI so charts, narrative, and exports run out of the box.

### Added
- Optional cleaning questions at Checkpoint 1 for missing values, extreme numeric outliers, and excluded columns.
- Visualization & narrative controls: breakdown dimensions, time granularity, chart styles, and audience tone.
- Formatted Excel workbook (`<stem>.clean.xlsx`) and standalone printable HTML report (`<stem>.report.html`) with inline SVG charts.

## [0.1.3] - 2026-11-27

### Added
- In story mode, `output_dir` also gets `<name>.pbip.zip`: a Power BI project with the
  cleaned table (personal-data columns left out), a model with measures for the main facts,
  and a report page for each story page. Not yet opened in Power BI Desktop.

## [0.1.2] - 2026-11-20

### Security
- A table name in a SQLite file could lead the cleaned CSV and the report out of the output
  folder. Names are now cleaned of folders and special characters before they're used.

### Fixed
- A table name with a `/` in it no longer stops the run on Linux and macOS.
- A path to a device or a pipe is refused with a clear error instead of being read.

## [0.1.1] - 2026-11-02

### Added
- In the web UI (margin-api 0.1.2 or later), the data file can be uploaded instead of typed
  as a path, and the cleaned table and the report are offered for download.

### Fixed
- The description of `stop_after` still said the story was not built yet.

### Security
- Text in the cleaned CSV that a spreadsheet would run as a formula gets a `'` in front, and the
  run's warnings and the report say how many cells that changed. Plain negatives and phone
  numbers are left alone.
- Excel and Parquet files that unpack to more than 2 GB are refused.
- SQLite files can't call functions with side effects from their schema, and a `#` or `?` in
  their path is read as part of the path.
- The SQL that checks each fact can't reach a file or the network.
- The model is told, behind a random marker, that names from the file are data, not instructions.

## [0.1.0] - 2026-10-29

### Added
- Reads CSV, TSV, Excel, Parquet, JSON and SQLite; detects encodings and delimiters, and
  reads text files as text so nothing is guessed on the way in.
- Finds the table: skips title rows, combines column names split over two rows, names the
  columns of a file without names, and makes every name unique.
- Cleans numbers (currency signs, percentages, separators, decimal commas, negatives in
  brackets, Arabic-Indic digits), dates in any order, markers that mean no value, extra
  spaces, different spellings of one label, empty rows and columns, total rows and
  repeated rows.
- Asks, in one batch, about anything the file can't settle, with the evidence and a
  suggested answer. Answers can be given up front, or every suggestion taken with
  `assume_defaults`.
- A final check against the file: every value is in the result or left empty by a step
  that says so, and every removed row is explained.
- Describes each column: its role, how its values add up and why, its unit, and whether it
  looks like personal data (whose values are then left out of the report).
- `stop_after="story"` sets up the story: the main number, what one row is, the main date,
  how unclear numbers add up, and which columns to focus on in a wide table.
- Writes the cleaned table as CSV and the report as JSON to `output_dir`.
- Finds the facts for the story: totals, changes over time (with incomplete first or last
  periods left out), trends, breakdowns and concentration, groups that grew or shrank
  (in total and per row), gaps between groups, correlations, anomalies (also at a finer
  time grain, per day of each period), outlier rows and Simpson's paradox. p-values are
  corrected for the number of tests.
- Every fact is recomputed in DuckDB from separately written SQL and must match within
  0.0001, or the run fails.
- Link ids that repeat (a customer id in an orders table), columns of years, and 0/1 flags
  are recognised.
- Writes the story: a second checkpoint to choose the insights and give context; pages laid
  out by rules; a model writes with fact tokens instead of numbers; a validator refuses
  typed numbers, unknown names, wrong directions, unsupported causes, unhedged
  low-confidence claims and paradox-blind quotes, and sends the problems back twice at
  most; a template writes the story when the model is missing or keeps failing.
- Charts for each story page, drawn from the facts: a line over time, bars, before-and-after
  dots and a meter. Anomaly facts carry the series they were found in, also checked in
  DuckDB.
- Its own result view in the web UI: the story page by page with its charts, every number
  a button that opens its fact (method, rows, confidence, caveats, the SQL that checked
  it), a table view for every chart, and how the data was cleaned.
