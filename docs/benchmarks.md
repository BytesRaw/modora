# Modora benchmarks

The published numbers of milestone M4 (PLAN P9). Measured 2026-11-29/30 on the development server: Linux x86-64 (4 vCPU, AMD EPYC), Python 3.14.10,
SQLite 3.54.1, PostgreSQL 18.6 on localhost. Numbers from one machine do not carry over to
another; rerun the scripts below to compare on yours. CI gates regressions with an A/B run
of the same suites on the same runner (`tools/bench/ab.py`), never with recorded numbers.

Contents: [reference flows](#reference-flows-plan-p92) · [framework suites](#framework-suites) ·
[profile and hot spots](#profile-of-the-reference-flows-plan-p91) ·
[native speedups](#native-speedups-plan-p93-p94) · [free-threaded Python](#free-threaded-python-plan-p95)

## Reproducing

```bash
uv sync --group bench
uv run --group bench python tools/bench/run.py --pg-url postgresql://modora:modora@localhost:5432/modora_bench --json results.json
uv run --group bench python tools/bench/run.py --only flows,pgflows --pg-url …   # one family
```

`run.py` prints one table of every suite (SQLite always; PostgreSQL with `--pg-url`); the
sizes of the flows can be changed with `MODORA_BENCH_FLOW_ORDERS`, `…_CONFIRM` and `…_IMPORT`.
The tables below are one run of that command, on the machine described above.

## Reference flows (PLAN P9.2)

```bash
uv run --group bench python tools/bench/run.py --only flows,pgflows --pg-url postgresql://…/modora_bench
```

The `flows` (SQLite) and `pgflows` (PostgreSQL) suites of `tools/bench/run.py` time the flows
below without a profiler: each in its own transaction, rolled back afterwards, as the admin
user with a cold cache, the read-only ones best of 3. CI runs them with every other suite and
keeps the results of each commit (`bench-results-<sha>`).

| Flow | SQLite 3.54 | PostgreSQL 18 |
|---|---:|---:|
| create 10,000 orders with 1–5 lines (30,000 lines) | 3,097 ms | 8,825 ms |
| list load: 80 orders | 17.8 ms | 27.8 ms |
| list load: 1,000 orders | 50.1 ms | 66.4 ms |
| list load: 10,000 orders | 237 ms | 239 ms |
| form load: 100 orders with lines (each a new transaction) | 2,029 ms (20 ms each) | 3,646 ms (36 ms each) |
| confirm 1,000 orders (emails and PDFs queued) | 108 ms | 325 ms |
| dashboards: 3 `read_group` over 10,000 orders | 27.9 ms | 35.6 ms |
| import 50,000 contacts (4 columns, a country by name) | 4,648 ms | 7,960 ms |

## Framework suites

The building blocks the design rests on (ARCHITECTURE §12), from the same run.

| Case | SQLite | PostgreSQL 18 |
|---|---:|---:|
| 200,000 rows × 7: raw driver fetch | 394 ms | 445 ms |
| … SQLAlchemy Core `select().all()` | 650 ms | 528 ms |
| … SQLAlchemy ORM `scalars(select(Model)).all()` | 4,007 ms | 3,946 ms |
| 50,000 inserts: SQLAlchemy Core / SQLAlchemy ORM | 399 / 4,162 ms | 2,713 / 6,545 ms |
| 200,000 rows to JSON: dicts + orjson / built by the database | 701 / 194 ms | 1,104 / 664 ms |
| Modora: create 10,000 orders (batch) | 451 ms | 856 ms |
| Modora: create 10,000 lines + compute subtotals and totals | 671 ms | 1,321 ms |
| Modora: search + read 10,000 orders, cold cache | 120 ms | 127 ms |
| Modora: `mapped("customer_id.name")` over 10,000 orders, cold (3 queries) | 141 ms | 148 ms |
| Modora: write 10,000 orders + flush | 135 ms | 329 ms |
| Modora: write prices of 10,000 lines + recompute chain | 732 ms | 1,213 ms |
| Modora: `read_group` by customer (500 groups) | 7.8 ms | 9.2 ms |
| Modora: unlink 10,000 orders (cascading lines) | 102 ms | 225 ms |
| API: `search_read` 10,000 rows, dicts + encoder / DB-built JSON | 191 / 62 ms (3.1×) | 234 / 107 ms (2.2×) |

| Case | Result |
|---|---:|
| field access per record: descriptor / plain dict / bulk over the cache column | 842 / 100 / 70 ns |
| JSON dumps of 100,000 rows: json / orjson / msgspec | 232 / 33 / 44 ms |
| a 150-node form with 180 XPath inheritances, per cache fill | 18.6 ms |
| Typst: a 500-row table to PDF | 43 ms |

## Profile of the reference flows (PLAN P9.1)

The flows are what users and programs do with the `shop` app (`tools/bench/flows.py`): open a
list of 80, 1,000 or 10,000 orders (`search_read_spec`, as the web client), open 100 order
forms with their lines (`read_spec`, a cold cache each time), confirm 1,000 orders, read three
dashboard groupings over 10,000 orders, import 50,000 contacts, on 10,000 generated orders of
200 customers with 1 to 5 lines each. They run as the admin user (access rules apply).

```bash
uv run --group bench python tools/bench/profile_flows.py --pg-url postgresql://…/modora_bench
uv run --group bench python tools/bench/profile_flows.py            # SQLite
```

For each flow the script reports wall time, SQL statements and the time spent in them, and,
with pyinstrument sampling, the functions with the most self time.

### Before and after, PostgreSQL 18

| Flow | Before: ms (queries) | After: ms (queries) | |
|---|---:|---:|---:|
| create 10,000 orders with 30,000 lines | 153,500 | 10,500 | 14.6× |
| list load: 80 orders | 192 (15) | 71 (9) | 2.7× |
| list load: 1,000 orders | 235 (15) | 72 (5) | 3.3× |
| list load: 10,000 orders | 506 (15) | 417 (5) | 1.2× |
| form load: 100 orders with lines | 19,736 (2,006) | 5,009 (606) | 3.9× |
| confirm 100 orders | 13,582 (1,236) | — | |
| confirm 1,000 orders | about 136,000 (12,000) | 286 (12) | about 475× |
| dashboards: 3 `read_group` over 10,000 orders | 126 (12) | 88 (4) | 1.4× |
| import 50,000 contacts | 45,298 (62) | 14,220 (52) | 3.2× |

(*Confirm 1,000* before is ten times the measured *confirm 100*; the confirmation email and its
PDF are now rendered by a job worker, so the after column does not include them: a worker
renders an order's email and PDF in about 35 ms.)

### The ten hot spots

1. **Multi-row `INSERT` on PostgreSQL.** A page of 1,000 rows of 25 columns is a statement
   with 25,000 placeholders, which psycopg parses again for every page (`_split_query`,
   `_query2pg_nocache`: 21% of all sampled time): about 640 ms per page. *Fixed:* inserts send
   one array per column, `INSERT … SELECT … FROM unnest(…) WITH ORDINALITY`
   (`modora.db.functions.insert_returning_ids`): 4.4× for 20,000 rows of 8 columns, and the
   bulk of the gains above for creates and imports.
2. **Access rules recomputed in every transaction.** Each request read the rules and walked
   the user's implied groups one level per query: about 10 queries and over half of a form
   load. *Fixed:* `sys.access` keeps an `AccessSnapshot` per registry, checked against an
   access stamp in the database (one query per transaction) that changes to rules, groups and
   memberships bump at commit.
3. **Record checks when a rule allows everything.** Taking the snapshot path first returned an
   always-true rule instead of "no rule", so every read ran a pointless record query (caught
   by this profile). *Fixed:* a granting rule without domain means no record rule.
4. **One sequence `UPDATE` per created order.** *Fixed:* `sys.sequence.next_many_by_code(code,
   count)` reserves a batch of numbers in one statement; `shop.order.create` uses it.
5. **Rendering the confirmation inline.** `action_confirm` rendered the template and a PDF per
   order (Typst, about 35 ms each) inside the user's request. *Fixed:* confirming queues one job
   for the batch, which posts the emails (whose sending is another job).
6. **Followers added one record at a time** (2 queries per confirmed order). *Fixed:*
   `mail.thread._subscribe({record: contacts})` adds them for a batch in two queries.
7. **Batched `UPDATE`s on PostgreSQL** ran as a pipelined `executemany`. *Fixed:* flushes send
   `UPDATE … FROM unnest(:ids, :col…)` (`update_rows`), 2.7× for 10,000 rows (ARCHITECTURE §12).
8. **Building 10,000 rows of a list in Python** (`read_spec`: 376 of 417 ms for 10,000 orders)
   — open; it is the candidate the speedups crate measures (P9.4).
9. **Statement construction per read**: SQLAlchemy Core builds and compiles each `SELECT` of a
   form's reads (`Query.select`, `_memoized_property`, `_generate_cache_key`): most of the 36 ms
   of Python per form load — open.
10. **Converting import cells** (`data_exchange._convert`: 0.9 s of 14 s for 50,000 rows) and
    **psycopg dumping arrays element by element** (`_dump_list`: 1.2 s) — small; no change.

The remaining time of the PostgreSQL flows is mostly round trips (`psycopg wait`: 22%).

## Native speedups (PLAN P9.3, P9.4)

`packages/modora-speedups` (PyO3 + maturin) holds native code with pure-Python twins and shared
tests (`packages/modora/tests/tools/test_speedups.py`). Modora uses a native function only when
it measures faster.

| Candidate | Where the profile puts it | Python | Native | Used |
|---|---|---:|---:|---|
| `encode_rows`: 10,000 rows × 6 columns → JSON | 10 ms of a 10,000-row list load | 15.8 ms (dicts + orjson) | 22.3 ms | no |
| CSV/XLSX cell conversion | 0.9 s of a 50,000-row import | — | not built | no |
| field access, recordset iteration | most of the remaining Python time | — | — | never (ARCHITECTURE §12) |

orjson is already SIMD Rust, so building dicts and calling it beats a generic encoder that
inspects each Python value through PyO3. The rest of the time is round trips and the ORM's
per-record path, which stays in Python by design.

## Free-threaded Python (PLAN P9.5)

```bash
uv run python tools/bench/bench_threads_orm.py 4 [database URL]                  # GIL build
~/.venvs/modora-3.14t/bin/python tools/bench/bench_threads_orm.py 4 [URL]       # free-threaded
uv run python tools/bench/bench_threads_server.py --server "label=python:workers" …
```

The web client's two most common calls on the shop (a list of 80 orders, then an order form
with its lines), each in its own transaction like a request, in one thread and in four threads
of one process (`bench_threads_orm.py`, requests per second):

| Build | Database | 1 thread | 4 threads | scaling |
|---|---|---:|---:|---:|
| 3.14 (GIL) | SQLite | 32.7 | 19.8 | 0.61× |
| 3.14t (free-threaded) | SQLite | 26.8 | 20.8 | 0.77× |
| 3.14 (GIL) | PostgreSQL 18 | 13.2 | 14.1 | 1.06× |
| 3.14t (free-threaded) | PostgreSQL 18 | 10.2 | 16.3 | 1.60× |

The same mix over HTTP against `modora run` with 8 client processes (`bench_threads_server.py`,
SQLite, the client sharing the 4 vCPUs): one GIL process 21–28 requests/s, four GIL worker
processes 59–99 requests/s (the spread is between runs on this VM), one free-threaded process
25–28 requests/s; `--workers 4` on the free-threaded build performed like one process.

**Decision: process workers on the GIL build stay the default.** On the free-threaded build
single-threaded work is 20–25% slower, threads scale to 1.6× on PostgreSQL and not at all on
SQLite, and lxml (needed by addons whose view inheritance uses custom XPath, like
`shop_discount`) turns the GIL back on when it loads. Modora keeps running and being tested on
3.14t (CI), and its code stays thread-safe; the evaluation also found that every request of a
process queued on the per-database registry lock while reading the registry sequence, which is
fixed (the lock is now taken only to rebuild). To revisit with Python 3.15 and a free-threaded
lxml.
