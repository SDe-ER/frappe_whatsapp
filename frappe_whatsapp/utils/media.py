"""Media of WhatsApp messages (SDCE, DEC-20261207-002).

Rules:
- ORIGINAL BYTES ONLY. The bytes that Meta returns are written to the private files folder unchanged and the
  File record points to them by file_url. File(content=...) is not used: with the System Setting
  "strip_exif_metadata_from_uploaded_images" Frappe rewrites JPEG content on save.
- The sha256 that Meta sends (webhook payload or media lookup) must match the downloaded bytes, and the stored
  file is read back and compared again.
- Files are private and attached to the WhatsApp Message, so only users who can read the message can read them.
- A failed download never drops the message: the message keeps media_status "Pending" (retried by the hourly job,
  at most MAX_ATTEMPTS times), then "Failed". Media that Meta no longer has is "Not Available".
"""
import base64
import hashlib
import hmac
import mimetypes
import os
import re
import time

import frappe
import requests

PENDING = "Pending"
DOWNLOADED = "Downloaded"
NOT_AVAILABLE = "Not Available"
FAILED = "Failed"

MAX_ATTEMPTS = 5
RETRY_STATUS = (429, 500, 502, 503, 504)
HTTP_TRIES = 3
BATCH = 500
PAUSE_SECONDS = 0.25
BACKLOG_LOCK = "frappe_whatsapp:media_backlog"
BACKLOG_LOCK_SECONDS = 3600
# Extensions that a stored file may get. A sender chooses the file name of a document: an extension outside this
# list (for example xhtml or svg, which a browser could run from the site's own address) is never used.
SAFE_EXTENSIONS = frozenset((
	"jpg", "jpeg", "png", "webp", "gif", "heic", "mp4", "3gp", "mov", "mp3", "m4a", "aac", "amr", "ogg", "opus", "wav",
	"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv", "zip", "rar", "7z", "vcf", "bin",
))
MIME_EXTENSIONS = {
	"image/jpeg": "jpg",
	"image/png": "png",
	"image/webp": "webp",
	"audio/ogg": "ogg",
	"audio/mpeg": "mp3",
	"audio/mp4": "m4a",
	"audio/aac": "aac",
	"audio/amr": "amr",
	"video/mp4": "mp4",
	"video/3gpp": "3gp",
	"application/pdf": "pdf",
}


def sha256_matches(expected, digest: bytes) -> bool:
	"""Compare Meta's sha256 (hex or base64) with a digest. No expected value = nothing to compare."""
	expected = (expected or "").strip()
	if not expected:
		return True
	if hmac.compare_digest(expected.lower(), digest.hex()):
		return True
	return hmac.compare_digest(expected, base64.b64encode(digest).decode())


def extension_for(filename, mime_type) -> str:
	"""File extension from the sender's file name, else from the MIME type. Only SAFE_EXTENSIONS, else "bin"."""
	ext = os.path.splitext(filename or "")[1].lstrip(".").lower()
	if ext in SAFE_EXTENSIONS:
		return ext
	mime = (mime_type or "").split(";")[0].strip().lower()
	ext = MIME_EXTENSIONS.get(mime) or (mimetypes.guess_extension(mime) or "").lstrip(".")
	return ext if ext in SAFE_EXTENSIONS else "bin"


def _get(url, headers, timeout):
	"""GET with a polite retry on rate limit and server errors."""
	response = None
	for attempt in range(HTTP_TRIES):
		response = requests.get(url, headers=headers, timeout=timeout)
		if response.status_code not in RETRY_STATUS or attempt == HTTP_TRIES - 1:
			break
		try:
			wait = int(response.headers.get("Retry-After"))
		except (TypeError, ValueError):
			wait = 2 ** (attempt + 1)
		time.sleep(max(1, min(wait, 30)))
	return response


def _file_sha256(path) -> str:
	digest = hashlib.sha256()
	with open(path, "rb") as handle:
		for block in iter(lambda: handle.read(1024 * 1024), b""):
			digest.update(block)
	return digest.hexdigest()


def store_original(message_name, data: bytes, sha_hex: str, extension: str) -> str:
	"""Write the bytes unchanged as a private file, attach it to the message and return its file_url."""
	# One file per message: a private file that several records share can only be attached by a user who can
	# already read it, and the webhook runs as Guest.
	suffix = re.sub(r"[^A-Za-z0-9]", "", message_name)[-12:]
	file_name = f"wa-{sha_hex[:24]}-{suffix}.{extension}"
	file_url = f"/private/files/{file_name}"
	attached = {"attached_to_doctype": "WhatsApp Message", "attached_to_name": message_name}
	existing = frappe.db.get_value("File", {**attached, "file_url": file_url}, "name")
	path = frappe.get_site_path("private", "files", file_name)
	if existing and os.path.exists(path) and _file_sha256(path) == sha_hex:
		return file_url

	os.makedirs(os.path.dirname(path), exist_ok=True)
	temp_path = f"{path}.{frappe.generate_hash(length=8)}.tmp"
	with open(temp_path, "wb") as handle:
		handle.write(data)
	os.replace(temp_path, path)
	if existing:
		return file_url
	try:
		file = frappe.get_doc({
			"doctype": "File",
			"file_name": file_name,
			"file_url": file_url,
			"is_private": 1,
			"attached_to_field": "attach",
			"file_size": len(data),
			**attached,
		})
		# Frappe's own switch for "this blob is already in place": the content is not processed again.
		file.flags.copy_from_existing_file = True
		file.insert(ignore_permissions=True)
		# Proof, also for a Frappe version without that switch: the file the record points to holds the original bytes.
		if not file.is_private or _file_sha256(file.get_full_path()) != sha_hex:
			raise ValueError("stored bytes differ from the downloaded bytes")
		if file.file_url != file_url:
			os.remove(path)  # that Frappe version made its own copy of the same bytes
	except Exception:
		if os.path.exists(path):
			os.remove(path)
		raise
	return file.file_url


def _attempt_failed(doc, reason):
	attempts = (doc.media_attempts or 0) + 1
	status = FAILED if attempts >= MAX_ATTEMPTS else PENDING
	frappe.db.set_value(
		"WhatsApp Message", doc.name, {"media_attempts": attempts, "media_status": status}, update_modified=False
	)
	frappe.log_error("WhatsApp media download failed", f"message {doc.name} attempt {attempts}: {reason}")
	return status


def _lookup_says_gone(response) -> bool:
	"""Meta answers 404, or 400 with error code 100 and subcode 33 (object does not exist), for a media id it no
	longer has. Code 100 alone is the general "invalid parameter" error (wrong API version, missing permission):
	that is a failed attempt, not missing media."""
	if response.status_code == 404:
		return True
	if response.status_code != 400:
		return False
	try:
		error = response.json().get("error") or {}
	except ValueError:
		return False
	return error.get("code") == 100 and error.get("error_subcode") == 33


def download(message, account=None):
	"""Download the media of one WhatsApp Message. Returns the resulting media_status."""
	doc = frappe.get_doc("WhatsApp Message", message) if isinstance(message, str) else message
	if not doc.media_id or doc.media_status == DOWNLOADED:
		return doc.media_status
	account = account or frappe.get_doc("WhatsApp Account", doc.whatsapp_account)
	token = account.get_password("token", raise_exception=False)
	if not token:
		# Counted, so that media of an account without a token cannot hold the queue forever.
		return _attempt_failed(doc, "the account has no token")

	headers = {"Authorization": f"Bearer {token}"}
	try:
		lookup = _get(f"{account.url}/{account.version}/{doc.media_id}/", headers, 30)
		if _lookup_says_gone(lookup):
			frappe.db.set_value("WhatsApp Message", doc.name, "media_status", NOT_AVAILABLE, update_modified=False)
			return NOT_AVAILABLE
		if lookup.status_code != 200:
			return _attempt_failed(doc, f"media lookup HTTP {lookup.status_code}")
		info = lookup.json()
		content = _get(info.get("url"), headers, 120)
		if content.status_code != 200:
			return _attempt_failed(doc, f"media content HTTP {content.status_code}")
		data = content.content
	except (requests.RequestException, ValueError, TypeError, AttributeError) as error:
		return _attempt_failed(doc, type(error).__name__)

	digest = hashlib.sha256(data).digest()
	for expected in (doc.media_sha256, info.get("sha256")):
		if not sha256_matches(expected, digest):
			return _attempt_failed(doc, "sha256 mismatch")

	mime_type = doc.media_mime_type or info.get("mime_type")
	savepoint = "fwa_media"
	frappe.db.savepoint(savepoint)
	try:
		file_url = store_original(doc.name, data, digest.hex(), extension_for(doc.media_filename, mime_type))
	except Exception as error:
		# A file that cannot be stored must not drop the message.
		frappe.db.rollback(save_point=savepoint)
		return _attempt_failed(doc, f"store: {type(error).__name__}")
	frappe.db.release_savepoint(savepoint)

	frappe.db.set_value(
		"WhatsApp Message",
		doc.name,
		{
			"attach": file_url,
			"media_status": DOWNLOADED,
			"media_sha256": doc.media_sha256 or digest.hex(),
			"media_mime_type": mime_type,
		},
		update_modified=False,
	)
	return DOWNLOADED


def enqueue_pending():
	"""Queue the backlog download after the current transaction is committed."""
	frappe.enqueue(
		"frappe_whatsapp.utils.media.download_pending", queue="long", timeout=3600, enqueue_after_commit=True
	)


def download_pending(limit=BATCH, pause=PAUSE_SECONDS):
	"""Background job: download the media of Pending messages, oldest first. One run at a time."""
	lock_key = frappe.cache.make_key(BACKLOG_LOCK)
	if not frappe.cache.set(lock_key, 1, nx=True, ex=BACKLOG_LOCK_SECONDS):
		return {"skipped": "another run holds the lock"}
	result = {}
	names = []
	try:
		names = frappe.get_all(
			"WhatsApp Message",
			filters={"media_status": PENDING, "media_id": ["is", "set"]},
			order_by="creation asc",
			limit=limit,
			pluck="name",
		)
		for name in names:
			status = download(name)
			result[status] = result.get(status, 0) + 1
			# nosemgrep: frappe-manual-commit -- background job; each file and its status must be durable on its own
			frappe.db.commit()
			time.sleep(pause)
	finally:
		frappe.cache.delete(lock_key)
	untried = {"media_status": PENDING, "media_id": ["is", "set"], "media_attempts": 0}
	if result.get(DOWNLOADED) and frappe.db.exists("WhatsApp Message", untried):
		# Media that arrived while this run was busy, or beyond its batch.
		frappe.enqueue("frappe_whatsapp.utils.media.download_pending", queue="long", timeout=3600)
	return result
