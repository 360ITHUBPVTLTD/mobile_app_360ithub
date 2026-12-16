// Copyright (c) 2026, pankaj@360ithub.com and contributors
// For license information, please see license.txt

frappe.ui.form.on("Mobile App Admin Settings", {
	refresh(frm) {
		// eSSL password is a vendor credential, not a user password - no strength meter
		frm.get_field("essl_password").disable_password_checks();
	},
});
