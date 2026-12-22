# The web client

Every Modora database comes with a web client at `/web`. It needs no build step on your
side: the client is built into the `modora` wheel, and the views you write in Python
(`ui.list`, `ui.form`, `ui.kanban`, …) are shown by it. This page shows what users see.
The pictures are the screenshots the client's own tests compare against, so they match the
current release.

## The look

The client uses a glass look. Bars and panels are made of frosted glass that floats over a
landscape, records sit on solid sheets, and the main actions are the colour of the app.
Users choose the theme (system, light or dark) and the glass (clear, or tinted for more
contrast) in their profile or the user menu.

```{image} ../_static/screens/home-light.png
:alt: The home screen: the apps as tiles over the landscape, the top bar with Ora, notifications and the user menu.
```

## Finding your way

The home screen shows the apps, and an app's menus are in the sidebar. `Ctrl+K` (`⌘K` on a
Mac), or the magnifier in the top bar, finds any menu of any app: type a part of its name, or
of the menus above it ("contact tags"), and press Enter. `Ctrl+Enter` opens it in a new tab.

## Lists, boards and forms

A list shows records in rows. Rows can be selected, edited in place and grouped, and the
search bar holds filters, groupings and saved searches. A board (kanban) shows records as
cards in columns; cards move between columns by mouse, by touch (hold, then drag) or by
keyboard (Space lifts a card, the arrow keys move it, Space drops it).

```{image} ../_static/screens/contacts-list-light.png
:alt: The contacts list with the search bar, the view switcher and the import and export buttons.
```

```{image} ../_static/screens/contacts-kanban-dark.png
:alt: The contacts as cards, in the dark theme.
```

The button in the search bar opens the panel of filters, groupings and favourites. Besides
those the view offers, **Custom filter…** builds one from rules: a field, a condition and a
value, with all or any of the rules to hold. Click the filter in the search bar to change it.
**Custom group…** groups by any stored field; dates group by year, quarter, month, week or
day. A search you use often can be saved as a favourite, and made the one the list opens with.

Lists and boards keep what you set. Open a record, follow a link or go to another app, and the
back button or the breadcrumbs bring you back to the same filters, groups, sorting and page.
Choosing the menu again opens the list afresh.

Views of numbers sit beside them. A **pivot table** groups records on rows and columns: add or
move groupings with the chips above it, click a header to open the level below, click a measure
to sort by it, and flip or download the whole table. A **graph** draws the same groups as bars,
lines or a ring, and shows them as a table when you prefer the figures. The filters of the search
bar apply to both, and a click on a number, bar or point opens the records behind it.

A **calendar** shows records on a month, or on the hours of a week or a day. Drag a record to
another day or hour, drag its end to change how long it takes, and click a free place to make a
new one; with the keyboard, Space lifts a record, the arrow keys move it (with Shift they change
its length) and Space drops it. The buttons above it hide people, kinds or statuses.

A form shows one record on a sheet: its title, fields in groups, notebook pages, and the
buttons of the view. Records with a chatter show it beside the sheet on wide screens and
below it on narrow ones: messages, team notes and activities. If you may see a record but not
change it, its form is there to read: the fields cannot be edited and there is nothing to save.

```{image} ../_static/screens/contact-form-light.png
:alt: A contact's form: the title, the action bar, the smart buttons and the fields in two columns.
```

## Ora

Ora, the assistant, opens beside the page and sees what the user sees. It answers
questions, finds and explains records, and proposes changes. A proposed change is applied
only when the user approves it. See [Ora](ai.md) for setting it up.

```{image} ../_static/screens/ora-light.png
:alt: Ora's panel open beside a contact's form.
```

## Notifications, profile and settings

The bell holds the inbox (mentions, messages on followed records) and the user's
activities, grouped by app. New items arrive as short banners at the top right. The profile
holds the user's name, language, timezone, theme, password and sign-in security (two-factor
codes and passkeys).

```{image} ../_static/screens/notifications-dark.png
:alt: The notifications panel with its Inbox and Activities tabs.
```

```{image} ../_static/screens/profile-light.png
:alt: The profile dialog.
```

## Import and export

Lists export the records they show as Excel or CSV, with a chosen set of fields that can be
saved for later. Import reads a CSV or spreadsheet file, suggests which field each column
fills, and can test the import first without writing anything.

```{image} ../_static/screens/import-dark.png
:alt: The import dialog with the column mapping and a preview of the rows.
```

## Phones

On phones the sidebar becomes a bar at the bottom, dialogs open as sheets from the bottom,
and every button is at least 44 pixels tall.

```{image} ../_static/screens/phone-form-light.png
:alt: A contact's form on a phone.
:width: 320px
```

## Accessibility

The client is tested with an automated accessibility check (axe) on every screen, in both
themes, and must show no serious issue. Every action can be done by keyboard, focus is
always visible, text has a contrast of at least 4.5:1 on every surface, and moving content
stops when the system asks for reduced motion.
