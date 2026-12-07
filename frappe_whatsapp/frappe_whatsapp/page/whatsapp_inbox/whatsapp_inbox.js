// SDCE (DEC-20261207-003): read-only WhatsApp inbox. It only reads: there is no send box, no read receipt and no
// write call. Every text from a message is put on the page as text, never as markup.
frappe.pages["whatsapp-inbox"].on_page_load = function (wrapper) {
	const METHOD = "frappe_whatsapp.utils.inbox.";
	const PAGE = 50;
	const REFRESH_MS = 30000;
	const PLACEHOLDER = "[media not available]";
	const AR = {
		"WhatsApp Inbox": "محادثات واتساب",
		"Search by name, number or text": "بحث بالاسم أو الرقم أو النص",
		"Search in this chat": "بحث في المحادثة",
		"Read only": "للقراءة فقط",
		"Select a chat": "اختر محادثة",
		"No chats": "لا توجد محادثات",
		"No messages": "لا توجد رسائل",
		"More chats": "محادثات أكثر",
		"Older messages": "رسائل أقدم",
		"Media not available": "الوسائط غير متاحة",
		"Showing matches only": "عرض النتائج المطابقة فقط",
		"Show all": "عرض الكل",
		Back: "رجوع",
		Refresh: "تحديث",
		Image: "صورة",
		Audio: "مقطع صوتي",
		Video: "فيديو",
		Document: "مستند",
		Contact: "جهة اتصال",
		You: "أنت",
	};
	const arabic = (frappe.boot.lang || "").startsWith("ar");
	const t = (text) => (arabic && AR[text]) || __(text);
	const locale = arabic ? "ar-EG-u-nu-latn" : undefined;
	const KIND = { image: "Image", audio: "Audio", video: "Video", document: "Document", contact: "Contact" };

	const page = frappe.ui.make_app_page({ parent: wrapper, title: t("WhatsApp Inbox"), single_column: true });
	const el = (tag, cls, text) => {
		const $node = $(document.createElement(tag));
		if (cls) $node.addClass(cls);
		if (text !== undefined && text !== null) $node.text(text);
		return $node;
	};

	const $root = el("div", "wa-inbox").appendTo(page.body);
	const $side = el("div", "wa-side").appendTo($root);
	const $main = el("div", "wa-main").appendTo($root);
	const $chat_search = el("input", "form-control input-sm").attr({ type: "search", placeholder: t("Search by name, number or text") });
	el("div", "wa-bar").append($chat_search).appendTo($side);
	const $chats = el("div", "wa-chats").appendTo($side);

	const $back = el("button", "btn btn-default btn-xs wa-back", t("Back"));
	const $title = el("div", "wa-title");
	const $thread_search = el("input", "form-control input-sm").attr({ type: "search", placeholder: t("Search in this chat") }).css("max-width", "220px");
	const $head = el("div", "wa-bar").append($back, $title, $thread_search, el("span", "wa-readonly", t("Read only"))).appendTo($main).hide();
	const $thread = el("div", "wa-thread").appendTo($main);

	const state = { chats: [], chat_search: "", chats_done: false, active: null, rows: [], thread_search: "", thread_done: false, ticket: 0 };

	const get = (method, args) => frappe.call({ method: METHOD + method, type: "GET", args: args }).then((r) => r.message || []);
	const as_date = (value) => frappe.datetime.str_to_obj(value);
	const day_of = (value) => (value || "").slice(0, 10);
	const time_text = (value) => as_date(value).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
	const day_text = (value) => as_date(value).toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" });
	const when_text = (value) => (day_of(value) === frappe.datetime.get_today() ? time_text(value) : day_text(value));
	const chat_title = (chat) => chat.name || "+" + chat.number;
	const safe_url = (url) => (/^\/(private\/)?files\/(?!\.{1,2}$)[^/\\?#]+$/.test(url || "") ? url : null);

	function preview(chat) {
		const kind = KIND[chat.last_content_type];
		let text = chat.last_message === PLACEHOLDER ? t("Media not available") : chat.last_message;
		if (!text) text = kind ? t(kind) : chat.last_content_type && chat.last_content_type !== "text" ? "[" + chat.last_content_type + "]" : "";
		return (chat.last_type === "Outgoing" ? t("You") + ": " : "") + (text || "");
	}

	function render_chats() {
		$chats.empty();
		if (!state.chats.length) return el("div", "wa-empty", t("No chats")).appendTo($chats);
		state.chats.forEach((chat) => {
			const $row = el("div", "wa-chat").toggleClass("active", chat.number === (state.active && state.active.number));
			el("div", "wa-avatar", (chat_title(chat).replace("+", "") || "?").slice(0, 1).toUpperCase()).appendTo($row);
			const $body = el("div", "wa-chat-body").appendTo($row);
			el("div", "wa-line").append(el("span", "wa-name", chat_title(chat)).attr("dir", "auto"), el("span", "wa-when", when_text(chat.last_at))).appendTo($body);
			el("div", "wa-line").append(el("span", "wa-preview", preview(chat)).attr("dir", "auto"), el("span", "wa-count", chat.messages)).appendTo($body);
			$row.on("click", () => open_chat(chat));
			$row.appendTo($chats);
		});
		if (!state.chats_done) {
			el("button", "btn btn-default btn-xs wa-more", t("More chats")).on("click", () => load_chats("more")).appendTo(el("div", "wa-empty").appendTo($chats));
		}
	}

	// Rows from the server replace the loaded rows of the same chat; the list stays newest first.
	function merge_chats(rows) {
		const fresh = new Set(rows.map((chat) => chat.number));
		state.chats = state.chats.filter((chat) => !fresh.has(chat.number)).concat(rows);
		state.chats.sort((a, b) => (a.last_at < b.last_at ? 1 : a.last_at > b.last_at ? -1 : a.number < b.number ? -1 : 1));
	}

	// mode "reset": a new list. "more": the next page. "refresh": the newest page, merged into the loaded list.
	function load_chats(mode) {
		const search = state.chat_search;
		const start = mode === "more" ? state.chats.length : 0;
		return get("conversations", { search: search, start: start, limit: PAGE }).then((rows) => {
			if (search !== state.chat_search) return;
			if (mode === "reset") state.chats = [];
			merge_chats(rows);
			if (mode !== "refresh") state.chats_done = rows.length < PAGE;
			if (state.active) state.active = state.chats.find((chat) => chat.number === state.active.number) || state.active;
			render_chats();
		});
	}

	function media_node(row) {
		const url = safe_url(row.attach);
		if (!url) {
			return KIND[row.content_type] && row.content_type !== "contact" && row.media_status
				? el("div", "wa-text muted", t(KIND[row.content_type]) + " - " + t("Media not available"))
				: null;
		}
		if (row.content_type === "image") {
			return el("a").attr({ href: url, target: "_blank", rel: "noopener" }).append(el("img").attr({ src: url, loading: "lazy", alt: t("Image") }));
		}
		if (row.content_type === "audio") return el("audio").attr({ src: url, controls: true, preload: "none" });
		if (row.content_type === "video") return el("video").attr({ src: url, controls: true, preload: "metadata" });
		return el("a", "wa-file", row.media_filename || t("Document")).attr({ href: url, target: "_blank", rel: "noopener", dir: "auto" });
	}

	function message_node(row) {
		const $msg = el("div", "wa-msg " + (row.type === "Outgoing" ? "out" : "in"));
		const $media = media_node(row);
		if ($media) $msg.append($media);
		if (row.message === PLACEHOLDER) el("div", "wa-text muted", t("Media not available")).appendTo($msg);
		else if (row.message) el("div", "wa-text", row.message).attr("dir", "auto").appendTo($msg);
		else if (!$media) el("div", "wa-text muted", KIND[row.content_type] ? t(KIND[row.content_type]) : "[" + (row.content_type || "?") + "]").appendTo($msg);
		el("div", "wa-meta", time_text(row.at)).attr("title", frappe.datetime.str_to_user(row.at)).appendTo($msg);
		return $msg;
	}

	function render_thread(keep_position) {
		const node = $thread.get(0);
		const from_bottom = node.scrollHeight - node.scrollTop;
		$thread.empty();
		if (!state.active) return el("div", "wa-empty", t("Select a chat")).appendTo($thread);
		if (state.thread_search) {
			el("div", "wa-note", t("Showing matches only") + " - ").append(
				el("a", null, t("Show all")).attr("href", "#").on("click", (event) => {
					event.preventDefault();
					$thread_search.val("");
					state.thread_search = "";
					load_thread(true);
				})
			).appendTo($thread);
		}
		if (!state.thread_done) {
			el("button", "btn btn-default btn-xs wa-more", t("Older messages")).on("click", () => load_thread(false)).appendTo($thread);
		}
		if (!state.rows.length) el("div", "wa-empty", t("No messages")).appendTo($thread);
		let day = null;
		state.rows.slice().reverse().forEach((row) => {
			if (day_of(row.at) !== day) {
				day = day_of(row.at);
				el("div", "wa-day", day_text(row.at)).appendTo($thread);
			}
			message_node(row).appendTo($thread);
		});
		node.scrollTop = keep_position ? node.scrollHeight - from_bottom : node.scrollHeight;
	}

	function load_thread(reset) {
		const chat = state.active;
		const search = state.thread_search;
		const ticket = ++state.ticket;
		const start = reset ? 0 : state.rows.length;
		return get("messages", { number: chat.number, start: start, limit: PAGE, search: search }).then((rows) => {
			if (ticket !== state.ticket) return null;
			const known = new Set(reset ? [] : state.rows.map((row) => row.name));
			state.rows = (reset ? [] : state.rows).concat(rows.filter((row) => !known.has(row.name)));
			state.thread_done = rows.length < PAGE;
			render_thread(!reset);
			return rows;
		});
	}

	function open_chat(chat) {
		state.active = chat;
		state.rows = [];
		state.thread_done = true;
		state.thread_search = state.chat_search;
		$thread_search.val(state.thread_search);
		$title.empty().append(el("b", null, chat_title(chat)).attr("dir", "auto"), el("small", "text-muted", "+" + chat.number).attr("dir", "ltr"));
		$head.css("display", "flex");
		$root.addClass("open");
		render_chats();
		render_thread(false);
		load_thread(true).then((rows) => {
			// The chat matched the search by its name or number, not by a message text: show the whole chat.
			if (rows && !rows.length && state.thread_search && state.active.number === chat.number) {
				state.thread_search = "";
				$thread_search.val("");
				load_thread(true);
			}
		});
	}

	function refresh() {
		load_chats("refresh");
		if (!state.active || state.thread_search) return;
		const chat = state.active;
		const ticket = state.ticket;
		get("messages", { number: chat.number, start: 0, limit: PAGE }).then((rows) => {
			if (ticket !== state.ticket || state.active.number !== chat.number) return;
			const known = new Set(state.rows.map((row) => row.name));
			const fresh = rows.filter((row) => !known.has(row.name));
			if (!fresh.length) return;
			const node = $thread.get(0);
			const at_bottom = node.scrollHeight - node.scrollTop - node.clientHeight < 80;
			state.rows = fresh.concat(state.rows);
			render_thread(!at_bottom);
		});
	}

	const debounce = (fn) => {
		let timer = null;
		return () => {
			clearTimeout(timer);
			timer = setTimeout(fn, 400);
		};
	};
	$chat_search.on("input", debounce(() => {
		state.chat_search = ($chat_search.val() || "").trim();
		load_chats("reset");
	}));
	$thread_search.on("input", debounce(() => {
		if (!state.active) return;
		state.thread_search = ($thread_search.val() || "").trim();
		load_thread(true);
	}));
	$back.on("click", () => $root.removeClass("open"));
	page.set_secondary_action(t("Refresh"), refresh);

	render_thread(false);
	load_chats("reset");
	setInterval(() => {
		if (!document.hidden && frappe.get_route()[0] === "whatsapp-inbox") refresh();
	}, REFRESH_MS);
};
