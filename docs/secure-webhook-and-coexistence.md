# Signed webhook and Coexistence onboarding (fork changes)

This fork of [shridarpatil/frappe_whatsapp](https://github.com/shridarpatil/frappe_whatsapp) adds security
controls to the Meta webhook and an Embedded Signup page for WhatsApp Business app onboarding (Coexistence).
The upstream license (MIT) and attribution stay unchanged.

## Webhook

Endpoint: `/api/method/frappe_whatsapp.utils.webhook.webhook` (guest, `GET` and `POST` only).

- `POST` requires the `X-Hub-Signature-256` header. The app computes HMAC-SHA256 of the exact raw request body with
  the **App Secret** of each Active WhatsApp Account and compares in constant time.
- If the header is missing, the signature is wrong, or no Active account has an App Secret, the endpoint returns
  `403`. It does not parse, log, write or download anything before this check.
- `GET` verification needs `hub.mode=subscribe` and a `hub.verify_token` that matches an Active account. The
  `hub.challenge` value must be alphanumeric (`-` and `_` allowed). Otherwise the endpoint returns `403`.
- Each change is processed only for the single Active, verified account whose `business_id` (WABA ID) and `phone_id`
  match the payload. There is no fallback to a default account.
- A message is stored at most once per Meta message id. Meta can repeat a delivery for up to 7 days.
- Media files are stored as **private** files with the original bytes (see "Media").
- `smb_message_echoes` (messages sent from the WhatsApp Business app) are stored as `Outgoing` messages. Nothing is
  sent to Meta for them.
- `history` and `smb_app_state_sync` are stored in the WhatsApp Notification Log and imported by a background job
  (see "History and contacts"). `account_update` is kept in the log only.
- The WhatsApp Flow endpoint `handle_flow_request` is not whitelisted.
- `Allow auto read receipt` now defaults to off.

## Account setup

On the **WhatsApp Account**:

1. Set `URL` (`https://graph.facebook.com`), `Version` (for example `v24.0`), `App ID`, **App Secret**,
   **Embedded Signup Config ID** and a random `Webhook Verify Token`.
2. Set `Status` to `Active` only when you are ready to receive webhooks.

## Coexistence onboarding

Prerequisites (Meta): the app must be a Solution Partner or Tech Provider. The Embedded Signup configuration must
support WhatsApp Business app onboarding, and the page domain must be in the app's allowed domains.

1. Open the Desk page `whatsapp-signup` (role `SDCE WhatsApp Owner` only).
2. Select the WhatsApp Account and click **Connect WhatsApp Business app**.
3. Complete the Meta popup on the phone owner's side.

The server accepts only the `FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING` event. It exchanges the code on the server,
checks that the phone number belongs to the WABA and reports `is_on_biz_app=true` and `platform_type=CLOUD_API`, and
then saves the token and IDs and subscribes the app to the WABA. It does not call `/register`, because the number is
already registered on the WhatsApp Business app.

## Access

Only the role `SDCE WhatsApp Owner` (and Administrator) can read or change the WhatsApp DocTypes, open the signup
page and the Bulk WhatsApp Status report, or call the whitelisted helper methods. System Manager alone gives no
access. A media file is a private file attached to its WhatsApp Message, so Frappe allows a download only to a user
who can read that message.

Limit: a user with System Manager can still give roles to users. Keep the number of System Managers small.

## History and contacts

After Coexistence onboarding, Meta sends the chat history of the business app (webhook field `history`) and its
contacts (field `smb_app_state_sync`). `frappe_whatsapp/utils/history.py` imports them from the stored log rows:

- One WhatsApp Message per Meta message id. A second delivery of the same id creates nothing.
- Direction: `history_context.from_me` gives `Outgoing`, all other messages are `Incoming`. `message_echoes` are
  `Outgoing`.
- `Message Time` and `creation` hold the original time of the message. `From History Sync` is set.
- Group threads are skipped.
- A `media_placeholder` is stored as a text message `[media not available]` with `Media Status` = `Not Available`.
  When Meta later sends the media of the same message id, the record gets the media and the status `Pending`.
- Contacts become `WhatsApp Profiles` records (name and number). No Contact, Customer or Supplier is created.
- The log rows are only read. They are not changed or deleted.

To import the stored rows again (for example the rows received before this version was installed):

```bash
bench --site <site> execute frappe_whatsapp.utils.history.backfill --kwargs "{'dry_run': 1}"
bench --site <site> execute frappe_whatsapp.utils.history.backfill --kwargs "{'dry_run': 0}"
```

The dry run writes nothing and prints the counts. The method is also whitelisted (`POST`) for a user who has
System Manager **and** `SDCE WhatsApp Owner`.

## Media

`frappe_whatsapp/utils/media.py` downloads media with the account token.

- The stored file has the bytes that Meta returned, without any change. The code writes the file to the private
  files folder and creates the File record for that file. It does not pass the content to Frappe, because Frappe
  rewrites JPEG files when the System Setting "Strip EXIF metadata from uploaded images" is on.
- The sha256 from Meta must match the downloaded bytes. The stored file is read again and compared.
- `Media Status`: `Pending` (to download), `Downloaded`, `Not Available` (Meta does not have the media), `Failed`
  (5 attempts failed). Each failure writes an Error Log row. The message record always stays.
- An hourly job downloads `Pending` media. It waits between files and retries on HTTP 429 and 5xx.

## Inbox (read only)

Desk page `whatsapp-inbox` (`/desk/whatsapp-inbox`), for the role `SDCE WhatsApp Owner` only.

- The page shows the chats by phone number, with the name from WhatsApp Profiles, and the messages of one chat.
  History messages and live messages are in the same chat. The time is the original message time.
- Search finds a chat by name, by number or by message text. The search box of a chat filters its messages.
- Images, audio and video play from the private file of the message. Frappe checks the read permission on the
  message before it serves the file.
- The page cannot send. It has no send box, sends no read receipt and marks nothing as read.
- Data comes from `frappe_whatsapp.utils.inbox.conversations` and `.messages`. Both accept `GET` only, need the owner
  role and read permission on WhatsApp Message, and write nothing.
- The page layout follows the Desk direction (RTL for Arabic). The page has its own Arabic labels.

## Tests

`frappe_whatsapp/utils/test_sdce_webhook_security.py` covers signatures, scoping, idempotency, private media, echoes,
the GET handshake, whitelisting and the signup checks.
`frappe_whatsapp/utils/test_sdce_history_and_access.py` covers the access lock, history and contacts import, the
backfill and original-bytes media.
`frappe_whatsapp/utils/test_sdce_inbox.py` covers the inbox: access, grouping, search, file URLs and read-only calls.

## Chat widget (SDCE, DEC-20261207-004)

A chat bubble on every Desk page and the page `whatsapp-inbox` show the WhatsApp chats and let the owner reply.
The look and the flow follow [shridarpatil/whatsapp_chat](https://github.com/shridarpatil/whatsapp_chat) at commit
`4ad3712528e9a56b536bccd190231663f04b8e7b`.

- Frontend: `frappe_whatsapp/public/whatsapp_chat/` holds a modified port of that project's frontend. Those two files
  are under the GNU General Public License, version 2 (`LICENSE` and `NOTICE` in that directory). The rest of this
  app stays MIT. The app has no build step: the files are plain JavaScript and CSS.
- Backend: `frappe_whatsapp/utils/chat.py` is new code. No backend code of whatsapp_chat is used.
- Access: every method needs the role "SDCE WhatsApp Owner". There is no guest method. For a user without the role
  the script asks the server nothing and adds nothing to the page.
- Data: the existing WhatsApp Message records and their private files. No Contact, Customer, Supplier or
  "WhatsApp Contact" record is created. Names come from WhatsApp Profiles.
- Read state: `WhatsApp Profiles.last_read_at`. A read receipt goes to Meta only for an account with
  "Allow auto read receipt" on.
- Sending (`chat.send`, POST): only to a number that already has a chat, and only while the last Incoming message is
  less than 24 hours old. Outside that time the method refuses and gives the reason. Templates are not sent. The
  page asks for a confirmation before every send. 20 messages a minute for each user. A file goes to Meta as an
  upload (not as a public link) and is stored as a private file with the same bytes. Allowed files: jpg, png, mp4,
  3gp, aac, m4a, mp3, amr, ogg, pdf, Word, Excel, PowerPoint, txt, within Meta's size limits.
- Audit: the owner and the creation time of the stored message are the sender and the time. Messages sent from the
  chat have the label "Chat". A message that Meta refuses is stored with status "Failed".
- Realtime: the events `whatsapp_chat_message` and `whatsapp_chat_status` go only to enabled users who hold the role.
  An event carries the number and the record name, never the text. Imported history sends no event.
- Sounds: the three sound names of whatsapp_chat (`chat-notification`, `chat-message-send`, `chat-message-receive`).

| Method | HTTP | What it does |
|---|---|---|
| `chat.settings` | GET | user name, sound switches, limits |
| `chat.rooms` | GET | chats with read state and reply window |
| `chat.messages` | GET | messages of one chat |
| `chat.contacts` | GET | synced contacts for the "new chat" dialog |
| `chat.save_settings` | POST | store the sound switches |
| `chat.mark_read` | POST | store the read mark |
| `chat.send` | POST | send a text or a file |
