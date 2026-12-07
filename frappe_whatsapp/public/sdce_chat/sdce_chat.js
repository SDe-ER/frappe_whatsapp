// SDCE WhatsApp chat (DEC-20261207-005): the Desk launcher and the inbox page. Written for this app.
// Rules: nothing is drawn and no server method is called for a user without the owner role. Every text from a
// message goes into the page as text, never as markup. The server checks every request again.
(function () {
	"use strict";

	const ROLE = "SDCE WhatsApp Owner";
	const METHOD = "frappe_whatsapp.utils.chat.";
	const INBOX_ROUTE = "whatsapp-inbox";
	const PAGE = 50;
	const TAB_LIMIT = 200;
	const JUMP_PAGES = 40;
	const SINGLE_WIDTH = 760;
	const REFRESH_MS = 60000;
	const VIEWABLE = ["image", "video"];
	const URL_PATTERN = /(https?:\/\/[^\s<>"']+)/gi;
	const SYSTEM_TEXT = /^\[(unsupported message|media not available)/i;
	const COLORS = ["#00a884", "#3b8dd0", "#7f66ff", "#ff7a59", "#c79a12", "#d9539f", "#5e8c61", "#c0504d", "#8d6e63", "#4f9aa8"];
	const EMOJI = (
		"😀 😃 😄 😁 😅 😂 🙂 😉 😊 😍 😘 😎 🤔 😐 😴 😢 😭 😡 👍 👎 👌 🙏 👏 💪 🤝 ✌️ 👋 ❤️ 💚 💯 ✅ ❌ ⚠️ ❓ ⏰ 📅 📌 📍 📎 📄 📷 🎥 " +
		"📞 💬 💰 🧾 🚚 🚜 🏗️ 🧱 ⛽ 🔧 ⚙️ 🛠️ 🌙 ☀️ 🌧️ 🎉"
	).split(" ");

	const ICONS = {
		search: "M11 4a7 7 0 1 0 0 14a7 7 0 0 0 0-14zM16.5 16.5L21 21",
		back: "M19 12H5M11 6l-6 6 6 6",
		close: "M6 6l12 12M18 6L6 18",
		more: "M12 5v.2M12 12v.2M12 19v.2",
		refresh: "M20 11a8 8 0 1 0-2.3 6.3M20 4v7h-7",
		emoji: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18zM8.5 14.5a4.5 4.5 0 0 0 7 0M9 9.5v.5M15 9.5v.5",
		attach: "M20 11.5l-8.2 8.2a5 5 0 0 1-7.1-7.1l8.6-8.6a3.5 3.5 0 0 1 5 5l-8.6 8.6a2 2 0 0 1-2.9-2.9l7.8-7.7",
		mic: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3",
		send: "M4 20l17-8L4 4l-.5 6.2L14 12 3.5 13.8z",
		tick1: "M5 12.5l4.5 4.5L19 7.5",
		tick2: "M2.5 12.5L7 17l9.5-9.5M11.5 16l1 1L22 7.5",
		clock: "M12 4a8 8 0 1 0 0 16a8 8 0 0 0 0-16zM12 8v4l2.5 2",
		alert: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18zM12 7.5v5.5M12 16.2v.3",
		doc: "M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6",
		image: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15.5 9.5v.1",
		video: "M4 6h11v12H4zM15 10l5-3v10l-5-3",
		play: "M8 5v14l11-7z",
		pause: "M7 5h4v14H7zM13 5h4v14h-4z",
		reply: "M10 8l-5 5 5 5M5 13h8a6 6 0 0 1 6 6",
		download: "M12 4v11M7 10.5l5 5 5-5M5 20h14",
		next: "M9 5l7 7-7 7",
		previous: "M15 5l-7 7 7 7",
		link: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
		block: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18zM5.7 5.7l12.6 12.6",
		chat: "M4 5h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-9l-5 4v-4H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zM8 9.5h8M8 13h5",
		expand: "M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7",
		template: "M4 4h16v6H4zM4 14h7v6H4zM15 15h5M15 19h5",
		pin: "M12 21s7-6.2 7-11a7 7 0 0 0-14 0c0 4.8 7 11 7 11zM12 8a2 2 0 1 0 0 4a2 2 0 0 0 0-4z",
		person: "M12 4a4 4 0 1 0 0 8a4 4 0 0 0 0-8zM4 20a8 8 0 0 1 16 0",
		bell: "M6 16v-5a6 6 0 0 1 12 0v5l2 2H4zM10 20a2 2 0 0 0 4 0",
	};
	const SOLID = ["send", "play", "pause"];

	const TEXT = {
		ar: {
			title: "واتساب", search: "ابحث عن محادثة أو رسالة", all: "الكل", unread: "غير مقروءة", media: "بها وسائط",
			none: "لا توجد محادثات", loading: "جارٍ التحميل…", today: "اليوم", yesterday: "أمس", you: "أنت",
			welcome: "واتساب شمس دبي", welcomeText: "اختر محادثة من القائمة لعرض الرسائل. الإرسال متاح فقط خلال 24 ساعة من آخر رسالة للعميل.",
			type: "اكتب رسالة", emoji: "رموز تعبيرية", attach: "إرفاق", send: "إرسال", audio: "إرسال ملف صوتي", back: "رجوع",
			close: "إغلاق", refresh: "تحديث", menu: "القائمة", openFull: "فتح صندوق الوارد الكامل", older: "رسائل أقدم",
			photos: "صور وفيديو", document: "مستند", template: "قالب رسالة", templateOff: "غير مفعّل: يحتاج وسيلة دفع في Meta",
			closedTitle: "انتهت مهلة الرد المجاني (24 ساعة)",
			closedText: "واتساب يسمح بالرسائل الحرة خلال 24 ساعة فقط من آخر رسالة للعميل. بعدها يلزم قالب معتمد.",
			openUntil: "الرد متاح حتى {0}", tomorrow: "غدًا", caption: "أضف تعليقًا", badType: "هذا النوع من الملفات لا يُرسل على واتساب",
			retry: "إعادة المحاولة", failed: "لم تُرسل", edited: "معدّلة", reply: "رد", cancel: "إلغاء",
			image: "صورة", video: "فيديو", voice: "رسالة صوتية", file: "مستند", location: "موقع", contact: "جهة اتصال",
			reaction: "تفاعل", sticker: "ملصق", message: "رسالة", noMedia: "الوسائط غير متاحة", pendingMedia: "جارٍ تحميل الوسائط",
			unsupported: "رسالة غير مدعومة", info: "معلومات جهة الاتصال", first: "أول رسالة", last: "آخر رسالة",
			count: "عدد الرسائل", window: "نافذة الرد", windowOpen: "مفتوحة حتى {0}", windowClosed: "مغلقة",
			linked: "مرتبط في ERP", noLinked: "لا يوجد سجل بهذا الرقم", searchChat: "بحث داخل المحادثة", noHits: "لا توجد نتائج",
			tabMedia: "الوسائط", tabDocs: "المستندات", tabLinks: "الروابط", nothing: "لا يوجد", download: "تنزيل الأصل",
			previous: "السابق", next: "التالي", tone: "صوت الرسائل", alerts: "تنبيه الرسائل الجديدة", on: "مفعّل", off: "متوقف",
			newMessage: "رسالة واتساب جديدة", sendFailed: "تعذّر الإرسال", of: "{0} من {1}", busy: "انتظر حتى ينتهي الإرسال الحالي",
		},
		en: {
			title: "WhatsApp", search: "Search a chat or a message", all: "All", unread: "Unread", media: "With media",
			none: "No chats", loading: "Loading…", today: "Today", yesterday: "Yesterday", you: "You",
			welcome: "SDCE WhatsApp", welcomeText: "Select a chat to read it. Sending is possible only within 24 hours of the customer's last message.",
			type: "Type a message", emoji: "Emoji", attach: "Attach", send: "Send", audio: "Send an audio file", back: "Back",
			close: "Close", refresh: "Refresh", menu: "Menu", openFull: "Open the full inbox", older: "Older messages",
			photos: "Photos and videos", document: "Document", template: "Message template", templateOff: "Off: needs a payment method in Meta",
			closedTitle: "The free reply time (24 hours) is over",
			closedText: "WhatsApp allows free messages only within 24 hours of the customer's last message. After that an approved template is needed.",
			openUntil: "You can reply until {0}", tomorrow: "tomorrow", caption: "Add a caption", badType: "This file type cannot be sent on WhatsApp",
			retry: "Try again", failed: "Not sent", edited: "Edited", reply: "Reply", cancel: "Cancel",
			image: "Photo", video: "Video", voice: "Voice message", file: "Document", location: "Location", contact: "Contact",
			reaction: "Reaction", sticker: "Sticker", message: "Message", noMedia: "Media not available", pendingMedia: "Media is downloading",
			unsupported: "Unsupported message", info: "Contact info", first: "First message", last: "Last message",
			count: "Messages", window: "Reply window", windowOpen: "Open until {0}", windowClosed: "Closed",
			linked: "Linked in ERP", noLinked: "No record with this number", searchChat: "Search in this chat", noHits: "No results",
			tabMedia: "Media", tabDocs: "Docs", tabLinks: "Links", nothing: "Nothing here", download: "Download original",
			previous: "Previous", next: "Next", tone: "Message sound", alerts: "New message alert", on: "On", off: "Off",
			newMessage: "New WhatsApp message", sendFailed: "The message was not sent", of: "{0} of {1}", busy: "Wait until the current message is sent",
		},
	};

	const lang = () => (((window.frappe && frappe.boot && frappe.boot.lang) || "ar").startsWith("ar") ? "ar" : "en");
	const t = (key, ...values) => (TEXT[lang()][key] || key).replace(/\{(\d)\}/g, (_match, index) => values[+index]);
	const direction = () => document.documentElement.getAttribute("dir") || (lang() === "ar" ? "rtl" : "ltr");

	// ------------------------------------------------------------------ small tools
	function el(tag, props, ...kids) {
		const node = document.createElement(tag);
		Object.entries(props || {}).forEach(([key, value]) => {
			if (value == null || value === false) return;
			if (key === "class") node.className = value;
			else if (key === "text") node.textContent = value;
			else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
			else node.setAttribute(key, value === true ? "" : value);
		});
		kids.flat().forEach((kid) => kid != null && kid !== false && node.append(kid));
		return node;
	}

	function icon(name) {
		const space = "http://www.w3.org/2000/svg";
		const svg = document.createElementNS(space, "svg");
		const path = document.createElementNS(space, "path");
		const solid = SOLID.includes(name);
		svg.setAttribute("viewBox", "0 0 24 24");
		svg.setAttribute("aria-hidden", "true");
		svg.setAttribute("fill", solid ? "currentColor" : "none");
		if (!solid) {
			svg.setAttribute("stroke", "currentColor");
			svg.setAttribute("stroke-width", name === "more" ? "3" : "1.9");
			svg.setAttribute("stroke-linecap", "round");
			svg.setAttribute("stroke-linejoin", "round");
		}
		path.setAttribute("d", ICONS[name]);
		svg.append(path);
		return svg;
	}

	const iconButton = (name, title, onclick, extra) =>
		el("button", { type: "button", class: "sdwa-icon" + (extra ? " " + extra : ""), title: title, "aria-label": title, onclick: onclick }, icon(name));

	const pad = (value) => String(value).padStart(2, "0");
	function toDate(value) {
		const match = /^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)(?::(\d\d))?/.exec(String(value || ""));
		return match ? new Date(+match[1], match[2] - 1, +match[3], +match[4], +match[5], +(match[6] || 0)) : null;
	}
	const clock = (date) => (date ? pad(date.getHours()) + ":" + pad(date.getMinutes()) : "");
	const dayKey = (date) => date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate());
	const plainDate = (date) => pad(date.getDate()) + "/" + pad(date.getMonth() + 1) + "/" + date.getFullYear();
	function daysAgo(date) {
		const now = new Date();
		return Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - new Date(date.getFullYear(), date.getMonth(), date.getDate())) / 86400000);
	}
	function dayLabel(date) {
		const days = daysAgo(date);
		if (days === 0) return t("today");
		if (days === 1) return t("yesterday");
		if (days > 1 && days < 7) return date.toLocaleDateString(lang(), { weekday: "long" });
		return plainDate(date);
	}
	function listTime(value) {
		const date = toDate(value);
		if (!date) return "";
		const days = daysAgo(date);
		return days === 0 ? clock(date) : days === 1 ? t("yesterday") : plainDate(date);
	}
	const fullTime = (value) => {
		const date = toDate(value);
		return date ? plainDate(date) + " " + clock(date) : "";
	};
	function windowTime(value) {
		const date = toDate(value);
		if (!date) return "";
		return clock(date) + (daysAgo(date) < 0 ? " (" + t("tomorrow") + ")" : "");
	}
	const showNumber = (number) => "+" + number;

	function avatar(name, number, size) {
		let sum = 0;
		String(number || name || "").split("").forEach((character) => (sum = (sum * 31 + character.charCodeAt(0)) % 9973));
		const words = String(name || "").trim().split(/\s+/).filter(Boolean);
		const initials = words.slice(0, 2).map((word) => Array.from(word)[0]).join(/[؀-ۿ]/.test(name || "") ? "‌" : "").toUpperCase();
		return el("span", { class: "sdwa-avatar" + (size ? " is-" + size : ""), style: "background:" + COLORS[sum % COLORS.length] }, initials || icon("person"));
	}

	const KINDS = new Map([
		["image", ["image", "image"]], ["video", ["video", "video"]], ["audio", ["mic", "voice"]], ["document", ["doc", "file"]],
		["location", ["pin", "location"]], ["contact", ["person", "contact"]], ["reaction", ["emoji", "reaction"]],
	]);
	function kindOf(type, mime) {
		if (type === "image" && /webp/i.test(mime || "")) return ["image", t("sticker")];
		const kind = KINDS.get(type);
		return kind ? [kind[0], t(kind[1])] : [null, ""];
	}

	// What the chat list and a quoted block show for a message: an icon and one line of text.
	function summary(type, text, fileName) {
		const [name, label] = kindOf(type);
		const clean = SYSTEM_TEXT.test(text || "") ? t("noMedia") : (text || "").replace(/\s+/g, " ").trim();
		return { icon: SYSTEM_TEXT.test(text || "") ? "block" : name, text: type === "reaction" ? label + " " + clean : clean || fileName || label || "" };
	}

	function tick(status) {
		const value = String(status || "").toLowerCase();
		if (["read", "played", "marked as read"].includes(value)) return ["tick2", "is-read"];
		if (value === "delivered") return ["tick2", ""];
		if (["sent", "success", "accepted"].includes(value)) return ["tick1", ""];
		if (["sending", "pending", "unconfirmed"].includes(value)) return ["clock", ""];
		if (["failed", "error"].includes(value)) return ["alert", "is-failed"];
		return null;
	}

	function linkify(text, parent) {
		String(text).split(URL_PATTERN).forEach((part, index) => {
			if (index % 2) parent.append(el("a", { href: part, target: "_blank", rel: "noopener noreferrer nofollow", text: part }));
			else if (part) parent.append(document.createTextNode(part));
		});
		return parent;
	}

	const escapeText = (text) => (frappe.utils && frappe.utils.escape_html ? frappe.utils.escape_html(String(text)) : "");
	const alertUser = (text, indicator) => frappe.show_alert && frappe.show_alert({ message: escapeText(text), indicator: indicator || "red" });
	const sound = (name) => frappe.utils && frappe.utils.play_sound && frappe.utils.play_sound(name);

	// ------------------------------------------------------------------ server
	const get = (method, args) => frappe.call({ method: METHOD + method, type: "GET", args: args || {} }).then((r) => r.message);
	const post = (method, args) => frappe.call({ method: METHOD + method, type: "POST", args: args || {} }).then((r) => r.message);
	function upload(method, fields, file) {
		const form = new FormData();
		Object.entries(fields).forEach(([key, value]) => value != null && value !== "" && form.append(key, value));
		if (file) form.append("file", file, file.name);
		return fetch("/api/method/" + METHOD + method, {
			method: "POST", body: form, credentials: "same-origin",
			headers: { Accept: "application/json", "X-Frappe-CSRF-Token": frappe.csrf_token },
		}).then((response) =>
			response.json().catch(() => ({})).then((body) => {
				if (response.ok) return body.message || {};
				let reason = "";
				try {
					reason = JSON.parse(JSON.parse(body._server_messages)[0]).message;
				} catch (error) {
					reason = "";
				}
				const holder = el("div", { text: "" });
				holder.textContent = String(reason || "HTTP " + response.status).replace(/<[^>]*>/g, "");
				return { ok: false, error: holder.textContent };
			})
		);
	}

	const hub = { apps: new Set(), launcher: null, settings: null };
	const isOwner = () => {
		const roles = frappe.user_roles || (frappe.boot && frappe.boot.user && frappe.boot.user.roles) || [];
		return roles.includes(ROLE) && frappe.session && frappe.session.user !== "Administrator";
	};

	// ------------------------------------------------------------------ the chat window
	class ChatApp {
		constructor(parent, options) {
			this.options = options || {};
			this.rooms = [];
			this.rows = [];
			this.search = "";
			this.only = "";
			this.chat = null;
			this.reply = null;
			this.moreRooms = false;
			this.moreRows = false;
			this.root = el("div", { class: "sdwa", dir: direction() });
			this.build();
			parent.append(this.root);
			if (window.ResizeObserver) new ResizeObserver(() => this.fit()).observe(this.root);
			this.fit();
			hub.apps.add(this);
			this.loadRooms(true);
		}

		fit() {
			this.root.classList.toggle("is-single", !!this.options.popup || this.root.clientWidth < SINGLE_WIDTH);
		}

		visible() {
			return !document.hidden && this.root.offsetParent !== null;
		}

		// ---------------------------------------------------------------- side column
		build() {
			const me = (hub.settings && hub.settings.user) || "";
			this.input = el("input", { type: "search", placeholder: t("search"), "aria-label": t("search"), oninput: () => this.onSearch() });
			this.list = el("div", { class: "sdwa-list", onscroll: () => this.onListScroll() });
			this.chips = el("div", { class: "sdwa-chips" }, [["", "all"], ["unread", "unread"], ["media", "media"]].map(([value, label]) =>
				el("button", { type: "button", class: "sdwa-chip" + (value === this.only ? " is-on" : ""), "data-only": value, text: t(label), onclick: () => this.setFilter(value) })
			));
			this.sideBar = el("div", { class: "sdwa-bar" },
				avatar(me, me, "sm"),
				el("div", { class: "sdwa-bar-title", text: t("title") }),
				this.options.popup && iconButton("expand", t("openFull"), () => this.openFull()),
				iconButton("more", t("menu"), (event) => this.settingsMenu(event)),
				this.options.popup && iconButton("close", t("close"), () => this.options.onclose && this.options.onclose())
			);
			this.main = el("div", { class: "sdwa-main" });
			this.root.append(
				el("div", { class: "sdwa-side" }, this.sideBar, el("div", { class: "sdwa-search" }, el("label", {}, icon("search"), this.input)), this.chips, this.list),
				this.main
			);
			this.showWelcome();
			this.root.addEventListener("click", (event) => {
				if (this.pop && !this.pop.contains(event.target) && !event.target.closest("[data-pop]")) this.closePop();
			});
		}

		showWelcome() {
			this.chat = null;
			this.root.classList.remove("is-chat");
			this.main.replaceChildren(el("div", { class: "sdwa-welcome" }, icon("chat"), el("h2", { text: t("welcome") }), el("p", { text: t("welcomeText") })));
		}

		openFull() {
			if (this.options.onclose) this.options.onclose();
			frappe.set_route(INBOX_ROUTE);
		}

		settingsMenu(event) {
			const current = Object.assign({ enable_message_tone: 1, enable_notifications: 1 }, hub.settings && hub.settings.user_settings);
			const toggle = (key, label, iconName) =>
				el("button", { type: "button", onclick: () => {
					current[key] = current[key] ? 0 : 1;
					post("save_settings", current).then((saved) => {
						hub.settings.user_settings = saved || current;
						this.closePop();
					});
				} }, icon(iconName), el("span", {}, label, el("small", { text: current[key] ? t("on") : t("off") })));
			this.openPop(this.sideBar, el("div", { class: "sdwa-menu" },
				toggle("enable_message_tone", t("tone"), "bell"),
				toggle("enable_notifications", t("alerts"), "chat"),
				el("button", { type: "button", onclick: () => { this.closePop(); this.refresh(); } }, icon("refresh"), el("span", { text: t("refresh") }))
			), event);
		}

		openPop(anchor, content, event) {
			this.closePop();
			if (event) event.currentTarget.setAttribute("data-pop", "");
			this.pop = el("div", { class: "sdwa-pop" }, content);
			anchor.append(this.pop);
		}

		closePop() {
			if (this.pop) this.pop.remove();
			this.pop = null;
		}

		onSearch() {
			clearTimeout(this.searchTimer);
			this.searchTimer = setTimeout(() => {
				this.search = this.input.value.trim();
				this.loadRooms(true);
			}, 300);
		}

		setFilter(value) {
			this.only = value;
			this.chips.querySelectorAll(".sdwa-chip").forEach((chip) => chip.classList.toggle("is-on", chip.getAttribute("data-only") === value));
			this.loadRooms(true);
		}

		onListScroll() {
			if (this.moreRooms && !this.loadingRooms && this.list.scrollTop + this.list.clientHeight > this.list.scrollHeight - 200) this.loadRooms(false);
		}

		refresh() {
			this.loadRooms(true);
			if (this.chat) this.loadLatest();
		}

		loadRooms(reset) {
			const ticket = (this.roomTicket = (this.roomTicket || 0) + 1);
			const start = reset ? 0 : this.rooms.length;
			this.loadingRooms = true;
			return get("rooms", { search: this.search, only: this.only, start: start, limit: reset ? Math.max(PAGE, this.rooms.length) : PAGE })
				.then((result) => {
					if (ticket !== this.roomTicket) return;
					const rooms = (result && result.rooms) || [];
					this.rooms = reset ? rooms : this.rooms.concat(rooms);
					this.moreRooms = rooms.length >= PAGE;
					if (hub.launcher) hub.launcher.setUnread(result ? result.unread : 0);
					this.renderRooms();
				})
				.catch(() => {})
				.then(() => (this.loadingRooms = false));
		}

		renderRooms() {
			if (!this.rooms.length) return this.list.replaceChildren(el("div", { class: "sdwa-empty", text: t("none") }));
			this.list.replaceChildren(...this.rooms.map((room) => this.roomRow(room)));
		}

		roomRow(room) {
			const last = summary(room.last_content_type, room.last_message);
			const mark = room.last_type === "Outgoing" ? tick(room.last_status) : null;
			const unread = !room.is_read;
			return el("button", {
				type: "button", class: "sdwa-row" + (unread ? " is-unread" : "") + (this.chat && this.chat.number === room.number ? " is-open" : ""),
				"data-number": room.number, onclick: () => this.openChat(room),
			},
				avatar(room.name, room.number),
				el("div", { class: "sdwa-row-main" },
					el("div", { class: "sdwa-row-top" },
						el("span", { class: "sdwa-row-name" }, el("bdi", { text: room.name || showNumber(room.number) })),
						el("span", { class: "sdwa-row-time", text: listTime(room.last_at) })
					),
					el("div", { class: "sdwa-row-bottom" },
						el("div", { class: "sdwa-row-last" },
							mark && el("span", { class: "sdwa-tick " + mark[1] }, icon(mark[0])),
							last.icon && icon(last.icon),
							el("span", { text: last.text })
						),
						unread && el("span", { class: "sdwa-badge", text: String(room.unread || 1) })
					)
				)
			);
		}

		// ---------------------------------------------------------------- one chat
		openChat(room) {
			this.chat = { number: room.number, name: room.name || "", window: room.window || { open: false } };
			this.rows = [];
			this.reply = null;
			this.moreRows = false;
			this.root.classList.add("is-chat");
			this.list.querySelectorAll(".sdwa-row").forEach((row) => row.classList.toggle("is-open", row.getAttribute("data-number") === room.number));
			this.msgs = el("div", { class: "sdwa-msgs", onscroll: () => this.onMsgScroll() });
			this.foot = el("div", { class: "sdwa-foot" });
			const title = this.chat.name || showNumber(room.number);
			this.main.replaceChildren(
				el("div", { class: "sdwa-bar sdwa-head", onclick: (event) => !event.target.closest("button") && this.openInfo() },
					iconButton("back", t("back"), () => this.showWelcome(), "sdwa-back sdwa-flip"),
					avatar(this.chat.name, room.number, "sm"),
					el("div", { class: "sdwa-head-main" },
						el("div", { class: "sdwa-head-name" }, el("bdi", { text: title })),
						this.chat.name && el("div", { class: "sdwa-head-sub" }, el("bdi", { text: showNumber(room.number) }))
					),
					iconButton("search", t("searchChat"), () => this.openInfo(true))
				),
				el("div", { class: "sdwa-wall" }, this.msgs),
				this.foot
			);
			this.msgs.append(el("div", { class: "sdwa-note", text: t("loading") }));
			this.renderFoot();
			this.loadLatest(true);
		}

		loadLatest(first) {
			const chat = this.chat;
			if (!chat) return Promise.resolve();
			return get("messages", { number: chat.number, limit: PAGE }).then((result) => {
				if (this.chat !== chat || !result) return;
				const fresh = (result.messages || []).slice().reverse();
				const known = new Set(fresh.map((row) => row.name));
				const atBottom = first || this.msgs.scrollHeight - this.msgs.scrollTop - this.msgs.clientHeight < 120;
				if (first) this.moreRows = fresh.length >= PAGE;
				this.rows = this.rows.filter((row) => !row.local && !known.has(row.name)).concat(fresh);
				const changed = !chat.window || chat.window.open !== result.window.open || chat.window.ends_at !== result.window.ends_at;
				chat.window = result.window;
				this.renderMessages();
				if (atBottom) this.msgs.scrollTop = this.msgs.scrollHeight;
				if (changed || first) this.renderFoot();
				this.markRead();
			}).catch(() => {});
		}

		loadOlder() {
			const chat = this.chat;
			if (!chat || this.loadingRows || !this.moreRows) return Promise.resolve();
			this.loadingRows = true;
			return get("messages", { number: chat.number, start: this.rows.filter((row) => !row.local).length, limit: PAGE }).then((result) => {
				if (this.chat !== chat || !result) return;
				const older = (result.messages || []).slice().reverse();
				const known = new Set(this.rows.map((row) => row.name));
				this.moreRows = older.length >= PAGE;
				const height = this.msgs.scrollHeight;
				this.rows = older.filter((row) => !known.has(row.name)).concat(this.rows);
				this.renderMessages();
				this.msgs.scrollTop += this.msgs.scrollHeight - height;
			}).catch(() => {}).then(() => (this.loadingRows = false));
		}

		onMsgScroll() {
			if (this.msgs.scrollTop < 120) this.loadOlder();
		}

		markRead() {
			const chat = this.chat;
			if (!chat || !this.visible()) return;
			const room = this.rooms.find((row) => row.number === chat.number);
			const incoming = this.rows.filter((row) => row.type === "Incoming");
			const newest = incoming.length ? incoming[incoming.length - 1].at : "";
			// The cached chat list can be older than the messages: a newer incoming message always needs a new mark.
			const known = chat.readThrough === undefined ? !!(room && room.is_read) : chat.readThrough === newest;
			chat.readThrough = newest;
			if (known) return;
			post("mark_read", { number: chat.number }).then(() => hub.apps.forEach((app) => app.loadRooms(true))).catch(() => {});
		}

		renderMessages() {
			const nodes = [];
			let lastDay = null;
			let lastType = null;
			if (this.moreRows) nodes.push(el("button", { type: "button", class: "sdwa-more", text: t("older"), onclick: () => this.loadOlder() }));
			this.rows.forEach((row) => {
				const date = toDate(row.at) || new Date();
				const day = dayKey(date);
				if (day !== lastDay) {
					nodes.push(el("div", { class: "sdwa-day", text: dayLabel(date) }));
					lastType = null;
				}
				nodes.push(this.bubble(row, date, row.type !== lastType));
				lastDay = day;
				lastType = row.type;
			});
			if (!this.rows.length) nodes.push(el("div", { class: "sdwa-note", text: t("nothing") }));
			if (this.playing) this.playing.pause();
			this.msgs.replaceChildren(...nodes);
		}

		bubble(row, date, first) {
			const out = row.type === "Outgoing";
			const text = row.message || "";
			const kind = row.content_type;
			const system = SYSTEM_TEXT.test(text) || String(row.status || "").toLowerCase() === "deleted";
			const missing = !row.attach && ["image", "video", "audio", "document"].includes(kind);
			const bubble = el("div", { class: "sdwa-bubble" });
			if (row.quoted) bubble.append(this.quoteBlock(row.quoted, true));
			if (system || missing) {
				const label = /^\[unsupported/i.test(text) ? t("unsupported") : row.media_status === "Pending" ? t("pendingMedia") : t("noMedia");
				bubble.append(el("div", { class: "sdwa-system" }, icon("block"), el("span", { text: label })));
			} else if (VIEWABLE.includes(kind)) bubble.append(this.photo(row));
			else if (kind === "audio") bubble.append(this.voice(row, out));
			else if (kind === "document") bubble.append(this.docCard(row));
			else if (["location", "contact"].includes(kind)) {
				const [name, label] = kindOf(kind);
				bubble.append(el("div", { class: "sdwa-system" }, icon(name), el("span", { text: label })));
			}
			if (text && !system && !(missing && !text)) bubble.append(linkify(text, el("span", { class: "sdwa-body" })));
			const mark = out ? tick(row.status) : null;
			bubble.append(el("span", { class: "sdwa-meta", title: fullTime(row.at) },
				row.label === "edit" && el("span", { text: t("edited") }),
				el("span", { text: clock(date) }),
				mark && el("span", { class: "sdwa-tick " + mark[1], title: mark[1] === "is-failed" ? t("failed") : null }, icon(mark[0]))
			));
			if (row.can_retry && !row.local) {
				bubble.append(el("div", {}, el("button", { type: "button", class: "sdwa-retry", text: t("retry"), onclick: () => this.retry(row) })));
			}
			if (row.reactions && row.reactions.length) bubble.append(el("span", { class: "sdwa-react", text: row.reactions.join(" ") }));
			const canReply = row.can_reply && this.chat.window && this.chat.window.open;
			return el("div", {
				class: "sdwa-msg" + (out ? " is-out" : "") + (first ? " is-first" : "") + (row.reactions && row.reactions.length ? " has-react" : ""),
				"data-name": row.name,
			}, bubble, canReply && iconButton("reply", t("reply"), () => this.setReply(row), "sdwa-act sdwa-flip"));
		}

		quoteBlock(quoted, jump) {
			const line = summary(quoted.content_type, quoted.message, quoted.media_filename);
			return el("button", { type: "button", class: "sdwa-quote", onclick: jump ? () => this.jumpTo(quoted.name, JUMP_PAGES) : null },
				el("b", { text: quoted.type === "Outgoing" ? t("you") : this.chat.name || showNumber(this.chat.number) }),
				el("span", { text: line.text || t("message") })
			);
		}

		// Scroll to a message; older pages are loaded until it is there.
		jumpTo(name, pages) {
			if (this.jump(name)) return Promise.resolve(true);
			if (!this.moreRows || pages <= 0) return Promise.resolve(false);
			return this.loadOlder().then(() => this.jumpTo(name, pages - 1));
		}

		jump(name) {
			const node = Array.from(this.msgs.children).find((child) => child.getAttribute("data-name") === name);
			if (!node) return false;
			node.scrollIntoView({ block: "center" });
			node.classList.remove("is-flash");
			void node.offsetWidth;
			node.classList.add("is-flash");
			return true;
		}

		photo(row) {
			const open = () => {
				const items = this.rows.filter((item) => item.attach && VIEWABLE.includes(item.content_type));
				openBox(items, items.indexOf(row));
			};
			return mediaTile(row, open);
		}

		docCard(row) {
			return docLink(row);
		}

		voice(row, out) {
			const audio = new Audio();
			audio.preload = "none";
			audio.src = row.attach;
			const time = el("time", { text: "0:00" });
			const range = el("input", { type: "range", min: "0", max: "100", value: "0", "aria-label": t("voice") });
			const button = el("button", { type: "button", "aria-label": t("voice") }, icon("play"));
			const show = (seconds) => (time.textContent = Math.floor(seconds / 60) + ":" + pad(Math.floor(seconds % 60)));
			const setIcon = (name) => button.replaceChildren(icon(name));
			button.addEventListener("click", () => {
				if (!audio.paused) return audio.pause();
				if (this.playing && this.playing !== audio) this.playing.pause();
				this.playing = audio;
				audio.play().catch(() => alertUser(t("noMedia")));
			});
			audio.addEventListener("play", () => setIcon("pause"));
			audio.addEventListener("pause", () => setIcon("play"));
			audio.addEventListener("loadedmetadata", () => isFinite(audio.duration) && show(audio.duration));
			audio.addEventListener("timeupdate", () => {
				show(audio.currentTime);
				if (isFinite(audio.duration) && audio.duration) range.value = String((audio.currentTime / audio.duration) * 100);
			});
			audio.addEventListener("ended", () => {
				range.value = "0";
				if (isFinite(audio.duration)) show(audio.duration);
			});
			range.addEventListener("input", () => {
				if (isFinite(audio.duration) && audio.duration) audio.currentTime = (range.value / 100) * audio.duration;
			});
			const parts = [el("span", { class: "sdwa-voice-mic" }, icon("mic")), button, range, time];
			return el("div", { class: "sdwa-voice" }, out ? parts : parts.slice(1).concat(parts[0]));
		}

		// ---------------------------------------------------------------- composer
		renderFoot() {
			const chat = this.chat;
			if (!chat) return;
			this.closePop();
			if (!chat.window || !chat.window.open) {
				return this.foot.replaceChildren(el("div", { class: "sdwa-closed" },
					el("b", { text: t("closedTitle") }), el("span", { text: t("closedText") }), el("br"),
					el("button", { type: "button", disabled: true, title: t("templateOff"), text: t("template") + " — " + t("templateOff") })
				));
			}
			const settings = hub.settings || {};
			this.hasText = false;
			this.text = el("textarea", { class: "sdwa-text", rows: "1", placeholder: t("type"), "aria-label": t("type"), maxlength: String(settings.text_max || 4096), dir: "auto" });
			this.sendButton = iconButton("mic", t("audio"), () => this.onSendClick(), "sdwa-send");
			this.text.addEventListener("input", () => this.onType());
			this.text.addEventListener("keydown", (event) => {
				if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
					event.preventDefault();
					this.onSendClick(true);
				}
			});
			this.file = el("input", { type: "file", hidden: true, onchange: () => this.onFile() });
			this.foot.replaceChildren(
				this.reply ? el("div", { class: "sdwa-replying" }, this.quoteBlock(this.replyQuote()), iconButton("close", t("cancel"), () => this.setReply(null))) : "",
				el("div", { class: "sdwa-compose" },
					iconButton("emoji", t("emoji"), (event) => this.emojiMenu(event)),
					iconButton("attach", t("attach"), (event) => this.attachMenu(event)),
					this.text, this.sendButton, this.file
				),
				el("div", { class: "sdwa-window", text: t("openUntil", windowTime(chat.window.ends_at)) })
			);
		}

		replyQuote() {
			const row = this.reply;
			return { name: row.name, type: row.type, content_type: row.content_type, message: row.message, media_filename: row.media_filename };
		}

		setReply(row) {
			const draft = this.text ? this.text.value : "";
			this.reply = row;
			this.renderFoot();
			if (this.text) {
				this.text.value = draft;
				this.onType();
				this.text.focus();
			}
		}

		onType() {
			const has = !!this.text.value.trim();
			this.text.style.height = "auto";
			this.text.style.height = Math.min(this.text.scrollHeight, 130) + "px";
			if (has !== this.hasText) {
				this.hasText = has;
				this.sendButton.replaceChildren(icon(has ? "send" : "mic"));
				this.sendButton.title = has ? t("send") : t("audio");
				this.sendButton.classList.toggle("sdwa-flip", has);
			}
		}

		onSendClick(fromKey) {
			const text = this.text.value.trim();
			if (text && this.sending) return alertUser(t("busy"), "orange");
			if (text) return this.send(text, null);
			if (!fromKey) this.pick(((hub.settings || {}).audio_accept || []).join(","));
		}

		emojiMenu(event) {
			this.openPop(this.foot, el("div", { class: "sdwa-emoji" }, EMOJI.map((symbol) =>
				el("button", { type: "button", text: symbol, onclick: () => {
					const at = this.text.selectionStart == null ? this.text.value.length : this.text.selectionStart;
					this.text.value = this.text.value.slice(0, at) + symbol + this.text.value.slice(at);
					this.text.focus();
					this.text.selectionStart = this.text.selectionEnd = at + symbol.length;
					this.onType();
				} })
			)), event);
		}

		attachMenu(event) {
			const accept = (hub.settings || {}).accept || [];
			const photos = accept.filter((extension) => [".jpg", ".jpeg", ".png", ".mp4", ".3gp"].includes(extension));
			const item = (name, label, onclick, note) =>
				el("button", { type: "button", disabled: !onclick, onclick: onclick }, icon(name), el("span", {}, label, note && el("small", { text: note })));
			this.openPop(this.foot, el("div", { class: "sdwa-menu" },
				item("image", t("photos"), () => this.pick(photos.join(","))),
				item("doc", t("document"), () => this.pick(accept.join(","))),
				item("template", t("template"), null, t("templateOff"))
			), event);
		}

		pick(accept) {
			this.closePop();
			this.file.setAttribute("accept", accept);
			this.file.value = "";
			this.file.click();
		}

		onFile() {
			const file = this.file.files && this.file.files[0];
			if (!file) return;
			const extension = "." + file.name.split(".").pop().toLowerCase();
			if (!((hub.settings || {}).accept || []).includes(extension)) return alertUser(t("badType"));
			const isAudio = ((hub.settings || {}).audio_accept || []).includes(extension);
			const address = URL.createObjectURL(file);
			const close = () => {
				URL.revokeObjectURL(address);
				sheet.remove();
			};
			let view = el("div", { class: "sdwa-doc" }, el("span", { class: "sdwa-doc-icon" }, icon(isAudio ? "mic" : "doc")),
				el("span", { class: "sdwa-doc-name" }, el("b", { text: file.name }), el("small", { text: Math.max(1, Math.round(file.size / 1024)) + " KB" })));
			if (file.type.startsWith("image/")) view = el("img", { src: address, alt: "" });
			else if (file.type.startsWith("video/")) view = el("video", { src: address, controls: true });
			const caption = el("textarea", { class: "sdwa-text", rows: "1", placeholder: t("caption"), maxlength: "1024", dir: "auto", hidden: isAudio });
			const go = () => {
				if (this.sending) return alertUser(t("busy"), "orange");
				close();
				this.send(isAudio ? "" : caption.value.trim(), file);
			};
			const sheet = el("div", { class: "sdwa-sheet" },
				el("div", { class: "sdwa-bar" }, iconButton("close", t("cancel"), close), el("div", { class: "sdwa-bar-title", text: file.name })),
				el("div", { class: "sdwa-sheet-body" }, view),
				el("div", { class: "sdwa-compose" }, caption, iconButton("send", t("send"), go, "sdwa-send sdwa-flip"))
			);
			this.main.append(sheet);
			if (!isAudio) caption.focus();
		}

		send(text, file) {
			const chat = this.chat;
			if (!chat || this.sending) return;
			this.sending = true;
			const now = new Date();
			const local = {
				name: "local-" + now.getTime(), local: true, type: "Outgoing", content_type: "text", status: "Sending",
				message: text || (file ? file.name : ""), at: dayKey(now) + " " + clock(now) + ":00",
				quoted: this.reply ? this.replyQuote() : null,
			};
			const replyTo = this.reply ? this.reply.name : null;
			this.rows.push(local);
			this.reply = null;
			this.renderMessages();
			this.msgs.scrollTop = this.msgs.scrollHeight;
			this.renderFoot();
			upload("send", { number: chat.number, message: text, reply_to: replyTo }, file)
				.then((result) => this.afterSend(result))
				.catch(() => this.afterSend({ ok: false, error: "" }))
				.then(() => (this.sending = false));
		}

		afterSend(result) {
			if (result && result.ok) sound("chat-message-send");
			else alertUser(t("sendFailed") + (result && result.error ? ": " + result.error : ""));
			hub.apps.forEach((app) => {
				app.loadRooms(true);
				if (app.chat && this.chat && app.chat.number === this.chat.number) app.loadLatest();
			});
			if (this.text) this.text.focus();
		}

		retry(row) {
			if (this.sending) return;
			this.sending = true;
			row.status = "Sending";
			this.renderMessages();
			post("retry", { name: row.name })
				.then((result) => this.afterSend(result))
				.catch(() => this.afterSend({ ok: false, error: "" }))
				.then(() => (this.sending = false));
		}

		// ---------------------------------------------------------------- contact info
		openInfo(focusSearch) {
			const chat = this.chat;
			if (!chat) return;
			if (this.info) this.info.remove();
			const body = el("div", { class: "sdwa-info-body" }, el("div", { class: "sdwa-empty", text: t("loading") }));
			this.info = el("div", { class: "sdwa-info" },
				el("div", { class: "sdwa-bar" }, iconButton("close", t("close"), () => this.info.remove()), el("div", { class: "sdwa-bar-title", text: t("info") })),
				body
			);
			this.main.append(this.info);
			get("profile", { number: chat.number }).then((profile) => {
				if (this.chat !== chat || !profile || !profile.exists) return body.replaceChildren(el("div", { class: "sdwa-empty", text: t("nothing") }));
				body.replaceChildren(...this.infoCards(profile));
				if (focusSearch) body.querySelector("input").focus();
			}).catch(() => {});
		}

		infoCards(profile) {
			const chat = this.chat;
			const name = profile.name || profile.whatsapp_name || "";
			const fact = (label, value) => [el("dt", { text: label }), el("dd", { text: value })];
			const linked = (profile.linked || []).map((row) =>
				el("div", { class: "sdwa-linkrow" }, icon("link"), el("div", {},
					el("a", { href: frappe.utils.get_form_link ? frappe.utils.get_form_link(row.doctype, row.name) : "#", text: row.title }),
					el("small", { text: __(row.doctype) + " · " + row.name })
				))
			);
			const hits = el("div");
			const search = el("input", { type: "search", placeholder: t("searchChat"), "aria-label": t("searchChat") });
			let timer = null;
			search.addEventListener("input", () => {
				clearTimeout(timer);
				timer = setTimeout(() => {
					const value = search.value.trim();
					if (value.length < 2) return hits.replaceChildren();
					get("messages", { number: chat.number, search: value, limit: PAGE }).then((result) => {
						if (search.value.trim() !== value) return;
						const rows = (result && result.messages) || [];
						hits.replaceChildren(...(rows.length ? rows.map((row) =>
							el("button", { type: "button", class: "sdwa-hit", onclick: () => this.jumpTo(row.name, JUMP_PAGES).then((found) => found && this.root.classList.contains("is-single") && this.info.remove()) },
								el("small", { text: (row.type === "Outgoing" ? t("you") + " · " : "") + fullTime(row.at) }),
								el("span", { class: "sdwa-body", text: summary(row.content_type, row.message, row.media_filename).text })
							)) : [el("div", { class: "sdwa-muted", text: t("noHits") })]));
					}).catch(() => {});
				}, 300);
			});
			const pane = el("div");
			const tabs = el("div", { class: "sdwa-tabs" }, [["media", "tabMedia", profile.media], ["docs", "tabDocs", profile.docs], ["links", "tabLinks", null]].map(([kind, label, count]) =>
				el("button", { type: "button", class: "sdwa-tab", "data-kind": kind, text: t(label) + (count ? " (" + count + ")" : ""), onclick: () => showTab(kind) })
			));
			const showTab = (kind) => {
				tabs.querySelectorAll(".sdwa-tab").forEach((tab) => tab.classList.toggle("is-on", tab.getAttribute("data-kind") === kind));
				pane.replaceChildren(el("div", { class: "sdwa-muted", text: t("loading") }));
				get("chat_media", { number: chat.number, kind: kind, limit: TAB_LIMIT }).then((rows) => {
					if (this.chat !== chat) return;
					rows = rows || [];
					if (!rows.length) return pane.replaceChildren(el("div", { class: "sdwa-muted", text: t("nothing") }));
					if (kind === "media") pane.replaceChildren(el("div", { class: "sdwa-grid" }, rows.map((row, index) => mediaTile(row, () => openBox(rows, index)))));
					else if (kind === "docs") pane.replaceChildren(...rows.map((row) => docLink(row, fullTime(row.at))));
					else pane.replaceChildren(...rows.map((row) =>
						el("div", { class: "sdwa-linkrow" }, icon("link"), el("div", { style: "min-width:0" },
							el("a", { href: row.url, target: "_blank", rel: "noopener noreferrer nofollow", text: row.url }),
							el("small", { text: fullTime(row.at) })
						))));
				}).catch(() => {});
			};
			showTab("media");
			return [
				el("div", { class: "sdwa-card is-top" },
					avatar(name, profile.number, "xl"),
					el("h3", {}, el("bdi", { text: name || showNumber(profile.number) })),
					el("div", { class: "sdwa-muted" }, el("bdi", { text: showNumber(profile.number) })),
					profile.whatsapp_name && profile.whatsapp_name !== name && el("div", { class: "sdwa-muted" }, el("bdi", { text: "~ " + profile.whatsapp_name }))
				),
				el("div", { class: "sdwa-card" }, el("dl", { class: "sdwa-facts" },
					fact(t("first"), fullTime(profile.first_at)), fact(t("last"), fullTime(profile.last_at)), fact(t("count"), String(profile.messages)),
					fact(t("window"), profile.window && profile.window.open ? t("windowOpen", windowTime(profile.window.ends_at)) : t("windowClosed"))
				)),
				el("div", { class: "sdwa-card" }, el("h4", { text: t("linked") }), linked.length ? linked : el("div", { class: "sdwa-muted", text: t("noLinked") })),
				el("div", { class: "sdwa-card" }, el("h4", { text: t("searchChat") }), el("div", { class: "sdwa-search" }, el("label", {}, icon("search"), search)), hits),
				el("div", { class: "sdwa-card" }, tabs, pane),
			];
		}

		// ---------------------------------------------------------------- realtime
		onMessage(event) {
			clearTimeout(this.eventTimer);
			this.eventTimer = setTimeout(() => this.loadRooms(true), 400);
			if (this.chat && event.number === this.chat.number) this.loadLatest();
		}

		onStatus(event) {
			const row = this.rows.find((item) => item.name === event.name);
			if (row && event.status) {
				row.status = event.status;
				const top = this.msgs.scrollTop;
				this.renderMessages();
				this.msgs.scrollTop = top;
			}
			const room = this.rooms.find((item) => item.number === event.number);
			if (room && room.last_type === "Outgoing") this.onMessage({});
		}
	}

	// ------------------------------------------------------------------ shared pieces
	function mediaTile(row, open) {
		const video = row.content_type === "video";
		return el("div", {
			class: "sdwa-photo", role: "button", tabindex: "0", "aria-label": video ? t("video") : t("image"), onclick: open,
			onkeydown: (event) => event.key === "Enter" && open(),
		},
			video ? el("video", { src: row.attach + "#t=0.1", preload: "metadata", muted: true, playsinline: true }) : el("img", { src: row.attach, alt: "", loading: "lazy" }),
			video && el("span", { class: "sdwa-play" }, icon("play"))
		);
	}

	function docLink(row, note) {
		const name = row.media_filename || String(row.attach).split("/").pop();
		return el("a", { class: "sdwa-doc", href: row.attach, download: name, target: "_blank", rel: "noopener" },
			el("span", { class: "sdwa-doc-icon" }, icon("doc")),
			el("span", { class: "sdwa-doc-name" }, el("b", { text: name }), el("small", { text: note || name.split(".").pop() })),
			icon("download")
		);
	}

	// Full-screen viewer. The download link is the stored file itself: the original bytes.
	function openBox(items, index) {
		if (!items.length || index < 0) return;
		const rtl = direction() === "rtl";
		const label = el("span");
		const stage = el("div");
		const caption = el("div", { class: "sdwa-box-cap" });
		const save = el("a", { title: t("download"), "aria-label": t("download"), target: "_blank", rel: "noopener" }, icon("download"));
		const previous = el("button", { type: "button", class: "sdwa-flip", title: t("previous"), "aria-label": t("previous"), onclick: () => show(index - 1) }, icon("previous"));
		const next = el("button", { type: "button", class: "sdwa-flip", title: t("next"), "aria-label": t("next"), onclick: () => show(index + 1) }, icon("next"));
		const close = () => {
			document.removeEventListener("keydown", onKey);
			box.remove();
		};
		const box = el("div", { class: "sdwa-box", dir: direction(), role: "dialog", "aria-modal": "true" },
			el("div", { class: "sdwa-box-bar" }, label, save, el("button", { type: "button", title: t("close"), "aria-label": t("close"), onclick: close }, icon("close"))),
			el("div", { class: "sdwa-box-stage" }, previous, stage, next),
			caption
		);
		stage.style.display = "contents";
		function show(to) {
			if (to < 0 || to >= items.length) return;
			index = to;
			const row = items[index];
			const name = row.media_filename || String(row.attach).split("/").pop();
			stage.replaceChildren(row.content_type === "video" ? el("video", { src: row.attach, controls: true, autoplay: true }) : el("img", { src: row.attach, alt: "" }));
			label.textContent = t("of", index + 1, items.length) + " · " + fullTime(row.at);
			caption.textContent = SYSTEM_TEXT.test(row.message || "") ? "" : row.message || "";
			save.setAttribute("href", row.attach);
			save.setAttribute("download", name);
			previous.disabled = index === 0;
			next.disabled = index === items.length - 1;
		}
		function onKey(event) {
			if (event.key === "Escape") close();
			else if (event.key === "ArrowLeft") show(index + (rtl ? 1 : -1));
			else if (event.key === "ArrowRight") show(index + (rtl ? -1 : 1));
		}
		box.addEventListener("click", (event) => event.target === box && close());
		document.addEventListener("keydown", onKey);
		document.body.append(box);
		show(index);
	}

	// ------------------------------------------------------------------ the launcher on every Desk page
	class Launcher {
		constructor() {
			this.badge = el("span", { class: "sdwa-badge", hidden: true });
			this.fab = el("button", { type: "button", class: "sdwa-fab", title: t("title"), "aria-label": t("title"), onclick: () => this.toggle() }, icon("chat"), this.badge);
			this.popup = el("div", { class: "sdwa-popup", hidden: true });
			this.root = el("div", { class: "sdwa-launch", dir: direction() }, this.popup, this.fab);
			document.body.append(this.root);
			this.onRoute();
			if (frappe.router && frappe.router.on) frappe.router.on("change", () => this.onRoute());
			this.poll();
			setInterval(() => !document.hidden && this.poll(), REFRESH_MS);
		}

		onRoute() {
			const route = (frappe.get_route && frappe.get_route()) || [];
			const inbox = route[0] === INBOX_ROUTE;
			this.root.hidden = inbox;
			if (inbox) this.toggle(false);
		}

		toggle(open) {
			open = open === undefined ? this.popup.hidden : open;
			this.popup.hidden = !open;
			this.root.classList.toggle("is-open", open);
			if (!open) return;
			if (!this.app) this.app = new ChatApp(this.popup, { popup: true, onclose: () => this.toggle(false) });
			else this.app.refresh();
			this.app.markRead();
		}

		poll() {
			if (this.app && !this.popup.hidden) return this.app.loadRooms(true);
			return get("rooms", { limit: 1 }).then((result) => this.setUnread(result ? result.unread : 0)).catch(() => {});
		}

		setUnread(count) {
			this.badge.hidden = !count;
			this.badge.textContent = count > 99 ? "99+" : String(count || "");
		}
	}

	function onRealtimeMessage(event) {
		event = event || {};
		const watching = Array.from(hub.apps).some((app) => app.visible() && app.chat && app.chat.number === event.number);
		const seen = Array.from(hub.apps).some((app) => app.visible());
		const settings = (hub.settings && hub.settings.user_settings) || {};
		hub.apps.forEach((app) => app.root.isConnected && app.onMessage(event));
		if (hub.launcher && !seen) hub.launcher.poll();
		if (event.type !== "Incoming" || watching) return;
		if (settings.enable_message_tone) sound("chat-message-receive");
		if (settings.enable_notifications && !seen) alertUser(t("newMessage"), "green");
	}

	let ready = null;
	function start() {
		if (!isOwner()) return Promise.resolve(false);
		if (!ready) {
			ready = get("settings").then((settings) => {
				if (!settings || !settings.enabled) return false;
				hub.settings = settings;
				frappe.realtime.on("whatsapp_chat_message", onRealtimeMessage);
				frappe.realtime.on("whatsapp_chat_status", (event) => hub.apps.forEach((app) => app.root.isConnected && app.onStatus(event || {})));
				document.addEventListener("visibilitychange", () => {
					if (!document.hidden) hub.apps.forEach((app) => app.root.isConnected && app.visible() && app.refresh());
				});
				hub.launcher = new Launcher();
				return true;
			}).catch(() => false);
		}
		return ready;
	}

	frappe.provide("frappe.WhatsAppChat");
	// The inbox page: the same window, full size. Resolves to null for a user without the role.
	frappe.WhatsAppChat.mount_page = function ($parent) {
		return start().then((ok) => {
			if (!ok) return null;
			const frame = el("div", { class: "sdwa-frame" });
			$parent.get(0).append(frame);
			const app = new ChatApp(frame, { popup: false });
			return { refresh: () => app.refresh() };
		});
	};

	$(function () {
		if (frappe.session && frappe.session.user && frappe.session.user !== "Guest") start();
	});
})();
