# The web client

Every Modora database comes with a web client at `/web`. It needs no build step on your
side: the client is built into the `modora` wheel, and the views you write in Python
(`ui.list`, `ui.form`, `ui.kanban`, …) are shown by it. This page shows what users see.
The pictures are taken anew from the demo data for every release.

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
Mac), or the magnifier in the top bar, finds anything you may open:

* a menu of any app, by a part of its name or of the menus above it ("contact tags");
* a record, by a part of what it is known by: a contact by name, email, phone, reference or tax
  ID. Type three letters or more; several words narrow the search;
* before you type, the records you opened last;
* with the assistant installed, the last row asks Ora what you typed.

Enter opens the marked row, `Ctrl+Enter` opens it in a new tab.

## Lists, boards and forms

A list shows records in rows. Rows can be selected and grouped, and the search bar holds
filters, groupings and saved searches. Select some rows (or all the search finds) to change one
field on all of them, run one of the model's actions, archive or delete them. The columns button
chooses the columns, and your choice stays. In lists that allow it, a click edits the row: Enter
saves it and goes to the next one, Escape gives the changes up, and New adds a row. A board (kanban) shows records as
cards in columns; cards move between columns by mouse, by touch (hold, then drag) or by
keyboard (Space lifts a card, the arrow keys move it, Space drops it). A column shows how many
cards it has and, where the view asks for it, their total and a bar of their progress. It loads
its cards a page at a time, folds to a strip that stays folded for you, and its New button adds a
card with just a name.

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
below it on narrow ones: messages, team notes and activities. *Attach files* adds files to a
message or note; you can also drop them on it or paste them. *Files* shows all files of the record,
and adds some without a message, so nobody is emailed. You can delete the files you added and the
notes you wrote (administrators: anybody's); emails, their files and the logged changes stay. A file opens over the page: turn the
wheel or use two fingers to make a picture larger, and drag to move it. If you may see a record but not
change it, its form is there to read: the fields cannot be edited and there is nothing to save.
A button that you click shows that it is working, and the form's buttons wait until it is done.

Some records have lines: the lines of an order, the people and addresses of a company. They show
as rows or cards in the form, and some have a switch between the two that remembers your choice.
A click opens a line in a form of its own, over the record; rows of some lists are edited where
they are, with a button at their end for the form. Lines are moved by their handle, with the
mouse, a finger or Alt and the arrow keys. All of it is saved with the record, or taken back with
*Discard*. More than 80 lines show by page, and the totals under them count every line.

Others may work on the same records. What they change shows in your open lists and forms by
itself. Beside the name of a record you see who else has it open. If somebody saves it while you
are editing, your save waits: you see what they changed, and choose to save your fields too, to
take their version, or to go on editing.

```{image} ../_static/screens/contact-form-light.png
:alt: A contact's form: the title, the action bar, the smart buttons and the fields in two columns.
```

## Calendar

With the Calendar app installed, *My events* shows your week. Click a free hour to add an event,
drag an event to move it and drag its lower edge to make it longer. In the event, *Attendees*
lists who takes part and what they answered, *Send invitations* emails those who were not told
yet, and *Repeat* makes it come back every day, week, month or year. When you change a repeated
event, *Changes apply to* chooses between this event, the next ones too, or all of them.

*Reminder* says how long before the start you and the attendees are told, in the inbox and on your
devices. With Discuss installed, *Call in Modora* makes the meeting a call: *Join the call* on the event,
or a click on the reminder, opens it.

A meeting planned as an activity on a record is in the agenda too, and *Open* on the activity
shows it. *Calendar feed* gives you an address to see your events in another calendar program.

## Ora

Ora, the assistant, opens beside the page and sees what the user sees. It answers
questions, finds and explains records, and proposes changes. A proposed change is applied
only when the user approves it. See [Ora](ai.md) for setting it up.

```{image} ../_static/screens/ora-light.png
:alt: Ora's panel open beside a contact's form.
```

## Chat

With [Discuss](discuss.md) installed, the chat button in the top bar opens your conversations
beside whatever you are working on, and every record has a **Discuss** button.

## Notifications, profile and settings

A **dashboard** shows numbers, charts and short lists on one page. A number tells how it changed
against the same days of the month (or week, or year) before. Click a number, a bar or a title to
list the records behind it, and use the browser's Back button to return.

The **activity view** (the clock among a screen's views) lists the records with something to
do, the most urgent first, with a column per kind of activity. A cell says when the next one is
due: open it to finish it with a word on how it went, change it, or plan another.

The bell holds the inbox (mentions, messages on followed records) and the user's
activities, grouped by app. New items arrive as short banners at the top right. The profile
holds the user's name, language, timezone, theme, password and sign-in security (two-factor
codes and passkeys).

```{image} ../_static/screens/notifications-dark.png
:alt: The notifications panel with its Inbox and Activities tabs, and two approvals to decide.
```

```{image} ../_static/screens/profile-light.png
:alt: The profile dialog.
```

The language is each user's own. **Arabic** comes with Modora, and everything is mirrored for it: an
administrator activates it under *Settings*, and who wants it chooses it in the profile. Messages,
emails, notifications and PDFs follow.

```{image} ../_static/screens/arabic-light.png
:alt: A quotation in Arabic, with the page from right to left.
```

## Import and export

Lists export the records they show as Excel or CSV, with a chosen set of fields that can be
saved for later. Import reads a CSV or spreadsheet file, suggests which field each column
fills, and can test the import first without writing anything.

```{image} ../_static/screens/import-dark.png
:alt: The import dialog with the column mapping and a preview of the rows.
```

## Phones

On a phone, what you read is at the top and what you press is at the bottom.

- **Getting around**: the bar at the bottom holds the first menus of the app and a button for all of
  them. Your picture at the top right opens the inbox, the chat, Ora, your profile and the theme.
- **Records**: *Save* and the main action stay at the bottom, above the keyboard; the other actions
  are behind the three dots. A field for a picture offers the camera.
- **Lists** show cards. Hold one to choose it, then tap others. View, filters and grouping are in the
  menu of the list.
- **Boards** show one column at a time: swipe, or tap a name above. The three dots of a card move it
  to another column, as dragging does.
- **The calendar** opens on the day or as an agenda, as you left it.
- **Wide tables** keep their first column and say how many more there are.

Swiping and holding are shortcuts: every one of them also has a button.

```{image} ../_static/screens/phone-form-light.png
:alt: A contact's form on a phone.
:width: 320px
```

## Install it as an app

Modora can sit on your home screen or desktop like any other app, once it is served over https.

- **Android**, and **Windows, macOS and Linux** with Chrome or Edge: *Install the app* in your user
  menu. On a computer Modora gets a window of its own and a place among your programs.
- **iPhone and iPad**: open the share menu of the browser and choose *Add to Home Screen*.
- **Safari on a Mac** (version 17 or later): in the menu *File*, choose *Add to Dock*.

*Install the app* shows the steps where the browser wants you to do it yourself. Firefox on a
computer does not install web apps: use one of the others there.

The program is kept on the device, so it opens at once. Your records are not: without a connection
Modora says that you are offline, and what you are writing stays on the screen until you can save
it. When the server has a new version, a bar offers to update; it never interrupts what you are
writing. Signing out removes everything about you from the device. When you were signed out elsewhere, a
bar says so and leads back in.

## Notifications on your devices

The installed app asks whether you want to hear of news: choose *Turn on*, allow it, and a first
notification shows that it works. You can do the same in *My profile*, under *Notifications on your
devices*, also in a browser. The device then tells you of mentions, direct messages, activities and
what Ora wants you to approve, also while Modora is closed. On iPhone and iPad this needs the
installed app. Each device is turned on by itself.

While you are looking at Modora on another device, a notification waits a minute and is not sent if you
have read the news there by then. As soon as you turn to another window, or close Modora, your devices
are told at once.

If nothing appears on a computer, its own settings may hold it back. In Windows, look under *System*,
*Notifications*: notifications and those of your browser (or of Modora, once installed) must be on,
and *Do not disturb* off. On a Mac, look under *Notifications*, and check that no *Focus* is on.

There you also choose what you are told of, how much a notification says (who and what, only who, or
only that there is something), and see your devices, to test or remove them. Nothing is sent in your
quiet hours, or when you have already seen it in Modora. Signing out ends it for that
device.

## Accessibility

The client is tested with an automated accessibility check (axe) on every screen, in both
themes, and must show no serious issue. Every action can be done by keyboard, focus is
always visible, text has a contrast of at least 4.5:1 on every surface, and moving content
stops when the system asks for reduced motion.
