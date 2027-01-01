# ORM

The classes and decorators of `from modora import models, fields, api, Command`. The
[ORM guide](../../guide/orm.md) explains how they fit together.

## Models

```{eval-rst}
.. automodule:: modora.orm.models
   :no-members:

.. autoclass:: modora.orm.models.Model
   :no-members:

.. autoclass:: modora.orm.models.TransientModel
   :no-members:

.. autoclass:: modora.orm.models.AbstractModel
   :no-members:

.. autoclass:: modora.orm.models.BaseModel
   :members: browse, ids, with_env, sudo, with_user, with_context, with_company, with_prefetch,
             with_delay, ensure_one, exists, filtered, filtered_domain, mapped, sorted, grouped,
             check_access, default_get, create, write, unlink, read, search, search_count,
             search_fetch, search_read, read_group, copy_data, copy, new, onchange,
             invalidate_model, invalidate_recordset, flush_model, flush_recordset

.. autoclass:: modora.orm.models.Constraint
.. autoclass:: modora.orm.models.Guard
.. autoclass:: modora.orm.models.Index
.. autoclass:: modora.orm.models.UniqueIndex
```

## Methods every model has for clients

```{eval-rst}
.. automodule:: modora.orm.client
   :no-members:

.. autoclass:: modora.orm.client.ClientMethods
   :members:
```

## Fields

```{eval-rst}
.. automodule:: modora.orm.fields
   :members: Field, Boolean, Integer, Float, Monetary, Char, Text, Html, Selection, Date,
             Datetime, Json, Binary, Many2one, One2many, Many2many, SOURCE_LANG
   :exclude-members: sa_type, convert_to_cache, convert_to_record, convert_to_column,
                     convert_to_write, convert_to_read, setup_base, setup_full, merge
```

## Decorators

```{eval-rst}
.. automodule:: modora.orm.api
```

## Relational commands

```{eval-rst}
.. automodule:: modora.orm.commands
   :members: Command
```

## Environment

```{eval-rst}
.. automodule:: modora.orm.environment
   :members: Environment, NewId
```

## Raw SQL

```{eval-rst}
.. automodule:: modora.tools.sql
```
