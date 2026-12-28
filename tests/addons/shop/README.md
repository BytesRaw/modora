# modora-shop

A reference app of Modora (PLAN P8.1): shop orders and their lines, a confirmation workflow
with a sequence, a printed order (`modora.report`) and a confirmation email with the PDF,
sent by a job. It is documentation by example: models, views, data, security, reports, mail
templates and tests of one small addon.

```bash
uv run modora db init -d shop -i shop --with-demo
uv run modora run -d shop --job-workers 1
```
