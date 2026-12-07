"""WhatsApp chat: server side (SDCE, DEC-20261207-004, DEC-20261207-005).

The Desk launcher and the inbox page read and send through this module. Rules:
- Every method needs the role "SDCE WhatsApp Owner" and permission on WhatsApp Message. There is no guest method.
- Chats and messages come from the existing WhatsApp Message records (see inbox.py). No Contact, Customer,
  Supplier or other record is created for a number. Names come from WhatsApp Profiles.
- A message can be sent only to a number that already has a chat, and only while Meta's customer service
  window is open: the last Incoming message of the chat is less than 24 hours old. Templates are not sent.
- The profile of a chat looks up ERP records by the mobile number, read-only and with the user's own permissions.
- Opening a chat stores a read mark on the WhatsApp Profile. A read receipt goes to Meta only for an account
  with "Allow auto read receipt" on.
- Realtime events go to the users who hold the owner role, never to the whole site. An event carries the
  number and the record name only; the page reads the content through the guarded methods.
"""
import hashlib
import os
import re

import frappe
import requests
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, now_datetime
from pypika import Case, Order
from pypika.functions import Coalesce, Count, Max, Min

from frappe_whatsapp.utils import OWNER_ROLE, inbox, media

WINDOW_HOURS = 24
TEXT_MAX = 4096
CAPTION_MAX = 1024
SEND_LIMIT = 20
SEND_LIMIT_SECONDS = 60
HTTP_TIMEOUT = 30
MB = 1024 * 1024
# What Meta accepts in a free-form message: MIME type -> (content type, size limit).
MEDIA_TYPES = {
	"image/jpeg": ("image", 5 * MB),
	"image/png": ("image", 5 * MB),
	"video/mp4": ("video", 16 * MB),
	"video/3gpp": ("video", 16 * MB),
	"audio/aac": ("audio", 16 * MB),
	"audio/mp4": ("audio", 16 * MB),
	"audio/mpeg": ("audio", 16 * MB),
	"audio/amr": ("audio", 16 * MB),
	"audio/ogg": ("audio", 16 * MB),
	"application/pdf": ("document", 100 * MB),
	"application/msword": ("document", 100 * MB),
	"application/vnd.openxmlformats-officedocument.wordprocessingml.document": ("document", 100 * MB),
	"application/vnd.ms-excel": ("document", 100 * MB),
	"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ("document", 100 * MB),
	"application/vnd.ms-powerpoint": ("document", 100 * MB),
	"application/vnd.openxmlformats-officedocument.presentationml.presentation": ("document", 100 * MB),
	"text/plain": ("document", 100 * MB),
}
# A fixed table: the MIME type never comes from the browser or from the server's own MIME registry.
EXTENSION_TYPES = {
	"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "mp4": "video/mp4", "3gp": "video/3gpp",
	"aac": "audio/aac", "m4a": "audio/mp4", "mp3": "audio/mpeg", "amr": "audio/amr", "ogg": "audio/ogg",
	"pdf": "application/pdf", "doc": "application/msword",
	"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
	"xls": "application/vnd.ms-excel",
	"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
	"ppt": "application/vnd.ms-powerpoint",
	"pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
	"txt": "text/plain",
}
SETTING_KEYS = ("enable_message_tone", "enable_notifications")
ROOM_FILTERS = ("unread", "media")
MEDIA_CONTENT = ("image", "video", "audio", "document")
# The tabs of the profile panel: tab -> content types.
MEDIA_KINDS = {"media": ("image", "video"), "docs": ("document",), "links": ()}
# The private file that media.store_original writes for a message: wa-<sha256 start>-<record suffix>.<extension>
STORED_FILE = re.compile(r"^/private/files/wa-[0-9a-f]{24}-[A-Za-z0-9]{1,12}\.([a-z0-9]{2,5})\Z")
LINK = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
LINKS_PER_MESSAGE = 5
# ERP records that the profile panel may link to: (DocType, mobile field, title field).
LINK_SOURCES = (
	("Employee", "cell_number", "employee_name"),
	("Customer", "mobile_no", "customer_name"),
	("Supplier", "mobile_no", "supplier_name"),
)
# A number is compared by its last digits: the same mobile is stored with and without the country code.
LINK_DIGITS = 9
LINK_MIN_DIGITS = 7
LINK_QUERY_DIGITS = 4
LINK_LIMIT = 10
LINK_QUERY_LIMIT = 100
EVENT_MESSAGE = "whatsapp_chat_message"
EVENT_STATUS = "whatsapp_chat_status"


class GraphError(Exception):
	"""Meta refused the request or could not be reached."""

	# True when the request went out and no answer came: the message may have been sent.
	uncertain = False


def _digits(number):
	return re.sub(r"[^0-9]", "", str(number or ""))


def _user_settings():
	return {key: cint(frappe.defaults.get_user_default(f"whatsapp_chat_{key}") or 1) for key in SETTING_KEYS}


def _read_marks(numbers=None):
	profile = frappe.qb.DocType("WhatsApp Profiles")
	query = frappe.qb.from_(profile).select(profile.number, profile.last_read_at)
	if numbers is not None:
		if not numbers:
			return {}
		query = query.where(profile.number.isin(list(numbers) + [f"+{number}" for number in numbers]))
	marks = {}
	for row in query.run(as_dict=True):
		# A profile number may be stored with a "+" or spaces; the chat number has digits only.
		number = _digits(row.number)
		if number and row.last_read_at and (number not in marks or row.last_read_at > marks[number]):
			marks[number] = row.last_read_at
	return marks


def _is_read(last_incoming_at, read_at):
	return not last_incoming_at or bool(read_at and get_datetime(read_at) >= get_datetime(last_incoming_at))


def _window(last_incoming_at):
	"""Is Meta's customer service window open, and until when."""
	if not last_incoming_at:
		return {"open": False, "ends_at": None}
	ends_at = add_to_date(get_datetime(last_incoming_at), hours=WINDOW_HOURS)
	return {"open": now_datetime() < ends_at, "ends_at": ends_at}


def _chat_state(chat):
	"""Does the number have a chat, when did it last write, and which account received that."""
	message, number, at = inbox._table()
	rows = (
		frappe.qb.from_(message)
		.select(message.type, at.as_("at"), message.whatsapp_account)
		.where(number == chat)
		.orderby(at, order=Order.desc)
		.orderby(message.name, order=Order.desc)
		.limit(1)
		.run(as_dict=True)
	)
	if not rows:
		return frappe._dict(exists=False, last_incoming_at=None, account=None)
	incoming = (
		frappe.qb.from_(message)
		.select(at.as_("at"), message.whatsapp_account)
		.where((number == chat) & (message.type == "Incoming") & (Coalesce(message.content_type, "") != "reaction"))
		.orderby(at, order=Order.desc)
		.limit(1)
		.run(as_dict=True)
	)
	last = incoming[0] if incoming else frappe._dict()
	return frappe._dict(exists=True, last_incoming_at=last.get("at"), account=last.get("whatsapp_account"))


def _unread_numbers():
	message, number, at = inbox._table()
	rows = (
		frappe.qb.from_(message)
		.select(number.as_("number"), Max(at).as_("last_incoming_at"))
		.where((message.type == "Incoming") & (number != "") & (Coalesce(message.content_type, "") != "reaction"))
		.groupby(number)
		.run(as_dict=True)
	)
	marks = _read_marks()
	return [row.number for row in rows if not _is_read(row.last_incoming_at, marks.get(row.number))]


def _unread_count(chat, read_at):
	"""How many messages of the other party came after the read mark."""
	message, number, at = inbox._table()
	condition = (number == chat) & (message.type == "Incoming") & (Coalesce(message.content_type, "") != "reaction")
	if read_at:
		condition = condition & (at > get_datetime(read_at))
	return cint(frappe.qb.from_(message).select(Count("*")).where(condition).run()[0][0])


def _media_numbers():
	message, number, _at = inbox._table()
	rows = (
		frappe.qb.from_(message)
		.select(number.as_("number"))
		.where(message.content_type.isin(MEDIA_CONTENT) & (number != ""))
		.distinct()
		.run(as_dict=True)
	)
	return [row.number for row in rows]


def _decorate(chat, rows):
	"""Give each message the message it answers and its reactions. Meta's ids stay on the server."""
	message, number, at = inbox._table()
	wanted = {row.reply_to_message_id for row in rows if cint(row.is_reply) and row.reply_to_message_id}
	own = [row.message_id for row in rows if row.message_id]
	quoted, reactions = {}, {}
	if wanted:
		found = (
			frappe.qb.from_(message)
			.select(message.message_id, message.name, message.type, message.content_type, message.message, message.media_filename)
			.where((number == chat) & message.message_id.isin(sorted(wanted)))
			.run(as_dict=True)
		)
		for row in found:
			quoted[row.message_id] = {
				"name": row.name, "type": row.type, "content_type": row.content_type,
				"message": (row.message or "")[:140], "media_filename": row.media_filename,
			}
	if own:
		found = (
			frappe.qb.from_(message)
			.select(message.reply_to_message_id, message.type, message.message)
			.where((number == chat) & (message.content_type == "reaction") & message.reply_to_message_id.isin(own))
			.orderby(at)
			.orderby(message.name)
			.run(as_dict=True)
		)
		for row in found:
			# One reaction per side; a later one replaces it and an empty one removes it.
			reactions.setdefault(row.reply_to_message_id, {})[row.type] = row.message or ""
	for row in rows:
		row.quoted = quoted.get(row.reply_to_message_id) if cint(row.is_reply) else None
		row.reactions = [emoji for emoji in reactions.get(row.message_id, {}).values() if emoji]
		row.can_reply = 1 if row.message_id else 0
		failed = row.type == "Outgoing" and row.label == "Chat" and str(row.status or "").lower() == "failed"
		row.can_retry = 1 if failed and not row.message_id else 0
		for key in ("message_id", "reply_to_message_id", "is_reply"):
			row.pop(key, None)
	return rows


def _linked(chat):
	"""ERP records with the same mobile number. Read-only: the user's own permissions decide what is shown."""
	if len(chat) < LINK_MIN_DIGITS:
		return []
	tail = chat[-LINK_DIGITS:]
	# The stored number may have spaces or dashes: the query looks at its last digits, the full check is made here.
	pattern = "%" + tail[-LINK_QUERY_DIGITS:]
	found = {}

	def add(doctype, name, title):
		found.setdefault((doctype, name), {"doctype": doctype, "name": name, "title": title or name})

	for doctype, field, title in LINK_SOURCES:
		if not frappe.db.exists("DocType", doctype) or not frappe.has_permission(doctype, "read"):
			continue
		meta = frappe.get_meta(doctype)
		if not (meta.has_field(field) and meta.has_field(title)):
			continue
		rows = frappe.get_list(doctype, filters={field: ["like", pattern]}, fields=["name", field, title], limit=LINK_QUERY_LIMIT)
		for row in rows:
			if _digits(row.get(field)).endswith(tail):
				add(doctype, row.name, row.get(title))
	if frappe.has_permission("Contact", "read"):
		contacts = frappe.get_list(
			"Contact", or_filters={"mobile_no": ["like", pattern], "phone": ["like", pattern]},
			fields=["name", "mobile_no", "phone"], limit=LINK_QUERY_LIMIT,
		)
		names = [row.name for row in contacts if _digits(row.mobile_no).endswith(tail) or _digits(row.phone).endswith(tail)]
		if names:
			links = frappe.get_all(
				"Dynamic Link",
				filters={"parenttype": "Contact", "parent": ["in", names], "link_doctype": ["in", [source[0] for source in LINK_SOURCES]]},
				fields=["link_doctype", "link_name", "link_title"],
			)
			for link in links:
				if frappe.has_permission(link.link_doctype, "read", doc=link.link_name):
					add(link.link_doctype, link.link_name, link.link_title)
	return sorted(found.values(), key=lambda row: (row["doctype"], row["title"]))[:LINK_LIMIT]


@frappe.whitelist(methods=["GET"])
def settings():
	"""What the widget needs before it draws anything. A user without the role gets a permission error."""
	inbox._guard()
	return {
		"enabled": True,
		"user": frappe.db.get_value("User", frappe.session.user, "full_name") or frappe.session.user,
		"user_email": frappe.session.user,
		"user_settings": _user_settings(),
		"window_hours": WINDOW_HOURS,
		"text_max": TEXT_MAX,
		"accept": sorted("." + extension for extension in EXTENSION_TYPES),
		"audio_accept": sorted("." + ext for ext, mime in EXTENSION_TYPES.items() if MEDIA_TYPES[mime][0] == "audio"),
		# Templates stay off until the Meta account can pay for them.
		"templates_enabled": False,
	}


@frappe.whitelist(methods=["POST"])
def save_settings(enable_message_tone: int = 1, enable_notifications: int = 1):
	"""Store the two sound switches of the current user."""
	inbox._guard()
	values = {"enable_message_tone": enable_message_tone, "enable_notifications": enable_notifications}
	for key in SETTING_KEYS:
		frappe.defaults.set_user_default(f"whatsapp_chat_{key}", 1 if cint(values[key]) else 0)
	return _user_settings()


@frappe.whitelist(methods=["GET"])
def rooms(search: str | None = None, start: int = 0, limit: int = inbox.PAGE, only: str | None = None):
	"""Chats, newest first, each with its unread count and the state of the sending window.

	`only`: "unread" or "media" keeps the chats with unread messages or with media."""
	inbox._guard()
	unread = _unread_numbers()
	numbers = None
	if only in ROOM_FILTERS:
		numbers = unread if only == "unread" else _media_numbers()
	chats = inbox._conversations(search, start, limit, numbers)
	marks = _read_marks([chat.number for chat in chats])
	for chat in chats:
		chat.is_read = 1 if _is_read(chat.last_incoming_at, marks.get(chat.number)) else 0
		chat.unread = 0 if chat.is_read else _unread_count(chat.number, marks.get(chat.number))
		chat.window = _window(chat.last_incoming_at)
	return {"rooms": chats, "unread": len(unread)}


@frappe.whitelist(methods=["GET"])
def messages(number: str, start: int = 0, limit: int = inbox.PAGE, search: str | None = None):
	"""Messages of one chat, newest first, and the state of the sending window."""
	rows = inbox.messages(number, start=start, limit=limit, search=search)
	chat = _digits(number)
	state = _chat_state(chat) if chat else frappe._dict(exists=False, last_incoming_at=None)
	return {"messages": _decorate(chat, rows), "exists": state.exists, "window": _window(state.last_incoming_at)}


@frappe.whitelist(methods=["GET"])
def profile(number: str):
	"""What the "contact info" panel shows: names, dates, counts and the ERP records with the same mobile."""
	inbox._guard()
	chat = _digits(number)
	if not chat:
		return {"exists": False}
	message, column, at = inbox._table()
	in_chat = (column == chat) & (Coalesce(message.content_type, "") != "reaction")
	totals = (
		frappe.qb.from_(message)
		.select(
			Count("*").as_("messages"), Min(at).as_("first_at"), Max(at).as_("last_at"),
			Max(Case().when(message.type == "Incoming", at)).as_("last_incoming_at"),
		)
		.where(in_chat)
		.run(as_dict=True)[0]
	)
	if not cint(totals.messages):
		return {"exists": False}
	by_type = dict(
		frappe.qb.from_(message).select(message.content_type, Count("*")).where(in_chat).groupby(message.content_type).run()
	)
	whatsapp_name = (
		frappe.qb.from_(message)
		.select(message.profile_name)
		.where(in_chat & (message.type == "Incoming") & (Coalesce(message.profile_name, "") != ""))
		.orderby(at, order=Order.desc)
		.limit(1)
		.run()
	)
	names = inbox._profile_names([chat, f"+{chat}"])
	return {
		"exists": True,
		"number": chat,
		"name": names.get(chat) or names.get(f"+{chat}") or "",
		"whatsapp_name": whatsapp_name[0][0] if whatsapp_name else "",
		"messages": cint(totals.messages),
		"first_at": totals.first_at,
		"last_at": totals.last_at,
		"media": sum(cint(by_type.get(kind)) for kind in MEDIA_KINDS["media"]),
		"docs": sum(cint(by_type.get(kind)) for kind in MEDIA_KINDS["docs"]),
		"window": _window(totals.last_incoming_at),
		"linked": _linked(chat),
	}


@frappe.whitelist(methods=["GET"])
def chat_media(number: str, kind: str = "media", start: int = 0, limit: int = inbox.PAGE):
	"""The media, the documents or the links of one chat, newest first."""
	inbox._guard()
	chat = _digits(number)
	if not chat or kind not in MEDIA_KINDS:
		return []
	start, limit = inbox._limits(start, limit)
	message, column, at = inbox._table()
	query = (
		frappe.qb.from_(message)
		.select(
			message.name, message.type, message.content_type, message.message, at.as_("at"), message.attach,
			message.media_mime_type, message.media_filename,
		)
		.where(column == chat)
		.orderby(at, order=Order.desc)
		.orderby(message.name, order=Order.desc)
		.limit(limit)
		.offset(start)
	)
	if kind == "links":
		rows = query.where(message.message.like("%http%")).run(as_dict=True)
		return [
			{"name": row.name, "type": row.type, "at": row.at, "url": url[:500]}
			for row in rows
			for url in LINK.findall(row.message or "")[:LINKS_PER_MESSAGE]
		]
	rows = query.where(message.content_type.isin(MEDIA_KINDS[kind]) & (Coalesce(message.attach, "") != "")).run(as_dict=True)
	return [row for row in rows if inbox.FILE_URL.match(row.attach or "")]


@frappe.whitelist(methods=["POST"])
def mark_read(number: str):
	"""Store that the user has seen the chat. Returns how many read receipts went to Meta (0 unless enabled)."""
	inbox._guard()
	chat = _digits(number)
	if not chat:
		return {"receipts": 0}
	profiles = frappe.get_all("WhatsApp Profiles", filters={"number": ["in", [chat, f"+{chat}"]]}, pluck="name")
	for profile in profiles:
		frappe.db.set_value("WhatsApp Profiles", profile, "last_read_at", now_datetime(), update_modified=False)
	if not profiles and _chat_state(chat).exists:
		# A chat without a profile (deleted, or stored in another form) gets one, so that its read mark can be kept.
		frappe.get_doc({"doctype": "WhatsApp Profiles", "number": chat, "last_read_at": now_datetime()}).insert()
	return {"receipts": _send_read_receipts(chat)}


def _send_read_receipts(chat):
	"""A read receipt for the newest live message, only for accounts that allow it. Meta marks the earlier ones."""
	allowed = frappe.get_all("WhatsApp Account", filters={"allow_auto_read_receipt": 1, "status": "Active"}, pluck="name")
	if not allowed:
		return 0
	rows = frappe.get_all(
		"WhatsApp Message",
		filters={
			"from": ["in", [chat, f"+{chat}"]], "type": "Incoming", "is_history": 0,
			"whatsapp_account": ["in", allowed], "message_id": ["is", "set"],
		},
		fields=["name", "status"],
		order_by="creation desc",
		limit=1,
	)
	sent = 0
	for row in rows:
		if row.status == "marked as read":
			continue
		try:
			if frappe.get_doc("WhatsApp Message", row.name).send_read_receipt():
				sent += 1
		except Exception:
			frappe.log_error("WhatsApp chat: read receipt failed", f"message={row.name}")
	return sent


def _rate_limit():
	"""A fixed window, as in frappe.rate_limiter: the counter starts with the first send and ends after the window."""
	key = frappe.cache.make_key(f"frappe_whatsapp:chat_send:{frappe.session.user}")
	# nosemgrep: frappe-cache-breaks-multitenancy -- the key is made by make_key, so it belongs to this site
	if not frappe.cache.get(key):
		frappe.cache.setex(key, SEND_LIMIT_SECONDS, 0)
	if cint(frappe.cache.incrby(key, 1)) > SEND_LIMIT:
		frappe.throw(_("Too many messages. Wait one minute."), frappe.TooManyRequestsError)


def _uploaded_file():
	"""The uploaded file as (bytes, file name, MIME type, content type), or None."""
	request = getattr(frappe.local, "request", None)
	upload = request.files.get("file") if request is not None and getattr(request, "files", None) else None
	if upload is None:
		return None
	stem, dot_extension = os.path.splitext(os.path.basename((upload.filename or "").replace("\\", "/")))
	file_name = stem[: 140 - len(dot_extension)] + dot_extension
	extension = dot_extension.lstrip(".").lower()
	mime_type = EXTENSION_TYPES.get(extension)
	if not mime_type or extension not in media.SAFE_EXTENSIONS:
		frappe.throw(_("This file type cannot be sent on WhatsApp."))
	content_type, limit = MEDIA_TYPES[mime_type]
	data = upload.stream.read(limit + 1)
	if not data:
		frappe.throw(_("The file is empty."))
	if len(data) > limit:
		frappe.throw(_("The file is larger than WhatsApp allows ({0} MB).").format(limit // MB))
	return frappe._dict(data=data, file_name=file_name, mime_type=mime_type, content_type=content_type, extension=extension)


def _graph(account, path, **kwargs):
	"""POST to the Graph API of the account. Raises GraphError with Meta's message."""
	headers = {"Authorization": f"Bearer {account.get_password('token')}"}
	url = f"{account.url}/{account.version}/{account.phone_id}/{path}"
	try:
		response = requests.post(url, headers=headers, timeout=HTTP_TIMEOUT, **kwargs)
	except requests.ReadTimeout as error:
		failure = GraphError(_("WhatsApp did not answer in time. The message may have been sent: check the phone."))
		failure.uncertain = path == "messages"
		raise failure from error
	except requests.RequestException as error:
		raise GraphError(_("WhatsApp could not be reached.")) from error
	try:
		body = response.json()
	except ValueError:
		body = {}
	if response.status_code >= 400 or not isinstance(body, dict) or body.get("error"):
		error = body.get("error") if isinstance(body, dict) else None
		detail = (error or {}).get("message") if isinstance(error, dict) else None
		raise GraphError(str(detail or f"HTTP {response.status_code}")[:300])
	return body


def _deliver(account, chat, text, upload, context_id=None):
	"""Send one free-form message. Returns Meta's message id."""
	data = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": chat}
	if context_id:
		data["context"] = {"message_id": context_id}
	if upload is None:
		data.update({"type": "text", "text": {"preview_url": False, "body": text}})
	else:
		uploaded = _graph(
			account, "media",
			data={"messaging_product": "whatsapp", "type": upload.mime_type},
			files={"file": (upload.file_name, upload.data, upload.mime_type)},
		)
		body = {"id": uploaded.get("id")}
		if not body["id"]:
			raise GraphError(_("WhatsApp did not accept the file."))
		if text and upload.content_type != "audio":
			body["caption"] = text
		if upload.content_type == "document":
			body["filename"] = upload.file_name
		data.update({"type": upload.content_type, upload.content_type: body})
	sent = _graph(account, "messages", json=data)
	try:
		return sent["messages"][0]["id"]
	except (KeyError, IndexError, TypeError) as error:
		raise GraphError(_("WhatsApp did not confirm the message.")) from error


def _open_account(chat):
	"""The account of the chat. Raises unless a free-form message may go to the chat now."""
	state = _chat_state(chat)
	if not state.exists:
		frappe.throw(_("You can send only to a number that already has a chat."))
	if not _window(state.last_incoming_at)["open"]:
		frappe.throw(_(
			"WhatsApp allows a free message only within {0} hours of the customer's last message. "
			"This chat is outside that time, so the message was not sent."
		).format(WINDOW_HOURS))
	if not state.account or frappe.db.get_value("WhatsApp Account", state.account, "status") != "Active":
		frappe.throw(_("The WhatsApp account of this chat is not active."))
	return state.account


def _reply_target(chat, reply_to):
	"""Meta's id of the message that is answered. It must be a message of the same chat."""
	if not reply_to:
		return None
	message, column, _at = inbox._table()
	rows = frappe.qb.from_(message).select(message.message_id).where((message.name == str(reply_to)) & (column == chat)).run()
	if not rows or not rows[0][0]:
		frappe.throw(_("The message to reply to was not found in this chat."))
	return rows[0][0]


def _stored_upload(doc):
	"""The file of a message, as store_original wrote it when the message was first sent. Nothing else is read."""
	missing = _("The file of this message is not stored. Attach it again.")
	attach = doc.attach or ""
	match = STORED_FILE.match(attach)
	extension = match.group(1) if match else ""
	mime_type = EXTENSION_TYPES.get(extension)
	if not mime_type or extension not in media.SAFE_EXTENSIONS:
		frappe.throw(missing)
	# Only the message's own file: the File record that was attached to this record.
	own = {"file_url": attach, "attached_to_doctype": "WhatsApp Message", "attached_to_name": doc.name, "is_private": 1}
	path = frappe.get_site_path("private", "files", os.path.basename(attach))
	content_type, limit = MEDIA_TYPES[mime_type]
	if not frappe.db.exists("File", own) or not os.path.isfile(path) or os.path.getsize(path) > limit:
		frappe.throw(missing)
	# nosemgrep: frappe-security-file-traversal -- STORED_FILE allows one file name of our own pattern in private/files
	with open(path, "rb") as handle:
		data = handle.read()
	if not data or hashlib.sha256(data).hexdigest() != doc.media_sha256:
		frappe.throw(missing)
	return frappe._dict(
		data=data, file_name=doc.media_filename or os.path.basename(attach), mime_type=mime_type,
		content_type=content_type, extension=extension,
	)


def _dispatch(doc, account, chat, text, upload, context_id):
	"""Make the one request to Meta for a stored record. Returns the error text, or None."""
	try:
		message_id = _deliver(account, chat, text, upload, context_id)
	except GraphError as failure:
		# "Unconfirmed" cannot be sent again from here: a second copy could reach the customer.
		doc.db_set("status", "Unconfirmed" if failure.uncertain else "Failed", update_modified=False)
		return str(failure)
	doc.db_set({"message_id": message_id, "status": "sent"}, update_modified=False)
	return None


@frappe.whitelist(methods=["POST"])
def send(number: str, message: str | None = None, reply_to: str | None = None):
	"""Send a free-form text, or a file with an optional caption, to an existing chat inside the 24-hour window.

	The file comes as the multipart field "file". `reply_to` is the record name of the message that is answered.
	The sender and the time are the owner and the creation of the stored record. A message that Meta refuses is
	stored with status Failed.
	"""
	inbox._guard()
	frappe.has_permission("WhatsApp Message", "create", throw=True)
	chat = _digits(number)
	text = (message or "").strip() if isinstance(message, str) else ""
	upload = _uploaded_file()
	if not chat or (not text and upload is None):
		frappe.throw(_("There is nothing to send."))
	if len(text) > (TEXT_MAX if upload is None else CAPTION_MAX):
		frappe.throw(_("The text is too long."))
	if upload is not None and upload.content_type == "audio" and text:
		frappe.throw(_("A voice or audio file cannot have a caption."))
	account_name = _open_account(chat)
	context_id = _reply_target(chat, reply_to)
	_rate_limit()

	account = frappe.get_doc("WhatsApp Account", account_name)
	doc = frappe.get_doc({
		"doctype": "WhatsApp Message", "type": "Outgoing", "to": chat, "message_type": "Manual",
		"content_type": upload.content_type if upload else "text", "message": text,
		"whatsapp_account": account_name, "message_timestamp": now_datetime(), "label": "Chat",
		"is_reply": 1 if context_id else 0, "reply_to_message_id": context_id,
	})
	doc.flags.skip_meta_send = True  # the request to Meta is made here, once, and never by the controller
	if upload is not None:
		doc.update({"media_mime_type": upload.mime_type, "media_filename": upload.file_name})
	# The record exists before anything goes to Meta: a message is never sent without its audit record.
	doc.status = "Sending"
	doc.insert()
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the audit record must survive whatever happens after Meta accepts
	error = _dispatch(doc, account, chat, text, upload, context_id)
	if upload is not None:
		try:
			sha_hex = hashlib.sha256(upload.data).hexdigest()
			file_url = media.store_original(doc.name, upload.data, sha_hex, upload.extension)
			doc.db_set(
				{"attach": file_url, "media_sha256": sha_hex, "media_status": media.DOWNLOADED}, update_modified=False
			)
		except Exception:
			frappe.log_error("WhatsApp chat: the sent file could not be stored", f"message={doc.name}")
	return {"ok": error is None, "error": error, "name": doc.name, "status": doc.status}


@frappe.whitelist(methods=["POST"])
def retry(name: str):
	"""Send a failed message of this chat window again. The same rules as a first send apply."""
	inbox._guard()
	frappe.has_permission("WhatsApp Message", "create", throw=True)
	# The row is locked until the status is stored: a second request for the same message waits, then is refused.
	frappe.db.get_value("WhatsApp Message", str(name), "status", for_update=True)
	doc = frappe.get_doc("WhatsApp Message", str(name))
	if doc.type != "Outgoing" or doc.label != "Chat" or doc.message_id or str(doc.status or "").lower() != "failed":
		frappe.throw(_("Only a failed message that was written here can be sent again."))
	chat = _digits(doc.to)
	account_name = _open_account(chat)
	text = doc.message or ""
	upload = None if doc.content_type == "text" else _stored_upload(doc)
	if not text and upload is None:
		frappe.throw(_("There is nothing to send."))
	context_id = doc.reply_to_message_id if cint(doc.is_reply) else None
	if context_id:
		message, column, _at = inbox._table()
		if not frappe.qb.from_(message).select(message.name).where((message.message_id == context_id) & (column == chat)).limit(1).run():
			context_id = None
	_rate_limit()
	doc.db_set({"status": "Sending", "message_timestamp": now_datetime()}, update_modified=False)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- releases the row lock with the new status before the request to Meta
	account = frappe.get_doc("WhatsApp Account", account_name)
	error = _dispatch(doc, account, chat, text, upload, context_id)
	return {"ok": error is None, "error": error, "name": doc.name, "status": doc.status}


def owner_users():
	"""Enabled users who were given the owner role. Administrator and Guest never get an event."""
	holders = frappe.get_all("Has Role", filters={"role": OWNER_ROLE, "parenttype": "User"}, pluck="parent")
	holders = sorted(set(holders) - {"Administrator", "Guest"})
	if not holders:
		return []
	return frappe.get_all("User", filters={"name": ["in", holders], "enabled": 1}, pluck="name", order_by="name")


def _publish(event, doc, **extra):
	number = _digits(doc.get("from") if doc.type == "Incoming" else doc.to)
	if not number:
		return
	payload = {"number": number, "name": doc.name, "type": doc.type, **extra}
	for user in owner_users():
		frappe.publish_realtime(event, payload, user=user, after_commit=True)


def on_message_insert(doc, method=None):
	"""Tell the owner's open pages that a chat has a new message. Imported history is silent."""
	if cint(doc.get("is_history")):
		return
	try:
		_publish(EVENT_MESSAGE, doc)
	except Exception:
		frappe.log_error("WhatsApp chat: realtime event failed", f"message={doc.name}")


def on_message_update(doc, method=None):
	"""Tell the owner's open pages that the delivery status of a message changed."""
	if doc.flags.in_insert or cint(doc.get("is_history")) or not doc.has_value_changed("status"):
		return
	try:
		_publish(EVENT_STATUS, doc, status=doc.status)
	except Exception:
		frappe.log_error("WhatsApp chat: realtime event failed", f"message={doc.name}")
