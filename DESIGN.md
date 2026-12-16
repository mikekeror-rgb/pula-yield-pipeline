# Production design

**Scenario:** new country data arrives every month from several partners; the pricing team reads the output.

The pipeline in this repo runs on a laptop with one command. This design keeps the same steps and adds what several partners need: separate runs per delivery, saved history and alerts. The most important rule: nothing reaches pricing without passing the checks.

---

## 1. Architecture

```mermaid
flowchart LR
    P[Partner files<br/>monthly, per country] --> L[Landing<br/>raw files + checksum]
    L --> R[Raw layer<br/>unchanged]
    R --> C[Clean layer<br/>types, tidy text]
    C --> Q1{Block checks}
    Q1 -- fail --> X[Stop: nothing published<br/>alert + ask partner]
    Q1 -- pass --> F[Fact + lookups]
    F --> Q2{Warn checks}
    Q2 --> A{Person approves<br/>new version}
    A --> M[Pricing tables<br/>versioned]
    M --> T[Pricing team]
    Q2 --> D[DQ report + alerts]
```

Partner files arrive each month and are stored exactly as received, with a checksum, then loaded unchanged into a raw layer and tidied into a clean layer with proper data types. Block checks run on the clean data: if one fails, nothing is published, the team is alerted and the partner is asked for a fix; if they pass, the fact and lookup tables are built. Warn checks then flag or exclude doubtful rows, which produces versioned tables for the pricing team, along with a data quality report and alerts.

---

## 2. Orchestration and scheduling

I would use Dagster. It is Python, so the functions become its steps. It can split work into partitions, and a failed check can stop the steps after it, which is how my block checks work.

- **Trigger:** A run starts when the file arrives. A monthly schedule looks for deliveries that are overdue.
- **Partition:** partner, country and delivery month. Delivery month is not crop year, because one file can hold many years.
- **Country settings:** valid seasons, crop units and district aliases are configuration, not code.

Plain cron would do for one partner, but it won't show which delivery failed or needs rerun. Airflow is more to operate than a few monthly files justify.


---

## 3. Reruns, backfills, and late or corrected data

- **Reruns:** The builds run in one transaction, so it gives the same result each time, and a failure changes nothing. In production a run replaces only its own partition
- **Backfills:** rebuild the chosen partitions from the stored original files.
- **Late data:** doesn't hold up other partners. The late country keeps its last good version, with its date showing.
- **Corrected data:** is stored beside the old file under its own checksum. We rebuild that partition and save what changed: rows added, removed and edited, and the effect on yields.

Outlier and area-jump checks compare years, so a correction reruns them on the country's full history.

---

## 4. Where the quality checks sit, and what happens when one fails

| Checkpoint | Checks | On failure |
|---|---|---|
| On arrival | checksum, columns, row count | stop |
| After clean | 5 block checks, e.g. duplicates, unknown season | stop |
| After fact | 12 warn checks, e.g. zero production, outliers | flag or exclude rows |
| Before publishing | yields and row counts against the last version | a person approves |

Block: the build is undone, but the check results are kept. The partner gets the failing rows, and pricing keeps the last good version. Warn: excluded rows stay in the fact table but not in the pricing table, and flagged rows carry their flags.

This delivery passed every block check, but the warn checks show why they matter:

- Zero or missing? 3,523 rows report zero production and 3,730 are blank. A zero may be a total crop failure or missing data, so both are excluded until the partner explains.
- Mixed units: coconut yields run from 2 to 38,800 per hectare within West Bengal alone. All 1,985 rows are excluded.
- Changed boundaries: Firozepur appears to crop four times its land area. Fazilka was split from it in 2011, and the map shows only what remains. Boundaries therefore need versions with dates.

---

## 5. Storage layers and cloud layout

```text
s3://…/landing/partner=/country=/delivery=/<sha256>/   original file, never changed
s3://…/clean/  fact/                                   Parquet, same partitions
s3://…/pricing/run_id=/   dq/run_id=/                  one folder per run, all kept
s3://…/boundaries/version=/                            map files by date
```

A container on ECS Fargate runs Python and DuckDB. Runs write Parquet, because only one process at a time can write to a DuckDB file. Pricing queries an Athena view that points to the approved version, so publishing is one switch. Partner credentials sit in Secrets Manager, and alias tables in Git, where changes are reviewed.

Cost: this delivery is 15 MB, so data volume hardly matters. Keeping Dagster on is the main cost, at about $36 a month (1 vCPU, 2 GB) plus a small database. Pipeline runs, storage and queries should add only a few dollars. Satellite or weather data would change that.

---

## 6. Monitoring, alerting, and telling consumers about changes

We watch run success and duration, days since each partner's last delivery, row counts, each check's failure rate over time, and the share of districts matched to a map (647 of 652 today).

Alerts: a block failure or overdue delivery goes to the data team and the partner contact. A jump in a warn check goes to the data team.

The pricing team learns about changes in three ways: a run_id on every row, a short note with each release (countries changed, rows excluded and why, how yields moved), and a data contract listing columns and units. Breaking changes are announced first.

---

## 7. Trade-offs and what I would do first

DuckDB is simple and cheap, but won't suit many people writing at once. Strict block checks can delay a whole delivery, but a late price is easier to fix than a wrong one.

I would build in this order: (1) partitions and stored originals, (2) saved check history with alerts, (3) versioned pricing tables, (4) Dagster, (5) a second country, to prove the settings approach works.
