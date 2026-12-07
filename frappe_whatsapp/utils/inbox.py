"""Read-only WhatsApp inbox (SDCE, DEC-20261207-003).

Data source of the Desk page "whatsapp-inbox". Rules:
- Only a user with the role "SDCE WhatsApp Owner" and read permission on WhatsApp Message gets data.
- Every method is a GET and writes nothing: no message is sent, no read receipt, nothing is marked as read.
- A chat is the other party's number: `from` of an Incoming message, `to` of an Outgoing one. History and live
  messages are rows of the same DocType, so they are in the same chat.
- Time is the original message time (message_timestamp); rows stored before that field existed use creation.
- Access is by role only, for the one owner. User Permissions and shares are not applied: a user either sees every
  chat of every account or nothing.
"""
import re

import frappe
from frappe.utils import cint
from pypika import Case, Field, Order
from pypika.functions import Coalesce, Count, Max, Replace

from frappe_whatsapp.utils import only_for_whatsapp_owner

PAGE = 50
MAX_PAGE = 200
SEARCH_MAX = 100
FILE_URL = re.compile(r"^/(private/)?files/(?!\.{1,2}\Z)[^/\\?#%\x00-\x1f]+\Z")
# Characters that a stored number may carry besides digits (a number typed in Desk keeps its spaces).
NUMBER_NOISE = "+ -()"


def _guard():
	only_for_whatsapp_owner()
	# Administrator holds every role by rule. The chats are for the user who was given the role, nobody else.
	if frappe.session.user == "Administrator":
		raise frappe.PermissionError
	frappe.has_permission("WhatsApp Message", "read", throw=True)


def _table():
	"""The message table with the two computed columns: the chat number and the message time."""
	message = frappe.qb.DocType("WhatsApp Message")
	number = Case().when(message.type == "Incoming", Field("from", table=message)).else_(Field("to", table=message))
	for character in NUMBER_NOISE:
		number = Replace(number, character, "")
	return message, number, Coalesce(message.message_timestamp, message.creation)


def _like(text):
	"""LIKE pattern that finds the text itself: the wildcards in it are escaped."""
	return "%" + re.sub(r"([\\%_])", r"\\\1", text) + "%"


def _limits(start, limit):
	return max(cint(start), 0), min(max(cint(limit) or PAGE, 1), MAX_PAGE)


def _clean_search(search):
	return (search or "").strip()[:SEARCH_MAX] if isinstance(search, str) else ""


def _profile_names(numbers=None, search=None):
	profile = frappe.qb.DocType("WhatsApp Profiles")
	query = frappe.qb.from_(profile).select(profile.number, profile.profile_name)
	if numbers is not None:
		if not numbers:
			return {}
		query = query.where(profile.number.isin(numbers))
	if search:
		query = query.where(profile.profile_name.like(_like(search)) | profile.number.like(_like(search)))
	return {row.number: row.profile_name for row in query.run(as_dict=True) if row.number}


def _matching_numbers(search):
	"""Numbers of the chats that match the search: by number, by contact name or by message text."""
	message, number, _at = _table()
	pattern = _like(search)
	condition = message.message.like(pattern) | message.profile_name.like(pattern)
	if re.search(r"\d", search):
		condition = condition | number.like(_like(re.sub(r"[+\s()-]", "", search)))
	by_profile = list(_profile_names(search=search))
	if by_profile:
		condition = condition | number.isin(by_profile)
	rows = frappe.qb.from_(message).select(number.as_("number")).where(condition).distinct().run(as_dict=True)
	return [row.number for row in rows if row.number]


@frappe.whitelist(methods=["GET"])
def conversations(search: str | None = None, start: int = 0, limit: int = PAGE):
	"""Chats, newest first: number, name, time, direction and text of the last message, message count."""
	_guard()
	return _conversations(search, start, limit)


def _conversations(search=None, start=0, limit=PAGE, numbers=None):
	"""The chat list. `numbers` limits it to those chats. The caller checks the access."""
	search = _clean_search(search)
	start, limit = _limits(start, limit)
	if numbers is not None and not numbers:
		return []
	message, number, at = _table()
	query = (
		frappe.qb.from_(message)
		.select(
			number.as_("number"), Max(at).as_("last_at"), Count("*").as_("messages"),
			Max(message.profile_name).as_("message_name"),
			# A reaction is not a message: it does not open the reply window and does not make a chat unread.
			Max(Case().when((message.type == "Incoming") & (Coalesce(message.content_type, "") != "reaction"), at)).as_("last_incoming_at"),
		)
		.where(number != "")
		.groupby(number)
		.orderby(Max(at), order=Order.desc)
		.orderby(number)
		.limit(limit)
		.offset(start)
	)
	if numbers is not None:
		query = query.where(number.isin(list(numbers)))
	if search:
		matching = _matching_numbers(search)
		if not matching:
			return []
		query = query.where(number.isin(matching))
	chats = query.run(as_dict=True)
	if not chats:
		return []

	numbers = [chat.number for chat in chats]
	names = _profile_names(numbers)
	last = {}
	rows = (
		frappe.qb.from_(message)
		.select(number.as_("number"), at.as_("at"), message.type, message.content_type, message.message, message.status)
		.where(number.isin(numbers) & at.isin([chat.last_at for chat in chats]))
		.orderby(message.name)
		.run(as_dict=True)
	)
	for row in rows:
		last[(row.number, row.at)] = row
	for chat in chats:
		row = last.get((chat.number, chat.last_at)) or {}
		chat.update({
			"name": names.get(chat.number) or chat.pop("message_name", None) or "",
			"last_type": row.get("type"),
			"last_content_type": row.get("content_type"),
			"last_status": row.get("status"),
			"last_message": (row.get("message") or "")[:140],
		})
		chat.pop("message_name", None)
	return chats


@frappe.whitelist(methods=["GET"])
def messages(number: str, start: int = 0, limit: int = PAGE, search: str | None = None):
	"""Messages of one chat, newest first. With search: only the messages whose text contains it."""
	_guard()
	chat = re.sub(r"[^0-9]", "", str(number or ""))
	if not chat:
		return []
	search = _clean_search(search)
	start, limit = _limits(start, limit)
	message, number_column, at = _table()
	query = (
		frappe.qb.from_(message)
		.select(
			message.name, message.type, message.content_type, message.message, at.as_("at"), message.status,
			message.attach, message.media_status, message.media_mime_type, message.media_filename,
			message.is_history, message.label, message.owner,
			message.message_id, message.is_reply, message.reply_to_message_id,
		)
		# A reaction is shown on the message it belongs to (chat.py), not as a message of its own.
		.where((number_column == chat) & (Coalesce(message.content_type, "") != "reaction"))
		.orderby(at, order=Order.desc)
		.orderby(message.name, order=Order.desc)
		.limit(limit)
		.offset(start)
	)
	if search:
		query = query.where(message.message.like(_like(search)))
	rows = query.run(as_dict=True)
	for row in rows:
		if not FILE_URL.match(row.attach or ""):
			row.attach = None
	return rows
