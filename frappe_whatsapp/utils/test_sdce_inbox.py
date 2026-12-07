# SDCE tests: read-only WhatsApp inbox (DEC-20261207-003). All values are invented.
import json
import os
import re
from unittest.mock import patch

import frappe

from frappe_whatsapp.testing import IntegrationTestCase
from frappe_whatsapp.utils import OWNER_ROLE, history, inbox
from frappe_whatsapp.utils.test_sdce_history_and_access import ACC, OTHER_USER, OWN, OWNER_USER, PHONE, WABA, envelope

PEER_A = "15550101111"
PEER_B = "15550102222"
PAGE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frappe_whatsapp", "page", "whatsapp_inbox")


def text(number, message_id, timestamp, body, from_me=False):
	context = {"status": "DELIVERED", "from_me": True} if from_me else {"status": "READ"}
	return {"from": OWN if from_me else number, "id": message_id, "timestamp": str(timestamp), "type": "text",
		"text": {"body": body}, "history_context": context}


def history_payload():
	return envelope("history", {"history": [{"metadata": {"phase": 0, "chunk_order": 1, "progress": 50}, "threads": [
		{"id": PEER_A, "messages": [
			text(PEER_A, "wamid.inbox_a1", 1780000000, "old quote 100% <b>final</b>"),
			text(PEER_A, "wamid.inbox_a2", 1780000060, "our price list", from_me=True),
		]},
		{"id": PEER_B, "messages": [
			text(PEER_B, "wamid.inbox_b0", 1780004000, "folder C:\\temp, it's ready"),
			text(PEER_B, "wamid.inbox_b1", 1780005000, "second chat_x"),
		]},
	]}]})


def contacts_payload():
	return envelope("smb_app_state_sync", {"state_sync": [{"type": "contact", "action": "add",
		"contact": {"full_name": "Ahmed Supplier", "first_name": "Ahmed", "phone_number": f"+{PEER_A}"}}]})


def live_payload():
	return envelope("messages", {
		"contacts": [{"profile": {"name": "A"}, "wa_id": PEER_A}],
		"messages": [{"from": PEER_A, "id": "wamid.inbox_a3", "timestamp": "1780009000", "type": "text",
			"text": {"body": "live hello"}}],
	})


class TestSDCEInbox(IntegrationTestCase):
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
		self.logs = []
		for payload, fields in (
			(contacts_payload(), history.HISTORY_FIELDS), (history_payload(), history.HISTORY_FIELDS),
			(live_payload(), history.LIVE_FIELDS),
		):
			log = frappe.get_doc({"doctype": "WhatsApp Notification Log", "template": "Webhook", "meta_data": json.dumps(payload)})
			log.insert(ignore_permissions=True)
			self.logs.append(log.name)
			history.process_log(log.name, fields=fields)
		frappe.set_user(OWNER_USER)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for name in frappe.get_all("WhatsApp Message", filters={"message_id": ["like", "wamid.inbox_%"]}, pluck="name"):
			frappe.delete_doc("WhatsApp Message", name, force=True, ignore_permissions=True)
		for name in frappe.get_all("WhatsApp Profiles", filters={"number": ["in", [PEER_A, PEER_B]]}, pluck="name"):
			frappe.delete_doc("WhatsApp Profiles", name, force=True, ignore_permissions=True)
		for name in self.logs:
			frappe.delete_doc("WhatsApp Notification Log", name, force=True, ignore_permissions=True)
		for key in frappe.cache.keys("*frappe_whatsapp:wamid:wamid.inbox_*"):
			frappe.cache.delete(key)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- cleanup

	def _chats(self, **kwargs):
		return [chat for chat in inbox.conversations(**kwargs) if chat.number in (PEER_A, PEER_B)]

	def test_users_without_the_role_get_nothing(self):
		for user in (OTHER_USER, "Guest"):
			frappe.set_user(user)
			with self.assertRaises(frappe.PermissionError):
				inbox.conversations()
			with self.assertRaises(frappe.PermissionError):
				inbox.messages(PEER_A)

	def test_chats_are_grouped_by_number_newest_first(self):
		first, second = self._chats(limit=200)
		self.assertEqual((first.number, first.name, first.messages), (PEER_A, "Ahmed Supplier", 3))
		self.assertEqual((first.last_message, first.last_type), ("live hello", "Incoming"))
		self.assertEqual(str(first.last_at), str(frappe.db.get_value("WhatsApp Message", {"message_id": "wamid.inbox_a3"}, "message_timestamp")))
		self.assertEqual((second.number, second.messages, second.last_message), (PEER_B, 2, "second chat_x"))

	def test_history_and_live_messages_are_one_thread(self):
		rows = inbox.messages(f"+{PEER_A}")
		self.assertEqual([row.message for row in rows], ["live hello", "our price list", "old quote 100% <b>final</b>"])
		self.assertEqual([row.type for row in rows], ["Incoming", "Outgoing", "Incoming"])
		self.assertEqual([row.is_history for row in rows], [0, 1, 1])
		self.assertEqual([row.message for row in inbox.messages(PEER_A, start=1, limit=1)], ["our price list"])
		self.assertEqual([row.message for row in inbox.messages(PEER_A, search="PRICE")], ["our price list"])
		self.assertEqual(len(inbox.messages("+1 (555) 010-2222")), 2)
		self.assertEqual(inbox.messages(""), [])
		self.assertEqual(inbox.messages("15550109999"), [])

	def test_search_by_name_number_and_text(self):
		numbers = lambda search: [chat.number for chat in self._chats(search=search, limit=200)]  # noqa: E731
		self.assertEqual(numbers("ahmed"), [PEER_A])
		self.assertEqual(numbers("+1 555-010 2222"), [PEER_B])
		self.assertEqual(numbers("0102222"), [PEER_B])
		self.assertEqual(numbers("second chat"), [PEER_B])
		self.assertEqual(numbers("price list"), [PEER_A])
		# The wildcards of LIKE are plain characters in a search.
		self.assertEqual(numbers("100%"), [PEER_A])
		self.assertEqual(numbers("chat_x"), [PEER_B])
		self.assertEqual(numbers("second_chat"), [])
		self.assertEqual(numbers("C:\\temp"), [PEER_B])
		self.assertEqual(numbers("it's ready"), [PEER_B])
		self.assertEqual(numbers("' or '1'='1"), [])
		self.assertEqual([row.message for row in inbox.messages(PEER_B, search="C:\\")], ["folder C:\\temp, it's ready"])
		self.assertEqual(numbers("no such text anywhere 7f3a"), [])
		# A text search still shows the whole chat summary, not only the matching message.
		self.assertEqual(self._chats(search="old quote")[0].messages, 3)

	def test_a_number_typed_with_spaces_is_the_same_chat(self):
		name = frappe.db.get_value("WhatsApp Message", {"message_id": "wamid.inbox_a2"}, "name")
		frappe.db.set_value("WhatsApp Message", name, "to", "+1 (555) 010-1111", update_modified=False)
		self.assertEqual(self._chats(limit=200)[0].messages, 3)
		self.assertEqual(len(inbox.messages(PEER_A)), 3)
		self.assertEqual(self._chats(search="555 010 1111")[0].number, PEER_A)

	def test_plain_text_is_not_stripped(self):
		name = frappe.db.get_value("WhatsApp Message", {"message_id": "wamid.inbox_a3"}, "name")
		frappe.db.set_value("WhatsApp Message", name, "message", "price <100 and >50 ok", update_modified=False)
		self.assertEqual(self._chats(limit=200)[0].last_message, "price <100 and >50 ok")
		self.assertEqual(inbox.messages(PEER_A)[0].message, "price <100 and >50 ok")

	def test_only_site_file_urls_are_returned(self):
		name = frappe.db.get_value("WhatsApp Message", {"message_id": "wamid.inbox_a3"}, "name")
		for url, expected in (
			("/private/files/wa-abc-123.jpg", "/private/files/wa-abc-123.jpg"), ("/files/a.pdf", "/files/a.pdf"),
			("https://example.com/a.jpg", None), ("//example.com/a.jpg", None), ("javascript:alert(1)", None),
			("/private/files/../../site_config.json", None), ("/api/method/logout", None), ("/files/..", None),
			("/private/files/.", None),
		):
			frappe.db.set_value("WhatsApp Message", name, "attach", url, update_modified=False)
			self.assertEqual(inbox.messages(PEER_A)[0].attach, expected, url)

	def test_reading_writes_nothing_and_sends_nothing(self):
		before = frappe.db.sql("select count(*), max(modified) from `tabWhatsApp Message`")
		with patch("requests.post") as post, patch("requests.get") as get, patch("frappe.db.set_value") as set_value:
			inbox.conversations(search="ahmed")
			inbox.messages(PEER_A)
		self.assertFalse(post.called or get.called or set_value.called)
		self.assertEqual(frappe.db.sql("select count(*), max(modified) from `tabWhatsApp Message`"), before)

	def test_methods_are_get_only(self):
		for method in (inbox.conversations, inbox.messages):
			self.assertIn(method, frappe.whitelisted)
			# Frappe 16 adds QUERY to a GET method: also a read, never a write.
			allowed = set(frappe.allowed_http_methods_for_whitelisted_func[method])
			self.assertIn("GET", allowed)
			self.assertLessEqual(allowed, {"GET", "QUERY"})

	def test_page_is_for_the_owner_role_and_only_mounts_the_chat_components(self):
		with open(os.path.join(PAGE_DIR, "whatsapp_inbox.json"), encoding="utf-8") as handle:
			page = json.load(handle)
		self.assertEqual([row["role"] for row in page["roles"]], [OWNER_ROLE])
		with open(os.path.join(PAGE_DIR, "whatsapp_inbox.js"), encoding="utf-8") as handle:
			script = handle.read()
		self.assertIn("frappe.WhatsAppChat.mount_page", script)
		self.assertEqual(re.findall(r"frappe_whatsapp\.[\w.]+", script), [])
		for forbidden in ("frappe.call", "frappe.client", "frappe.db.", "xcall", "insert", "set_value", "innerHTML", ".html("):
			self.assertNotIn(forbidden, script, forbidden)
