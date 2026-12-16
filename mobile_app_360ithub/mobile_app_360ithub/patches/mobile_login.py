import frappe
import frappe
from frappe.auth import LoginManager as FrappeLoginManager, validate_ip_address as original_validate_ip_address


class MobileLoginManager(FrappeLoginManager):
    """Custom LoginManager that skips IP validation for mobile app requests."""

    def post_login(self, session_end=None, audit_user=None):
        # Run standard on_login hooks
        self.run_trigger("on_login")

        # Skip IP validation if not a mobile app
        if frappe.get_request_header('X-Mobile-App') != '1':
            original_validate_ip_address(self.user)

        # Continue standard flow
        self.validate_hour()
        self.get_user_info()
        # Beverich: pass both through like Frappe's own post_login (used by "login as" / impersonation)
        self.make_session(session_end=session_end, audit_user=audit_user)
        self.setup_boot_cache()
        self.set_user_info()



def mobile_validate_ip_address(user):
    """Wrapper to skip IP validation for mobile requests."""
    if frappe.get_request_header('X-Mobile-App') == '1':
        return True
    return original_validate_ip_address(user)


# --- PATCH Frappe’s authentication globally ---
try:
    import frappe.auth as _frappe_auth

    # Only replace if not already patched
    if _frappe_auth.LoginManager.__name__ != "MobileLoginManager":
        _frappe_auth.LoginManager = MobileLoginManager

    _frappe_auth.validate_ip_address = mobile_validate_ip_address

except Exception as e:
    frappe.log_error(f"Mobile login patch failed: {e}", "MobileLoginManager Patch Error")
    pass
