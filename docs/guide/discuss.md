# Discuss: team chat

Discuss is the chat of the people who work in the same database. It is a built-in app
(`discuss`): install it and every internal user finds **Discuss** on the home screen and a
chat button in the top bar.

```{image} ../_static/screens/discuss-light.png
:alt: Discuss with the rooms at the left and a conversation.
```

## Using it

- **Rooms** are open (everyone in the company can find and join them) or by invitation.
  **Direct chats** are between two or more people. The **+** button creates a room or shows the
  open ones; to start a direct chat, type a colleague's name in the search box.
- **Search** finds rooms, people and messages at once. Opening a message found shows it in its
  place in the conversation.
- **Writing.** Enter sends, Shift+Enter starts a new line, and the up arrow edits your last
  message. `**bold**`, `*italic*`, `` `code` ``, `> quote` and `- list` are formatted. Drop or
  paste files and pictures. Point at a message to react, answer, pin, edit or delete it.
- **Files.** Press a picture, film, sound, PDF or text to see it over the conversation; the arrows go to
  the next file of the message, Escape closes it. Other files are downloaded. iPhones, iPads and most
  Android phones open a PDF in a page of its own or save it.
- **Mentions.** `@name` puts the message in that person's inbox, even if they muted the room.
  `@all` reaches everyone who did not mute it.
- **Records.** Paste the address of a record and it shows as a card. Colleagues who may not
  read the record see that it is there, not what it is. The **Discuss** button of a form does the
  same the other way round: it shows what was said about the record in your rooms and lets you
  write about it without leaving the form.
- **Notifications.** For each room choose all messages, only mentions or nothing, mute it, or keep
  it at the top (the **i** button). Quiet hours are in your profile. *Notify me in this browser*
  shows messages while Modora is in the background or you work in another window.
- **Ora.** With the assistant installed, `@Ora` answers in the room. It sees only what *everybody*
  in the room may read, and changes nothing. After a longer absence, **Summarise** at the *New* line
  asks Ora in private what you missed.

### Calls

The telephone and the camera at the top of a chat or a room start a call: with sound, or with
pictures too. The camera button first shows your own picture and lets you choose the microphone,
camera and loudspeaker.

- **In a direct chat** of up to four people the others hear it ring for 45 seconds, on every page of
  Modora they have open and on the devices where they turned on notifications. It stops everywhere
  as soon as they answer or decline on one of them. A missed call is in their inbox.
- **In a room** nobody is disturbed: the call shows at the top of the room and in the list of rooms,
  and whoever wants to joins it. **+** in the call rings particular members.
- **Up to four people** take part. The next one reads that the call is full.
- **Go on working**: the arrows at the top right make the call a small window that stays while you
  move through Modora. Closing or reloading the page leaves the call; the room lets you join again.
- **Share your screen**: one person at a time. The one who shares sees a bar that says so, with a
  button to stop; the browser's own button stops it too. Phones show a shared screen but
  cannot share theirs.
- **On another device**: open the room there and press *Go on here*. The first device leaves the call.
- **Weak connection** means that you or the other person has a poor network. Pictures get smaller,
  slower and then stop so that you still hear each other. After a change of network the call
  connects again by itself.
- **Quiet hours, muted rooms** and your choice of notifications hold for ringing too.

The browser asks once for the microphone and camera. If you refused by mistake, allow them again in
the settings of the site (the icon left of the address). Sound and pictures go from
browser to browser, encrypted, and are not recorded; the room keeps only a line with the length of the
call. *Call* is also on the form of contacts who are users, and a meeting can be a call
(see [the calendar](client.md)).

If a call stays at *Connecting…*, the networks of the two people do not let their browsers reach each
other: the server needs a [relay](../deployment.md#calls).

Only the people in a room read it. That includes administrators: nobody else can open a private room
or a direct chat from the application.

**Settings > Discuss** deletes messages after a number of days, for each kind of room. Pinned
messages stay.

## Posting from code

Post to a room as the current user with `_post`. It needs no membership, so check who may
trigger it:

```python
class Order(models.Model):
    _inherit = "shop.order"

    def action_confirm(self):
        result = super().action_confirm()
        room = self.env.ref("my_shop.room_sales")
        for order in self:
            room._post(
                f"**{order.name}** is confirmed",
                records=[{"model": order._name, "id": order.id}],
            )
        return result
```

Rooms of your module are data records:

```python
record("room_sales", "discuss.room", name="Sales", kind="open", description="Orders and offers")
```

`_post` also takes `mention_ids` (user ids of members), `everyone=True`, `attachment_ids`,
`reply_to` and, instead of the text, `body_html` (sanitized). It takes the same few statements
however many people are in the room, and the message is delivered when the transaction commits.

Clients and scripts use the public methods, which work for members only: `discuss.room`
`overview`, `open_direct(user_ids)`, `create_room(...)`, `history(before=…, after=…, around=…)`,
`post(text, …)`, `find_messages(text)`, and `discuss.message` `edit`, `react`, `pin`, `remove`:

```bash
curl -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"ids": [3], "args": ["The nightly export is done"]}' \
  https://example.com/rpc/discuss.room/post
```

Follow a room live on the bus channel `discuss.room:<id>` (see
[Notifications to browsers](services.md#notifications-to-browsers)).

## Answers that others will read

When your code computes something that several people will see, put their user ids in the context.
Every access check then allows only what the current user *and all of them* may do:

```python
shared = self.with_context(access_audience=room.member_ids.mapped("user_id").ids)
shared.env["shop.order"].search([])      # only orders everybody in the room may read
```

A tool for Ora that reads as superuser has to look at `env.audience` itself.
