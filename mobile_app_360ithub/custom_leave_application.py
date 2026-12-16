# File: shantala_chits_360ithub/custom_leave_application.py

import frappe
from frappe import _
from hrms.hr.doctype.leave_application.leave_application import LeaveApplication
from mobile_app_360ithub.custom_shift_type import resolve_active_shift, get_multi_employee_shifts_for_period
from frappe.utils import getdate, format_date

class CustomLeaveApplication(LeaveApplication):

    def create_or_update_attendance(self, attendance_name, date):
        is_half_day_leave = self.half_day_date and frappe.utils.getdate(date) == frappe.utils.getdate(self.half_day_date)
        status = "Half Day" if is_half_day_leave else "On Leave"


        if attendance_name and is_half_day_leave:
            doc = frappe.get_doc("Attendance", attendance_name)

            if doc.status == "Half Day" and doc.leave_application:
                
                first_la_id = doc.leave_application
                first_la_type = doc.leave_type

                comment_text = _(
                    "This day is a full 'On Leave' day composed of two half-day leaves:<br>"
                    "1. First Half: {0} ({1})<br>"
                    "2. Second Half: {2} ({3})"
                ).format(
                    frappe.get_desk_link("Leave Application", first_la_id),
                    first_la_type,
                    frappe.get_desk_link("Leave Application", self.name),
                    self.leave_type
                )
                

                doc.db_set({
                    "status": "On Leave",
                    "leave_type": self.leave_type,
                    "leave_application": self.name,
                    "half_day_status": None,
                    "modify_half_day_status": 0,
                    "custom_attendance_note":comment_text
                })
                
                return # Stop execution here, the merge is complete.
            
        if status == "Half Day":

            shift = resolve_active_shift(self.employee, date, True)
            is_half_day_shift = False
            if shift:
                is_half_day_shift = frappe.db.get_value("Shift Type", shift, "custom_is_half_day_shift")

            # Resolve half-day status metrics
            if is_half_day_shift:
                # Since it's a half-day shift, there is no "other half" to be absent from.
                half_day_status = None
                modify_half_day_status = 0 # Lock it from Auto-Attendance overrides
            else:
                half_day_status = "Absent"
                modify_half_day_status = 1 # Let Auto-Attendance evaluate checkins

            comment_text = _("Half-Day Leave Applied: {0} ({1})").format(
                frappe.get_desk_link("Leave Application", self.name),
                self.leave_type
            )
            if is_half_day_shift:
                comment_text += "<br>" + _("Note: Covers 100% of the scheduled half-day shift.")

            if attendance_name:
                doc = frappe.get_doc("Attendance", attendance_name)


                modify_half_day_status = 1
                if doc.status == "Half Day" and not is_half_day_shift:
                    half_day_status = "Present"
                    modify_half_day_status = 0

                doc.db_set({
                    "status": status,
                    "leave_type": self.leave_type,
                    "leave_application": self.name,
                    "half_day_status": half_day_status,
                    # CRITICAL FIX: Always force this to 1 so Auto-Attendance evaluates it
                    "modify_half_day_status": modify_half_day_status,
                    "custom_attendance_note": comment_text
                })
            else:
                doc = frappe.new_doc("Attendance")
                doc.employee = self.employee
                doc.attendance_date = date
                doc.company = self.company
                doc.leave_type = self.leave_type
                doc.leave_application = self.name
                doc.status = status
                doc.half_day_status = half_day_status
                doc.shift = shift
                # CRITICAL FIX: Always force to 1
                doc.modify_half_day_status = modify_half_day_status  # Clarity had a trailing comma (tuple)
                doc.custom_attendance_note = comment_text
                
                doc.flags.ignore_validate = True
                doc.insert(ignore_permissions=True)
                doc.submit()
  
        # --- SCENARIO 3: FULL DAY LEAVES ---
        else:
            # Let standard Frappe handle full day leaves
            super().create_or_update_attendance(attendance_name, date)



        # --- SCENARIO 2: A first Half-Day LA or a Full-Day LA (No changes here) ---
        # if status == "Half Day" and not doc.attendance_request:

        #     doc = frappe.new_doc("Attendance")
        #     doc.employee = self.employee
        #     doc.attendance_date = date
        #     doc.company = self.company
        #     doc.leave_type = self.leave_type
        #     doc.leave_application = self.name
        #     doc.status = status
        #     doc.half_day_status = "Absent"
        #     doc.modify_half_day_status = 1
        #     doc.flags.ignore_validate = True
        #     doc.insert(ignore_permissions=True)
        #     doc.submit()
        # else:
            # super().create_or_update_attendance(attendance_name, date)
        # super().create_or_update_attendance(attendance_name, date)

    def validate_attendance(self):
        # Do not block cancellation or rejection if attendance already exists
        if self.status in ["Open", "Rejected", "Cancelled"]:
            return
            
        # For all other statuses, run the standard HRMS attendance validation
        super().validate_attendance()
    def validate(self):
        # 1. Run standard native validations first
        super().validate()
        
        # 2. Case A: Single-Day Leave Applications
        # Case A: Single-Day Leave Applications

        shifts_by_date, shift_metadata = get_multi_employee_shifts_for_period(
            employee_list=[self.employee],
            start_date=self.from_date,
            end_date=self.to_date
        )

        if self.from_date == self.to_date:
            
            
            shift_name = shifts_by_date.get(self.employee, {}).get(str(self.from_date))
            if shift_name:
                meta = shift_metadata.get(shift_name)
                if meta and meta.get("custom_is_half_day_shift"):
                    
                    # If the user has not configured the Leave Application as a Half Day
                    if not self.half_day:
                        frappe.throw(
                            msg=_(
                                "The date you selected (<b>{0}</b>) is scheduled under a half-day shift (<b>{1}</b>). "
                                "Full-day leave applications are not permitted on half-day shifts.<br><br>"
                                "<b>How to resolve this:</b>"
                                "<ul>"
                                "  <li>Tick the <b>Half Day</b> checkbox.</li>"
                                "  <li>Set the <b>Half Day Date</b> field to <b>{0}</b>.</li>"
                                "</ul>"
                                "This ensures that only <b>0.5 days</b> are deducted from your leave balance."
                            ).format(format_date(self.from_date), shift_name),
                            title=_("Half-Day Leave Required"),
                            exc=frappe.ValidationError
                        )
            return
            
        # 3. Case B: Multi-Day Leave Applications (Date Ranges)
        # Fetch the assignments for the entire period in exactly 2 optimized SQL queries
        
        
        emp_shifts = shifts_by_date.get(self.employee, {})
        for date_str, shift_name in emp_shifts.items():
            if shift_name:
                meta = shift_metadata.get(shift_name)
                if meta and meta.get("custom_is_half_day_shift"):
                    # Block creation and throw a clear, friendly instruction
                    frappe.throw(
                        msg=_(
                            "The leave date range contains a half-day shift (<b>{0}</b>) on <b>{1}</b>.<br><br>"
                            "To ensure accurate leave balance calculations, please submit separate Leave Applications "
                            "for the weekdays and the half-day shift."
                        ).format(shift_name, format_date(date_str)),
                        title=_("Multi-Day Leave Restriction"),
                        exc=frappe.ValidationError
                    )
