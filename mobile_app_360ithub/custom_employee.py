import frappe
from frappe.utils import today,add_days, cint, flt, getdate,get_first_day,get_last_day,now_datetime
from datetime import datetime, timedelta, date
from frappe.utils import today, get_time
from datetime import datetime
from mobile_app_360ithub.custom_shift_type import get_multi_employee_shifts_for_period

def before_save_employee(doc, method):
    if not doc.payroll_cost_center:
        frappe.throw(("Payroll Cost Center is required in Employee."))


@frappe.whitelist()
def get_base_salary(employee):
    ctc =  frappe.get_value("Employee", employee, "ctc")
    return ctc/12


def employee_validate(doc, method=None):
    frappe.log_error("Employee Validate Triggered", "Employee Validation")
    if doc.checkin_method == "Biometric" and not doc.attendance_device_id:
        frappe.throw(("Attendance Device ID is required for Employee with Biometric check-in method. Please update and try again."))


def get_employee_for_user():
    current_user = frappe.session.user
    employee = frappe.get_all("Employee", 
        filters={"user_id": current_user, "status": "Active"}, 
        fields=["name", "employee_name"]
    )
    # Return the first employee record found, or None
    return employee[0] if employee else None


@frappe.whitelist()
def get_employees_present_today():
    # Get today's date
    today_date = today()
    # date_str  = "2026-05-29"
    # today_date = date_str

    start_dt = f"{today_date} 00:00:00"
    end_dt = f"{today_date} 23:59:59"
    
    # Fetch check-ins strictly within that 24-hour window
    checkins = frappe.get_all('Employee Checkin', 
                              filters={'time': ['between', [start_dt, end_dt]]},
                              fields=['employee', 'employee_name', 'time', 'log_type'],
                              order_by='time')
    
    # # Fetch all check-ins and check-outs for today, ordered by time
    # checkins = frappe.get_all('Employee Checkin', 
    #                           filters={'time': ['>=', today_date]},
    #                           fields=['employee', 'employee_name', 'time', 'log_type'],
    #                           order_by='time')
    
    # Process the logs to get the first IN, last OUT, and total break hours for each employee
    employee_logs = {}
    for checkin in checkins:
        employee = checkin['employee']
        if employee not in employee_logs:
            employee_logs[employee] = {
                'employee_name': checkin['employee_name'], 
                'first_in': None, 
                'last_out': None,
                'total_break_seconds': 0  # Track break time in seconds for precise calculation
            }

        # Calculate break duration based on previous OUT and current IN
        if employee_logs[employee]['last_out'] and checkin['log_type'] == 'IN':
            out_time = employee_logs[employee]['last_out']
            break_duration_seconds = (checkin['time'] - out_time).total_seconds()
            employee_logs[employee]['total_break_seconds'] += break_duration_seconds

        # Set first IN and OUT
        if checkin['log_type'] == 'IN' and employee_logs[employee]['first_in'] is None:
            employee_logs[employee]['first_in'] = checkin['time']
        
        employee_logs[employee]['last_log'] = checkin['log_type']
        
        if checkin['log_type'] == 'OUT':
            employee_logs[employee]['last_out'] = checkin['time']

    shifts_by_emp_and_date, shift_metadata= get_multi_employee_shifts_for_period(employee_logs.keys(), today_date, today_date)
    shifts_map = {}
    # print("ssSSSSSSSSSSSSSSSSSSSSSSSSSSSSSS",shifts_by_emp_and_date, shift_metadata)
    for emp in shifts_by_emp_and_date:
        shifts_map[emp] = shifts_by_emp_and_date[emp][today_date]
    
    # Prepare the final list
    result = []
    for employee, logs in employee_logs.items():
        last_out = logs['last_out'] if logs.get('last_log') == 'OUT' else None
        
        # Convert break time from seconds to hours and minutes (HH:MM)
        total_break_seconds = logs['total_break_seconds']
        break_hours = int(total_break_seconds // 3600)  # Full hours
        break_minutes = int((total_break_seconds % 3600) // 60)  # Remaining minutes
        
        # Format total break hours as HH:MM
        total_break_hours_formatted = f"{break_hours}h {break_minutes}m"

        # 🔥 LATE CALCULATION (MULTI SHIFT SUPPORT)
        late_formatted = "0h 0m"

        if logs['first_in']:

            # 1️⃣ Get shift from Shift Assignment
            shift_type = shifts_map.get(employee) if shifts_map else None

            # 2️⃣ Fallback to default shift

            if not shift_type:
                shift_type = frappe.db.get_value("Employee", employee, "default_shift")

            if shift_type:
                shift = frappe.get_doc("Shift Type", shift_type)

                shift_start = get_time(shift.start_time)
                first_in_time = logs['first_in']

                shift_start_dt = datetime.combine(first_in_time.date(), shift_start)

                diff = (first_in_time - shift_start_dt).total_seconds() / 60

                # 🔥 Apply grace period (if enabled)
                grace = shift.late_entry_grace_period or 0

                # if diff > grace:
                #     late_minutes = int(diff - grace)
                late_minutes = int(diff) if diff > 0 else 0

                hours = late_minutes // 60
                minutes = late_minutes % 60

                late_formatted = f"{hours}h {minutes}m"

        result.append({
            'employee': employee,
            'employee_name': logs['employee_name'],
            'first_in': logs['first_in'],
            'last_out': last_out,
            'total_break_hours': total_break_hours_formatted,  # Display in HH:MM format
            'late_minutes': late_formatted 
        })
    # print('resultttttttttttttttttttt',result)
    return result



@frappe.whitelist()
def get_employees_with_birthday_in_current_month():
    current_date = now_datetime().date()
    one_week_before = current_date - timedelta(days=7)
    one_week_after = current_date + timedelta(days=7)

    # Fetch employees with birthdays and custom anniversary dates
    employees = frappe.get_all("Employee",
        filters={
            "status": "Active",
        },
        fields=["name", "employee_name", "date_of_birth", "custom_anniversary_date","date_of_joining"],
    )

    curr_mon = {}
    for emp in employees:
        if emp.date_of_birth:
            dob_this_year = emp.date_of_birth.replace(year=current_date.year)
            if one_week_before <= dob_this_year <= one_week_after:
                date_key = emp.date_of_birth.strftime("%m-%d")
                if date_key in curr_mon:
                    curr_mon[date_key].append((emp.employee_name, "birthday"))
                else:
                    curr_mon[date_key] = [(emp.employee_name, "birthday")]

        if emp.custom_anniversary_date:
            anniv_this_year = emp.custom_anniversary_date.replace(year=current_date.year)
            if one_week_before <= anniv_this_year <= one_week_after:
                date_key = emp.custom_anniversary_date.strftime("%m-%d")
                if date_key in curr_mon:
                    curr_mon[date_key].append((emp.employee_name, "anniversary"))
                else:
                    curr_mon[date_key] = [(emp.employee_name, "anniversary")]
        
        if emp.date_of_joining:
            anniv_this_year = emp.date_of_joining.replace(year=current_date.year)
            if one_week_before <= anniv_this_year <= one_week_after:
                date_key = emp.date_of_joining.strftime("%m-%d")
                if date_key in curr_mon:
                    curr_mon[date_key].append((emp.employee_name, "joining"))
                else:
                    curr_mon[date_key] = [(emp.employee_name, "joining")]

    sorted_curr_mon = {key: curr_mon[key] for key in sorted(curr_mon)}
    return sorted_curr_mon




@frappe.whitelist()
def get_my_approved_leaves():
    emp = get_employee_for_user()
    if not emp: return []
    
    employee_id = emp.name
    current_date = now_datetime().date()

    leave_applications = frappe.get_all(
        'Leave Application',
        filters={
            'employee': employee_id,
            'status': 'Approved',
            'docstatus': 1,
            'to_date': ['>=', current_date]
        },
        fields=['employee_name', "leave_approver", 'from_date', 'to_date', 'total_leave_days', 'name']
    )
    
    for app in leave_applications:
        if app.leave_approver:
            app["leave_approver_name"] = frappe.db.get_value("Employee", {"user_id": app.leave_approver}, "employee_name")
            
    return leave_applications




@frappe.whitelist()
def get_my_pending_leaves():
    user = frappe.session.user
    # Get employee ID for the logged-in user
    employee_id = frappe.db.get_value("Employee", {"user_id": user}, "name")
    
    # 1. Main filters (must be Draft/Open)
    filters = {
        'docstatus': 0,
        'status': ('not in', ['Cancelled', 'Rejected']),
    }
    
    # 2. OR filters (I applied OR I need to approve)
    or_filters = [
        ['leave_approver', '=', user]
    ]
    
    if employee_id:
        or_filters.append(['employee', '=', employee_id])

    leave_applications = frappe.get_all(
        'Leave Application',
        filters=filters,
        or_filters=or_filters,
        fields=['name', 'employee', 'employee_name', 'leave_approver', 'posting_date', 'from_date', 'to_date', 'total_leave_days'],
        order_by="creation desc"
    )
 
    for app in leave_applications:
        # Flag for JS to show action button
        app["is_approver"] = (app.leave_approver == user)
        
        if app.leave_approver:
            # Get Full Name of Approver from User table
            app["leave_approver_name"] = frappe.db.get_value("User", app.leave_approver, "full_name") or app.leave_approver
        else:
            app["leave_approver_name"] = "-"
            
    return leave_applications



import frappe
from frappe import _

def validate_leave_approver_on_submit(doc, method=None):
    """
    Restricts submission of Leave Application to the designated leave_approver
    or users with the 'SCHITS Administrator' or 'HR Manager' role.
    """
    # 1. Allow if user has the SCHITS Administrator or HR Manager role
    user_roles = set(frappe.get_roles())
    clarity_settings = frappe.get_cached_doc("Mobile App Admin Settings")
    master_roles = set([row.role for row in clarity_settings.get("hr_admin_role", [])])
    if user_roles.intersection(master_roles):
        return
    # 2. If current user is NOT the designated leave approver, throw error
    if doc.leave_approver != frappe.session.user:
        # Fetch full name of the designated approver for a clearer message
        approver_name = frappe.db.get_value("User", doc.leave_approver, "full_name") or doc.leave_approver
        
        frappe.throw(
            _("Only the designated leave approver ({0}), HR Manager, or Administrator is authorized to submit/approve this application.")
            .format(approver_name)
        )

# @frappe.whitelist()
# def get_my_absents_formatted():
#     # Use your existing absent logic
#     absent_data = get_employees_with_absent()
#     if not absent_data:
#         return {"absent_data": {}, "emp_count": 0}
    
#     # Calculate the count for the header (e.g., the "(1)" in the title)
#     total_count = sum(len(v) for v in absent_data.values())
    
#     return {
#         "absent_data": absent_data,
#         "emp_count": total_count
#     }


# @frappe.whitelist()
# def get_existing_logs(employee, attendance_date):
#     # Fetch ALL biometric/office logs for the whole day
#     logs = frappe.get_all("Employee Checkin", 
#         filters={
#             "employee": employee, 
#             "time": ["between", [attendance_date + " 00:00:00", attendance_date + " 23:59:59"]]
#         },
#         fields=["time", "log_type"],
#         order_by="time asc"
#     )

#     total_seconds = 0
#     last_in_time = None
    
#     html = "<table class='table table-bordered' style='font-size:12px;'><thead><tr style='background:#3498DB;color:white;'><th>System Punch</th><th>Type</th></tr></thead><tbody>"

#     for log in logs:
#         time_str = log.time.strftime("%H:%M:%S")
#         html += f"<tr><td>{time_str}</td><td>{log.log_type}</td></tr>"

#         # Correct Math: Sum every segment between an IN and an OUT
#         if log.log_type == "IN":
#             if not last_in_time:
#                 last_in_time = log.time
#         elif log.log_type == "OUT":
#             if last_in_time:
#                 total_seconds += (log.time - last_in_time).total_seconds()
#                 last_in_time = None # Reset to wait for the next IN

#     html += "</tbody></table>"
    
#     return {
#         "html": html,
#         "office_hours": round(total_seconds / 3600, 2) # Hours already in system
#     }

@frappe.whitelist()
def get_existing_logs(employee, attendance_date):
    # Fetch ALL logs for the day
    logs = frappe.get_all("Employee Checkin",
        filters={
            "employee": employee,
            "time": ["between", [attendance_date + " 00:00:00", attendance_date + " 23:59:59"]]
        },
        fields=["time", "log_type", "system_generated"],
        order_by="time asc"
    )

    # --- EXPERT STEP: SEPARATE THE LOGS ---
    # Group 1: Original Biometric Punches (system_generated = 0)
    biometric_logs = [l for l in logs if l.system_generated == 0]
    
    # Group 2: Attendance Request Punches (system_generated = 1)
    requested_logs = [l for l in logs if l.system_generated == 1]

    # Header
    html = """
    <table class='table table-bordered' style='font-size:13px; border: 1px solid #d1d8dd;'>
        <thead>
            <tr style='background:#3498DB; color:white;'>
                <th style='width: 75%'>Check-in History</th>
                <th style='width: 25%'>Type</th>
            </tr>
        </thead>
        <tbody>
    """

    # 1. FIRST: Show all Biometric Punches at the top (Struck through)
    if biometric_logs:
        for log in biometric_logs:
            time_str = log.time.strftime("%H:%M:%S")
            row_style = "color: #95a5a6; text-decoration: line-through; background-color: #fcfcfc;"
            html += f"<tr style='{row_style}'><td>{time_str} <small></small></td><td>{log.log_type}</td></tr>"
    else:
        html += "<tr><td colspan='2' style='color:#7f8c8d; font-style:italic; padding:8px;'>No original biometric logs found.</td></tr>"

    # 2. SEPARATOR LINE: Clean separation between History and Request
    html += "<tr><td colspan='2' style='padding:0; border-top: 3px solid #e67e22;'></td></tr>"

    # 3. SECOND: Show all Attendance Request Punches at the bottom (Bold)
    if requested_logs:
        for log in requested_logs:
            time_str = log.time.strftime("%H:%M:%S")
            row_style = "font-weight: bold; background-color: #fff9f0;"
            label = " <span style='color:#e67e22; font-size:11px;'>(Attendance Request)</span>"
            html += f"<tr style='{row_style}'><td>{time_str}{label}</td><td>{log.log_type}</td></tr>"
    else:
        html += "<tr><td colspan='2' style='color:#e67e22; font-weight:bold; padding:8px;'>New Request Punches Pending...</td></tr>"

    html += "</tbody></table>"

    # Logic for Total Hours (Calculated based on the FINAL requested sequence)
    # We only use requested_logs for the final hour calculation if they exist
    calc_logs = requested_logs if requested_logs else biometric_logs
    total_seconds = 0
    last_in_time = None
    for log in calc_logs:
        if log["log_type"] == "IN":
            if not last_in_time: last_in_time = log["time"]
        elif log["log_type"] == "OUT":
            if last_in_time:
                total_seconds += (log["time"] - last_in_time).total_seconds()
                last_in_time = None

    return {
        "html": html,
        "office_hours": round(total_seconds / 3600, 2)
    }

@frappe.whitelist()
def get_shift_thresholds(shift_type_name):
    # Fetch thresholds from the Shift Type document
    return frappe.db.get_value("Shift Type", shift_type_name, 
        ["working_hours_threshold_for_half_day", "working_hours_threshold_for_absent"], 
        as_dict=True
    )


import frappe

from datetime import timedelta
from frappe.utils import getdate, add_days, date_diff, today
from hrms.hr.utils import get_holiday_dates_for_employee
from mobile_app_360ithub.custom_hr import get_hr_absent_dashboard_data

@frappe.whitelist()
def get_my_absents_formatted(from_date=None, to_date=None, sort_order="desc"):
    """Entry point for the Employee Dashboard"""
    user = frappe.session.user
    # user = "chethuchethan3838@gmail.com"
    # Find the employee linked to the currently logged-in user
    emp = frappe.db.get_value("Employee", {"user_id": user}, "name")
    
    if not emp:
        return {"data":[], "count": 0, "from_date": from_date, "to_date": to_date}

    # Call the master logic filtered only for THIS employee
    # return get_employees_with_absent(
    #     from_date=from_date, 
    #     to_date=to_date, 
    #     employee=emp, 
    #     sort_order=sort_order
    # )
    return get_hr_absent_dashboard_data(from_date=from_date, to_date=to_date, employee=emp, sort_order="desc")



# @frappe.whitelist()
# def get_employees_with_absent(from_date=None, to_date=None, employee=None, sort_order="desc"):
#     if not from_date or not to_date or from_date == "undefined":
#         to_date = today()
#         from_date = str(add_days(to_date, -30))

#     if not employee or employee in ["", "undefined", "null"]:
#         return {"data": [], "count": 0}

#     yesterday = add_days(today(), -1)
#     # We shouldn't ask employees to regularize future dates
#     end_date = min(getdate(to_date), getdate(yesterday))
#     start_date = getdate(from_date)

#     # 1. Fetch Holidays & Weekends for this employee
#     holiday_dates = get_holiday_dates_for_employee(employee, start_date, end_date)
#     holiday_dates_str = [str(d) for d in holiday_dates]

#     # Fetch Employee Details once
#     emp_details = frappe.db.get_value("Employee", employee, ["employee_name", "default_shift","date_of_joining","relieving_date"], as_dict=True)
#     employee_name = emp_details.employee_name if emp_details else ""
#     shift = emp_details.default_shift if emp_details else ""


#     calc_rule = "Every Valid Check-in and Check-out" # Default fallback
#     HALF_DAY_THRESHOLD = 4.0 
#     if shift:
#         fetched_rule = frappe.db.get_value("Shift Type", shift, "working_hours_calculation_based_on")
#         if fetched_rule:
#             calc_rule = fetched_rule

#         fetch_half_day_threshold = frappe.db.get_value("Shift Type", shift, "working_hours_threshold_for_absent")

#         if fetch_half_day_threshold:
#             HALF_DAY_THRESHOLD = fetch_half_day_threshold

#     if emp_details:
#         doj = emp_details.get("date_of_joining")
#         relieving_date = emp_details.get("relieving_date")

#         # Push the start_date forward if they joined after the requested from_date
#         if doj and getdate(doj) > start_date:
#             start_date = getdate(doj)
            
#         # Pull the end_date backward if they left before the requested to_date
#         if relieving_date and getdate(relieving_date) < end_date:
#             end_date = getdate(relieving_date)

#         hrms_implementation_date = getdate("2020-01-01") # Changed to YYYY-MM-DD
#         try:
#             # get_single_value is highly efficient as it queries the tabSingles table directly
#             implementation_date = frappe.db.get_single_value("Mobile App Admin Settings", "360_hrms_implementation")
#             if implementation_date:
#                 hrms_implementation_date = getdate(implementation_date)
#         except Exception as e:
#             frappe.log_error(message=f"Unable to get HRMS Implementation Date: \n{e}", title="Mobile App Admin Settings")

#         # Push the start_date forward if the system wasn't live yet
#         if hrms_implementation_date and start_date < hrms_implementation_date:
#             start_date = hrms_implementation_date

#     # If the adjusted start is after the end (e.g., they haven't joined yet in this date range)
#     if start_date > end_date:
#         return {"data": [], "count": 0, "from_date": from_date, "to_date": to_date}

#     result_list = []
    

#     # 2. THE FIX: Iterate over CALENDAR DAYS, not database records
#     total_days = date_diff(end_date, start_date) + 1
    
#     for i in range(total_days):
#         current_date = add_days(start_date, i)
#         date_str = str(current_date)

#         # 3. Check for existing Attendance
#         # Notice we ignore Cancelled (docstatus 2) records. They are ghosts to us.
#         att = frappe.db.get_value("Attendance", 
#             {"employee": employee, "attendance_date": date_str, "docstatus": ["<", 2]}, 
#             ["name", "status", "docstatus"], as_dict=True)

#         # --- HIDE PERFECT DAYS ---
#         if att and att.status in ["Present", "On Leave", "Work From Home"] and att.docstatus == 1:
#             continue

#         # --- HIDE GHOST HOLIDAYS ---
#         # If no attendance exists, and it's a holiday, skip it. They don't need to regularize Sunday.
#         if not att and date_str in holiday_dates_str:
#             continue

#         # If we reach here, it's a day that REQUIRES attention!
#         # It is either Absent, Half Day, or Completely Missing (Ghost Day)
#         current_status = att.status if att else "Missing Record"

#         start_dt = f"{date_str} 00:00:00"
#         end_dt = f"{date_str} 23:59:59"

#         logs = frappe.get_all("Employee Checkin", 
#             filters={"employee": employee, "time": ["between", [start_dt, end_dt]],"skip_auto_attendance":0,"system_generated":0}, 
#             fields=["time", "log_type", "system_generated"], order_by="time asc")

#         temp_logs = list(logs)
#         if temp_logs and len(temp_logs) % 2 != 0:
#             if temp_logs[-1]["log_type"] == "IN":
#                 temp_logs.append({"time": temp_logs[-1]["time"] + timedelta(minutes=1), "log_type": "OUT"})

#         total_seconds = 0
#         display_hours = 0
#         if temp_logs:
#             if calc_rule == "First Check-in and Last Check-out":
#                 # Fetch absolute first IN and absolute last OUT
#                 first_in = next((l["time"] for l in temp_logs if l["log_type"] == "IN"), None)
#                 last_out = next((l["time"] for l in reversed(temp_logs) if l["log_type"] == "OUT"), None)
                
#                 if first_in and last_out and last_out > first_in:
#                     total_seconds = (last_out - first_in).total_seconds()
#             else:
#                 # "Every Valid Check-in and Check-out" logic
#                 last_in = None
#                 for log in temp_logs:
#                     if log["log_type"] == "IN" and not last_in: 
#                         last_in = log["time"]
#                     elif log["log_type"] == "OUT" and last_in:
#                         total_seconds += (log["time"] - last_in).total_seconds()
#                         last_in = None

#         # Trust Frappe's official record first, fallback to raw log math if Missing/Ghost day
#         if att and att.get("working_hours"):
#             display_hours = frappe.utils.flt(att.working_hours)
#         else:
#             display_hours = round(total_seconds / 3600, 2)
            
#         # total_seconds = 0
#         # display_hours = 0
#         # last_in = None
#         # for log in temp_logs:
#         #     if log["log_type"] == "IN" and not last_in: last_in = log["time"]
#         #     elif log["log_type"] == "OUT" and last_in:
#         #         total_seconds += (log["time"] - last_in).total_seconds()
#         #         last_in = None
#         # if att and att.get("working_hours"):
#         #     display_hours = frappe.utils.flt(att.working_hours)
#         # else:
#         #     display_hours = round(total_seconds / 3600, 2)

#         # --- FETCH DOCUMENTS ---
#         all_leaves = frappe.get_all("Leave Application", 
#             filters={"employee": employee, "docstatus": ["<", 2], "from_date": ["<=", date_str], "to_date": [">=", date_str]}, 
#             fields=["name", "status", "half_day"])
            
#         arq_info = frappe.db.get_value("Attendance Request", 
#             {"employee": employee, "docstatus": ["<", 2], "from_date": date_str}, 
#             ["name", "docstatus", "half_day", "custom_status"], as_dict=True)

#         has_leave = len(all_leaves) > 0
#         has_arq = bool(arq_info)

#         leave_is_approved = has_leave and all(l.status == "Approved" for l in all_leaves)
#         leave_is_draft = has_leave and any(l.status in ["Draft", "Open"] for l in all_leaves)
#         is_full_day_leave = has_leave and (any(not l.half_day for l in all_leaves) or len(all_leaves) >= 2)
        
#         arq_is_rejected = has_arq and arq_info.get("custom_status") == "Rejected"
#         arq_is_submitted = has_arq and arq_info.get("docstatus") == 1 and not arq_is_rejected

#         is_full_day_doc = is_full_day_leave or (has_arq and not arq_info.get("half_day") and not arq_is_rejected)

#         # --- RESOLUTION LOGIC ---
#         day_value = 0.0
        
#         # 1. Add Leave Value
#         if has_leave and leave_is_approved:
#             day_value += 1.0 if is_full_day_leave else 0.5
            
#         # 2. Add ARQ Value
#         if has_arq and arq_is_submitted:
#             day_value += 1.0 if not arq_info.get("half_day") else 0.5
            
#         # 3. Add Worked Hours Value
#         if display_hours >= HALF_DAY_THRESHOLD:
#             day_value += 0.5

#         # Draft/Rejected states always require action
#         is_any_draft = leave_is_draft or (has_arq and arq_info.docstatus == 0)
        
#         # VERDICT: If the day doesn't add up to 1.0, or there are drafts/rejections, show it!
#         requires_action = is_any_draft or arq_is_rejected or day_value < 1.0

#         if requires_action:
#             l_status = ""
#             if has_leave:
#                 l_status = "Leave Approved" if leave_is_approved else ("Leave in Draft" if leave_is_draft else "Leave Awaiting Approval")
            
#             a_status = ""
#             if has_arq:
#                 if arq_is_rejected:
#                     a_status = "On-Duty Req Rejected"
#                 elif arq_is_submitted:
#                     a_status = "On-Duty Req Approved"
#                 elif arq_info.docstatus == 0:
#                     a_status = "On-Duty Req in Draft"
#                 else:
#                     a_status = "On-Duty Req Awaiting Approval"

#             # --- REMARK & SUFFIX LOGIC ---
#             combined = " & ".join(filter(None, [l_status, a_status]))
            
#             if not combined:
#                 if not att:
#                     if display_hours:
#                         remark = f"Missing Attendance Record ({display_hours}h): Regularization Required"
#                     else:
#                         remark = "Absent (No Checkins): Regularization Required"
#                 elif att.status == "Absent":
#                     if display_hours == 0:
#                         remark = "Absent (No Checkins): Regularization Required"
#                     else:
#                         remark = f"Absent (Short Attendance: {display_hours}h): Regularization Required"
#                 elif att.status == "Half Day":
#                     remark = f"Half Day Marked ({display_hours}h): Apply Leave for remaining Half Day \nor Apply Full day On-Duty Req"
#             else:
#                 suffix = ""
#                 if arq_is_rejected:
#                     suffix = " (Action needed)"
#                 elif day_value < 1.0 and not is_any_draft:
#                     # If it's mathematically incomplete and no drafts are pending, tell them to apply
#                     suffix = " (Remaining half pending)"
                
#                 remark = f"{combined}{suffix}"
        

#             leave_names_str = ", ".join([l.name for l in all_leaves]) if has_leave else None
#             leave_status_str = ", ".join([l.status for l in all_leaves]) if has_leave else None
#             final_arq_status = "Rejected" if arq_is_rejected else ("Submitted" if arq_is_submitted else ("Draft" if has_arq else None))

#             result_list.append({
#                 "date": date_str,
#                 "employee": employee,
#                 "employee_name": employee_name,
#                 "shift": shift,
#                 "logs": logs,
#                 "hours": display_hours,
#                 "remark": remark,
#                 # Include the current status so the UI can show if it's "Absent", "Half Day", or "Missing Record"
#                 "current_status": current_status, 
#                 "leave_name": leave_names_str,
#                 "leave_status": leave_status_str,
#                 "arq_name": arq_info.get("name") if has_arq else None,
#                 "arq_status": final_arq_status,
#                 "is_full_day_doc": is_full_day_doc
#             })

#     # Optional: Reverse the list so the newest dates are at the top (since we iterated chronologically)
#     if sort_order == "desc":
#         result_list.reverse()

#     return {"data": result_list, "count": len(result_list), "from_date": from_date, "to_date": to_date}

@frappe.whitelist()
def get_simple_logs_for_leave(employee, attendance_date):
    """
    Returns a clean, simple HTML table of punches without 
    strikethroughs or regularization labels.
    """
    if not employee or not attendance_date:
        return None

    logs = frappe.get_all("Employee Checkin",
        filters={
            "employee": employee,
            "time": ["between", [attendance_date + " 00:00:00", attendance_date + " 23:59:59"]]
        },
        fields=["time", "log_type"],
        order_by="time asc"
    )

    if not logs:
        return None

    html = """
    <table class='table table-bordered' style='font-size:13px; border: 1px solid #d1d8dd; margin: 0;'>
        <thead>
            <tr style='background:#3498DB; color:white;'>
                <th style='width: 70%'>Punch Time</th>
                <th style='width: 30%'>Type</th>
            </tr>
        </thead>
        <tbody>
    """

    for log in logs:
        time_str = log.time.strftime("%H:%M:%S")
        html += f"<tr><td>{time_str}</td><td>{log.log_type}</td></tr>"

    html += "</tbody></table>"
    return html

@frappe.whitelist()
def get_approver_name_service(user_id):
    """
    Expert Helper: Fetches Employee Name from User ID.
    Bypasses client-side permission restrictions.
    """
    if not user_id:
        return None
    return frappe.db.get_value("Employee", {"user_id": user_id}, "employee_name")



@frappe.whitelist()
def get_simple_logs_for_leave(employee, attendance_date):
    """
    Returns a clean, simple HTML table of punches without
    strikethroughs or regularization labels.
    """
    if not employee or not attendance_date:
        return None
 
    logs = frappe.get_all("Employee Checkin",
        filters={
            "employee": employee,
            "time": ["between", [attendance_date + " 00:00:00", attendance_date + " 23:59:59"]]
        },
        fields=["time", "log_type"],
        order_by="time asc"
    )
 
    if not logs:
        return None
 
    html = """
    <table class='table table-bordered' style='font-size:13px; border: 1px solid #d1d8dd; margin: 0;'>
        <thead>
            <tr style='background:#3498DB; color:white;'>
                <th style='width: 70%'>Punch Time</th>
                <th style='width: 30%'>Type</th>
            </tr>
        </thead>
        <tbody>
    """
 
    for log in logs:
        time_str = log.time.strftime("%H:%M:%S")
        html += f"<tr><td>{time_str}</td><td>{log.log_type}</td></tr>"
 
    html += "</tbody></table>"
    return html
 
@frappe.whitelist()
def get_approver_name_service(user_id):
    """
    Expert Helper: Fetches Employee Name from User ID.
    Bypasses client-side permission restrictions.
    """
    if not user_id:
        return None
    return frappe.db.get_value("Employee", {"user_id": user_id}, "employee_name")


@frappe.whitelist()
def get_my_pending_arq():
    user = frappe.session.user
    # Get employee ID for the logged-in user
    employee_id = frappe.db.get_value("Employee", {"user_id": user}, "name")
    
    # 1. Main filters: Must be Draft (docstatus 0) 
    filters = {
        'docstatus': 0,
        'custom_status': ['not in', ['Rejected', 'Cancelled']]
    }
    
    # 2. OR filters: (I am the Approver) OR (I am the Applicant)
    or_filters = [
        ['custom_attendance_request_approver', '=', user]
    ]
    
    if employee_id:
        or_filters.append(['employee', '=', employee_id])

    # 3. Fetch the requests
    arq_list = frappe.get_all(
        'Attendance Request',
        filters=filters,
        or_filters=or_filters,
        fields=['name', 'employee', 'employee_name', 'custom_attendance_request_approver', 'from_date', 'half_day', 'reason'],
        order_by="creation desc"
    )
 
    for req in arq_list:
        # Check if the logged-in user is the one who needs to click 'Approve'
        req["is_approver"] = (req.custom_attendance_request_approver == user)
        
        if req.custom_attendance_request_approver:
            req["approver_display_name"] = frappe.db.get_value("User", req.custom_attendance_request_approver, "full_name") or req.custom_attendance_request_approver
        else:
            req["approver_display_name"] = "-"
            
    return arq_list


# ---- Beverich-only (mobile_app_360ithub) ----

@frappe.whitelist()
def get_employees_with_absent(from_date=None, to_date=None, employee=None, sort_order="desc"):
    if not from_date or not to_date or from_date == "undefined":
        to_date = today()
        from_date = str(add_days(to_date, -30))

    if not employee or employee in ["", "undefined", "null"]:
        return {"data": [], "count": 0}

    yesterday = add_days(today(), -1)
    # We shouldn't ask employees to regularize future dates
    end_date = min(getdate(to_date), getdate(yesterday))
    start_date = getdate(from_date)

    # 1. Fetch Holidays & Weekends for this employee
    holiday_dates = get_holiday_dates_for_employee(employee, start_date, end_date)
    holiday_dates_str = [str(d) for d in holiday_dates]

    # Fetch Employee Details once
    emp_details = frappe.db.get_value("Employee", employee, ["employee_name", "default_shift", "date_of_joining", "relieving_date"], as_dict=True)
    employee_name = emp_details.employee_name if emp_details else ""
    shift = emp_details.default_shift if emp_details else ""

    if emp_details:
        doj = emp_details.get("date_of_joining")
        relieving_date = emp_details.get("relieving_date")

        # Push the start_date forward if they joined after the requested from_date
        if doj and getdate(doj) > start_date:
            start_date = getdate(doj)
            
        # Pull the end_date backward if they left before the requested to_date
        if relieving_date and getdate(relieving_date) < end_date:
            end_date = getdate(relieving_date)

        hrms_implementation_date = getdate("2020-01-01") # Changed to YYYY-MM-DD
        try:
            # get_single_value is highly efficient as it queries the tabSingles table directly
            implementation_date = frappe.db.get_single_value("Mobile App Admin Settings", "360_hrms_implementation")
            if implementation_date:
                hrms_implementation_date = getdate(implementation_date)
        except Exception as e:
            frappe.log_error(message=f"Unable to get HRMS Implementation Date: \n{e}", title="Mobile App Admin Settings")

        # Push the start_date forward if the system wasn't live yet
        if hrms_implementation_date and start_date < hrms_implementation_date:
            start_date = hrms_implementation_date

    # If the adjusted start is after the end (e.g., they haven't joined yet in this date range)
    if start_date > end_date:
        return {"data": [], "count": 0, "from_date": from_date, "to_date": to_date}

    calc_rule = "Every Valid Check-in and Check-out" # Default fallback
    HALF_DAY_THRESHOLD = 4.0 
    if shift:
        fetched_rule = frappe.db.get_value("Shift Type", shift, "working_hours_calculation_based_on")
        if fetched_rule:
            calc_rule = fetched_rule

        fetch_half_day_threshold = frappe.db.get_value("Shift Type", shift, "working_hours_threshold_for_absent")

        if fetch_half_day_threshold:
            HALF_DAY_THRESHOLD = fetch_half_day_threshold

    result_list = []
    

    # 2. THE FIX: Iterate over CALENDAR DAYS, not database records
    total_days = date_diff(end_date, start_date) + 1
    
    for i in range(total_days):
        current_date = add_days(start_date, i)
        date_str = str(current_date)

        # 3. Check for existing Attendance
        # Notice we ignore Cancelled (docstatus 2) records. They are ghosts to us.
        att = frappe.db.get_value("Attendance", 
            {"employee": employee, "attendance_date": date_str, "docstatus": ["<", 2]}, 
            ["name", "status", "docstatus"], as_dict=True)

        # --- HIDE PERFECT DAYS ---
        if att and att.status in ["Present", "On Leave", "Work From Home"] and att.docstatus == 1:
            continue

        # --- HIDE GHOST HOLIDAYS ---
        # If no attendance exists, and it's a holiday, skip it. They don't need to regularize Sunday.
        if not att and date_str in holiday_dates_str:
            continue

        # If we reach here, it's a day that REQUIRES attention!
        # It is either Absent, Half Day, or Completely Missing (Ghost Day)
        current_status = att.status if att else "Missing Record"

        start_dt = f"{date_str} 00:00:00"
        end_dt = f"{date_str} 23:59:59"

        logs = frappe.get_all("Employee Checkin", 
            filters={"employee": employee, "time": ["between", [start_dt, end_dt]],"skip_auto_attendance":0,"system_generated":0}, 
            fields=["time", "log_type", "system_generated"], order_by="time asc")

        temp_logs = list(logs)
        if temp_logs and len(temp_logs) % 2 != 0:
            if temp_logs[-1]["log_type"] == "IN":
                temp_logs.append({"time": temp_logs[-1]["time"] + timedelta(minutes=1), "log_type": "OUT"})

        total_seconds = 0
        display_hours = 0
        if temp_logs:
            if calc_rule == "First Check-in and Last Check-out":
                # Fetch absolute first IN and absolute last OUT
                first_in = next((l["time"] for l in temp_logs if l["log_type"] == "IN"), None)
                last_out = next((l["time"] for l in reversed(temp_logs) if l["log_type"] == "OUT"), None)
                
                if first_in and last_out and last_out > first_in:
                    total_seconds = (last_out - first_in).total_seconds()
            else:
                # "Every Valid Check-in and Check-out" logic
                last_in = None
                for log in temp_logs:
                    if log["log_type"] == "IN" and not last_in: 
                        last_in = log["time"]
                    elif log["log_type"] == "OUT" and last_in:
                        total_seconds += (log["time"] - last_in).total_seconds()
                        last_in = None

        # Trust Frappe's official record first, fallback to raw log math if Missing/Ghost day
        if att and att.get("working_hours"):
            display_hours = frappe.utils.flt(att.working_hours)
        else:
            display_hours = round(total_seconds / 3600, 2)
            
        # total_seconds = 0
        # display_hours = 0
        # last_in = None
        # for log in temp_logs:
        #     if log["log_type"] == "IN" and not last_in: last_in = log["time"]
        #     elif log["log_type"] == "OUT" and last_in:
        #         total_seconds += (log["time"] - last_in).total_seconds()
        #         last_in = None
        # if att and att.get("working_hours"):
        #     display_hours = frappe.utils.flt(att.working_hours)
        # else:
        #     display_hours = round(total_seconds / 3600, 2)

        # --- FETCH DOCUMENTS ---
        all_leaves = frappe.get_all("Leave Application", 
            filters={"employee": employee, "docstatus": ["<", 2], "from_date": ["<=", date_str], "to_date": [">=", date_str]}, 
            fields=["name", "status", "half_day"])
            
        arq_info = frappe.db.get_value("Attendance Request", 
            {"employee": employee, "docstatus": ["<", 2], "from_date": date_str}, 
            ["name", "docstatus", "half_day", "custom_status"], as_dict=True)

        has_leave = len(all_leaves) > 0
        has_arq = bool(arq_info)

        leave_is_approved = has_leave and all(l.status == "Approved" for l in all_leaves)
        leave_is_draft = has_leave and any(l.status in ["Draft", "Open"] for l in all_leaves)
        is_full_day_leave = has_leave and (any(not l.half_day for l in all_leaves) or len(all_leaves) >= 2)
        
        arq_is_rejected = has_arq and arq_info.get("custom_status") == "Rejected"
        arq_is_submitted = has_arq and arq_info.get("docstatus") == 1 and not arq_is_rejected

        is_full_day_doc = is_full_day_leave or (has_arq and not arq_info.get("half_day") and not arq_is_rejected)

        # --- RESOLUTION LOGIC ---
        day_value = 0.0
        
        # 1. Add Leave Value
        if has_leave and leave_is_approved:
            day_value += 1.0 if is_full_day_leave else 0.5
            
        # 2. Add ARQ Value
        if has_arq and arq_is_submitted:
            day_value += 1.0 if not arq_info.get("half_day") else 0.5
            
        # 3. Add Worked Hours Value
        if display_hours >= HALF_DAY_THRESHOLD:
            day_value += 0.5

        # Draft/Rejected states always require action
        is_any_draft = leave_is_draft or (has_arq and arq_info.docstatus == 0)
        
        # VERDICT: If the day doesn't add up to 1.0, or there are drafts/rejections, show it!
        requires_action = is_any_draft or arq_is_rejected or day_value < 1.0

        if requires_action:
            l_status = ""
            if has_leave:
                l_status = "Leave Approved" if leave_is_approved else ("Leave in Draft" if leave_is_draft else "Leave Awaiting Approval")
            
            a_status = ""
            if has_arq:
                if arq_is_rejected:
                    a_status = "On-Duty Req Rejected"
                elif arq_is_submitted:
                    a_status = "On-Duty Req Approved"
                elif arq_info.docstatus == 0:
                    a_status = "On-Duty Req in Draft"
                else:
                    a_status = "On-Duty Req Awaiting Approval"

            # --- REMARK & SUFFIX LOGIC ---
            combined = " & ".join(filter(None, [l_status, a_status]))
            
            if not combined:
                if not att:
                    if display_hours:
                        remark = f"Missing Attendance Record ({display_hours}h): Regularization Required"
                    else:
                        remark = "Absent (No Checkins): Regularization Required"
                elif att.status == "Absent":
                    if display_hours == 0:
                        remark = "Absent (No Checkins): Regularization Required"
                    else:
                        remark = f"Absent (Short Attendance: {display_hours}h): Regularization Required"
                elif att.status == "Half Day":
                    remark = f"Half Day Marked ({display_hours}h): Apply Leave for remaining Half Day \nor Apply Full day On-Duty Req"
            else:
                suffix = ""
                if arq_is_rejected:
                    suffix = " (Action needed)"
                elif day_value < 1.0 and not is_any_draft:
                    # If it's mathematically incomplete and no drafts are pending, tell them to apply
                    suffix = " (Remaining half pending)"
                
                remark = f"{combined}{suffix}"
        # requires_action = True
        # is_any_draft = leave_is_draft or (has_arq and arq_info.docstatus == 0)

        # if is_any_draft or arq_is_rejected:
        #     requires_action = True 
        # elif is_full_day_doc and (leave_is_approved or arq_is_submitted):
        #     requires_action = False 
        # elif display_hours >= HALF_DAY_THRESHOLD and ((has_leave and leave_is_approved) or arq_is_submitted):
        #     requires_action = False
        # elif (has_leave and leave_is_approved) and arq_is_submitted:
        #     requires_action = False

        # if requires_action:
        #     l_status = ""
        #     if has_leave:
        #         l_status = "Leave Approved" if leave_is_approved else ("Leave in Draft" if leave_is_draft else "Leave Awaiting Approval")
            
        #     a_status = ""
        #     if has_arq:
        #         if arq_is_rejected:
        #             a_status = "On-Duty Req Rejected"
        #         elif arq_is_submitted:
        #             a_status = "On-Duty Req Approved"
        #         elif arq_info.docstatus == 0:
        #             a_status = "On-Duty Req in Draft"
        #         else:
        #             a_status = "On-Duty Req Awaiting Approval"

        #     # --- REMARK & SUFFIX LOGIC ---
        #     combined = " & ".join(filter(None, [l_status, a_status]))
            
        #     if not combined:
        #         if not att:
        #             if display_hours:
        #                 remark = f"Missing Attendance Record ({display_hours}h): Regularization Required"
        #             else:
        #                 remark = "Absent (No Checkins): Regularization Required"
        #         elif att.status == "Absent":
        #             if display_hours == 0:
        #                 remark = "Absent (No Checkins): Regularization Required"
        #             else:
        #                 remark = f"Absent (Short Attendance: {display_hours}h): Regularization Required"
        #         elif att.status == "Half Day":
        #             remark = f"Half Day Marked ({display_hours}h): Apply for remaining half"
        #     else:
        #         suffix = ""
        #         if arq_is_rejected:
        #             suffix = " (Action needed)"
        #         elif display_hours < HALF_DAY_THRESHOLD and not is_full_day_doc:
        #             if not (has_leave and has_arq):
        #                 suffix = " (Remaining half pending)"
                
        #         remark = f"{combined}{suffix}"

            leave_names_str = ", ".join([l.name for l in all_leaves]) if has_leave else None
            leave_status_str = ", ".join([l.status for l in all_leaves]) if has_leave else None
            final_arq_status = "Rejected" if arq_is_rejected else ("Submitted" if arq_is_submitted else ("Draft" if has_arq else None))

            result_list.append({
                "date": date_str,
                "employee": employee,
                "employee_name": employee_name,
                "shift": shift,
                "logs": logs,
                "hours": display_hours,
                "remark": remark,
                # Include the current status so the UI can show if it's "Absent", "Half Day", or "Missing Record"
                "current_status": current_status, 
                "leave_name": leave_names_str,
                "leave_status": leave_status_str,
                "arq_name": arq_info.get("name") if has_arq else None,
                "arq_status": final_arq_status,
                "is_full_day_doc": is_full_day_doc
            })

    # Optional: Reverse the list so the newest dates are at the top (since we iterated chronologically)
    if sort_order == "desc":
        result_list.reverse()

    return {"data": result_list, "count": len(result_list), "from_date": from_date, "to_date": to_date}
