// SDCE (DEC-20261207-005): the WhatsApp inbox page. It shows the same chat window as the Desk launcher
// (public/sdce_chat/sdce_chat.js), full size. The page itself calls no server method.
frappe.pages["whatsapp-inbox"].on_page_load = function (wrapper) {
	const arabic = (frappe.boot.lang || "").startsWith("ar");
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: arabic ? "محادثات واتساب" : __("WhatsApp Inbox"),
		single_column: true,
	});
	const refresh = arabic ? "تحديث" : __("Refresh");
	frappe.WhatsAppChat.mount_page($(page.body)).then((list) => {
		if (list) page.set_secondary_action(refresh, () => list.refresh());
		else $(document.createElement("div")).addClass("text-muted").text(__("Not permitted")).appendTo(page.body);
	});
};
