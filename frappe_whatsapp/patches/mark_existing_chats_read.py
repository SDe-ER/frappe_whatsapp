"""SDCE chat widget (DEC-20261207-004): the chats that exist when the widget arrives start as read."""
import frappe
from frappe.utils import now_datetime


def execute():
	profile = frappe.qb.DocType("WhatsApp Profiles")
	frappe.qb.update(profile).set(profile.last_read_at, now_datetime()).where(profile.last_read_at.isnull()).run()
