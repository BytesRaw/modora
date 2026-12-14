# Design samples

Interactive samples of how the web client should look. They are references for the look and the
motion only and are not shipped with the package.

| Sample | For | Plan |
|---|---|---|
| [`glass/index.html`](glass/index.html) | The glass look of the whole client: root menu, list, kanban, calendar, form with every field type, chatter, activities, notifications, Ora, light and dark | P16 |

Open the file in a browser; it is one page with made-up data and needs no server (only the Inter
font is loaded from the network, with the system font as fallback).

**What to take from a sample:** colours, the material, shapes, spacing, sizes, icons, motion, and
how a component looks in each state.

**What not to take:** workflows, rules, models, field names, texts or code. The order flow, the
scripted answers of Ora and the sample messages only fill the screens. Behaviour comes from
[`ARCHITECTURE.md`](../ARCHITECTURE.md) and the task in [`PLAN.md`](../PLAN.md).

**Where to look** (add the address to the file):

| Address | Shows |
|---|---|
| `#apps` | Root menu with app tiles and the messages panel |
| `#orders` | List: search with filters and grouping, view switcher, selection bar |
| `#orders-kanban`, `#orders-calendar` | Kanban and calendar |
| `#order-SO-1048` | Form (editable): related-record buttons, status bar, chatter; the tab *Field types* has every field type and widget, editable and read-only |
| `#order-SO-1046` | Form (read-only) with messages and team notes |
| Bell in the top bar | Activities and inbox; a banner arrives a few seconds after opening the page |
| Sun or moon in the top bar | Light and dark, with the change of scene |
