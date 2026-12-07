# SDCE tests: WhatsApp chat widget backend (DEC-20261207-004). All values are invented. Meta is always mocked.
import hashlib
import json
import os
import re
from io import BytesIO
from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import add_to_date, now_datetime
from frappe.utils.password import set_encrypted_password
from werkzeug.datastructures import FileStorage

from frappe_whatsapp import hooks
from frappe_whatsapp.testing import IntegrationTestCase
from frappe_whatsapp.utils import OWNER_ROLE, chat, history
from frappe_whatsapp.utils.test_sdce_history_and_access import ACC, OTHER_USER, OWNER_USER, PHONE, WABA
from frappe_whatsapp.utils.test_sdce_inbox import PEER_A, PEER_B, contacts_payload, history_payload, live_payload

PLAIN_USER = "wa-plain-user@example.com"
STRANGER = "15550107777"
WIDGET_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "public", "whatsapp_chat")
READ_METHODS = (chat.settings, chat.rooms, chat.messages, chat.contacts)
WRITE_METHODS = (chat.save_settings, chat.mark_read, chat.send)
RECEIPT = "frappe_whatsapp.frappe_whatsapp.doctype.whatsapp_message.whatsapp_message.WhatsAppMessage.send_read_receipt"


def graph_response(body, status=200):
	response = MagicMock()
	response.status_code = status
	response.json.return_value = body
	return response


def upload(name="site photo.jpg", data=b"\xff\xd8\xff\xe0 invented jpeg bytes"):
	extension = name.rsplit(".", 1)[-1].lower()
	mime_type = chat.EXTENSION_TYPES[extension]
	return frappe._dict(
		data=data, file_name=name, mime_type=mime_type, content_type=chat.MEDIA_TYPES[mime_type][0], extension=extension
	)


class TestSDCEChat(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.db.exists("WhatsApp Account", ACC):
			frappe.get_doc({
				"doctype": "WhatsApp Account", "account_name": ACC, "status": "Active", "url": "https://graph.facebook.com",
				"version": "v26.0", "phone_id": PHONE, "business_id": WABA, "app_id": "998", "webhook_verify_token": "hist-verify",
			}).insert(ignore_permissions=True)
		set_encrypted_password("WhatsApp Account", ACC, "invented-test-token", "token")
		for email, roles in ((OWNER_USER, ["System Manager", OWNER_ROLE]), (OTHER_USER, ["System Manager"]), (PLAIN_USER, [])):
			if not frappe.db.exists("User", email):
				user = frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0})
				user.insert(ignore_permissions=True)
				if roles:
					user.add_roles(*roles)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- fixture visible to later queries

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.set_value("WhatsApp Account", ACC, "allow_auto_read_receipt", 0)
		self.logs = []
		for payload, fields in (
			(contacts_payload(), history.HISTORY_FIELDS), (history_payload(), history.HISTORY_FIELDS),
			(live_payload(), history.LIVE_FIELDS),
		):
			log = frappe.get_doc({"doctype": "WhatsApp Notification Log", "template": "Webhook", "meta_data": json.dumps(payload)})
			log.insert(ignore_permissions=True)
			self.logs.append(log.name)
			history.process_log(log.name, fields=fields)
		self._age("wamid.inbox_a3", 1)
		frappe.cache.delete_value(f"frappe_whatsapp:chat_send:{OWNER_USER}")
		frappe.set_user(OWNER_USER)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		names = set(frappe.get_all("WhatsApp Message", filters={"message_id": ["like", "wamid.inbox_%"]}, pluck="name"))
		names.update(frappe.get_all("WhatsApp Message", filters={"label": "Chat", "to": ["in", [PEER_A, PEER_B, STRANGER]]}, pluck="name"))
		for name in names:
			for file in frappe.get_all("File", filters={"attached_to_doctype": "WhatsApp Message", "attached_to_name": name}, pluck="name"):
				frappe.delete_doc("File", file, force=True, ignore_permissions=True)
			frappe.delete_doc("WhatsApp Message", name, force=True, ignore_permissions=True)
		for name in frappe.get_all("WhatsApp Profiles", filters={"number": ["in", [PEER_A, PEER_B, STRANGER]]}, pluck="name"):
			frappe.delete_doc("WhatsApp Profiles", name, force=True, ignore_permissions=True)
		for name in self.logs:
			frappe.delete_doc("WhatsApp Notification Log", name, force=True, ignore_permissions=True)
		for key in frappe.cache.keys("*frappe_whatsapp:wamid:wamid.inbox_*"):
			frappe.cache.delete(key)
		frappe.cache.delete_value(f"frappe_whatsapp:chat_send:{OWNER_USER}")
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- cleanup

	def _age(self, message_id, hours):
		"""Make the stored message that many hours old."""
		name = frappe.db.get_value("WhatsApp Message", {"message_id": message_id}, "name")
		frappe.db.set_value(
			"WhatsApp Message", name, "message_timestamp", add_to_date(now_datetime(), hours=-hours), update_modified=False
		)

	def _room(self, number):
		return next(room for room in chat.rooms(limit=200)["rooms"] if room.number == number)

	def _sent(self, number=PEER_A):
		return frappe.get_all(
			"WhatsApp Message", filters={"label": "Chat", "to": number},
			fields=["name", "owner", "creation", "status", "message", "message_id", "message_type", "content_type", "template",
				"type", "attach", "whatsapp_account", "media_sha256"],
		)

	# ---------------------------------------------------------------- access
	def test_every_method_refuses_a_user_without_the_role(self):
		calls = (
			(chat.settings, {}), (chat.rooms, {}), (chat.messages, {"number": PEER_A}), (chat.contacts, {"search": "ahmed"}),
			(chat.save_settings, {}), (chat.mark_read, {"number": PEER_A}),
			(chat.send, {"number": PEER_A, "message": "hello", "confirmed": 1}),
		)
		self.assertEqual({call[0] for call in calls}, set(READ_METHODS + WRITE_METHODS))
		before = frappe.db.count("WhatsApp Message")
		for user in (OTHER_USER, PLAIN_USER, "Guest"):
			frappe.set_user(user)
			with patch("requests.post") as post:
				for method, kwargs in calls:
					with self.assertRaises(frappe.PermissionError, msg=f"{user} {method.__name__}"):
						method(**kwargs)
				self.assertFalse(post.called)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("WhatsApp Message"), before)
		self.assertIsNone(frappe.db.get_value("WhatsApp Profiles", {"number": PEER_A}, "last_read_at"))

	def test_no_guest_method_and_writes_are_post_only(self):
		for method in READ_METHODS + WRITE_METHODS:
			self.assertIn(method, frappe.whitelisted)
			self.assertNotIn(method, frappe.guest_methods)
		for method in READ_METHODS:
			allowed = set(frappe.allowed_http_methods_for_whitelisted_func[method])
			self.assertIn("GET", allowed)
			self.assertLessEqual(allowed, {"GET", "QUERY"})
		for method in WRITE_METHODS:
			self.assertEqual(list(frappe.allowed_http_methods_for_whitelisted_func[method]), ["POST"])
		whitelisted = [name for name in dir(chat) if callable(getattr(chat, name)) and getattr(chat, name) in frappe.whitelisted]
		self.assertEqual(sorted(whitelisted), sorted(method.__name__ for method in READ_METHODS + WRITE_METHODS))

	def test_reading_writes_nothing_and_sends_nothing(self):
		before = frappe.db.sql("select count(*), max(modified) from `tabWhatsApp Message`")
		profiles = frappe.db.sql("select count(*), max(modified), max(last_read_at) from `tabWhatsApp Profiles`")
		with patch("requests.post") as post, patch("requests.get") as get, patch(RECEIPT) as receipt:
			chat.settings()
			chat.rooms(search="ahmed")
			chat.messages(PEER_A)
			chat.contacts("ahmed")
		self.assertFalse(post.called or get.called or receipt.called)
		self.assertEqual(frappe.db.sql("select count(*), max(modified) from `tabWhatsApp Message`"), before)
		self.assertEqual(frappe.db.sql("select count(*), max(modified), max(last_read_at) from `tabWhatsApp Profiles`"), profiles)

	# ---------------------------------------------------------------- list, read state, contacts
	def test_rooms_carry_read_state_and_window(self):
		result = chat.rooms(limit=200)
		room = self._room(PEER_A)
		self.assertEqual((room.name, room.is_read, room.window["open"]), ("Ahmed Supplier", 0, True))
		self.assertEqual((self._room(PEER_B).is_read, self._room(PEER_B).window["open"]), (0, False))
		self.assertGreaterEqual(result["unread"], 2)

		with patch("requests.post") as post, patch(RECEIPT) as receipt:
			self.assertEqual(chat.mark_read(f"+{PEER_A}"), {"receipts": 0})
		self.assertFalse(post.called or receipt.called)
		self.assertEqual(self._room(PEER_A).is_read, 1)
		self.assertEqual(chat.rooms(limit=200)["unread"], result["unread"] - 1)
		self.assertEqual(chat.mark_read(STRANGER), {"receipts": 0})
		self.assertFalse(frappe.db.exists("WhatsApp Profiles", {"number": STRANGER}))

	def test_a_chat_without_a_profile_can_be_marked_as_read(self):
		for name in frappe.get_all("WhatsApp Profiles", filters={"number": ["in", [PEER_B, f"+{PEER_B}"]]}, pluck="name"):
			frappe.delete_doc("WhatsApp Profiles", name, force=True, ignore_permissions=True)
		self.assertEqual(self._room(PEER_B).is_read, 0)
		chat.mark_read(PEER_B)
		self.assertEqual(self._room(PEER_B).is_read, 1)
		self.assertEqual(frappe.db.count("WhatsApp Profiles", {"number": PEER_B}), 1)

	def test_a_new_incoming_message_makes_the_chat_unread_again(self):
		chat.mark_read(PEER_A)
		name = frappe.db.get_value("WhatsApp Message", {"message_id": "wamid.inbox_a3"}, "name")
		frappe.db.set_value(
			"WhatsApp Message", name, "message_timestamp", add_to_date(now_datetime(), minutes=5), update_modified=False
		)
		self.assertEqual(self._room(PEER_A).is_read, 0)

	def test_read_receipts_follow_the_account_setting(self):
		with patch(RECEIPT, return_value=True) as receipt:
			self.assertEqual(chat.mark_read(PEER_A), {"receipts": 0})
			self.assertFalse(receipt.called)
			frappe.db.set_value("WhatsApp Account", ACC, "allow_auto_read_receipt", 1)
			# Only the live message gets a receipt: the two history messages of the chat never do.
			self.assertEqual(chat.mark_read(PEER_A), {"receipts": 1})
			self.assertEqual(receipt.call_count, 1)

	def test_contacts_search_creates_nothing(self):
		counts = lambda: (frappe.db.count("Contact"), frappe.db.count("WhatsApp Profiles"))  # noqa: E731
		before = counts()
		self.assertEqual(chat.contacts("ahmed"), [{"number": PEER_A, "name": "Ahmed Supplier"}])
		self.assertEqual(chat.contacts("a"), [])
		self.assertEqual(chat.contacts("' or '1'='1"), [])
		self.assertEqual(counts(), before)

	def test_messages_return_the_window_of_the_chat(self):
		result = chat.messages(PEER_A)
		self.assertEqual([row.message for row in result["messages"]], ["live hello", "our price list", "old quote 100% <b>final</b>"])
		self.assertEqual((result["exists"], result["window"]["open"]), (True, True))
		self.assertEqual((chat.messages(PEER_B)["window"]["open"], chat.messages(STRANGER)["exists"]), (False, False))

	def test_user_settings_are_stored_per_user(self):
		self.assertEqual(chat.settings()["user_settings"], {"enable_message_tone": 1, "enable_notifications": 1})
		self.assertEqual(chat.save_settings(enable_message_tone=0, enable_notifications=1)["enable_message_tone"], 0)
		self.assertEqual(chat.settings()["user_settings"], {"enable_message_tone": 0, "enable_notifications": 1})
		chat.save_settings(enable_message_tone=1, enable_notifications=1)

	# ---------------------------------------------------------------- sending
	def test_send_text_inside_the_window(self):
		counts = lambda: (frappe.db.count("Contact"), frappe.db.count("WhatsApp Profiles"), frappe.db.count("Communication"))  # noqa: E731
		before = counts()
		with patch("requests.post", return_value=graph_response({"messages": [{"id": "wamid.inbox_sent_1"}]})) as post:
			result = chat.send(f"+{PEER_A}", "  thank you  ", confirmed=1)
		self.assertEqual((result["ok"], result["status"], result["error"]), (True, "sent", None))
		self.assertEqual(post.call_count, 1)
		url, kwargs = post.call_args.args[0], post.call_args.kwargs
		self.assertEqual(url, f"https://graph.facebook.com/v26.0/{PHONE}/messages")
		self.assertEqual(kwargs["headers"], {"Authorization": "Bearer invented-test-token"})
		self.assertEqual(kwargs["json"], {
			"messaging_product": "whatsapp", "recipient_type": "individual", "to": PEER_A, "type": "text",
			"text": {"preview_url": False, "body": "thank you"},
		})
		(row,) = self._sent()
		self.assertEqual(
			(row.owner, row.status, row.message, row.message_id, row.message_type, row.content_type, row.template, row.type),
			(OWNER_USER, "sent", "thank you", "wamid.inbox_sent_1", "Manual", "text", None, "Outgoing"),
		)
		self.assertEqual(row.whatsapp_account, ACC)
		self.assertLess(abs((now_datetime() - row.creation).total_seconds()), 120)
		self.assertEqual(counts(), before)
		self.assertEqual(chat.messages(PEER_A)["messages"][0].owner, OWNER_USER)

	def test_send_is_blocked_outside_the_24_hour_window(self):
		for hours, allowed in ((23.9, True), (24.1, False), (240, False)):
			self._age("wamid.inbox_a3", hours)
			with patch("requests.post", return_value=graph_response({"messages": [{"id": f"wamid.inbox_sent_w{int(hours)}"}]})) as post:
				if allowed:
					self.assertTrue(chat.send(PEER_A, "inside", confirmed=1)["ok"])
				else:
					with self.assertRaises(frappe.ValidationError) as raised:
						chat.send(PEER_A, "outside", confirmed=1)
					self.assertIn("24", str(raised.exception))
				self.assertEqual(post.called, allowed)
		self.assertEqual([row.message for row in self._sent()], ["inside"])
		# The other chat has only old messages.
		with patch("requests.post") as post, self.assertRaises(frappe.ValidationError):
			chat.send(PEER_B, "hello", confirmed=1)
		self.assertFalse(post.called)

	def test_an_outgoing_message_does_not_open_the_window(self):
		self._age("wamid.inbox_a3", 30)
		self._age("wamid.inbox_a2", 1)  # our own message, one hour old
		with patch("requests.post") as post, self.assertRaises(frappe.ValidationError):
			chat.send(PEER_A, "hello", confirmed=1)
		self.assertFalse(post.called)

	def test_send_needs_a_confirmation_an_existing_chat_and_content(self):
		cases = (
			{"number": PEER_A, "message": "hello"},
			{"number": PEER_A, "message": "hello", "confirmed": 0},
			{"number": STRANGER, "message": "hello", "confirmed": 1},
			{"number": "", "message": "hello", "confirmed": 1},
			{"number": PEER_A, "message": "   ", "confirmed": 1},
			{"number": PEER_A, "message": "x" * (chat.TEXT_MAX + 1), "confirmed": 1},
		)
		with patch("requests.post") as post:
			for kwargs in cases:
				with self.assertRaises(frappe.ValidationError, msg=str(kwargs)[:60]):
					chat.send(**kwargs)
		self.assertFalse(post.called)
		self.assertEqual(self._sent(), [])
		self.assertEqual(self._sent(STRANGER), [])
		self.assertFalse(frappe.db.exists("WhatsApp Profiles", {"number": STRANGER}))

	def test_a_refused_message_is_stored_as_failed(self):
		refusal = graph_response({"error": {"message": "(#131047) Re-engagement message", "code": 131047}}, status=400)
		with patch("requests.post", return_value=refusal):
			result = chat.send(PEER_A, "hello", confirmed=1)
		self.assertEqual((result["ok"], result["status"]), (False, "Failed"))
		self.assertIn("131047", result["error"])
		(row,) = self._sent()
		self.assertEqual((row.status, row.message_id, row.owner), ("Failed", None, OWNER_USER))

	def test_send_file_uploads_to_meta_and_keeps_the_original_bytes(self):
		file = upload()
		responses = [graph_response({"id": "media-77"}), graph_response({"messages": [{"id": "wamid.inbox_sent_file"}]})]
		with patch.object(chat, "_uploaded_file", return_value=file), patch("requests.post", side_effect=responses) as post:
			result = chat.send(PEER_A, "the site today", confirmed=1)
		self.assertTrue(result["ok"])
		media_call, message_call = post.call_args_list
		self.assertEqual(media_call.args[0], f"https://graph.facebook.com/v26.0/{PHONE}/media")
		self.assertEqual(media_call.kwargs["files"], {"file": ("site photo.jpg", file.data, "image/jpeg")})
		self.assertEqual(message_call.kwargs["json"]["image"], {"id": "media-77", "caption": "the site today"})
		(row,) = self._sent()
		self.assertEqual((row.content_type, row.message, row.media_sha256), ("image", "the site today", hashlib.sha256(file.data).hexdigest()))
		self.assertTrue(row.attach.startswith("/private/files/"))
		stored = frappe.get_doc("File", {"file_url": row.attach})
		self.assertEqual((stored.is_private, stored.attached_to_name), (1, row.name))
		with open(stored.get_full_path(), "rb") as handle:
			self.assertEqual(handle.read(), file.data)

	def test_only_whatsapp_file_types_and_sizes_are_accepted(self):
		def request_with(name, data):
			request = MagicMock()
			request.files = {"file": FileStorage(stream=BytesIO(data), filename=name)}
			return request

		with patch.object(frappe.local, "request", request_with("r" * 200 + ".PDF", b"abc"), create=True):
			found = chat._uploaded_file()
		self.assertEqual((found.extension, len(found.file_name), found.file_name[-4:]), ("pdf", 140, ".PDF"))
		for name in ("run.exe", "page.html", "drawing.svg", "script.js", "noextension", "photo.jpg.php"):
			with patch.object(frappe.local, "request", request_with(name, b"abc"), create=True):
				with self.assertRaises(frappe.ValidationError, msg=name):
					chat._uploaded_file()
		with patch.object(frappe.local, "request", request_with("C:\\Users\\x\\..\\photo.JPG", b"abc"), create=True):
			file = chat._uploaded_file()
		self.assertEqual((file.file_name, file.mime_type, file.content_type), ("photo.JPG", "image/jpeg", "image"))
		with patch.object(frappe.local, "request", request_with("empty.pdf", b""), create=True):
			with self.assertRaises(frappe.ValidationError):
				chat._uploaded_file()
		with patch.dict(chat.MEDIA_TYPES, {"image/png": ("image", 4)}):
			with patch.object(frappe.local, "request", request_with("big.png", b"12345"), create=True):
				with self.assertRaises(frappe.ValidationError):
					chat._uploaded_file()

	def test_sending_is_rate_limited_per_user(self):
		answers = [graph_response({"messages": [{"id": f"wamid.inbox_sent_r{index}"}]}) for index in range(5)]
		with patch.object(chat, "SEND_LIMIT", 2), patch("requests.post", side_effect=answers) as post:
			chat.send(PEER_A, "one", confirmed=1)
			chat.send(PEER_A, "two", confirmed=1)
			with self.assertRaises(frappe.TooManyRequestsError):
				chat.send(PEER_A, "three", confirmed=1)
		self.assertEqual(post.call_count, 2)
		self.assertEqual(sorted(row.message for row in self._sent()), ["one", "two"])

	# ---------------------------------------------------------------- realtime
	def test_realtime_goes_to_owner_users_only(self):
		self.assertEqual(chat.owner_users(), [OWNER_USER])
		frappe.set_user("Administrator")
		payload = live_payload()
		payload["entry"][0]["changes"][0]["value"]["messages"][0].update({"id": "wamid.inbox_a4", "text": {"body": "secret text"}})
		log = frappe.get_doc({"doctype": "WhatsApp Notification Log", "template": "Webhook", "meta_data": json.dumps(payload)})
		log.insert(ignore_permissions=True)
		self.logs.append(log.name)
		with patch("frappe.publish_realtime") as publish:
			history.process_log(log.name, fields=history.LIVE_FIELDS)
			name = frappe.db.get_value("WhatsApp Message", {"message_id": "wamid.inbox_a4"}, "name")
			doc = frappe.get_doc("WhatsApp Message", name)
			doc.status = "read"
			doc.save(ignore_permissions=True)
		chat_calls = [call for call in publish.call_args_list if call.args[0] in (chat.EVENT_MESSAGE, chat.EVENT_STATUS)]
		self.assertEqual([call.args[0] for call in chat_calls], [chat.EVENT_MESSAGE, chat.EVENT_STATUS])
		for call in chat_calls:
			self.assertEqual(call.kwargs.get("user"), OWNER_USER)
			self.assertNotIn("secret text", json.dumps(call.args[1]))
		self.assertEqual(chat_calls[0].args[1], {"number": PEER_A, "name": name, "type": "Incoming"})
		self.assertEqual(chat_calls[1].args[1], {"number": PEER_A, "name": name, "type": "Incoming", "status": "read"})
		# No event of this app goes to the whole site.
		own = [call for call in publish.call_args_list if str(call.args[0]).startswith("whatsapp")]
		self.assertEqual([call for call in own if not call.kwargs.get("user")], [])

	def test_imported_history_is_silent(self):
		frappe.set_user("Administrator")
		for name in frappe.get_all("WhatsApp Message", filters={"message_id": ["like", "wamid.inbox_%"]}, pluck="name"):
			frappe.delete_doc("WhatsApp Message", name, force=True, ignore_permissions=True)
		for key in frappe.cache.keys("*frappe_whatsapp:wamid:wamid.inbox_*"):
			frappe.cache.delete(key)
		with patch("frappe.publish_realtime") as publish:
			history.process_log(self.logs[1], fields=history.HISTORY_FIELDS)
		self.assertEqual(frappe.db.count("WhatsApp Message", {"message_id": ["like", "wamid.inbox_%"]}), 4)
		self.assertEqual([call for call in publish.call_args_list if call.args[0].startswith("whatsapp_chat")], [])

	# ---------------------------------------------------------------- the shipped files
	def test_widget_files_and_hooks(self):
		with open(os.path.join(WIDGET_DIR, "whatsapp_chat.js"), encoding="utf-8") as handle:
			script = handle.read()
		self.assertEqual(set(re.findall(r"frappe_whatsapp\.[\w.]+", script)), {"frappe_whatsapp.utils.chat."})
		self.assertIn(f'const ROLE = "{OWNER_ROLE}";', script)
		for forbidden in ("innerHTML", ".html(", "insertAdjacentHTML", "document.write", "eval(", "frappe.client", "frappe.db.", "allow_guest"):
			self.assertNotIn(forbidden, script, forbidden)
		for method in re.findall(r'(?:get|post)\("(\w+)"', script) + ["send"]:
			self.assertIn(getattr(chat, method), frappe.whitelisted, method)
		for name in ("LICENSE", "NOTICE", "whatsapp_chat.css"):
			self.assertTrue(os.path.getsize(os.path.join(WIDGET_DIR, name)) > 500, name)
		with open(os.path.join(WIDGET_DIR, "LICENSE"), encoding="utf-8") as handle:
			self.assertIn("GNU GENERAL PUBLIC LICENSE", handle.read(200))
		self.assertEqual(
			[(sound["name"], sound["src"], sound["volume"]) for sound in hooks.sounds],
			[("chat-notification", "/assets/frappe/sounds/email.mp3", 0.2), ("chat-message-send", "/assets/frappe/sounds/submit.mp3", 0.2),
				("chat-message-receive", "/assets/frappe/sounds/alert.mp3", 0.5)],
		)
		self.assertTrue(any("whatsapp_chat/whatsapp_chat.js" in path for path in hooks.app_include_js))
		self.assertTrue(any("whatsapp_chat/whatsapp_chat.css" in path for path in hooks.app_include_css))
