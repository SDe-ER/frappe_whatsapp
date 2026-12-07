"""WhatsApp chat widget: server side (SDCE, DEC-20261207-004).

The Desk widget and the inbox page read and send through this module. Rules:
- Every method needs the role "SDCE WhatsApp Owner" and permission on WhatsApp Message. There is no guest method.
- Chats and messages come from the existing WhatsApp Message records (see inbox.py). No Contact, Customer,
  Supplier or other record is created for a number. Names come from WhatsApp Profiles.
- A message can be sent only to a number that already has a chat, and only while Meta's customer service
  window is open: the last Incoming message of the chat is less than 24 hours old. Templates are not sent.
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
from pypika import Order
from pypika.functions import Max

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
EVENT_MESSAGE = "whatsapp_chat_message"
EVENT_STATUS = "whatsapp_chat_status"


class GraphError(Exception):
	"""Meta refused the request or could not be reached."""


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
		.where((number == chat) & (message.type == "Incoming"))
		.orderby(at, order=Order.desc)
		.limit(1)
		.run(as_dict=True)
	)
	last = incoming[0] if incoming else frappe._dict()
	return frappe._dict(exists=True, last_incoming_at=last.get("at"), account=last.get("whatsapp_account"))


def _unread_total():
	message, number, at = inbox._table()
	rows = (
		frappe.qb.from_(message)
		.select(number.as_("number"), Max(at).as_("last_incoming_at"))
		.where((message.type == "Incoming") & (number != ""))
		.groupby(number)
		.run(as_dict=True)
	)
	marks = _read_marks()
	return sum(1 for row in rows if not _is_read(row.last_incoming_at, marks.get(row.number)))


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
def rooms(search: str | None = None, start: int = 0, limit: int = inbox.PAGE):
	"""Chats, newest first, each with its read state and the state of the sending window."""
	chats = inbox.conversations(search=search, start=start, limit=limit)
	marks = _read_marks([chat.number for chat in chats])
	for chat in chats:
		chat.is_read = 1 if _is_read(chat.last_incoming_at, marks.get(chat.number)) else 0
		chat.window = _window(chat.last_incoming_at)
	return {"rooms": chats, "unread": _unread_total()}


@frappe.whitelist(methods=["GET"])
def messages(number: str, start: int = 0, limit: int = inbox.PAGE, search: str | None = None):
	"""Messages of one chat, newest first, and the state of the sending window."""
	rows = inbox.messages(number, start=start, limit=limit, search=search)
	state = _chat_state(_digits(number)) if _digits(number) else frappe._dict(exists=False, last_incoming_at=None)
	return {"messages": rows, "exists": state.exists, "window": _window(state.last_incoming_at)}


@frappe.whitelist(methods=["GET"])
def contacts(search: str):
	"""Synced contacts for the "new chat" dialog: name and number. Nothing is created."""
	inbox._guard()
	search = inbox._clean_search(search)
	if len(search) < 2:
		return []
	names = inbox._profile_names(search=search)
	rows = [{"number": number, "name": name or ""} for number, name in names.items()]
	return sorted(rows, key=lambda row: (row["name"].lower(), row["number"]))[:20]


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
	if not frappe.cache.get(key):
		# nosemgrep: frappe-cache-breaks-multitenancy -- the key is made by make_key, so it belongs to this site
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


def _deliver(account, chat, text, upload):
	"""Send one free-form message. Returns Meta's message id."""
	data = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": chat}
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


@frappe.whitelist(methods=["POST"])
def send(number: str, message: str | None = None, confirmed: int = 0):
	"""Send a free-form text, or a file with an optional caption, to an existing chat inside the 24-hour window.

	The file comes as the multipart field "file". The sender and the time are the owner and the creation of
	the stored record. A message that Meta refuses is stored with status Failed.
	"""
	inbox._guard()
	frappe.has_permission("WhatsApp Message", "create", throw=True)
	if not cint(confirmed):
		frappe.throw(_("Confirm the message before it is sent."))
	chat = _digits(number)
	text = (message or "").strip() if isinstance(message, str) else ""
	upload = _uploaded_file()
	if not chat or (not text and upload is None):
		frappe.throw(_("There is nothing to send."))
	if len(text) > (TEXT_MAX if upload is None else CAPTION_MAX):
		frappe.throw(_("The text is too long."))
	if upload is not None and upload.content_type == "audio" and text:
		frappe.throw(_("A voice or audio file cannot have a caption."))

	state = _chat_state(chat)
	if not state.exists:
		frappe.throw(_("You can send only to a number that already has a chat."))
	if not _window(state.last_incoming_at)["open"]:
		frappe.throw(_(
			"WhatsApp allows a free message only within {0} hours of the customer's last message. "
			"This chat is outside that time, so the message was not sent."
		).format(WINDOW_HOURS))
	account_name = state.account
	if not account_name or frappe.db.get_value("WhatsApp Account", account_name, "status") != "Active":
		frappe.throw(_("The WhatsApp account of this chat is not active."))
	_rate_limit()

	account = frappe.get_doc("WhatsApp Account", account_name)
	doc = frappe.get_doc({
		"doctype": "WhatsApp Message", "type": "Outgoing", "to": chat, "message_type": "Manual",
		"content_type": upload.content_type if upload else "text", "message": text,
		"whatsapp_account": account_name, "message_timestamp": now_datetime(), "label": "Chat",
	})
	doc.flags.skip_meta_send = True  # the request to Meta is made here, once, and never by the controller
	if upload is not None:
		doc.update({"media_mime_type": upload.mime_type, "media_filename": upload.file_name})
	# The record exists before anything goes to Meta: a message is never sent without its audit record.
	doc.status = "Sending"
	doc.insert()
	error = None
	try:
		doc.db_set({"message_id": _deliver(account, chat, text, upload), "status": "sent"}, update_modified=False)
	except GraphError as failure:
		error = str(failure)
		doc.db_set("status", "Failed", update_modified=False)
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
