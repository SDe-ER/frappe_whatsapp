"""WhatsApp Business app history and contacts (Coexistence) — SDCE, DEC-20261207-002.

Meta sends the chat history of the business app once, after onboarding, as webhook field "history", and the
contacts of the app as field "smb_app_state_sync". The signed webhook stores every delivery unchanged in
"WhatsApp Notification Log" (template "Webhook"); this module reads those rows and creates the records.

Payload shapes of field "history" (seen on the live account, 2026-12-06, and in Meta's reference):
- value.history[].threads[].messages[]: the chat messages. thread.id is the other party's number,
  history_context.from_me marks our own messages, type "media_placeholder" stands for media that is not sent.
  value.history[].metadata holds phase, chunk_order and progress.
- value.messages[] (incoming) and value.message_echoes[] (outgoing): the media of recent messages, with the SAME
  message id as an earlier media_placeholder.
- value.history[].errors[]: for example code 2593109 when the business declined to share its history.

Rules:
- Idempotent on the Meta message id. Running the same row again creates nothing.
- Group chats are skipped.
- Contacts are stored as WhatsApp Profiles (name + number) only. No Contact, Customer or Supplier is created.
- The Notification Log rows are never changed or deleted.
- Nothing is sent to Meta except media downloads (frappe_whatsapp.utils.media).
"""
import json
import re

import frappe
from frappe.utils import cint

from frappe_whatsapp.utils import OWNER_ROLE, media, webhook

DEFAULT_SINCE = "2026-12-06 23:50:00"
HISTORY_FIELDS = ("history", "smb_app_state_sync")
LIVE_FIELDS = ("messages", "smb_message_echoes")


def digits(number) -> str:
	return re.sub(r"\D", "", str(number or ""))


def contact_name(number, run):
	"""Name of a synced contact for this number, or None."""
	number = digits(number)
	if number not in run.names:
		run.names[number] = frappe.db.get_value("WhatsApp Profiles", {"number": number}, "profile_name")
	return run.names[number]


def process_messages(value, account, run, history):
	"""value.messages[] and value.message_echoes[]: same shape in the live and in the history webhooks."""
	for message in value.get("messages") or []:
		webhook.ingest_message(message, account, contact_name(message.get("from"), run), "Incoming", run, history)
	for echo in value.get("message_echoes") or []:
		webhook.ingest_message(echo, account, contact_name(echo.get("to"), run), "Outgoing", run, history)


def process_history(value, account, run):
	process_messages(value, account, run, history=True)
	for error in value.get("errors") or []:
		_history_error(error, run)
	own_number = digits((value.get("metadata") or {}).get("display_phone_number"))
	for item in value.get("history") or []:
		meta = item.get("metadata") or {}
		run.stats[f"chunk|phase={meta.get('phase')}|chunk_order={meta.get('chunk_order')}|progress={meta.get('progress')}"] += 1
		for error in item.get("errors") or []:
			_history_error(error, run)
		for thread in item.get("threads") or []:
			_process_thread(thread, own_number, account, run)


def _history_error(error, run):
	code = error.get("code")
	run.stats[f"history_error|{code}"] += 1
	if not run.dry_run:
		frappe.log_error("WhatsApp history sync error", f"code={code} title={error.get('title')}")


def _process_thread(thread, own_number, account, run):
	thread_id = str(thread.get("id") or "")
	messages = thread.get("messages") or []
	if not thread_id.lstrip("+").isdigit():
		# A one-to-one thread is identified by a phone number; anything else is a group or a broadcast.
		run.stats["message|group_skipped"] += len(messages)
		return
	run.stats["thread"] += 1
	name = contact_name(thread_id, run)
	for message in messages:
		sender = digits(message.get("from"))
		from_me = bool((message.get("history_context") or {}).get("from_me")) or (own_number and sender == own_number)
		if from_me:
			webhook.ingest_message({**message, "to": thread_id}, account, name, "Outgoing", run, history=True)
		else:
			webhook.ingest_message({**message, "from": sender or thread_id}, account, name, "Incoming", run, history=True)


def process_state_sync(value, account, run):
	"""Contacts of the business app -> WhatsApp Profiles (name + number). Nothing else is created."""
	for state in value.get("state_sync") or []:
		if state.get("type") != "contact":
			run.stats[f"state_sync|ignored|{state.get('type')}"] += 1
			continue
		contact = state.get("contact") or {}
		number = digits(contact.get("phone_number"))
		name = contact.get("full_name") or contact.get("first_name")
		if not number or state.get("action") == "remove":
			run.stats[f"contact|{'removed_kept' if number else 'no_number'}"] += 1
			continue
		run.stats[f"contact|{_upsert_profile(number, name, account, run)}"] += 1


def _upsert_profile(number, name, account, run):
	existing = frappe.db.get_value("WhatsApp Profiles", {"number": number}, ["name", "profile_name"], as_dict=True)
	if existing and (not name or existing.profile_name == name):
		return "unchanged"
	if number in run.seen:
		return "unchanged"
	run.names.pop(number, None)
	if run.dry_run:
		run.seen[number] = True
		return "updated" if existing else "created"
	if existing:
		profile = frappe.get_doc("WhatsApp Profiles", existing.name)
		profile.profile_name = name
		profile.save(ignore_permissions=True)
		return "updated"
	frappe.get_doc({
		"doctype": "WhatsApp Profiles", "profile_name": name, "number": number, "whatsapp_account": account.name,
	}).insert(ignore_permissions=True)
	return "created"


def process_log(log, run=None, fields=HISTORY_FIELDS, accounts=None):
	"""Ingest the changes of one stored webhook delivery. The row itself is only read.

	accounts: the accounts whose App Secret signed the delivery. Without it (backfill) every Active account is
	eligible: a row is stored only after its signature was verified."""
	run = run or webhook.Run(defer_media=True)
	data = json.loads(frappe.db.get_value("WhatsApp Notification Log", log, "meta_data") or "{}")
	if not isinstance(data, dict):
		return run
	if accounts is None:
		accounts = frappe.get_all("WhatsApp Account", filters={"status": "Active"}, pluck="name")
	for entry in data.get("entry") or []:
		waba_id = str(entry.get("id") or "")
		for change in entry.get("changes") or []:
			field = change.get("field")
			if field not in fields:
				continue
			value = change.get("value") or {}
			account = webhook.scoped_account(waba_id, (value.get("metadata") or {}).get("phone_number_id"), accounts)
			if not account:
				run.stats[f"change|no_matching_account|{field}"] += 1
				continue
			run.stats[f"change|{field}"] += 1
			if field == "history":
				process_history(value, account, run)
			elif field == "smb_app_state_sync":
				process_state_sync(value, account, run)
			else:
				process_messages(value, account, run, history=False)
	return run


def process_log_job(log, accounts=None):
	"""Background job queued by the webhook for a history or contacts delivery."""
	run = webhook.Run(defer_media=True)
	try:
		process_log(log, run, accounts=accounts)
	except Exception:
		run.release_locks()
		raise
	if run.media_pending:
		media.enqueue_pending()


def only_for_history_admin():
	"""The backfill needs System Manager AND the WhatsApp owner role (Administrator passes)."""
	if frappe.session.user == "Administrator":
		return
	if not {"System Manager", OWNER_ROLE} <= set(frappe.get_roles()):
		raise frappe.PermissionError


@frappe.whitelist(methods=["POST"])
def backfill(dry_run=1, since=DEFAULT_SINCE, include_live=1):
	"""Ingest the stored history and contacts deliveries again.

	bench --site <site> execute frappe_whatsapp.utils.history.backfill --kwargs "{'dry_run': 1}"

	dry_run=1 (default) writes nothing and returns the counts. A real run over HTTP is queued as a background job.
	include_live=1 also reads the stored live deliveries, which adds the media id to messages stored before
	this version (their media is then downloaded again as original bytes).
	"""
	only_for_history_admin()
	dry_run = cint(dry_run)
	if not dry_run and getattr(frappe.local, "request", None):
		frappe.enqueue(
			"frappe_whatsapp.utils.history.run_backfill", queue="long", timeout=10800,
			dry_run=0, since=since, include_live=cint(include_live),
		)
		return {"queued": True}
	return run_backfill(dry_run=dry_run, since=since, include_live=cint(include_live))


def run_backfill(dry_run=1, since=DEFAULT_SINCE, include_live=1):
	run = webhook.Run(dry_run=bool(cint(dry_run)), defer_media=True)
	logs = frappe.get_all(
		"WhatsApp Notification Log",
		filters={"template": "Webhook", "creation": [">=", since]},
		order_by="creation asc",
		pluck="name",
	)
	run.stats["log_rows"] = len(logs)
	# Contacts first, so that the messages get the contact names.
	passes = [("smb_app_state_sync",), ("history", *(LIVE_FIELDS if cint(include_live) else ()))]
	for fields in passes:
		for log in logs:
			try:
				process_log(log, run, fields)
			except Exception:
				frappe.db.rollback()
				run.release_locks()
				raise
			if not run.dry_run:
				# nosemgrep: frappe-manual-commit -- long admin job; each delivery is durable on its own and safe to repeat
				frappe.db.commit()
				run.locks = []
	if run.media_pending and not run.dry_run:
		media.enqueue_pending()
		# nosemgrep: frappe-manual-commit -- releases the enqueue_after_commit job
		frappe.db.commit()

	summary = {
		"dry_run": run.dry_run,
		"since": since,
		"first_message": str(run.first_timestamp) if run.first_timestamp else None,
		"last_message": str(run.last_timestamp) if run.last_timestamp else None,
		"counts": dict(sorted(run.stats.items())),
	}
	print(json.dumps(summary, indent=1, ensure_ascii=False))
	return summary
