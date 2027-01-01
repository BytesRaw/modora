# Modora benchmarks

The published numbers of milestone M4 (PLAN P9), on the development server: Linux x86-64
(4 vCPU, AMD EPYC), Python 3.14.10, SQLite 3.54.1, PostgreSQL 18.6 on localhost. The reference
flows, the framework suites and the request overhead were measured on 2026-12-02 (after P9.7);
the profile and the free-threaded evaluation on 2026-11-29/30, with the code of that time. Numbers from one machine do not carry over to
another; rerun the scripts below to compare on yours. CI gates regressions with an A/B run
of the same suites on the same runner (`tools/bench/ab.py`), never with recorded numbers.

Contents: [reference flows](#reference-flows-plan-p92) · [framework suites](#framework-suites) ·
[profile and hot spots](#profile-of-the-reference-flows-plan-p91) ·
[request overhead](#request-overhead-plan-p97) · [native speedups](#native-speedups-plan-p93-p94) ·
[free-threaded Python](#free-threaded-python-plan-p95) ·
[Discuss](#discuss-plan-p178) · [CRM](#crm-plan-p1412) ·
[Catalogue](#catalogue-plan-p272-p274) · [Sales](#sales-plan-p283) · [Purchasing](#purchasing-plan-p293)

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
| create 10,000 orders with 1–5 lines (30,000 lines) | 3,201 ms | 11,803 ms |
| list load: 80 orders | 6.6 ms | 15.0 ms |
| list load: 1,000 orders | 19.9 ms | 24.5 ms |
| list load: 10,000 orders | 157 ms | 185 ms |
| form load: 100 orders with lines (each a new transaction) | 395 ms (4 ms each) | 1,610 ms (16 ms each) |
| confirm 1,000 orders (emails and PDFs queued) | 120 ms | 304 ms |
| dashboards: 3 `read_group` over 10,000 orders | 27.8 ms | 35.8 ms |
| import 50,000 contacts (4 columns, a country by name) | 4,118 ms | 8,024 ms |

The create flow on PostgreSQL varies most between runs on this VM (8.3 to 11.8 s for the same
code the same day: it is mostly round trips and array dumping).

## Framework suites

The building blocks the design rests on (ARCHITECTURE §12), from the same run.

| Case | SQLite | PostgreSQL 18 |
|---|---:|---:|
| 200,000 rows × 7: raw driver fetch | 363 ms | 405 ms |
| … SQLAlchemy Core `select().all()` | 507 ms | 511 ms |
| … SQLAlchemy ORM `scalars(select(Model)).all()` | 3,509 ms | 3,954 ms |
| 50,000 inserts: SQLAlchemy Core / SQLAlchemy ORM | 325 / 3,965 ms | 2,458 / 6,196 ms |
| 200,000 rows to JSON: dicts + orjson / built by the database | 601 / 182 ms | 1,005 / 581 ms |
| Modora: create 10,000 orders (batch) | 367 ms | 807 ms |
| Modora: create 10,000 lines + compute subtotals and totals | 663 ms | 1,183 ms |
| Modora: search + read 10,000 orders, cold cache | 126 ms | 108 ms |
| Modora: `mapped("customer_id.name")` over 10,000 orders, cold (3 queries) | 116 ms | 104 ms |
| Modora: write 10,000 orders + flush | 133 ms | 282 ms |
| Modora: write prices of 10,000 lines + recompute chain | 623 ms | 1,132 ms |
| Modora: `read_group` by customer (500 groups) | 6.7 ms | 8.2 ms |
| Modora: unlink 10,000 orders (cascading lines) | 76 ms | 164 ms |
| API: `search_read` 10,000 rows, dicts + encoder / DB-built JSON | 213 / 63 ms (3.4×) | 192 / 100 ms (1.9×) |

| Case | Result |
|---|---:|
| field access per record: descriptor / plain dict / bulk over the cache column | 807 / 92 / 60 ns |
| JSON dumps of 100,000 rows: json / orjson / msgspec | 231 / 33 / 46 ms |
| a 150-node form with 180 XPath inheritances, per cache fill | 17.7 ms |
| Typst: a 500-row table to PDF | 41 ms |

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

## Request overhead (PLAN P9.7)

After the profile, the cost of a small request was what remained: a list page or a form is a
few milliseconds of SQL, and every request also authenticated its caller, checked out a pooled
connection and ran its reads as separate statements. Each statement costs a round trip and,
on this VM, 0.2–0.4 ms of kernel CPU in the client, so P9.7 removed statements and work that
was the same for every request (ARCHITECTURE §3.1, §4.5, §12).

| Stage of a request (shop over HTTP, PostgreSQL) | Before | After |
|---|---:|---:|
| authentication: ORM reads of the session, its user and preferences / a per-process cache of verified credentials, checked against a session stamp | 5.5–8.5 ms | 0.2 ms |
| pool checkout: ping on every checkout / ping only after 30 s unused | 1.5 ms | 0.2 ms |
| a list page (`search_read_spec`): the search and the read of the page's columns, apart / in one query | 2 queries | 1 |
| an order form (`read_spec` with lines and names): the line ids and the lines' columns, apart / in one query | 4 queries | 3 |
| a search of all 9,000 orders' ids: result rows / one `array_agg(id ORDER BY …)` with a matching index | 21.4 ms | 6.6 ms |

The reference flows run in-process, so they show the fewer queries but not authentication or
the pool. Their query counts under the profiler went from 9, 5 and 5 to 8, 4 and 4 for the
three list loads, and from 606 to 506 for 100 form loads; the published flows above were
17.8 → 6.6 ms (SQLite) and 27.8 → 15.0 ms (PostgreSQL) for a list of 80, and 20 → 4 ms and
36 → 16 ms per form, between the 2026-11-30 run and this one.

Over HTTP, the mix of the free-threaded evaluation (a list of 80 orders and an order form,
8 clients, SQLite, `bench_threads_server.py` below) now serves 79–83 requests/s with one
process (p50 85–90 ms) and 316–371 requests/s with four worker processes (p50 17 ms), against
21–28 and 59–99 requests/s measured in P9.5 before these changes.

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

## 500 people at the same time (PLAN P20.1)

```bash
uv run --group bench python tools/bench/load.py prepare postgresql://…/modora_load
uv run python tools/bench/load.py run --url http://localhost:8069 --people 500 --seconds 600
```

The workload of ARCHITECTURE §12.1: each person has
a page open with its live connection and starts an action every ten seconds. The database holds
5,000 orders, 100,000 deals and 200,000 contacts.

**Before phase P20** (2026-12-25, version 0.2 and the changes until `533a233`): one web server with
4 worker processes, PostgreSQL 18 and the load itself together on the shared server of 4 vCPU and
8 GB described above, which is less than half of the processors the target allows. One minute
each, after everybody had signed in; times are 95th percentiles:

| Action | Target | 100 people | 500 people |
|---|---:|---:|---:|
| open a list | 400 ms | 1.5 s | 15.5 s |
| search a list or a customer | 400 ms | 1.1 s | 16.8 s |
| open a record | 400 ms | 1.6 s | 36.5 s |
| save a change | 500 ms | 1.7 s | 14.1 s |
| create an order or a contact | 600 ms | 2.2 s | 31.3 s |
| open the board of deals | 800 ms | 2.1 s | 52.2 s |
| move a deal on the board | 500 ms | 2.2 s | 17.5 s |
| open a room / write a message | 400 ms | 2.1 / 1.3 s | 14.8 / 13.1 s |
| open a dashboard | 1.5 s | 2.4 s | 35.2 s |
| a page reads its screen again after a change | 1.5 s | 1.6 s | 34.8 s |
| a message reaches a page | 1.0 s | 2.0 s | 18.8 s |
| requests per second, and failed | at most 0.1% | 56, none | 81, 3.2% |

With 100 people the server is busy but answers (half of the lists within 0.3 s). With 500 it is
far beyond what it can do: requests queue until they time out. Two reasons show in the numbers:

- **An action costs 131 ms of CPU** on average, of the web server and PostgreSQL together (a list
  43 ms, a record 119, a save 193, the board 314, a dashboard 440), measured alone. Fifty a second
  need 6.5 processors.
- **Pages that read their screen again** after somebody else's change are as many as the actions
  with 100 people, and grow with the square of the number of people: everybody's change reaches
  everybody's list.

### Cheaper requests (PLAN P20.6)

The same workload on the same server, before and after (2026-12-25/26). **CPU of one action**, of
the web server and of PostgreSQL together, one person alone, median of three rounds in turn:

| Action | Requests | CPU before | after |
|---|---:|---:|---:|
| open the board of deals | 5 → 1 | 354 ms | 180 ms |
| open a dashboard | 10 | 497 ms | 330 ms |
| save a change (opens the record first) | 4 | 195 ms | 171 ms |
| move a deal on the board | 1 | 160 ms | 118 ms |
| open a record | 3.3 → 3.2 | 121 ms | 104 ms |
| create an order or a contact | 1 | 109 ms | 72 ms |
| open a list | 1 | 57 ms | 31 ms |
| **an action of the workload, on average** | | **128 ms** | **99 ms** |

Rounds differ by up to a third on this shared server; searches, 60 at a time in two rounds, went
from 48 and 79 ms to 41 and 42, and messages did not change. **100 people for a minute**, an action
every 10 seconds each, on two web servers of 2 processes beside PostgreSQL and the load (median /
95th percentile; other work on the machine shows in the slowest moments of both):

| Action | Target (95%) | before | after |
|---|---:|---:|---:|
| open a list | 400 ms | 196 ms / 1.1 s | 68 ms / 281 ms |
| search a list or a customer | 400 ms | 410 ms / 1.4 s | 69 ms / 394 ms |
| open a record | 400 ms | 424 ms / 1.5 s | 149 ms / 735 ms |
| save a change | 500 ms | 281 ms / 955 ms | 113 ms / 510 ms |
| create an order or a contact | 600 ms | 472 ms / 1.3 s | 116 ms / 841 ms |
| open the board of deals | 800 ms | 636 ms / 1.7 s | 344 ms / 735 ms |
| move a deal on the board | 500 ms | 394 ms / 2.1 s | 256 ms / 1.6 s |
| open a room | 400 ms | 280 ms / 1.1 s | 115 ms / 1.1 s |
| write a message | 400 ms | 228 ms / 976 ms | 82 ms / 1.1 s |
| open a dashboard | 1.5 s | 1.5 s / 2.7 s | 368 ms / 1.9 s |
| load the page | 1.0 s | 538 ms / 937 ms | 220 ms / 1.2 s |
| a page reads its screen again | 1.5 s | 370 ms / 2.0 s | 90 ms / 772 ms |
| a message reaches a page | 1.0 s | 265 ms / 1.6 s | 90 ms / 986 ms |
| requests in the minute; of these, screens read again | | 3,688; 904 | 1,958; 442 |

What was changed, and what each change does:

| Change | Measured |
|---|---|
| A board is one request (`read_board`): groups and the cards of all columns, one query each | 39 → 11 queries; 218 → 91 ms of CPU in the web server |
| The companies a user may choose are kept between requests, behind the access stamp | 1 query less in every request (of 3 to 9) |
| A list with tags or other lists of records reads its rows once | a page of contacts 7 → 5 queries |
| A record rule is checked once per transaction when reading and writing have the same one | moving a deal 24.5 → 20.7 queries |
| Pages reload after longer pauses while others keep changing records (3 s, then up to 15 s for records on the screen and 60 s for others) | in a steady stream of changes of other records at most 9 reloads in 5 minutes, before about 100 |
| `random_page_cost = 1.1` for a database on SSDs, as [Deployment](deployment.md#postgresql) says | the cards of a board 48 → 20 ms in PostgreSQL |

**Free-threaded Python 3.15** was measured again (`bench_threads_orm.py`, PostgreSQL 18, two
rounds, requests per second):

| Build | 1 thread | 4 threads |
|---|---:|---:|
| 3.14 (GIL) | 25.1 / 26.9 | 39.9 / 34.6 |
| 3.15t (free-threaded) | 19.6 / 23.1 | 28.1 / 20.5 |

It is slower in one thread and in four, and the dependencies are not ready: lxml 6.2 turns the GIL
back on when it loads (the numbers are with `PYTHON_GIL=0`), and Typst, orjson and psycopg's C
driver have no wheels for it. Process workers on the GIL build stay the default.

### An hour of work (PLAN P20.7)

80 people for an hour on 2026-12-26 (`c61f938`): two web servers of 2 processes each and a job
server, beside PostgreSQL and the load on the same shared server of 4 vCPU:

| Action | Count | Target (95%) | median | 95% | 99% |
|---|---:|---:|---:|---:|---:|
| open a list | 6,390 | 400 ms | 55 ms | 228 ms | 496 ms |
| search a list or a customer | 3,581 | 400 ms | 51 ms | 231 ms | 455 ms |
| open a record | 10,611 | 400 ms | 117 ms | 416 ms | 737 ms |
| save a change | 3,716 | 500 ms | 87 ms | 278 ms | 484 ms |
| create an order or a contact | 1,151 | 600 ms | 100 ms | 385 ms | 853 ms |
| open the board of deals | 2,052 | 800 ms | 211 ms | 580 ms | 1.1 s |
| move a deal on the board | 1,157 | 500 ms | 148 ms | 497 ms | 906 ms |
| open a room | 1,052 | 400 ms | 82 ms | 317 ms | 664 ms |
| write a message | 1,755 | 400 ms | 65 ms | 244 ms | 467 ms |
| open a dashboard | 578 | 1.5 s | 224 ms | 644 ms | 1.2 s |
| load the page | 344 | 1.0 s | 147 ms | 510 ms | 1.1 s |
| print an order (PDF) | 185 | 2.0 s | 149 ms | 540 ms | 933 ms |
| import 200 contacts | 38 | 5.0 s | 237 ms | 855 ms | 1.7 s |
| a page reads its screen again | 21,593 | 1.5 s | 60 ms | 429 ms | 780 ms |
| a message reaches a page | 28,706 | 1.0 s | 77 ms | 313 ms | 629 ms |

- **97,340 requests, 5 failed** (0.005%, the limit is 0.1%): all five were two people who changed
  the same record, and the second was told so.
- **Every target is met but one**: a record opens in 416 ms at the 95th percentile, 4% above.
- **Memory does not grow**: the four web processes with their supervisors used 783 MB after 18
  minutes and 784 MB after an hour.
- **CPU**: the web servers used 1.10 processors and the job server 0.03. PostgreSQL, measured in a
  shorter run of the same load, used 0.49.

**More people** (two minutes each, PostgreSQL's CPU from its control group):

| People | Web servers | PostgreSQL | The machine is busy | Targets |
|---:|---:|---:|---:|---|
| 40 | 0.58 processors | | 22% | all met but one (428 ms for 400) |
| 80 | 0.98 | 0.49 | 36% | all met |
| 160 | 1.77 | 1.11 | 70% | 6 and 8 of 15 missed in two runs |

**Connections kept open.** With 160 people each process often needed more than the 5 connections it
kept, and opened about 8 a second for one use each: 22 ms of CPU in PostgreSQL and 15 ms in the
web server every time. With 10 kept and 5 more under load (the same maximum, and the default since)
PostgreSQL used 0.88 processors where it used 1.07 to 1.21 in four runs, and the machine was 63% busy
instead of 71%.

### Fewer and cheaper requests (PLAN P20.7)

160 people again, before (`50f4dea`) and after, on the same machine and data; a minute each, two runs
of both (2026-12-26). Milliseconds, median / 95th percentile, **above the target** in bold:

| Action | Target (95%) | before | | after | |
|---|---:|---:|---:|---:|---:|
| open a list | 400 | 137 / **420** | 142 / **457** | 65 / 197 | 67 / 262 |
| search a list or a customer | 400 | 128 / **797** | 159 / **546** | 69 / 220 | 68 / 371 |
| open a record | 400 | 206 / **683** | 247 / **725** | 129 / 357 | 127 / **521** |
| save a change | 500 | 168 / 489 | 219 / **683** | 101 / 239 | 86 / 397 |
| create an order or a contact | 600 | 213 / **977** | 195 / **736** | 100 / 403 | 126 / **856** |
| open the board of deals | 800 | 414 / **1,202** | 513 / **1,339** | 222 / 494 | 225 / 628 |
| move a deal on the board | 500 | 232 / **1,257** | 416 / **1,015** | 144 / 321 | 142 / 305 |
| open a room | 400 | 156 / **433** | 188 / **783** | 81 / **432** | 92 / 359 |
| write a message | 400 | 138 / **549** | 153 / **464** | 83 / 203 | 111 / 322 |
| open a dashboard | 1,500 | 482 / 1,017 | 529 / 894 | 280 / 453 | 386 / 524 |
| load the page | 1,000 | 329 / 684 | 582 / 769 | 201 / 244 | 270 / 648 |
| a page reads its screen again | 1,500 | 154 / 971 | 206 / 1,042 | 81 / 388 | 94 / 589 |
| a message reaches a page | 1,000 | 171 / 803 | 202 / 552 | 98 / 249 | 130 / 379 |
| targets missed, of 15 | | 8 | 9 | 1 | 2 |
| web servers / PostgreSQL, processors | | 1.93 / 1.25 | 1.96 / 1.27 | 1.64 / 0.85 | 1.65 / 0.85 |
| instructions a second, billions | | 4.38 | 4.37 | 2.99 | 2.90 |
| requests | | 3,786 | 3,405 | 2,055 | 2,014 |

The people do the same in both. No request failed. The other two actions, printing and importing,
came one to six times a run and met their targets.
Times on this shared server differ from run to run; the instructions the processors executed hardly
do. What was changed:

| Change | Measured |
|---|---|
| The reads of one moment share a request (`POST /rpc`), at most five in each | loading the page 13 → 6 requests, opening an order 3 → 1, a dashboard 22 → 7; CPU to open an order 81 → 54 ms, a deal 145 → 86, a dashboard 618 → 345 |
| A page that opens a record says so in the message that follows it, not in a request | part of the above |
| Columns of a board that show all they have are read together, without a limit | the cards of *Won* and *Lost*, 7 and 16 of 30,000 and 60,000 deals: 44 → 0.2 ms in PostgreSQL |
| The filter *Current* asks for the closing date only, with an index | the sums of the board 34 → 9 ms in PostgreSQL |
| A deal moved within its pipeline is not scored again | 22 → 15 queries, 89 → 54 ms of CPU in the web server |

**The target itself, 500 people on two web servers with 4 vCPU and a PostgreSQL server with 4, has
not been measured**: this server has a third of those processors for everything. By these numbers 500
people would keep both kinds of server about 65% busy on processors like these. That is as busy as
this server was with 160, where one and two targets were missed. Expect all of them to be met with
about 12 and 6 vCPU, or on faster processors.

## Discuss (PLAN P17.8)

```bash
uv run --group bench python tools/bench/run.py --only pgdiscuss --pg-url postgresql://…/modora_bench
```

Team chat on PostgreSQL 18 with 1,000,000 messages in 200 rooms, 5,000 people in one of them,
measured on 2026-12-23 on the server described above; the fastest of several runs, and other
programs were running. The targets are those of ARCHITECTURE §9.9. CI runs the suite too and
fails when a case takes more than three times its target.

| Case | Result | Target |
|---|---:|---:|
| overview: 200 rooms with unread counts and last messages | 51 ms | 150 ms |
| the latest 50 messages of a room | 30 ms | 40 ms |
| 50 messages around one of them | 35 ms | 40 ms |
| search: a rare word / two words / a common word | 25 / 43 / 23 ms | 50 ms |
| search: a word nobody wrote / in one room | 11 / 29 ms | 50 ms |
| one presence beat for 5,000 people | 247 ms | 1,000 ms |
| 100 messages by 4 processes, 25 of them into the room of 5,000 | 981 ms | 1,000 ms |

Posting is the case closest to its target, and the one that varies most between runs: most of
it is the commit (one per message, 15 to 30 ms on this disk), and the messages of one room wait
for each other until theirs is done.

## CRM (PLAN P14.12)

```bash
uv run --group bench python tools/bench/run.py --only pgcrm --pg-url postgresql://…/modora_bench
MODORA_BENCH_CRM_DEALS=200000 uv run …   # a fifth of the size: what CI runs
```

The CRM on PostgreSQL 18 with 1,000,000 deals (100,000 of them open) and 2,000,000 contacts,
and 50 salespeople in five teams, measured on 2026-12-24 on the server described above. Filling
the database takes about three minutes. The targets are those of ARCHITECTURE §5.8; CI runs the suite
with 200,000 deals and fails when a case takes more than three times its target.

A screen is the requests the web client sends for it, one after the other, as a salesperson who may
see all deals, with nothing cached but who they are. The fastest of 20 rounds counts, the screens
taking turns: this server shares its processors, and the same code can take twice as long a minute
later.

| Case | Result | Target |
|---|---:|---:|
| board of a pipeline: totals and the first 40 cards of six columns | 211 ms | 300 ms |
| a deal's form with its discussion | 39 ms | 60 ms |
| forecast of the coming months beside targets and last week | 280 ms | 500 ms |
| dashboard: ten numbers, charts and lists | 0.9 s | 2 s |
| assigning 10,000 deals by a rule | 9.8 s | 15 s |
| 50 entries of web forms by 4 processes | 714 ms | 1,000 ms |
| training the scores from 900,000 closed deals | 10.5 s | 60 s |

What it took, against the first version of the same screens:

- **Covering indexes** for what the reports add up (dashboard: from 7–9 s to 0.9 s), and the furthest
  stage a deal reached kept on the deal instead of read from its history.
- **The board opens with what is current**: open deals and those closed in the last 30 days. Without
  that filter its totals add up all million deals, and it takes 0.4 to 0.6 s.
- **Fewer queries per form**, for every model: the names of all linked records in one query, and no
  second check of records that the access rule was part of finding (a deal's form: from about 40
  queries and 160 ms to 39 ms).
- **One update per deal instead of two** when deals are assigned (25 s to 10 s): the score rules come
  from a cache shared by the transactions of a process, as access rules do. Indexes that the
  covering ones replace are gone, which every write gains from.

## Catalogue (PLAN P27.2, P27.4)

```bash
uv run --group bench python tools/bench/run.py --only pgcatalog --pg-url postgresql://…/modora_bench
MODORA_BENCH_CATALOG_PRODUCTS=20000 uv run …   # a fifth of the size: what CI runs
```

100,000 products (80,000 of them variants) on PostgreSQL 18, measured on 2026-12-30 on the server
described above, as an employee who reads products. The targets are those of ARCHITECTURE §5.9.

| Case | Result | Target |
|---|---:|---:|
| importing 100,000 products with their options | 78–114 s | 300 s |
| finding a name typed in full | 44–64 ms | 100 ms |
| finding two words of a name | 66–84 ms | 100 ms |
| finding a word of 10,000 names | 29–44 ms | 100 ms |
| finding two letters | 35–54 ms | 100 ms |
| finding a reference | 44–58 ms | 100 ms |
| finding a barcode | 36 ms | 100 ms |
| scanning a barcode, a reference | 22–30 ms, 14–27 ms | 100 ms |
| finding nothing | 36 ms | 100 ms |
| pricing 1,000 lines | 123–142 ms | 500 ms |
| a document of 1,000 lines, priced and taxed | 0.9 s | 3 s |

What it took, against the first version:

- **References in any case come from the search index.** Comparing them alone read the whole table
  (50–130 ms); the trigram index finds them, and also how words begin for one or two letters
  (two letters: from 237 to under 60 ms).
- **Searches of texts are never prepared statements.** After a few runs of the same statement
  PostgreSQL used one plan for every text, which read the whole table: 350 ms instead of 14.

## Sales (PLAN P28.3)

```bash
uv run --group bench python tools/bench/run.py --only pgsales --pg-url postgresql://…/modora_bench
```

250,000 orders with 1,000,000 lines on PostgreSQL 18, measured on 2026-12-31 on the server described above,
as somebody who sees all orders: every request the overview sends, one after the other.

| Case | Result | Target |
|---|---:|---:|
| the overview of Sales | 0.52–0.65 s | 1 s |
| the first page of orders | 16–18 ms | 100 ms |

What it took, against the first version (5.2 s):

- **What is not about products sums orders, not lines**: a quarter of the rows.
- **Access rules look at columns of the line itself.** They named the salesperson of the order, and
  joined it for every line.
- **A tile asks for the rows it shows**, and does not count the others.

## Purchasing (PLAN P29.3)

```bash
uv run --group bench python tools/bench/run.py --only pgpurchasing --pg-url postgresql://…/modora_bench
```

250,000 orders with 1,000,000 lines on PostgreSQL 18, one in fifty still to come, measured on 2026-12-31 on the
server described above, as somebody who sees all orders: every request the overview sends, one after the other.

| Case | Result | Target |
|---|---:|---:|
| the overview of Purchasing | 0.76 s | 1 s |
| the first page of orders | 23 ms | 100 ms |
| the first page of what is still to come | 40 ms | 100 ms |

**What is still to come has an index of its own.** Compared as a quantity above zero, it read every line (0.3 s
with a fifth of them); a yes/no column with a partial index finds the few that wait.
