"""Meta WhatsApp Cloud API webhook.

SDCE hardening (DEC-20261108-004):
- POST is accepted only with a valid X-Hub-Signature-256 (HMAC-SHA256 of the exact raw body, keyed with the
  App Secret of an Active WhatsApp Account, compared in constant time). Missing/invalid signature or no
  configured App Secret -> 403 before any parsing, logging, DB write or media download (fail closed).
- GET verification requires hub.mode=subscribe and a matching verify token of an Active account.
- Every change is scoped to the Active account whose business_id (WABA ID) and phone_id match the payload.
- Messages are idempotent on the Meta message id (Meta retries deliveries for up to 7 days).
- Media is stored as private files.
- Coexistence echoes (smb_message_echoes) are recorded as Outgoing messages without sending anything.

History and contacts (DEC-20261207-002): "history" and "smb_app_state_sync" changes are processed by a background
job from the stored Notification Log row (frappe_whatsapp.utils.history). Media is stored as original bytes
(frappe_whatsapp.utils.media).
"""
import collections
import datetime
import hashlib
import hmac
import json
import re
import time

import frappe
from frappe import _
from frappe.utils import convert_utc_to_system_timezone
from frappe.utils.html_utils import sanitize_html
from frappe.utils.password import get_decrypted_password
from werkzeug.wrappers import Response

from frappe_whatsapp.utils import media

SIGNATURE_HEADER = "X-Hub-Signature-256"
CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_\-]{1,256}$")
MEDIA_TYPES = ("image", "audio", "video", "document", "sticker")
MEDIA_FIELDS = ("media_id", "media_mime_type", "media_sha256", "media_filename", "media_status")
BACKGROUND_FIELDS = ("history", "smb_app_state_sync")
LOCK_SECONDS = 600
MEDIA_NOT_AVAILABLE_TEXT = "[media not available]"


class Run:
	"""State of one ingestion run (one webhook delivery, one stored log row, or one backfill)."""

	def __init__(self, dry_run=False, commit=False):
		self.dry_run = dry_run  # count only, write nothing
		# Background job: every message is committed on its own and a message that cannot be stored is logged and
		# skipped. Webhook request: one transaction, an error fails the request so that Meta sends it again.
		self.commit = commit
		self.stats = collections.Counter()
		self.seen = {}  # dry run: message id -> what a real run would have stored
		self.names = {}  # number -> contact name
		self.locks = []
		self.media_pending = False
		self.first_timestamp = None
		self.last_timestamp = None

	def release_locks(self):
		for key in self.locks:
			frappe.cache.delete(key)
		self.locks = []


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def webhook():
	"""Meta webhook (guest, signature-protected). Reason recorded in DECISIONS.md (DEC-20261108-004)."""
	if frappe.request.method == "GET":
		return get()
	return post()


def _reject(status=403):
	# Also set the status on frappe.local.response: the deprecated `cmd` route ignores returned Response objects.
	frappe.local.response["http_status_code"] = status
	return Response("", status=status)


def get():
	"""Webhook verification handshake."""
	args = frappe.request.args
	mode = args.get("hub.mode") or ""
	token = args.get("hub.verify_token") or ""
	challenge = args.get("hub.challenge") or ""
	if mode != "subscribe" or not token or not CHALLENGE_RE.match(challenge):
		return _reject()

	tokens = frappe.get_all(
		"WhatsApp Account",
		filters={"status": "Active", "webhook_verify_token": ["is", "set"]},
		pluck="webhook_verify_token",
	)
	if not any(hmac.compare_digest(token.encode(), (t or "").encode()) for t in tokens):
		return _reject()

	return Response(challenge, status=200, mimetype="text/plain")


def verified_accounts(raw_body: bytes) -> list[str]:
	"""Return Active accounts whose App Secret signs raw_body. Empty list = reject."""
	header = frappe.get_request_header(SIGNATURE_HEADER) or ""
	if not header.startswith("sha256="):
		return []
	provided = header[len("sha256=") :].strip().lower()
	if not provided:
		return []

	matched = []
	for name in frappe.get_all("WhatsApp Account", filters={"status": "Active"}, pluck="name"):
		secret = get_decrypted_password("WhatsApp Account", name, "app_secret", raise_exception=False)
		if not secret:
			continue
		expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
		if hmac.compare_digest(expected, provided):
			matched.append(name)
	return matched


def post():
	"""Receive notifications. Signature is checked before anything else."""
	raw_body = frappe.request.get_data(cache=True) or b""
	accounts = verified_accounts(raw_body)
	if not accounts:
		return _reject()

	try:
		data = json.loads(raw_body)
	except ValueError:
		return _reject(400)
	if not isinstance(data, dict) or data.get("object") != "whatsapp_business_account":
		return Response("", status=200)

	log = frappe.get_doc({
		"doctype": "WhatsApp Notification Log",
		"template": "Webhook",
		"meta_data": json.dumps(data),
	}).insert(ignore_permissions=True)

	run = Run()
	background = False
	try:
		for entry in data.get("entry") or []:
			waba_id = str(entry.get("id") or "")
			for change in entry.get("changes") or []:
				if change.get("field") in BACKGROUND_FIELDS:
					background = True
				else:
					process_change(waba_id, change, accounts, run)
	except Exception:
		# The request transaction is rolled back; release the dedupe locks so Meta's retry is processed.
		run.release_locks()
		raise
	if run.media_pending:
		# Never download inside the guest request: Meta can be slow, and the worker has a time limit.
		media.enqueue_pending()
	if background:
		# History chunks hold thousands of messages: answer Meta now, ingest from the stored row.
		frappe.enqueue(
			"frappe_whatsapp.utils.history.process_log_job",
			queue="long",
			timeout=3600,
			enqueue_after_commit=True,
			log=log.name,
			accounts=accounts,
		)
	return Response("", status=200)


def scoped_account(waba_id, phone_id, accounts):
	"""The single Active, signature-verified account for this WABA (and phone, when given)."""
	if not waba_id:
		return None
	filters = {"name": ["in", accounts], "status": "Active", "business_id": waba_id}
	if phone_id:
		filters["phone_id"] = phone_id
	names = frappe.get_all("WhatsApp Account", filters=filters, pluck="name")
	return frappe.get_doc("WhatsApp Account", names[0]) if len(names) == 1 else None


def process_change(waba_id, change, accounts, run=None):
	run = run or Run()
	field = change.get("field")
	value = change.get("value") or {}
	phone_id = (value.get("metadata") or {}).get("phone_number_id")

	if field == "message_template_status_update":
		if waba_id and frappe.db.exists(
			"WhatsApp Account", {"name": ["in", accounts], "status": "Active", "business_id": waba_id}
		):
			update_template_status(value)
		return

	if field not in ("messages", "smb_message_echoes"):
		# account_update, ...: kept in the Notification Log only. History and contacts: see post().
		return

	account = scoped_account(waba_id, phone_id, accounts)
	if not account:
		# Signed by our app but no single Active account matches this WABA/phone: never fall back to a default.
		frappe.log_error("WhatsApp webhook: no matching account", f"field={field} waba={waba_id} phone_number_id={phone_id}")
		return

	profile_name = next(
		(c.get("profile", {}).get("name") for c in value.get("contacts") or [] if c.get("profile")), None
	)
	for message in value.get("messages") or []:
		ingest_message(message, account, profile_name, "Incoming", run)
	for echo in value.get("message_echoes") or []:
		ingest_message(echo, account, None, "Outgoing", run)
	if value.get("statuses"):
		update_message_status(value, account.name)


def ingest_message(message, account, profile_name, direction, run=None, history=False):
	"""Create one WhatsApp Message, at most once per Meta message id. Returns the outcome:
	created, media_added (a known message got its media id), duplicate, malformed or group_skipped."""
	run = run or Run()
	outcome = _ingest(message, account, profile_name, direction, run, history)
	run.stats[f"message|{outcome}|{direction}|{message.get('type')}"] += 1
	return outcome


def _ingest(message, account, profile_name, direction, run, history):
	message_id = message.get("id")
	if not message_id:
		return "malformed"
	if message.get("group_id"):
		return "group_skipped"
	try:
		fields, flow_response = message_fields(message, account, profile_name, direction, history)
	except (KeyError, TypeError, AttributeError, ValueError):
		# One malformed message must not fail the whole delivery (Meta would retry it for 7 days).
		if not run.dry_run:
			frappe.log_error("WhatsApp webhook: malformed message skipped", f"id={message_id} type={message.get('type')}")
		return "malformed"

	timestamp = fields.get("message_timestamp")
	if timestamp:
		run.first_timestamp = min(run.first_timestamp or timestamp, timestamp)
		run.last_timestamp = max(run.last_timestamp or timestamp, timestamp)

	existing = run.seen.get(message_id) or _stored(message_id)
	if existing:
		return _add_media(existing, fields, run)

	if run.dry_run:
		run.seen[message_id] = frappe._dict(media_id=fields.get("media_id"), media_status=fields.get("media_status"))
		return "created"

	lock_key = frappe.cache.make_key(f"frappe_whatsapp:wamid:{message_id}")
	if not frappe.cache.set(lock_key, 1, nx=True, ex=LOCK_SECONDS):
		# Another worker is storing this id right now. If this delivery carries its media, wait for that record.
		existing = _wait_for_stored(message_id) if run.commit and fields.get("media_id") else None
		return _add_media(existing, fields, run) if existing else "duplicate"
	run.locks.append(lock_key)
	savepoint = "fwa_message"
	frappe.db.savepoint(savepoint)
	try:
		doc = frappe.get_doc(fields)
		doc.flags.skip_meta_send = True  # never send anything to Meta for webhook-created messages
		doc.insert(ignore_permissions=True)
		if history and timestamp:
			# A history record keeps the time of the original message, so that chats sort correctly.
			frappe.db.set_value(
				"WhatsApp Message", doc.name, {"creation": timestamp, "modified": timestamp}, update_modified=False
			)
	except Exception:
		frappe.cache.delete(lock_key)
		if not run.commit:
			raise
		# One message that cannot be stored must not lose the thousands of other messages of a history chunk.
		frappe.db.rollback(save_point=savepoint)
		frappe.log_error("WhatsApp history: message could not be stored", f"id={message_id} type={message.get('type')}")
		return "failed"
	frappe.db.release_savepoint(savepoint)
	if fields.get("media_id"):
		run.media_pending = True
	if run.commit:
		# nosemgrep: frappe-manual-commit -- background job; the record must be visible to the delivery that brings its media
		frappe.db.commit()
	if flow_response is not None:
		frappe.publish_realtime(  # nosemgrep: frappe-realtime-pick-room -- upstream behaviour: site-wide event for chat UIs
			"whatsapp_flow_response",
			{"phone": message.get("from"), "message_id": message_id, "flow_response": flow_response,
				"whatsapp_account": account.name},
		)
	return "created"


def _stored(message_id):
	return frappe.db.get_value(
		"WhatsApp Message", {"message_id": message_id}, ["name", "media_id", "media_status"], as_dict=True
	)


def _wait_for_stored(message_id):
	"""The record that another worker is committing for this id, or None after about 3 seconds."""
	for _attempt in range(6):
		time.sleep(0.5)
		# nosemgrep: frappe-manual-commit -- background job; ends the read snapshot so that the other worker's commit is visible
		frappe.db.commit()
		existing = _stored(message_id)
		if existing:
			return existing
	return None


def _add_media(existing, fields, run):
	"""A message that is already stored: only a media id that it does not have yet is added.

	Meta sends a history message first as a media_placeholder and later, with the same id, with its media."""
	if not fields.get("media_id") or existing.media_id or existing.media_status == media.DOWNLOADED:
		return "duplicate"
	if run.dry_run:
		run.seen[fields["message_id"]] = frappe._dict(media_id=fields["media_id"], media_status=media.PENDING)
		return "media_added"
	update = {key: fields.get(key) for key in MEDIA_FIELDS}
	update.update({"content_type": fields["content_type"], "media_attempts": 0})
	if existing.media_status == media.NOT_AVAILABLE:
		# set_value does not sanitize: the caption is text from the sender for an HTML Editor field.
		update["message"] = sanitize_html(fields.get("message") or "")
	frappe.db.set_value("WhatsApp Message", existing.name, update, update_modified=False)
	run.media_pending = True
	if run.commit:
		# nosemgrep: frappe-manual-commit -- background job; see _ingest
		frappe.db.commit()
	return "media_added"


def message_time(message):
	"""Meta's epoch timestamp as a naive datetime in the system time zone, or None."""
	try:
		epoch = int(message.get("timestamp"))
		utc = datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).replace(tzinfo=None)
	except (TypeError, ValueError, OverflowError, OSError):
		return None
	return convert_utc_to_system_timezone(utc).replace(tzinfo=None)


def contacts_text(contacts):
	"""Names and phone numbers of a shared contact card, as plain text."""
	lines = []
	for contact in contacts or []:
		name = (contact.get("name") or {}).get("formatted_name") or ""
		phones = ", ".join(p.get("phone") or p.get("wa_id") or "" for p in contact.get("phones") or [])
		lines.append(" ".join(part for part in (name, phones) if part))
	return "\n".join(line for line in lines if line) or "[contact]"


def message_fields(message, account, profile_name, direction, history=False):
	"""Map one Meta message to WhatsApp Message fields. Raises KeyError/TypeError on malformed input."""
	message_type = message.get("type")
	context = message.get("context") or {}
	is_reply = bool(context.get("id")) and "forwarded" not in context
	fields = {
		"doctype": "WhatsApp Message",
		"type": direction,
		"message_id": message["id"],
		"reply_to_message_id": context.get("id") if is_reply else None,
		"is_reply": is_reply,
		"content_type": message_type,
		"profile_name": profile_name,
		"whatsapp_account": account.name,
		"message_timestamp": message_time(message),
	}
	if direction == "Incoming":
		fields["from"] = message.get("from")
	else:
		# Echo of a message sent from the phone app: the counterpart is `to`; `from` is our own number.
		fields.update({"to": message.get("to"), "message_type": "Manual"})
	if not (fields.get("from") or fields.get("to")):
		raise ValueError("message without the other party's number")
	if history:
		status = (message.get("history_context") or {}).get("status")
		fields.update({"is_history": 1, "status": status.lower() if isinstance(status, str) else None})

	flow_response = None
	if message_type == "text":
		fields["message"] = (message.get("text") or {}).get("body")
	elif message_type == "reaction":
		fields["message"] = message["reaction"].get("emoji")
		fields["reply_to_message_id"] = message["reaction"].get("message_id")
	elif message_type == "interactive":
		interactive = message["interactive"]
		itype = interactive.get("type")
		if itype in ("button_reply", "list_reply"):
			fields.update({"message": interactive[itype]["id"], "content_type": "button"})
		elif itype == "nfm_reply":
			try:
				flow_response = json.loads(interactive["nfm_reply"].get("response_json") or "{}")
			except json.JSONDecodeError:
				flow_response = {}
			if not isinstance(flow_response, dict):
				flow_response = {}
			parts = [f"{k}: {v}" for k, v in flow_response.items() if v]
			fields.update({
				"message": ", ".join(parts) or "Flow completed",
				"content_type": "flow",
				"flow_response": json.dumps(flow_response),
			})
		else:
			fields.update({"message": json.dumps(interactive), "content_type": "interactive"})
	elif message_type == "order":
		fields.update({"message": _("New Order Received via WhatsApp"), "product_catalog_json": json.dumps(message["order"])})
	elif message_type in MEDIA_TYPES:
		body = message.get(message_type) or {}
		fields.update({
			"message": body.get("caption", ""),
			"media_id": body.get("id"),
			"media_mime_type": body.get("mime_type"),
			"media_sha256": body.get("sha256"),
			"media_filename": body.get("filename"),
			"media_status": media.PENDING if body.get("id") else media.NOT_AVAILABLE,
		})
		if message_type == "sticker":
			fields["content_type"] = "image"
	elif message_type == "media_placeholder":
		# History: Meta did not send this media (older than 14 days, or not shared).
		fields.update({"content_type": "text", "message": MEDIA_NOT_AVAILABLE_TEXT, "media_status": media.NOT_AVAILABLE})
	elif message_type == "contacts":
		fields.update({"content_type": "contact", "message": contacts_text(message.get("contacts"))})
	elif message_type == "edit":
		edited = message["edit"].get("message") or {}
		body = edited.get(edited.get("type")) or {}
		fields.update({
			"content_type": "text",
			"label": "edit",
			"message": body.get("body") or body.get("caption") or "[edit]",
			"reply_to_message_id": message["edit"].get("original_message_id"),
		})
	elif message_type == "button":
		fields["message"] = (message.get("button") or {}).get("text")
	elif message_type in ("errors", "unsupported"):
		title = next((e.get("title") for e in message.get("errors") or [] if e.get("title")), None)
		fields.update({"content_type": "text", "message": f"[unsupported message: {title or message_type}]"})
	else:
		payload = message.get(message_type)
		fields["message"] = payload.get(message_type) if isinstance(payload, dict) else None
		allowed = frappe.get_meta("WhatsApp Message").get_field("content_type").options.split("\n")
		if message_type not in allowed:
			fields["content_type"] = "text"
			fields["message"] = fields["message"] or f"[{message_type}]"

	return fields, flow_response


def update_template_status(data):
	"""Update template status."""
	frappe.db.sql(
		"""UPDATE `tabWhatsApp Templates`
		SET status = %(event)s
		WHERE id = %(message_template_id)s""",
		data,
	)


def update_message_status(data, account=None):
	"""Update message status, scoped to the account; unknown or missing message ids are ignored."""
	for status in data.get("statuses") or []:
		if not status.get("id"):
			continue
		filters = {"message_id": status["id"]}
		if account:
			filters["whatsapp_account"] = account
		name = frappe.db.get_value("WhatsApp Message", filters=filters)
		if not name:
			continue
		doc = frappe.get_doc("WhatsApp Message", name)
		doc.status = status.get("status")
		conversation = (status.get("conversation") or {}).get("id")
		if conversation:
			doc.conversation_id = conversation
		doc.save(ignore_permissions=True)
