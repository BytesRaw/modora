# HTTP, services and tests

## Controllers: `modora.http`

```{eval-rst}
.. automodule:: modora.http.routing
   :members: route, Controller

.. autodata:: modora.http.request
   :no-value:

.. autoclass:: modora.http.Request
   :members:

.. autoclass:: modora.http.Session
   :members:

.. automodule:: modora.http.errors
```

## Reports: `modora.report`

```{eval-rst}
.. automodule:: modora.report
```

## Jobs: `modora.jobs`

```{eval-rst}
.. automodule:: modora.jobs
   :members: RetryableJobError, JobRunner
```

## Translations

```{eval-rst}
.. autofunction:: modora._
.. autofunction:: modora._lt
```

## Formatting

```{eval-rst}
.. automodule:: modora.tools.formatting
```

## Calendars: `modora.tools.rrule`, `modora.tools.ics`

```{eval-rst}
.. automodule:: modora.tools.rrule
   :members: Rule

.. automodule:: modora.tools.ics
   :members: Component, Property, calendar, parse, timezone
```

## Exceptions: `modora.exceptions`

```{eval-rst}
.. automodule:: modora.exceptions
```

## Tests: `modora.tests`

```{eval-rst}
.. automodule:: modora.tests
   :members: TransactionCase, tagged, assert_query_count, run_jobs

.. autoclass:: modora.tests.smtp.SmtpSink
   :members:
```

## Configuration: `modora.config`

```{eval-rst}
.. automodule:: modora.config
   :members: Config, Option
```

## AI providers: `modora.ai`

```{eval-rst}
.. automodule:: modora.ai
   :members: make_provider, PROTOCOLS

.. automodule:: modora.ai.types
   :members: Message, Text, Image, Document, ToolCall, ToolResult, Reasoning, Tool, Request,
      Response, Usage, Capabilities, TextDelta, ToolCallEvent, Finished, ProviderError

.. autoclass:: modora.ai.base.Provider
   :members: stream, complete, capabilities

.. autoclass:: modora.ai.fake.FakeProvider

.. autofunction:: modora.ai.loop.run_tools
```
