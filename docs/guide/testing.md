# Testing

Modules ship their tests in a `tests` package. They use `TransactionCase`, run against a real
database (SQLite or PostgreSQL), and can state **performance contracts**: the number of
queries an operation may run.

## Writing tests

```python
# library/tests/test_loan.py
from datetime import date

from modora import Command
from modora.exceptions import ValidationError
from modora.tests import TransactionCase, tagged


@tagged("library")
class TestLoan(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.author = cls.env["library.author"].create({"name": "Le Guin"})
        cls.book = cls.env["library.book"].create({"title": "Earthsea", "author_id": cls.author.id})

    def test_due_date(self):
        loan = self.env["library.loan"].create({"book_id": self.book.id,
                                                "date_start": date(2027, 1, 1)})
        self.assertEqual(loan.date_due, date(2027, 1, 22))

    def test_days_must_be_positive(self):
        with self.assertRaises(ValidationError):
            self.env["library.loan"].create({"book_id": self.book.id, "days": 0})

    def test_author_books(self):
        self.author.write({"book_ids": [Command.create({"title": "Tehanu"})]})
        self.assertEqual(len(self.author.book_ids), 2)
```

* The class runs in one transaction that is rolled back at the end, and each test in a
  savepoint rolled back after it, so tests never see each other's changes and leave nothing
  behind. Records made in `setUpClass` are shared by the class's tests.
* `self.env` is a superuser environment. Test access rules with
  `self.env["library.book"].with_user(self.ref("base.user_demo"))`.
* `self.ref("module.xml_id")` returns a record by external id.
* Test files are the `test_*.py` modules of the module's `tests` package.

## Performance contracts

`assertQueryCount(n)` fails when the block runs a different number of SQL statements. Use it
on batch operations so that a change that makes them run one query per record fails a test:

```python
def test_list_reads_are_batched(self):
    self.env["library.book"].create([
        {"title": f"Book {i}", "author_id": self.author.id} for i in range(50)
    ])
    self.env.invalidate_all()                      # start with an empty cache
    with self.assertQueryCount(3):                 # search, books' columns, authors' names
        books = self.env["library.book"].search([("author_id", "=", self.author.id)])
        names = books.mapped("author_id.name")
    self.assertEqual(names, ["Le Guin"])
```

`assertQueryCount(n, exact=False)` accepts fewer queries. Outside `TransactionCase`,
`modora.tests.assert_query_count(env, n)` does the same.

## Jobs and emails in tests

`self.run_jobs()` runs the jobs the test queued, each in a savepoint, as a worker would, and
returns how many ran. `self.run_jobs(crons=True)` first queues the due scheduled actions;
`now=` runs jobs that are due by a later time.

```python
def test_reminder_is_sent(self):
    loan = self.env["library.loan"].create({"book_id": self.book.id})
    loan.with_delay().action_send_reminder()
    self.assertEqual(self.run_jobs(), 1)
```

To check outgoing email, run an SMTP server in the test with `modora.tests.smtp.SmtpSink`
and point the `mail.smtp_host` and `mail.smtp_port` parameters at it.

## Running tests

With the `modora` command:

```bash
modora test -d test_library --addons-path addons --tags /library
```

`modora test` creates the database when it does not exist (with demo data unless
`--without-demo`), installs the modules the tags name or `-i` gives, runs the selected tests
and exits with status 1 on a failure. Reusing the database between runs is faster; drop it
with `modora db drop test_library --yes` after changing fields.

`--tags` takes comma-separated specs, `[-][tag][/module][:Class[.method]]`:

| Spec | Runs |
|---|---|
| `/library` | The tests of the `library` module. |
| `library` | Classes tagged `library` (`@tagged("library")`). |
| `/library:TestLoan` | One class. |
| `/library:TestLoan.test_due_date` | One test. |
| `-slow` | Excludes classes tagged `slow`. |

Every class is tagged `standard` unless it is tagged `-standard`; without a positive spec the
standard tests of every installed module run. Tag slow classes `@tagged("slow", "-standard")`
to run them only when asked for.

### With pytest

The same classes run under pytest with the `modora.tests.fixtures` plugin, which gives each
module a fresh database with the module and its demo data installed:

```bash
MODORA_ADDONS_PATH=addons pytest -p modora.tests.fixtures addons/library
```

or once and for all in your project's `pyproject.toml`:

```toml
[tool.pytest.ini_options]
addopts = ["-p", "modora.tests.fixtures", "--import-mode=importlib"]
```

The plugin uses SQLite files by default. With `--db=pg` (or `MODORA_TEST_DB=pg`) it uses
PostgreSQL at `MODORA_TEST_PG_URL`, with a schema per database that is dropped afterwards,
so tests can run in parallel with `pytest-xdist`:

```bash
export MODORA_TEST_PG_URL=postgresql://modora:modora@localhost:5432/modora_test
pytest -p modora.tests.fixtures --db=pg -n auto addons/library
```

The plugin also provides fixtures for tests written as plain pytest functions:
`install_modules` (a context manager giving the registry of a fresh database with modules
installed), `new_database`, `database` and `db_url`.

```python
from modora.tests import rollback_env


def test_with_fixtures(install_modules):
    with install_modules("library", with_demo=True) as registry:
        with rollback_env(registry) as env:
            assert env["library.book"].search_count([]) > 0
```

Test both databases when your module has SQL of its own: SQLite in development,
PostgreSQL in production.
