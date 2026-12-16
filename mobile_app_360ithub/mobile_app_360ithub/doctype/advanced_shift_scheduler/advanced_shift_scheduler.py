# Copyright (c) 2026, pankaj and contributors
# For license information, please see license.txt

import calendar
from datetime import timedelta
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, getdate, date_diff, get_link_to_form, strip_html


class AdvancedShiftScheduler(Document):
    def validate(self):
        self.validate_dates()
        self.validate_child_tables()

    def on_submit(self):
        # Calculate scaling factor: total proposed operations
        total_days = date_diff(self.end_date, self.start_date) + 1
        total_ops = len(self.employees) * total_days

        if total_ops > 500:
            # Queue execution to prevent Gateway Timeout
            frappe.enqueue(
                method="mobile_app_360ithub.mobile_app_360ithub.doctype.advanced_shift_scheduler.advanced_shift_scheduler.run_generation_job",
                queue="long",
                timeout=3000,
                doc_name=self.name
            )
            frappe.msgprint(
                _("Due to high volume, shift generation has been queued in the background."),
                alert=True,
                indicator="blue"
            )
        else:
            # Process synchronously
            self.generate_shift_assignments()

    def on_cancel(self):
        self.rollback_shift_assignments()

    def validate_dates(self):
        if getdate(self.start_date) > getdate(self.end_date):
            frappe.throw(_("Start Date cannot be after End Date."))

    def validate_child_tables(self):
        if not self.get("employees"):
            frappe.throw(_("Please select at least one Employee."))
        if not self.get("rules"):
            frappe.throw(_("Please define at least one Shift Rule."))

        # Set to track and prevent duplicate week assignments on the same day
        seen_rules = set()

        for rule in self.rules:
            # 1. Enforce Shift Type Selection
            if not rule.shift_type:
                frappe.throw(
                    _("Please select a Shift Type for all configured rules.")
                )
            
            # 2. Enforce Numeric Week Boundaries
            if not rule.week_number or not (1 <= int(rule.week_number) <= 5):
                frappe.throw(
                    _("Week Number in rules must be populated and between 1 and 5.")
                )

            # 3. Prevent Internal Overlap Conflicts (e.g. Saturday W2 assigned to multiple shifts)
            compound_key = (rule.day_of_week, int(rule.week_number))
            if compound_key in seen_rules:
                frappe.throw(
                    _("Conflict Detected: Week {0} on {1} is already assigned to another shift type within this document.")
                    .format(rule.week_number, frappe.bold(rule.day_of_week))
                )
            seen_rules.add(compound_key)

    def generate_shift_assignments(self):
        """Core execution engine to resolve dates, validate overlaps, and insert Shift Assignments"""
        employee_ids = [emp.employee for emp in self.employees]
        
        # Fetch employee details in bulk to check active dates and company
        employees_info = {
            emp.name: emp for emp in frappe.get_all(
                "Employee",
                filters={"name": ["in", employee_ids]},
                fields=["name", "company", "date_of_joining", "relieving_date"]
            )
        }

        # 1. Compile exceptions map from rules: {(day_of_week, week_number): shift_type}
        rules_map = {}
        for rule in self.rules:
            rules_map[(rule.day_of_week, int(rule.week_number))] = rule.shift_type

        # 2. Resolve matching dates and their target shift types
        target_dates = [] # List of dicts: {"date": date_obj, "shift_type": str, "day_name": str}
        current_date = getdate(self.start_date)
        end_date = getdate(self.end_date)

        while current_date <= end_date:
            day_name = current_date.strftime("%A") # e.g., "Saturday"
            # N-th occurrence calculation
            occurrence_index = (current_date.day - 1) // 7 + 1
            
            if (day_name, occurrence_index) in rules_map:
                target_dates.append({
                    "date": current_date,
                    "shift_type": rules_map[(day_name, occurrence_index)]
                })
            current_date = add_days(current_date, 1)

        if not target_dates:
            return

        # 3. Bulk check overlapping Shift Assignments (Fail-Closed)
        self.validate_overlaps_bulk(employee_ids, target_dates, employees_info)

        # 4. Generate individual 1-day Shift Assignments
        created_count = 0
        skipped_count = 0
        failures = []
        for emp in self.employees:
            info = employees_info.get(emp.employee)
            if not info:
                continue

            joining_date = info.date_of_joining
            relieving_date = info.relieving_date
            company = info.company

            for target in target_dates:
                target_date = target["date"]

                # Validate if the target date matches their employment period in company
                if joining_date and target_date < joining_date:
                    skipped_count += 1
                    continue
                if relieving_date and target_date > relieving_date:
                    skipped_count += 1
                    continue

                if self.create_assignment(emp.employee, company, target, failures):
                    created_count += 1

        self.report_generation_summary(created_count, skipped_count, failures)

    def create_assignment(self, employee, company, target, failures):
        """Creates one Shift Assignment, isolated in a savepoint.

        Standard HRMS validations stay fully in force. A rejection (e.g. an Inactive
        employee) discards only that assignment instead of aborting the whole batch,
        and is collected in `failures` for reporting.
        """
        savepoint = "asa_" + frappe.generate_hash(length=8)
        frappe.db.savepoint(savepoint)
        try:
            # Use standard Shift Assignment document
            assignment = frappe.new_doc("Shift Assignment")
            assignment.employee = employee
            assignment.company = company
            assignment.shift_type = target["shift_type"]
            assignment.start_date = target["date"]
            assignment.end_date = target["date"]
            assignment.status = "Active"

            # Custom reference field added to Shift Assignment schema for traceback
            assignment.custom_advanced_shift_schedule = self.name

            assignment.flags.ignore_permissions = True
            assignment.save()
            assignment.submit()
        except Exception as e:
            # Discard only this assignment's writes, leaving earlier ones intact
            frappe.db.rollback(save_point=savepoint)
            failures.append({
                "employee": employee,
                "date": target["date"].strftime("%Y-%m-%d"),
                "reason": strip_html(str(e)).strip() or type(e).__name__
            })
            return False
        else:
            frappe.db.release_savepoint(savepoint)
            return True

    def report_generation_summary(self, created_count, skipped_count, failures):
        """Reports counts to the user, and records rejected assignments on the document.

        The comment is the durable record: when generation is queued, msgprint output
        never reaches anyone.
        """
        # Drop the messages accumulated by each caught validation error
        frappe.clear_messages()

        message = _("Successfully generated {0} Shift Assignments.").format(created_count)

        if skipped_count:
            message += "<br>" + _("{0} dates skipped as they fall outside the employee joining/relieving window.").format(skipped_count)

        if failures:
            lines = ["{0} on {1}: {2}".format(f["employee"], f["date"], f["reason"]) for f in failures]
            message += "<br>" + _("{0} assignments were rejected:").format(len(failures))
            message += "<ul><li>" + "</li><li>".join(lines[:10]) + "</li></ul>"
            if len(lines) > 10:
                message += _("...and {0} more. See the comment on this document for the full list.").format(len(lines) - 10)

            self.add_comment(
                "Comment",
                _("Rejected Shift Assignments:") + "<br>" + "<br>".join(lines[:100])
                + ("<br>" + _("...and {0} more.").format(len(lines) - 100) if len(lines) > 100 else "")
            )

        frappe.msgprint(message, indicator="orange" if failures else "green")

    def validate_overlaps_bulk(self, employee_ids, target_dates, employees_info):
        """Checks for any overlapping submitted Shift Assignments for any target employee on matching dates"""
        # Fetch existing active assignments that overlap our overall scheduler range
        existing_shifts = frappe.db.sql("""
            SELECT name, employee, start_date, end_date, shift_type 
            FROM `tabShift Assignment` 
            WHERE docstatus = 1 
              AND status = 'Active' 
              AND employee IN %(employees)s
              AND (
                (end_date >= %(start_date)s OR end_date IS NULL)
                AND start_date <= %(end_date)s
              )
        """, {
            "employees": employee_ids,
            "start_date": self.start_date,
            "end_date": self.end_date
        }, as_dict=True)

        if not existing_shifts:
            return

        # Convert existing shifts to a fast in-memory lookup map: { employee: { set of active dates } }
        lookup_map = {}
        for shift in existing_shifts:
            emp = shift["employee"]
            s_date = getdate(shift["start_date"])
            e_date = getdate(shift["end_date"]) if shift["end_date"] else getdate(self.end_date)

            if emp not in lookup_map:
                lookup_map[emp] = set()

            # Populate all days within the overlapping assignment range
            temp_date = s_date
            while temp_date <= e_date:
                lookup_map[emp].add(temp_date)
                temp_date = add_days(temp_date, 1)

        # Check proposed dates against the lookup map
        for emp in employee_ids:
            if emp in lookup_map:
                info = employees_info.get(emp)
                joining_date = info.date_of_joining if info else None
                relieving_date = info.relieving_date if info else None

                for target in target_dates:
                    target_date = target["date"]

                    # Only validate overlaps on dates when they were actually in the company
                    if joining_date and target_date < joining_date:
                        continue
                    if relieving_date and target_date > relieving_date:
                        continue

                    if target_date in lookup_map[emp]:
                        frappe.throw(
                            _("Overlap Conflict: Employee {0} already has an active Shift Assignment on {1}.")
                            .format(frappe.bold(emp), frappe.bold(target_date.strftime("%Y-%m-%d"))),
                            title=_("Shift Overlap Detected")
                        )

    def rollback_shift_assignments(self):
        """Rollback helper triggered when parent doc is cancelled."""
        # 1. Bulk check if any linked shift assignment is locked to Attendance or Employee Checkin
        self.validate_rollback_safe()

        linked_assignments = frappe.get_all(
            "Shift Assignment",
            filters={
                "custom_advanced_shift_schedule": self.name,
                "docstatus": ["!=", 2] # Non-cancelled
            },
            fields=["name"]
        )

        if not linked_assignments:
            return

        if len(linked_assignments) > 500:
            # Queue execution to prevent Gateway Timeout
            frappe.enqueue(
                method="mobile_app_360ithub.mobile_app_360ithub.doctype.advanced_shift_scheduler.advanced_shift_scheduler.run_rollback_job",
                queue="long",
                timeout=3000,
                doc_name=self.name
            )
            frappe.msgprint(
                _("Due to high volume, linked Shift Assignments are being cancelled and deleted in the background."),
                alert=True,
                indicator="blue"
            )
        else:
            self.execute_rollback(linked_assignments)

    def validate_rollback_safe(self):
        """Ensure no linked Shift Assignment is locked to Attendance or Employee Checkin."""
        # Check Employee Checkin link
        linked_checkin = frappe.db.sql("""
            SELECT c.name AS checkin_name, a.name AS assignment_name
            FROM `tabEmployee Checkin` c
            JOIN `tabShift Assignment` a
              ON c.employee = a.employee
              AND c.shift = a.shift_type
              AND DATE(c.time) BETWEEN a.start_date AND a.end_date
            WHERE a.custom_advanced_shift_schedule = %(name)s
              AND a.docstatus != 2
            LIMIT 1
        """, {"name": self.name}, as_dict=True)

        if linked_checkin:
            frappe.throw(
                _("Cannot cancel scheduler. Shift Assignment {0} is linked to Employee Checkin: {1}").format(
                    linked_checkin[0].assignment_name,
                    get_link_to_form("Employee Checkin", linked_checkin[0].checkin_name)
                )
            )

        # Check Attendance link
        linked_attendance = frappe.db.sql("""
            SELECT att.name AS attendance_name, a.name AS assignment_name
            FROM `tabAttendance` att
            JOIN `tabShift Assignment` a
              ON att.employee = a.employee
              AND att.shift = a.shift_type
              AND att.attendance_date BETWEEN a.start_date AND a.end_date
            WHERE a.custom_advanced_shift_schedule = %(name)s
              AND a.docstatus != 2
            LIMIT 1
        """, {"name": self.name}, as_dict=True)

        if linked_attendance:
            frappe.throw(
                _("Cannot cancel scheduler. Shift Assignment {0} is linked to Attendance: {1}").format(
                    linked_attendance[0].assignment_name,
                    get_link_to_form("Attendance", linked_attendance[0].attendance_name)
                )
            )

    def execute_rollback(self, linked_assignments=None):
        """Executes the cancellation and deletion of Shift Assignments."""
        if linked_assignments is None:
            linked_assignments = frappe.get_all(
                "Shift Assignment",
                filters={
                    "custom_advanced_shift_schedule": self.name,
                    "docstatus": ["!=", 2] # Non-cancelled
                },
                fields=["name"]
            )

        for d in linked_assignments:
            try:
                doc = frappe.get_doc("Shift Assignment", d.name)
                doc.flags.ignore_permissions = True
                doc.cancel()
                doc.delete()
            except frappe.ValidationError:
                frappe.throw(
                    _("Cannot cancel scheduler. One of the generated Shift Assignments ({0}) is locked to a Check-in or Attendance record.")
                    .format(d.name)
                )


def run_generation_job(doc_name):
    """Asynchronous background wrapper"""
    doc = frappe.get_doc("Advanced Shift Scheduler", doc_name)
    if doc.docstatus != 1:
        return
    try:
        doc.generate_shift_assignments()
        frappe.db.commit()
    except Exception as e:
        # Discard partially created assignments before committing the draft fallback
        frappe.db.rollback()
        frappe.log_error(message=frappe.get_traceback(), title=f"Advanced Shift Scheduler {doc_name} Failed")
        # Ensure fail-closed: set status/state if failure happens
        doc.db_set("docstatus", 0) # Fallback to draft on catastrophic failure
        frappe.db.commit()


def run_rollback_job(doc_name):
    """Asynchronous background rollback wrapper"""
    doc = frappe.get_doc("Advanced Shift Scheduler", doc_name)
    try:
        doc.execute_rollback()
        frappe.db.commit()
    except Exception as e:
        frappe.log_error(message=frappe.get_traceback(), title=f"Advanced Shift Scheduler Rollback {doc_name} Failed")
        
