"""SDCE access lock (DEC-20261207-001): the role must exist before the DocTypes that name it are synced."""
import frappe

from frappe_whatsapp.utils import OWNER_ROLE


def execute():
	if not frappe.db.exists("Role", OWNER_ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": OWNER_ROLE, "desk_access": 1}).insert(ignore_permissions=True)
