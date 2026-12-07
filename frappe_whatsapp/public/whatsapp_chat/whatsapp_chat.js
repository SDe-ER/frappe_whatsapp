/*
 * WhatsApp chat widget for Frappe Desk.
 *
 * Ported from shridarpatil/whatsapp_chat, commit 4ad3712528e9a56b536bccd190231663f04b8e7b
 * (public/js/whatsapp_chat.bundle.js and public/js/components/*.js; "frappe.Chat, Author - Nihal Mittal").
 * Copyright (C) the whatsapp_chat authors. Licensed under the GNU General Public License, version 2:
 * see LICENSE and NOTICE in this directory.
 *
 * Changed by SDCE on 2026-12-07 (DEC-20261207-004):
 * - one plain script instead of ES modules; no build step and no import of moment;
 * - every call goes to the new server module utils/chat.py (owner role on the server); no guest flow, no guest form;
 * - text from a message or a contact is always put on the page as text, never as markup;
 * - chats come from WhatsApp Message records; no WhatsApp Contact record; unread state from the server;
 * - sending asks for a confirmation and is blocked outside Meta's 24-hour window, with the reason shown;
 * - media from private files (image, video, audio, document), delivery status marks, older messages on demand;
 * - visible bubble on Desk with the unread count, Arabic labels, right-to-left and mobile layout;
 * - the same components also fill the page "whatsapp-inbox".
 */
(function () {
	"use strict";

	const ROLE = "SDCE WhatsApp Owner";
	const METHOD = "frappe_whatsapp.utils.chat.";
	const PAGE = 50;
	const REFRESH_MS = 30000;
	const PLACEHOLDER = "[media not available]";
	const BUBBLE_PATH =
		"M12 1c-6.627 0-12 4.364-12 9.749 0 3.131 1.817 5.917 4.64 7.7.868 2.167-1.083 4.008-3.142 4.503 2.271.195 6.311-.121 9.374-2.498 7.095.538 13.128-3.997 13.128-9.705 0-5.385-5.373-9.749-12-9.749z";
	const SEND_PATH = "M24 0l-6 22-8.129-7.239 7.802-8.234-10.458 7.227-7.215-1.754 24-12zm-15 16.668v7.332l3.258-4.431-3.258-2.901z";
	// Used only when the Desk icon set does not have the icon that the original widget names.
	const FALLBACK_ICONS = {
		close: "M6 6l12 12M18 6L6 18",
		"close-alt": "M6 6l12 12M18 6L6 18",
		left: "M15 5l-7 7 7 7",
		search: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zm5 12l4 4",
		users: "M8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zm8 0a3 3 0 1 0 0-6M2 20c0-3 3-5 6-5s6 2 6 5m2-5c3 0 6 2 6 5",
		"setting-gear": "M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zm0-6v3m0 12v3M3 12h3m12 0h3M5.6 5.6l2.1 2.1m8.6 8.6l2.1 2.1m0-12.8l-2.1 2.1m-8.6 8.6l-2.1 2.1",
		attachment: "M20 11l-8.5 8.5a5 5 0 0 1-7-7L13 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L14 7",
	};
	const AR = {
		"Show Chats": "المحادثات",
		"Close Chat": "إغلاق المحادثات",
		Chats: "المحادثات",
		"New Chat Room": "محادثة جديدة",
		"My Settings": "إعداداتي",
		Settings: "الإعدادات",
		"Search conversation": "بحث في المحادثات",
		"Go Back": "رجوع",
		"Search in this chat": "بحث في هذه المحادثة",
		"Type message": "اكتب رسالة",
		"Enable Message Tone": "تشغيل نغمة الرسائل",
		"Enable Notifications": "تشغيل الإشعارات",
		Save: "حفظ",
		Open: "فتح",
		Send: "إرسال",
		Today: "اليوم",
		Yesterday: "أمس",
		Error: "خطأ",
		"Something went wrong. Please refresh and try again.": "حدث خطأ. حدّث الصفحة وحاول مرة أخرى.",
		"Hi there ! 🙌🏼": "أهلاً 🙌🏼",
		"Your WhatsApp chats are here.": "محادثات واتساب الخاصة بك هنا.",
		"Select a chat to read it or to reply.": "اختر محادثة لقراءتها أو الرد عليها.",
		"No chats": "لا توجد محادثات",
		"No messages": "لا توجد رسائل",
		"More chats": "محادثات أكثر",
		"Older messages": "رسائل أقدم",
		"Media not available": "الوسائط غير متاحة",
		Image: "صورة",
		Audio: "مقطع صوتي",
		Video: "فيديو",
		Document: "مستند",
		Contact: "جهة اتصال",
		You: "أنت",
		"Name or number": "الاسم أو الرقم",
		"Type at least 2 characters": "اكتب حرفين على الأقل",
		"No contact found": "لا توجد جهة اتصال",
		"Send this message?": "إرسال هذه الرسالة؟",
		To: "إلى",
		File: "ملف",
		"The message was not sent": "لم تُرسل الرسالة",
		"Reply is closed: the customer's last message is older than {0} hours.": "الرد مغلق: آخر رسالة من العميل أقدم من {0} ساعة.",
		"Reply is closed: this number has no chat yet.": "الرد مغلق: لا توجد محادثة مع هذا الرقم بعد.",
		"Reply is open until {0}": "الرد متاح حتى {0}",
		Sending: "جارٍ الإرسال",
		Sent: "أُرسلت",
		Delivered: "وصلت",
		Read: "قُرئت",
		Failed: "فشلت",
		"New message": "رسالة جديدة",
	};
	const KIND = { image: "Image", audio: "Audio", video: "Video", document: "Document", contact: "Contact" };

	const arabic = () => ((frappe.boot && frappe.boot.lang) || "").startsWith("ar");
	function t(text, values) {
		let out = (arabic() && AR[text]) || __(text);
		(values || []).forEach((value, index) => {
			out = out.replace("{" + index + "}", value);
		});
		return out;
	}

	function el(tag, cls, text) {
		const $node = $(document.createElement(tag));
		if (cls) $node.addClass(cls);
		if (text !== undefined && text !== null) $node.text(text);
		return $node;
	}

	function svg(path, size, stroke) {
		const ns = "http://www.w3.org/2000/svg";
		const node = document.createElementNS(ns, "svg");
		node.setAttribute("width", size);
		node.setAttribute("height", size);
		node.setAttribute("viewBox", "0 0 24 24");
		const shape = document.createElementNS(ns, "path");
		shape.setAttribute("d", path);
		if (stroke) {
			node.setAttribute("fill", "none");
			node.setAttribute("stroke", "currentColor");
			node.setAttribute("stroke-width", "1.8");
			node.setAttribute("stroke-linecap", "round");
			node.setAttribute("stroke-linejoin", "round");
		}
		node.appendChild(shape);
		return $(node);
	}

	// The Desk icon of that name, as the original widget uses it; a drawn icon when Desk does not have it.
	function icon(name, size) {
		if (document.getElementById("icon-" + name) && frappe.utils && frappe.utils.icon) {
			return $(frappe.utils.icon(name, size));
		}
		return svg(FALLBACK_ICONS[name] || FALLBACK_ICONS.close, size === "lg" ? "20" : size === "md" ? "18" : "14", true).addClass("icon");
	}

	function avatar(name) {
		const letter = ((name || "?").replace(/^\+/, "").trim() || "?").slice(0, 1).toUpperCase();
		return el("span", "avatar avatar-medium").append(el("div", "avatar-frame standard-image", letter));
	}

	const as_date = (value) => (value instanceof Date ? value : value ? frappe.datetime.str_to_obj(value) : new Date());
	const pad = (value) => String(value).padStart(2, "0");
	const day_key = (value) => {
		const date = as_date(value);
		return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate());
	};
	const locale = () => (arabic() ? "ar-EG-u-nu-latn" : "en-US");

	function get_time(value) {
		return as_date(value).toLocaleTimeString(locale(), { hour: "numeric", minute: "2-digit", hour12: true });
	}

	// Same rule as the original: "room" = time today, else the date; "space" = Today, Yesterday, else the date.
	function get_date_from_now(value, type) {
		const date = as_date(value);
		const today = new Date();
		const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
		if (day_key(date) === day_key(today)) return type === "space" ? t("Today") : get_time(value);
		if (day_key(date) === day_key(yesterday)) return t("Yesterday");
		if (type === "space") return date.toLocaleDateString(locale(), { year: "numeric", month: "short", day: "numeric" });
		return pad(date.getDate()) + "/" + pad(date.getMonth() + 1) + "/" + date.getFullYear();
	}

	// The time, and the date as well when it is not today.
	function get_date_and_time(value) {
		const date = as_date(value);
		const time = get_time(value);
		if (day_key(date) === day_key(new Date())) return time;
		return time + " " + pad(date.getDate()) + "/" + pad(date.getMonth() + 1) + "/" + date.getFullYear();
	}

	function scroll_to_bottom($element) {
		if ($element && $element.length) $element.stop().animate({ scrollTop: $element[0].scrollHeight }, 300);
	}

	const safe_url = (url) => (/^\/(private\/)?files\/(?!\.{1,2}$)[^/\\?#]+$/.test(url || "") ? url : null);
	const room_title = (room) => room.name || "+" + room.number;

	function get(method, args) {
		return frappe.call({ method: METHOD + method, type: "GET", args: args || {} }).then((r) => r.message);
	}

	function post(method, args) {
		return frappe.call({ method: METHOD + method, type: "POST", args: args || {} }).then((r) => r.message);
	}

	function play(sound, setting) {
		const user = (frappe.WhatsAppChat.settings || {}).user || {};
		if (user[setting] === 0) return;
		try {
			frappe.utils.play_sound(sound);
		} catch (error) {
			// A browser may refuse a sound before the first click on the page.
		}
	}

	function preview_text(room) {
		const kind = KIND[room.last_content_type];
		let text = room.last_message === PLACEHOLDER ? t("Media not available") : room.last_message;
		if (!text) text = kind ? t(kind) : room.last_content_type && room.last_content_type !== "text" ? "[" + room.last_content_type + "]" : "";
		return text || "";
	}

	/* ------------------------------------------------------------------ hub: one realtime listener for every view */
	const hub = {
		lists: [],
		unread: 0,
		started: false,
		start() {
			if (this.started) return;
			this.started = true;
			frappe.realtime.on("whatsapp_chat_message", (res) => this.on_message(res || {}));
			frappe.realtime.on("whatsapp_chat_status", (res) => this.lists.forEach((list) => list.on_status(res || {})));
			// A chat that got a message while the browser tab was hidden is marked as read when the user comes back.
			document.addEventListener("visibilitychange", () => {
				if (document.hidden) return;
				this.lists.forEach((list) => {
					if (list.chat_space && list.chat_space.unseen && list.is_showing(list.chat_space.profile.number)) list.chat_space.mark_read();
				});
			});
			setInterval(() => {
				if (!document.hidden && this.lists.some((list) => list.is_visible())) this.refresh();
			}, REFRESH_MS);
		},
		refresh() {
			return Promise.all(this.lists.map((list) => list.refresh()));
		},
		set_unread(count) {
			this.unread = count || 0;
			$(".chat-notification-count").text(this.unread > 0 ? this.unread : "");
		},
		on_message(res) {
			const open = !document.hidden && this.lists.some((list) => list.is_showing(res.number));
			this.refresh().then(() => {
				if (res.type !== "Incoming") return;
				play("chat-message-receive", "enable_message_tone");
				if (open || ((frappe.WhatsAppChat.settings || {}).user || {}).enable_notifications === 0) return;
				const list = this.lists[0];
				const room = list && list.find_room(res.number);
				if (!room) return;
				const text = preview_text(room.profile);
				const line = text.length > 24 ? text.substring(0, 24) + "..." : text;
				frappe.show_alert(
					{
						message:
							'<a href="#" data-action="open-chat" style="text-decoration: none; color: inherit;"><strong>' +
							frappe.utils.escape_html(room_title(room.profile)) +
							'</strong><br><span style="opacity: 0.9;">' +
							frappe.utils.escape_html(line) +
							"</span></a>",
						indicator: "green",
					},
					5,
					{
						"open-chat": function () {
							if (frappe.WhatsAppChat.app && !frappe.WhatsAppChat.app.is_open && !list.is_page) {
								frappe.WhatsAppChat.app.chat_bubble.change_bubble();
							}
							setTimeout(() => room.open(), 100);
						},
					}
				);
			});
		},
	};

	/* ------------------------------------------------------------------ bubble */
	class ChatBubble {
		constructor(parent) {
			this.parent = parent;
			this.open_title = t("Show Chats");
			this.closed_title = t("Close Chat");
			this.$chat_bubble = el("div").attr({ title: this.open_title, id: "chat-bubble" });
			this.draw();
		}

		draw() {
			this.$chat_bubble.empty();
			if (this.parent.is_open) {
				el("div", "chat-bubble-closed chat-bubble")
					.append(el("span", "cross-icon").append(icon("close-alt", "lg")))
					.appendTo(this.$chat_bubble);
			} else {
				el("div", "p-3 chat-bubble")
					.append(el("span", "chat-message-icon").append(svg(BUBBLE_PATH, "1.1rem")))
					.append(el("div", null, this.open_title))
					.append(el("span", "badge chat-notification-count", hub.unread > 0 ? hub.unread : ""))
					.appendTo(this.$chat_bubble);
			}
			this.$chat_bubble.attr("title", this.parent.is_open ? this.closed_title : this.open_title);
		}

		render() {
			this.parent.$app_element.append(this.$chat_bubble);
			this.$chat_bubble.on("click", () => this.change_bubble());
			this.parent.$chat_element.find(".chat-cross-button").on("click", () => this.change_bubble());
		}

		change_bubble() {
			this.parent.is_open = !this.parent.is_open;
			this.draw();
			if (this.parent.is_open) this.parent.show_chat_widget();
			else this.parent.hide_chat_widget();
		}
	}

	/* ------------------------------------------------------------------ dialogs */
	class ChatUserSettings {
		constructor() {
			const user = frappe.WhatsAppChat.settings.user;
			this.user_settings_dialog = new frappe.ui.Dialog({
				title: t("My Settings"),
				fields: [
					{ label: t("Enable Message Tone"), fieldname: "enable_message_tone", fieldtype: "Check", default: user.enable_message_tone },
					{ label: t("Enable Notifications"), fieldname: "enable_notifications", fieldtype: "Check", default: user.enable_notifications },
				],
				primary_action_label: t("Save"),
				primary_action: (values) => {
					const next = { enable_message_tone: values.enable_message_tone ? 1 : 0, enable_notifications: values.enable_notifications ? 1 : 0 };
					post("save_settings", next).then((saved) => {
						frappe.WhatsAppChat.settings.user = saved || next;
					});
					this.user_settings_dialog.hide();
				},
			});
		}

		show() {
			this.user_settings_dialog.show();
		}
	}

	// The original creates a contact record here. This one only finds a synced contact and opens its chat.
	class ChatAddRoom {
		constructor(opts) {
			this.chat_list = opts.chat_list;
			this.add_room_dialog = new frappe.ui.Dialog({
				title: t("New Chat Room"),
				fields: [
					{ label: t("Name or number"), fieldname: "search", fieldtype: "Data" },
					{ fieldname: "results", fieldtype: "HTML" },
				],
			});
			this.$results = el("div", "chat-add-room-results").appendTo(this.add_room_dialog.fields_dict.results.$wrapper);
			let timer = null;
			this.add_room_dialog.fields_dict.search.$input.on("input", () => {
				clearTimeout(timer);
				timer = setTimeout(() => this.search(), 400);
			});
			this.note(t("Type at least 2 characters"));
		}

		note(text) {
			this.$results.empty().append(el("div", "text-muted small", text));
		}

		search() {
			const text = (this.add_room_dialog.get_value("search") || "").trim();
			if (text.length < 2) return this.note(t("Type at least 2 characters"));
			get("contacts", { search: text }).then((rows) => {
				if (text !== (this.add_room_dialog.get_value("search") || "").trim()) return;
				if (!rows || !rows.length) return this.note(t("No contact found"));
				this.$results.empty();
				rows.forEach((row) => {
					el("div", "chat-room")
						.append(avatar(row.name || row.number))
						.append(
							el("div", "chat-profile-info")
								.append(el("div", "chat-name", row.name || "+" + row.number).attr("dir", "auto"))
								.append(el("div", "last-message", "+" + row.number).attr("dir", "ltr"))
						)
						.on("click", () => {
							this.add_room_dialog.hide();
							this.chat_list.open_number(row.number, row.name);
						})
						.appendTo(this.$results);
				});
			});
		}

		show() {
			this.add_room_dialog.show();
		}
	}

	/* ------------------------------------------------------------------ welcome screen */
	class ChatWelcome {
		constructor(opts) {
			this.$wrapper = opts.$wrapper;
			this.$chat_welcome_screen = el("div", "chat-welcome");
			el("div", "chat-welcome-header")
				.append(el("span", "hero-icon").append(svg(BUBBLE_PATH, "1.4rem")))
				.append(el("h3", null, t("Hi there ! 🙌🏼")))
				.append(el("p", null, t("Your WhatsApp chats are here.") + " " + t("Select a chat to read it or to reply.")))
				.appendTo(this.$chat_welcome_screen);
		}

		render() {
			this.$wrapper.empty().append(this.$chat_welcome_screen);
		}
	}

	/* ------------------------------------------------------------------ one row of the chat list */
	class ChatRoom {
		constructor(opts) {
			this.chat_list = opts.chat_list;
			this.profile = opts.element;
			this.$chat_room = el("div", "chat-room");
			this.draw();
			this.$chat_room.on("click", () => this.open());
		}

		sanitize_last_message(message) {
			const text = message || "";
			return text.length > 20 ? text.substring(0, 20) + "..." : text;
		}

		draw() {
			const profile = this.profile;
			const prefix = profile.last_type === "Outgoing" ? t("You") + ": " : "";
			this.$chat_room.empty().toggleClass("active", this.chat_list.is_showing(profile.number));
			this.$chat_room.append(avatar(room_title(profile)));
			el("div", "chat-profile-info")
				.append(
					el("div", "chat-name")
						.append(el("span", "chat-name-text", room_title(profile)).attr("dir", "auto"))
						.append(el("div", "chat-latest").css("display", profile.is_read ? "none" : "inline-block"))
				)
				.append(
					el("div", "last-message", prefix + this.sanitize_last_message(preview_text(profile)))
						.attr("dir", "auto")
						.css("color", profile.is_read ? "var(--text-muted)" : "var(--text-color)")
				)
				.appendTo(this.$chat_room);
			el("div", "chat-date", profile.last_at ? get_date_from_now(profile.last_at, "room") : "").appendTo(this.$chat_room);
		}

		update(profile) {
			this.profile = profile;
			this.draw();
		}

		set_as_read() {
			if (!this.profile.is_read) {
				this.profile.is_read = 1;
				hub.set_unread(Math.max(hub.unread - 1, 0));
			}
			this.draw();
		}

		open() {
			this.chat_list.open_room(this);
		}
	}

	/* ------------------------------------------------------------------ one open chat */
	class ChatSpace {
		constructor(opts) {
			this.chat_list = opts.chat_list;
			this.$wrapper = opts.$wrapper;
			this.profile = opts.profile;
			this.rows = [];
			this.done = true;
			this.ticket = 0;
			this.window = { open: false };
			this.exists = true;
			this.sending = false;
			this.search = "";
			this.unseen = false;
			this.setup();
		}

		setup() {
			this.$chat_space = el("div", "chat-space");
			this.setup_header();
			this.$chat_space_container = el("div", "chat-space-container").appendTo(this.$chat_space);
			this.setup_actions();
			this.render();
			this.load(true).then(() => this.mark_read());
		}

		setup_header() {
			const title = room_title(this.profile);
			this.$header = el("div", "chat-header").appendTo(this.$chat_space);
			el("span", "chat-back-button")
				.attr("title", t("Go Back"))
				.append(icon("left", "sm"))
				.on("click", () => this.chat_list.close_space())
				.appendTo(this.$header);
			this.$header.append(avatar(title));
			el("div", "chat-profile-info")
				.append(el("div", "chat-profile-name", title).attr("dir", "auto"))
				.append(el("div", "chat-profile-number", "+" + this.profile.number).attr("dir", "ltr"))
				.appendTo(this.$header);
			if (!this.chat_list.is_page) return;
			// The inbox page keeps its search inside one chat.
			let timer = null;
			const $search = el("input", "form-control chat-thread-search")
				.attr({ type: "search", placeholder: t("Search in this chat"), dir: "auto" })
				.appendTo(this.$header);
			$search.on("input", () => {
				clearTimeout(timer);
				timer = setTimeout(() => {
					this.search = ($search.val() || "").trim();
					this.load(true);
				}, 400);
			});
		}

		setup_actions() {
			this.$window_note = el("div", "chat-window-note").appendTo(this.$chat_space);
			this.$chat_actions = el("div", "chat-space-actions").appendTo(this.$chat_space);
			this.$attach = el("span", "open-attach-items").append(icon("attachment", "lg")).appendTo(this.$chat_actions);
			this.$file = el("input")
				.attr({ type: "file", accept: (frappe.WhatsAppChat.settings.accept || []).join(",") })
				.css("display", "none")
				.appendTo(this.$chat_actions);
			this.$input = el("input", "form-control type-message")
				.attr({ type: "search", placeholder: t("Type message"), dir: "auto", maxlength: frappe.WhatsAppChat.settings.text_max || 4096 })
				.appendTo(this.$chat_actions);
			this.$send = el("span", "message-send-button").attr("title", t("Send")).append(svg(SEND_PATH, "1.1rem"));
			el("div").append(this.$send).appendTo(this.$chat_actions);

			this.$attach.on("click", () => {
				if (this.can_send()) this.$file.trigger("click");
			});
			this.$file.on("change", () => {
				const file = this.$file.get(0).files[0];
				this.$file.val("");
				if (file) this.handle_send_message(file);
			});
			this.$send.on("click", () => this.handle_send_message());
			this.$input.on("keydown", (event) => {
				if (event.which === 13) this.handle_send_message();
			});
		}

		can_send() {
			return Boolean(this.exists && this.window && this.window.open && !this.sending);
		}

		draw_window() {
			const hours = frappe.WhatsAppChat.settings.window_hours || 24;
			let note = "";
			if (!this.exists) note = t("Reply is closed: this number has no chat yet.");
			else if (!this.window.open) note = t("Reply is closed: the customer's last message is older than {0} hours.", [hours]);
			else if (this.window.ends_at) note = t("Reply is open until {0}", [get_date_and_time(this.window.ends_at)]);
			const open = Boolean(this.exists && this.window.open);
			this.$window_note.text(note).toggleClass("closed", !open);
			this.$chat_actions.toggleClass("disabled", !open);
			this.$input.prop("disabled", !open);
		}

		load(reset) {
			const ticket = ++this.ticket;
			const start = reset ? 0 : this.rows.length;
			return get("messages", { number: this.profile.number, start: start, limit: PAGE, search: this.search }).then(
				(res) => {
					if (ticket !== this.ticket || !res) return;
					const rows = res.messages || [];
					const known = new Set(reset ? [] : this.rows.map((row) => row.name));
					this.rows = (reset ? [] : this.rows).concat(rows.filter((row) => !known.has(row.name)));
					this.done = rows.length < PAGE;
					this.window = res.window || { open: false };
					this.exists = Boolean(res.exists);
					this.draw_window();
					this.draw_messages(!reset);
				},
				() => frappe.msgprint({ title: t("Error"), message: t("Something went wrong. Please refresh and try again.") })
			);
		}

		// The newest page again: new messages are added and the status marks of loaded messages are renewed.
		refresh() {
			const ticket = this.ticket;
			return get("messages", { number: this.profile.number, start: 0, limit: PAGE, search: this.search }).then((res) => {
				if (ticket !== this.ticket || !res) return;
				const fresh_rows = res.messages || [];
				const by_name = {};
				fresh_rows.forEach((row) => (by_name[row.name] = row));
				const known = new Set(this.rows.map((row) => row.name));
				const added = fresh_rows.filter((row) => !known.has(row.name));
				let changed = added.length > 0;
				this.rows = this.rows.map((row) => {
					const fresh = by_name[row.name];
					if (fresh && (fresh.status !== row.status || fresh.attach !== row.attach)) changed = true;
					return fresh || row;
				});
				this.rows = added.concat(this.rows);
				this.window = res.window || this.window;
				this.exists = Boolean(res.exists);
				this.draw_window();
				if (!changed) return;
				const node = this.$chat_space_container.get(0);
				const at_bottom = node.scrollHeight - node.scrollTop - node.clientHeight < 80;
				this.draw_messages(!at_bottom);
				if (added.some((row) => row.type === "Incoming")) this.mark_read();
			});
		}

		// Nothing is marked as read, and no read receipt can go out, while the browser tab is hidden.
		mark_read() {
			this.unseen = document.hidden;
			if (this.unseen) return Promise.resolve(null);
			const room = this.chat_list.find_room(this.profile.number);
			if (room) room.set_as_read();
			return post("mark_read", { number: this.profile.number }).catch(() => null);
		}

		make_date_line(value) {
			return el("div", "date-line").append(el("span", null, get_date_from_now(value, "space")));
		}

		status_mark(row) {
			const status = (row.status || "").toLowerCase();
			const marks = { sending: ["…", "Sending"], sent: ["✓", "Sent"], success: ["✓", "Sent"], delivered: ["✓✓", "Delivered"], read: ["✓✓", "Read"], failed: ["!", "Failed"] };
			const mark = marks[status];
			if (!mark) return null;
			return el("span", "message-status status-" + status, mark[0]).attr("title", t(mark[1]));
		}

		media_node(row) {
			const url = safe_url(row.attach);
			if (!url) {
				if (KIND[row.content_type] && row.content_type !== "contact" && row.media_status) {
					return el("div", "message-muted", t(KIND[row.content_type]) + " - " + t("Media not available"));
				}
				return null;
			}
			if (row.content_type === "image" || row.content_type === "sticker") {
				return el("a")
					.attr({ href: url, target: "_blank", rel: "noopener" })
					.append(el("img", "img-responsive chat-image").attr({ src: url, loading: "lazy", alt: t("Image") }));
			}
			if (row.content_type === "audio") return el("audio", "chat-audio").attr({ src: url, controls: true, preload: "none" });
			if (row.content_type === "video") return el("video", "chat-video").attr({ src: url, controls: true, preload: "metadata" });
			return el("a", "chat-file", row.media_filename || t("Document")).attr({ href: url, target: "_blank", rel: "noopener", dir: "auto" });
		}

		// As in the original: a message of the other party is "sender-message", our own is "recipient-message".
		make_message(row) {
			const outgoing = row.type === "Outgoing";
			const $line = el("div", outgoing ? "recipient-message" : "sender-message");
			const $bubble = el("div", "message-bubble").appendTo($line);
			const $media = this.media_node(row);
			const has_text = row.message && row.message !== PLACEHOLDER;
			if ($media) {
				$bubble.append($media);
				if ($media.find("img, video").length || $media.is("video")) $bubble.addClass("media-bubble");
				if (has_text) el("div", "message-caption", row.message).attr("dir", "auto").appendTo($bubble);
			} else if (row.message === PLACEHOLDER) {
				el("div", "message-muted", t("Media not available")).appendTo($bubble);
			} else if (has_text) {
				el("div", "message-text", row.message).attr("dir", "auto").appendTo($bubble);
			} else {
				el("div", "message-muted", KIND[row.content_type] ? t(KIND[row.content_type]) : "[" + (row.content_type || "?") + "]").appendTo($bubble);
			}
			const $time = el("div", "message-time", get_time(row.at)).attr("title", frappe.datetime.str_to_user(row.at));
			if (outgoing) {
				const $mark = this.status_mark(row);
				if ($mark) $time.append(" ", $mark);
				if (row.owner && row.label === "Chat") $time.attr("title", frappe.datetime.str_to_user(row.at) + " - " + row.owner);
			}
			$line.append($time);
			return $line;
		}

		draw_messages(keep_position) {
			const $box = this.$chat_space_container;
			const node = $box.get(0);
			const from_bottom = node.scrollHeight - node.scrollTop;
			$box.empty();
			if (!this.done) {
				el("button", "btn btn-default btn-xs chat-older", t("Older messages")).on("click", () => this.load(false)).appendTo($box);
			}
			if (!this.rows.length) el("div", "chat-empty", t("No messages")).appendTo($box);
			let day = null;
			this.rows
				.slice()
				.reverse()
				.forEach((row) => {
					if (day_key(row.at) !== day) {
						day = day_key(row.at);
						$box.append(this.make_date_line(row.at));
					}
					$box.append(this.make_message(row));
				});
			if (keep_position) node.scrollTop = node.scrollHeight - from_bottom;
			else scroll_to_bottom($box);
		}

		handle_send_message(file) {
			if (!this.can_send()) return;
			const text = (this.$input.val() || "").trim();
			if (!file && !text) return;
			const $body = el("div");
			el("p").append(el("b", null, t("To") + ": "), el("span", null, room_title(this.profile) + " (+" + this.profile.number + ")").attr("dir", "auto")).appendTo($body);
			if (file) el("p").append(el("b", null, t("File") + ": "), el("span", null, file.name).attr("dir", "auto")).appendTo($body);
			if (text) el("p", "chat-confirm-text", text).attr("dir", "auto").css("white-space", "pre-wrap").appendTo($body);
			const dialog = new frappe.ui.Dialog({
				title: t("Send this message?"),
				fields: [{ fieldname: "body", fieldtype: "HTML" }],
				primary_action_label: t("Send"),
				primary_action: () => {
					dialog.hide();
					this.send(text, file);
				},
			});
			dialog.fields_dict.body.$wrapper.append($body);
			dialog.show();
		}

		send(text, file) {
			this.sending = true;
			this.$chat_actions.addClass("disabled");
			const data = new FormData();
			data.append("number", this.profile.number);
			data.append("message", text);
			data.append("confirmed", "1");
			if (file) data.append("file", file, file.name);
			const fail = (reason) => frappe.msgprint({ title: t("The message was not sent"), message: frappe.utils.escape_html(reason || t("Something went wrong. Please refresh and try again.")), indicator: "red" });
			return fetch("/api/method/" + METHOD + "send", {
				method: "POST",
				credentials: "same-origin",
				headers: { Accept: "application/json", "X-Frappe-CSRF-Token": frappe.csrf_token },
				body: data,
			})
				.then((response) => response.json().catch(() => ({})).then((body) => ({ ok: response.ok, body: body })))
				.then((result) => {
					const message = result.body.message || {};
					if (result.ok && message.ok) {
						this.$input.val("");
						play("chat-message-send", "enable_message_tone");
					} else {
						let reason = message.error;
						try {
							reason = reason || JSON.parse(JSON.parse(result.body._server_messages)[0]).message;
						} catch (error) {
							// The server sent no readable reason.
						}
						fail(String(reason || "").replace(/<[^>]*>/g, ""));
					}
				})
				.catch(() => fail())
				.then(() => {
					this.sending = false;
					return this.refresh();
				})
				.then(() => {
					scroll_to_bottom(this.$chat_space_container);
					this.chat_list.refresh();
				});
		}

		render() {
			this.$wrapper.empty().append(this.$chat_space);
		}

		destroy() {
			this.ticket += 1;
			this.$chat_space.remove();
		}
	}

	/* ------------------------------------------------------------------ the chat list */
	class ChatList {
		constructor(opts) {
			this.$wrapper = opts.$wrapper;
			this.$space_wrapper = opts.$space_wrapper || opts.$wrapper;
			this.is_page = Boolean(opts.$space_wrapper);
			this.on_layout = opts.on_layout || function () {};
			this.rooms = [];
			this.chat_rooms = [];
			this.search = "";
			this.done = false;
			this.chat_space = null;
			this.setup();
			hub.lists.push(this);
		}

		setup() {
			this.$chat_list = el("div", "chat-list");
			const $icons = el("div", "chat-list-icons")
				.append(el("div", "add-room").attr("title", t("New Chat Room")).append(icon("users", "md")))
				.append(el("div", "user-settings").attr("title", t("Settings")).append(icon("setting-gear", "md")));
			el("div", "chat-list-header").append(el("h3", null, t("Chats")), $icons).appendTo(this.$chat_list);
			this.$search = el("input", "form-control chat-search-box").attr({ type: "search", placeholder: t("Search conversation"), dir: "auto" });
			el("div", "chat-search")
				.append(el("div", "input-group").append(this.$search, el("span", "search-icon").append(icon("search", "sm"))))
				.appendTo(this.$chat_list);
			this.$chat_rooms_container = el("div", "chat-rooms-container").appendTo(this.$chat_list);

			let timer = null;
			this.$search.on("input", () => {
				clearTimeout(timer);
				timer = setTimeout(() => {
					this.search = (this.$search.val() || "").trim();
					this.load("reset");
				}, 400);
			});
			$icons.find(".add-room").on("click", () => {
				if (!this.chat_add_room_modal) this.chat_add_room_modal = new ChatAddRoom({ chat_list: this });
				this.chat_add_room_modal.show();
			});
			$icons.find(".user-settings").on("click", () => {
				if (!this.chat_user_settings) this.chat_user_settings = new ChatUserSettings();
				this.chat_user_settings.show();
			});
		}

		is_visible() {
			return this.$chat_list.is(":visible") || Boolean(this.chat_space && this.chat_space.$chat_space.is(":visible"));
		}

		is_showing(number) {
			return Boolean(this.chat_space && this.chat_space.profile.number === number && this.chat_space.$chat_space.is(":visible"));
		}

		find_room(number) {
			return this.chat_rooms.find((room) => room.profile.number === number);
		}

		// mode "reset": a new list. "more": the next page. "refresh": the newest page, merged into the loaded list.
		load(mode) {
			const search = this.search;
			const start = mode === "more" ? this.rooms.length : 0;
			return get("rooms", { search: search, start: start, limit: PAGE }).then(
				(res) => {
					if (search !== this.search || !res) return;
					const rows = res.rooms || [];
					const fresh = new Set(rows.map((room) => room.number));
					this.rooms = (mode === "reset" ? [] : this.rooms.filter((room) => !fresh.has(room.number))).concat(rows);
					this.rooms.sort((a, b) => (a.last_at < b.last_at ? 1 : a.last_at > b.last_at ? -1 : a.number < b.number ? -1 : 1));
					if (mode !== "refresh") this.done = rows.length < PAGE;
					hub.set_unread(res.unread);
					this.render_messages();
				},
				() => {
					if (mode !== "refresh") frappe.msgprint({ title: t("Error"), message: t("Something went wrong. Please refresh and try again.") });
				}
			);
		}

		refresh() {
			const tasks = [this.load("refresh")];
			if (this.chat_space && this.chat_space.$chat_space.is(":visible")) tasks.push(this.chat_space.refresh());
			return Promise.all(tasks);
		}

		on_status(res) {
			if (this.is_showing(res.number)) this.chat_space.refresh();
		}

		render_messages() {
			this.$chat_rooms_container.empty();
			this.chat_rooms = this.rooms.map((room) => new ChatRoom({ chat_list: this, element: room }));
			if (!this.chat_rooms.length) el("div", "chat-empty", t("No chats")).appendTo(this.$chat_rooms_container);
			this.chat_rooms.forEach((room) => this.$chat_rooms_container.append(room.$chat_room));
			if (!this.done) {
				el("div", "chat-empty")
					.append(el("button", "btn btn-default btn-xs", t("More chats")).on("click", () => this.load("more")))
					.appendTo(this.$chat_rooms_container);
			}
		}

		open_room(room) {
			this.open_profile(room.profile);
		}

		open_number(number, name) {
			const room = this.find_room(number);
			this.open_profile(room ? room.profile : { number: number, name: name || "", is_read: 1 });
		}

		open_profile(profile) {
			if (this.chat_space) this.chat_space.destroy();
			if (!this.is_page) this.$chat_list.detach();
			this.chat_space = new ChatSpace({ $wrapper: this.$space_wrapper, chat_list: this, profile: profile });
			this.chat_rooms.forEach((room) => room.$chat_room.toggleClass("active", room.profile.number === profile.number));
			this.on_layout(true);
		}

		close_space() {
			if (this.chat_space) this.chat_space.destroy();
			this.chat_space = null;
			this.on_layout(false);
			if (this.is_page) {
				new ChatWelcome({ $wrapper: this.$space_wrapper }).render();
				this.chat_rooms.forEach((room) => room.$chat_room.removeClass("active"));
			} else {
				this.render();
			}
			this.load("refresh");
		}

		render() {
			this.$wrapper.empty().append(this.$chat_list);
		}
	}

	/* ------------------------------------------------------------------ the floating widget */
	class Chat {
		constructor(settings) {
			this.is_open = false;
			this.$app_element = el("div", "chat-app");
			this.$chat_container = el("div", "chat-container");
			this.$chat_element = el("div", "chat-element").hide();
			el("span", "chat-cross-button").append(icon("close", "lg")).appendTo(this.$chat_element);
			this.$chat_element.append(this.$chat_container).appendTo(this.$app_element);
			$("body").append(this.$app_element);
			this.chat_bubble = new ChatBubble(this);
			this.chat_bubble.render();
			this.chat_list = new ChatList({ $wrapper: this.$chat_container });
			this.chat_list.render();
			this.chat_list.load("reset");
			$(document).on("mouseup", (event) => {
				if (this.is_open && this.should_close(event)) this.chat_bubble.change_bubble();
			});
		}

		show_chat_widget() {
			this.is_open = true;
			this.$chat_element.fadeIn(250);
			this.chat_list.refresh();
			if (this.chat_list.chat_space) scroll_to_bottom(this.chat_list.chat_space.$chat_space_container);
		}

		hide_chat_widget() {
			this.is_open = false;
			this.$chat_element.fadeOut(300);
		}

		should_close(event) {
			return [".chat-app", ".navbar", ".modal", ".modal-backdrop", "#alert-container"].every((selector) => {
				const $area = $(selector);
				return !$area.is(event.target) && $area.has(event.target).length === 0;
			});
		}
	}

	/* ------------------------------------------------------------------ start */
	frappe.provide("frappe.WhatsAppChat");
	let ready = null;

	// Resolves with the settings for a user who holds the owner role, else with null.
	// For a user without the role there is no request to the server and no element on the page.
	frappe.WhatsAppChat.ready = function () {
		if (ready) return ready;
		const roles = frappe.user_roles || (frappe.boot && frappe.boot.user && frappe.boot.user.roles) || [];
		if (!roles.includes(ROLE)) {
			ready = Promise.resolve(null);
			return ready;
		}
		ready = get("settings").then(
			(res) => {
				if (!res || !res.enabled) return null;
				frappe.WhatsAppChat.settings = { user: res.user_settings || {}, window_hours: res.window_hours, text_max: res.text_max, accept: res.accept };
				hub.start();
				return res;
			},
			() => null
		);
		return ready;
	};

	// The inbox page: the same list and the same chat, side by side. Resolves with null for a user without the role.
	frappe.WhatsAppChat.mount_page = function ($parent) {
		return frappe.WhatsAppChat.ready().then((allowed) => {
			if (!allowed) return null;
			const $root = el("div", "chat-page").appendTo($parent);
			const $side = el("div", "chat-page-side").appendTo($root);
			const $main = el("div", "chat-page-main").appendTo($root);
			const list = new ChatList({ $wrapper: $side, $space_wrapper: $main, on_layout: (open) => $root.toggleClass("open", open) });
			list.render();
			new ChatWelcome({ $wrapper: $main }).render();
			list.load("reset");
			return list;
		});
	};

	$(function () {
		if (!("desk" in frappe) && !frappe.boot) return;
		frappe.WhatsAppChat.ready().then((allowed) => {
			// Administrator gets no realtime event (see owner_users), so it gets no bubble; the inbox page still opens.
			if (allowed && frappe.session.user !== "Administrator" && !frappe.WhatsAppChat.app) frappe.WhatsAppChat.app = new Chat();
		});
	});
})();
