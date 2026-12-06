# SDCE tests: access lock (DEC-20261207-001), history and contacts ingestion, original-bytes media (DEC-20261207-002).
# Payload shapes follow the deliveries received on the live account on 2026-12-06. All values are invented.
import base64
import hashlib
import json
import os
from io import BytesIO
from unittest.mock import MagicMock, patch

import frappe
import frappe.model.document
from frappe.utils.password import set_encrypted_password

from frappe_whatsapp.testing import IntegrationTestCase
from frappe_whatsapp.utils import OWNER_ROLE, bulk_messaging, history, media, webhook

ACC = "SDCE History Test Account"
WABA = "555555555555551"
PHONE = "666666666666661"
OWN = "15550009999"
PEER = "15550003333"
PEER2 = "15550004444"
OWNER_USER = "wa-owner@example.com"
OTHER_USER = "wa-other-sysmgr@example.com"
LOCKED_DOCTYPES = (
	"WhatsApp Message", "WhatsApp Notification Log", "WhatsApp Account", "WhatsApp Templates", "WhatsApp Notification",
	"Bulk WhatsApp Message", "WhatsApp Profiles", "WhatsApp Recipient List", "WhatsApp Settings", "WhatsApp Flow",
)


def jpeg_with_exif():
	"""A JPEG that carries EXIF: Frappe rewrites such a file when it strips EXIF on upload."""
	from PIL import Image

	exif = Image.Exif()
	exif[0x0112] = 6  # orientation
	exif[0x010F] = "SDCE test camera"
	buf = BytesIO()
	Image.new("RGB", (8, 4), (10, 120, 200)).save(buf, format="JPEG", exif=exif)
	return buf.getvalue()


def envelope(field, value):
	value = {"messaging_product": "whatsapp", "metadata": {"display_phone_number": OWN, "phone_number_id": PHONE}, **value}
	return {"object": "whatsapp_business_account", "entry": [{"id": WABA, "changes": [{"field": field, "value": value}]}]}


def thread_payload():
	ctx_in = {"history_context": {"status": "READ"}}
	ctx_out = {"history_context": {"status": "DELIVERED", "from_me": True}}
	messages = [
		{"from": PEER, "from_user_id": "u1", "id": "wamid.hist_in_text", "timestamp": "1780000000", "type": "text",
			"text": {"body": "hello from the past"}, **ctx_in},
		{"from": OWN, "id": "wamid.hist_out_text", "timestamp": "1780000060", "type": "text",
			"text": {"body": "our reply"}, **ctx_out},
		{"from": PEER, "id": "wamid.hist_placeholder", "timestamp": "1780000120", "type": "media_placeholder", **ctx_in},
		{"from": PEER, "id": "wamid.hist_contacts", "timestamp": "1780000180", "type": "contacts",
			"contacts": [{"name": {"formatted_name": "Card Person"}, "phones": [{"phone": "+1 555 000 7777"}]}], **ctx_in},
		{"from": OWN, "id": "wamid.hist_edit", "timestamp": "1780000240", "type": "edit",
			"edit": {"original_message_id": "wamid.hist_out_text", "message": {"type": "text", "text": {"body": "our corrected reply"}}},
			**ctx_out},
		{"from": PEER, "id": "wamid.hist_unsupported", "timestamp": "1780000300", "type": "errors",
			"errors": [{"code": 131051, "title": "Message type unknown", "message": "x", "error_data": {"details": "y"}}], **ctx_in},
	]
	group = [{"from": PEER2, "id": "wamid.hist_group_1", "timestamp": "1780000400", "type": "text", "text": {"body": "group talk"}, **ctx_in}]
	return envelope("history", {"history": [{
		"metadata": {"phase": 1, "chunk_order": 2, "progress": 22},
		"threads": [
			{"id": PEER, "context": {}, "messages": messages},
			{"id": "120363000000000000@g.us", "context": {}, "messages": group},
		],
	}]})


def media_payload(data, sha256=None, message_id="wamid.hist_placeholder"):
	sha256 = sha256 or base64.b64encode(hashlib.sha256(data).digest()).decode()
	return envelope("history", {"messages": [{
		"from": PEER, "from_user_id": "u1", "id": message_id, "timestamp": "1780000120", "type": "image",
		"image": {"id": "9001", "mime_type": "image/jpeg", "sha256": sha256, "url": "https://lookaside.example/9001", "caption": "site photo"},
	}]})


def contacts_payload(name="Peer Contact"):
	def contact(number, full_name, action="add"):
		return {"type": "contact", "action": action, "metadata": {"timestamp": "1780000000", "version": 1},
			"contact": {"full_name": full_name, "first_name": full_name.split()[0], "phone_number": number, "user_id": "u"}}

	return envelope("smb_app_state_sync", {"state_sync": [
		contact(f"+{PEER}", name), contact(PEER2, "Second Peer", action="remove"),
		{"type": "contact", "action": "add", "contact": {"full_name": "No Number", "user_id": "u9"}},
	]})


class TestSDCEHistoryAndAccess(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.db.exists("WhatsApp Account", ACC):
			frappe.get_doc({
				"doctype": "WhatsApp Account", "account_name": ACC, "status": "Active", "url": "https://graph.facebook.com",
				"version": "v26.0", "phone_id": PHONE, "business_id": WABA, "app_id": "998", "webhook_verify_token": "hist-verify",
			}).insert(ignore_permissions=True)
		for email, roles in ((OWNER_USER, ["System Manager", OWNER_ROLE]), (OTHER_USER, ["System Manager"])):
			if not frappe.db.exists("User", email):
				user = frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0})
				user.insert(ignore_permissions=True)
				user.add_roles(*roles)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- fixture visible to later queries

	def setUp(self):
		frappe.set_user("Administrator")
		set_encrypted_password("WhatsApp Account", ACC, "hist-test-token", "token")
		self.strip_exif = frappe.db.get_single_value("System Settings", "strip_exif_metadata_from_uploaded_images")
		frappe.db.set_single_value("System Settings", "strip_exif_metadata_from_uploaded_images", 1)
		frappe.clear_cache(doctype="System Settings")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for name in frappe.get_all("WhatsApp Message", filters={"message_id": ["like", "wamid.hist_%"]}, pluck="name"):
			frappe.delete_doc("WhatsApp Message", name, force=True, ignore_permissions=True)
		for name in frappe.get_all("WhatsApp Profiles", filters={"number": ["in", [PEER, PEER2, OWN]]}, pluck="name"):
			frappe.delete_doc("WhatsApp Profiles", name, force=True, ignore_permissions=True)
		for name in frappe.get_all("WhatsApp Notification Log", filters={"template": "Webhook"}, pluck="name"):
			frappe.delete_doc("WhatsApp Notification Log", name, force=True, ignore_permissions=True)
		for key in frappe.cache.keys("*frappe_whatsapp:wamid:wamid.hist_*"):
			frappe.cache.delete(key)
		frappe.db.set_single_value("System Settings", "strip_exif_metadata_from_uploaded_images", self.strip_exif)
		frappe.clear_cache(doctype="System Settings")
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- cleanup

	# helpers -------------------------------------------------------------
	def _log(self, payload):
		log = frappe.get_doc({"doctype": "WhatsApp Notification Log", "template": "Webhook", "meta_data": json.dumps(payload)})
		log.insert(ignore_permissions=True)
		return log.name

	def _row(self, message_id):
		return frappe.db.get_value(
			"WhatsApp Message", {"message_id": message_id},
			["name", "type", "from", "to", "message", "content_type", "status", "is_history", "creation", "message_timestamp",
				"media_status", "media_id", "media_sha256", "media_attempts", "attach", "profile_name", "reply_to_message_id", "label"],
			as_dict=True,
		)

	def _count(self):
		return frappe.db.count("WhatsApp Message", {"message_id": ["like", "wamid.hist_%"]})

	def _download(self, name, data, lookup=None, lookup_status=200):
		meta = MagicMock(status_code=lookup_status)
		meta.json.return_value = lookup or {"url": "https://lookaside.example/9001", "mime_type": "image/jpeg"}
		content = MagicMock(status_code=200, content=data)
		with patch("frappe_whatsapp.utils.media.requests.get", side_effect=[meta, content]) as get:
			status = media.download(name)
		return status, get

	# history -------------------------------------------------------------
	def test_thread_messages_keep_direction_time_and_status(self):
		run = history.process_log(self._log(thread_payload()))
		self.assertEqual(self._count(), 6)

		incoming = self._row("wamid.hist_in_text")
		self.assertEqual((incoming.type, incoming["from"], incoming.message), ("Incoming", PEER, "hello from the past"))
		self.assertEqual((incoming.is_history, incoming.status), (1, "read"))
		self.assertEqual(incoming.message_timestamp, webhook.message_time({"timestamp": "1780000000"}))
		self.assertEqual(incoming.creation, incoming.message_timestamp)

		outgoing = self._row("wamid.hist_out_text")
		self.assertEqual((outgoing.type, outgoing.to, outgoing.message, outgoing.status), ("Outgoing", PEER, "our reply", "delivered"))
		self.assertFalse(outgoing["from"])

		placeholder = self._row("wamid.hist_placeholder")
		self.assertEqual((placeholder.content_type, placeholder.message, placeholder.media_status),
			("text", webhook.MEDIA_NOT_AVAILABLE_TEXT, "Not Available"))

		card = self._row("wamid.hist_contacts")
		self.assertEqual(card.content_type, "contact")
		self.assertIn("Card Person", card.message)

		edit = self._row("wamid.hist_edit")
		self.assertEqual((edit.type, edit.message, edit.reply_to_message_id, edit.label),
			("Outgoing", "our corrected reply", "wamid.hist_out_text", "edit"))

		self.assertIn("Message type unknown", self._row("wamid.hist_unsupported").message)
		self.assertFalse(frappe.db.exists("WhatsApp Message", {"message_id": "wamid.hist_group_1"}))
		self.assertEqual(run.stats["message|group_skipped"], 1)
		self.assertEqual(run.stats["chunk|phase=1|chunk_order=2|progress=22"], 1)

	def test_history_is_idempotent(self):
		log = self._log(thread_payload())
		history.process_log(log)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- second run must see committed rows, as on a real retry
		for key in frappe.cache.keys("*frappe_whatsapp:wamid:wamid.hist_*"):
			frappe.cache.delete(key)
		run = history.process_log(log)
		self.assertEqual(self._count(), 6)
		self.assertEqual(sum(n for key, n in run.stats.items() if key.startswith("message|created")), 0)
		self.assertEqual(sum(n for key, n in run.stats.items() if key.startswith("message|duplicate")), 6)

	def test_no_message_is_sent_to_meta(self):
		with patch("frappe_whatsapp.frappe_whatsapp.doctype.whatsapp_message.whatsapp_message.WhatsAppMessage.send_outgoing") as send, \
			patch("frappe.integrations.utils.make_post_request") as post:
			history.process_log(self._log(thread_payload()))
			history.process_log(self._log(contacts_payload()))
			send.assert_not_called()
			post.assert_not_called()

	def test_history_error_is_logged(self):
		payload = envelope("history", {"history": [{"errors": [{"code": 2593109, "title": "History sharing declined"}]}]})
		before = frappe.db.count("Error Log", {"method": "WhatsApp history sync error"})
		run = history.process_log(self._log(payload))
		self.assertEqual(run.stats["history_error|2593109"], 1)
		self.assertEqual(frappe.db.count("Error Log", {"method": "WhatsApp history sync error"}), before + 1)
		self.assertEqual(self._count(), 0)

	# media ---------------------------------------------------------------
	def test_media_replaces_placeholder_with_original_bytes(self):
		data = jpeg_with_exif()
		history.process_log(self._log(thread_payload()))
		run = history.process_log(self._log(media_payload(data)))
		self.assertTrue(run.media_pending)
		self.assertEqual(self._count(), 6)  # same message id: no second record

		row = self._row("wamid.hist_placeholder")
		self.assertEqual((row.content_type, row.message, row.media_status, row.media_id), ("image", "site photo", "Pending", "9001"))
		self.assertFalse(row.attach)

		status, _get = self._download(row.name, data)
		self.assertEqual(status, "Downloaded")
		row = self._row("wamid.hist_placeholder")
		files = frappe.get_all("File", filters={"attached_to_doctype": "WhatsApp Message", "attached_to_name": row.name},
			fields=["name", "is_private", "file_url", "file_size"])
		self.assertEqual(len(files), 1)
		self.assertEqual((files[0].is_private, files[0].file_url, files[0].file_size), (1, row.attach, len(data)))
		self.assertTrue(row.attach.startswith("/private/files/"))
		with open(frappe.get_doc("File", files[0].name).get_full_path(), "rb") as handle:
			stored = handle.read()
		self.assertEqual(hashlib.sha256(stored).hexdigest(), hashlib.sha256(data).hexdigest())  # EXIF strip is on: bytes still original

		status, get = self._download(row.name, data)  # already downloaded: no request, no second file
		get.assert_not_called()
		self.assertEqual(frappe.db.count("File", {"attached_to_doctype": "WhatsApp Message", "attached_to_name": row.name}), 1)

	def test_media_before_placeholder_is_not_duplicated(self):
		data = jpeg_with_exif()
		history.process_log(self._log(media_payload(data)))
		history.process_log(self._log(thread_payload()))
		self.assertEqual(self._count(), 6)
		row = self._row("wamid.hist_placeholder")
		self.assertEqual((row.content_type, row.media_status, row.type), ("image", "Pending", "Incoming"))

	def test_sha256_mismatch_stores_nothing(self):
		data = jpeg_with_exif()
		history.process_log(self._log(media_payload(data, sha256=base64.b64encode(b"\x00" * 32).decode())))
		row = self._row("wamid.hist_placeholder")
		status, _get = self._download(row.name, data)
		row = self._row("wamid.hist_placeholder")
		self.assertEqual((status, row.media_status, row.media_attempts), ("Pending", "Pending", 1))
		self.assertFalse(row.attach)
		self.assertFalse(frappe.db.exists("File", {"attached_to_doctype": "WhatsApp Message", "attached_to_name": row.name}))

	def test_media_gone_at_meta_is_not_available(self):
		data = jpeg_with_exif()
		history.process_log(self._log(media_payload(data)))
		row = self._row("wamid.hist_placeholder")
		# code 100 alone is the general "invalid parameter" error: a failed attempt, the media may still exist
		status, _get = self._download(row.name, data, lookup={"error": {"code": 100}}, lookup_status=400)
		row = self._row("wamid.hist_placeholder")
		self.assertEqual((status, row.media_status, row.media_attempts), ("Pending", "Pending", 1))
		gone = {"error": {"code": 100, "error_subcode": 33}}
		status, _get = self._download(row.name, data, lookup=gone, lookup_status=400)
		self.assertEqual((status, self._row("wamid.hist_placeholder").media_status), ("Not Available", "Not Available"))

	def test_account_without_token_counts_as_failed_attempt(self):
		data = jpeg_with_exif()
		history.process_log(self._log(media_payload(data)))
		name = self._row("wamid.hist_placeholder").name
		frappe.db.delete("__Auth", {"doctype": "WhatsApp Account", "name": ACC, "fieldname": "token"})
		with patch("frappe_whatsapp.utils.media.requests.get") as get:
			self.assertEqual(media.download(name), "Pending")
			get.assert_not_called()
		self.assertEqual(self._row("wamid.hist_placeholder").media_attempts, 1)

	def test_one_bad_message_does_not_lose_the_others(self):
		payload = thread_payload()
		messages = payload["entry"][0]["changes"][0]["value"]["history"][0]["threads"][0]["messages"]
		messages[0]["timestamp"] = "99999999999999999999"  # out of range: stored without a message time
		payload["entry"][0]["changes"][0]["value"]["message_echoes"] = [
			{"from": OWN, "id": "wamid.hist_echo_no_to", "timestamp": "1780000500", "type": "text", "text": {"body": "x"}}]
		insert = frappe.model.document.Document.insert

		def failing_insert(doc, *args, **kwargs):
			if doc.doctype == "WhatsApp Message" and doc.message_id == "wamid.hist_out_text":
				raise frappe.ValidationError("boom")
			return insert(doc, *args, **kwargs)

		with patch("frappe.model.document.Document.insert", failing_insert):
			run = history.process_log(self._log(payload))
		self.assertEqual(self._count(), 5)
		self.assertIsNone(self._row("wamid.hist_in_text").message_timestamp)
		self.assertFalse(frappe.db.exists("WhatsApp Message", {"message_id": "wamid.hist_echo_no_to"}))
		self.assertEqual(run.stats["message|failed|Outgoing|text"], 1)
		self.assertEqual(run.stats["message|malformed|Outgoing|text"], 1)

		for key in frappe.cache.keys("*frappe_whatsapp:wamid:wamid.hist_*"):
			frappe.cache.delete(key)
		history.process_log(self._log(payload))  # the same delivery again stores the message that failed
		self.assertEqual(self._count(), 6)

	def test_failed_download_ends_as_failed_after_max_attempts(self):
		data = jpeg_with_exif()
		history.process_log(self._log(media_payload(data)))
		name = self._row("wamid.hist_placeholder").name
		for _attempt in range(media.MAX_ATTEMPTS):
			with patch("frappe_whatsapp.utils.media.requests.get", return_value=MagicMock(status_code=401)):
				status = media.download(name)
		row = self._row("wamid.hist_placeholder")
		self.assertEqual((status, row.media_status, row.media_attempts), ("Failed", "Failed", media.MAX_ATTEMPTS))

	def test_sha256_formats_and_extensions(self):
		digest = hashlib.sha256(b"abc").digest()
		self.assertTrue(media.sha256_matches(digest.hex().upper(), digest))
		self.assertTrue(media.sha256_matches(base64.b64encode(digest).decode(), digest))
		self.assertTrue(media.sha256_matches(None, digest))
		self.assertFalse(media.sha256_matches("00" * 32, digest))
		self.assertEqual(media.extension_for("Offer 12.PDF", "application/octet-stream"), "pdf")
		self.assertEqual(media.extension_for(None, "audio/ogg; codecs=opus"), "ogg")
		self.assertEqual(media.extension_for("../../etc/passwd", "image/jpeg"), "jpg")
		self.assertEqual(media.extension_for(None, None), "bin")
		for name in ("page.xhtml", "picture.svg", "run.html", "a.pdf" + chr(10), "x.php"):
			self.assertEqual(media.extension_for(name, "application/octet-stream"), "bin", name)
		self.assertEqual(media.extension_for("page.xhtml", "text/html"), "bin")

	def test_caption_of_late_media_is_sanitized(self):
		data = jpeg_with_exif()
		history.process_log(self._log(thread_payload()))
		payload = media_payload(data)
		payload["entry"][0]["changes"][0]["value"]["messages"][0]["image"]["caption"] = 'photo <img src=x onerror="alert(1)"><script>alert(2)</script>'
		history.process_log(self._log(payload))
		message = self._row("wamid.hist_placeholder").message
		self.assertIn("photo", message)
		self.assertNotIn("onerror", message)
		self.assertNotIn("<script", message)

	# contacts ------------------------------------------------------------
	def test_contacts_become_profiles_only(self):
		contacts_before = frappe.db.count("Contact")
		run = history.process_log(self._log(contacts_payload()))
		self.assertEqual(frappe.db.get_value("WhatsApp Profiles", {"number": PEER}, "profile_name"), "Peer Contact")
		self.assertFalse(frappe.db.exists("WhatsApp Profiles", {"number": PEER2}))  # action "remove": nothing created
		self.assertEqual((run.stats["contact|created"], run.stats["contact|removed_kept"], run.stats["contact|no_number"]), (1, 1, 1))

		run = history.process_log(self._log(contacts_payload(name="Peer Renamed")))
		self.assertEqual(run.stats["contact|updated"], 1)
		self.assertEqual(frappe.db.get_value("WhatsApp Profiles", {"number": PEER}, "profile_name"), "Peer Renamed")
		self.assertEqual(frappe.db.count("WhatsApp Profiles", {"number": PEER}), 1)
		self.assertEqual(frappe.db.count("Contact"), contacts_before)

		history.process_log(self._log(thread_payload()))
		self.assertEqual(self._row("wamid.hist_in_text").profile_name, "Peer Renamed")

	# backfill ------------------------------------------------------------
	def test_backfill_dry_run_then_real_run_then_repeat(self):
		data = jpeg_with_exif()
		logs = [self._log(thread_payload()), self._log(media_payload(data)), self._log(contacts_payload())]
		raw_before = {name: frappe.db.get_value("WhatsApp Notification Log", name, ["meta_data", "modified"]) for name in logs}

		dry = history.backfill(dry_run=1, since="2000-01-01 00:00:00")
		self.assertTrue(dry["dry_run"])
		self.assertEqual(self._count(), 0)
		self.assertFalse(frappe.db.exists("WhatsApp Profiles", {"number": PEER}))
		created = sum(n for key, n in dry["counts"].items() if key.startswith("message|created"))
		self.assertEqual((created, dry["counts"]["message|media_added|Incoming|image"], dry["counts"]["contact|created"]), (6, 1, 1))
		self.assertEqual(dry["counts"]["log_rows"], 3)

		with patch("frappe_whatsapp.utils.history.media.enqueue_pending") as enqueue:
			real = history.backfill(dry_run=0, since="2000-01-01 00:00:00")
			enqueue.assert_called_once()
		self.assertEqual(self._count(), 6)
		self.assertEqual(real["counts"], dry["counts"])
		self.assertEqual(self._row("wamid.hist_placeholder").media_status, "Pending")
		self.assertEqual(self._row("wamid.hist_in_text").profile_name, "Peer Contact")

		for key in frappe.cache.keys("*frappe_whatsapp:wamid:wamid.hist_*"):
			frappe.cache.delete(key)
		again = history.backfill(dry_run=0, since="2000-01-01 00:00:00")
		self.assertEqual(self._count(), 6)
		self.assertEqual(sum(n for key, n in again["counts"].items() if key.startswith(("message|created", "message|media_added"))), 0)
		raw_after = {name: frappe.db.get_value("WhatsApp Notification Log", name, ["meta_data", "modified"]) for name in logs}
		self.assertEqual(raw_before, raw_after)  # the raw rows are only read

	def test_backfill_needs_system_manager_and_owner_role(self):
		frappe.set_user(OTHER_USER)
		with self.assertRaises(frappe.PermissionError):
			history.backfill(dry_run=1)
		frappe.set_user(OWNER_USER)
		self.assertTrue(history.backfill(dry_run=1, since="2000-01-01 00:00:00")["dry_run"])
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			history.backfill(dry_run=1)

	# access lock ---------------------------------------------------------
	def test_only_the_owner_role_reads_whatsapp_doctypes(self):
		for doctype in LOCKED_DOCTYPES:
			self.assertTrue(frappe.has_permission(doctype, "read", user=OWNER_USER), doctype)
			self.assertFalse(frappe.has_permission(doctype, "read", user=OTHER_USER), doctype)
			self.assertFalse(frappe.has_permission(doctype, "write", user=OTHER_USER), doctype)
			roles = {perm.role for perm in frappe.get_meta(doctype).permissions}
			self.assertEqual(roles, {OWNER_ROLE}, doctype)

	def test_other_system_manager_cannot_read_message_or_its_private_file(self):
		data = jpeg_with_exif()
		history.process_log(self._log(media_payload(data)))
		row = self._row("wamid.hist_placeholder")
		self._download(row.name, data)
		message = frappe.get_doc("WhatsApp Message", row.name)
		file = frappe.get_doc("File", {"attached_to_doctype": "WhatsApp Message", "attached_to_name": row.name})

		self.assertTrue(message.has_permission("read", user=OWNER_USER))
		self.assertTrue(frappe.has_permission("File", "read", doc=file, user=OWNER_USER))
		self.assertFalse(message.has_permission("read", user=OTHER_USER))
		self.assertFalse(frappe.has_permission("File", "read", doc=file, user=OTHER_USER))

		frappe.set_user(OTHER_USER)
		with self.assertRaises(frappe.PermissionError):
			frappe.get_list("WhatsApp Message", limit=1)
		self.assertFalse(file.is_downloadable())
		frappe.set_user(OWNER_USER)
		self.assertTrue(file.is_downloadable())
		self.assertEqual(len(frappe.get_list("WhatsApp Message", filters={"name": row.name})), 1)

	def test_whitelisted_helpers_need_the_owner_role(self):
		from frappe_whatsapp.frappe_whatsapp.doctype.whatsapp_flow import whatsapp_flow
		from frappe_whatsapp.frappe_whatsapp.doctype.whatsapp_notification import whatsapp_notification
		from frappe_whatsapp.frappe_whatsapp.doctype.whatsapp_templates import whatsapp_templates
		from frappe_whatsapp.utils import embedded_signup

		frappe.set_user(OTHER_USER)
		calls = (
			lambda: bulk_messaging.get_progress("x"), lambda: bulk_messaging.retry_failed("x"),
			lambda: bulk_messaging.import_recipients("x", "User", "mobile_no"), bulk_messaging.schedule_bulk_messages,
			whatsapp_templates.fetch, whatsapp_notification.call_trigger_notifications,
			lambda: embedded_signup.start_signup(ACC),
			lambda: whatsapp_flow.get_whatsapp_flows(ACC), lambda: whatsapp_flow.import_flow_from_whatsapp(ACC, "1"),
			lambda: whatsapp_flow.sync_all_flows(ACC),
		)
		for call in calls:
			with self.assertRaises(frappe.PermissionError):
				call()
