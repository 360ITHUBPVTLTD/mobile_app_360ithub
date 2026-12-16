import frappe
from datetime import datetime, timedelta, date
from frappe.utils import get_first_day, get_last_day, add_months, getdate, add_days, now_datetime, date_diff
from mobile_app_360ithub.custom_shift_type import get_multi_employee_shifts_for_period
from frappe.utils import today  # Ensure this import is at the top of the file

@frappe.whitelist()
def get_approved_leave_applications():
    # 1. Properly define current_date
    current_date = today() 
    
    # 2. Map employees to their User IDs so the frontend can handle Reason Privacy
    all_emp = frappe.get_all("Employee", fields=["name", "user_id"])
    user_map = {emp.name: emp.user_id for emp in all_emp}

    # 3. Fetch the Leave Applications
    leave_applications = frappe.get_all(
        'Leave Application',
        filters={
            'status': 'Approved',
            'docstatus': 1,
            'to_date': ['>=', current_date]  # Filter only upcoming/ongoing leaves
        },
        fields=[
            "name", 
            "employee", 
            "employee_name", 
            "leave_approver", 
            "from_date", 
            "to_date", 
            "total_leave_days", 
            "description" # This is the Reason field
        ]
    )

    # 4. Enrich data for the Frontend
    for app in leave_applications:
        # Add the applicant's user_id for the frontend privacy check
        app["applicant_user_id"] = user_map.get(app.employee)
        
        # Add the Manager's Full Name
        if app.leave_approver:
            app["leave_approver_name"] = frappe.db.get_value("User", app.leave_approver, "full_name") or app.leave_approver
    
    return leave_applications


@frappe.whitelist()
def get_holiday_list_dates(holiday_list_name):
    """
    Returns a list of holiday date strings for a specific holiday list.
    Bypasses permission checks so Employees can see the 'Next Working Day'.
    """
    holidays = frappe.get_all(
        "Holiday", 
        filters={"parent": holiday_list_name}, 
        fields=["holiday_date"],
        order_by="holiday_date asc"
    )
    # Return as simple strings ['2026-01-01', '2026-01-04', ...]
    return [str(h.holiday_date) for h in holidays]


from frappe.utils import today, add_days, getdate


@frappe.whitelist()
def get_upcoming_holidays_filtered():
    """
    Returns holidays for the next 10 days:
    - Excludes all Sundays.
    - Includes only 1st and 3rd Saturdays.
    - Includes all other non-weekend holidays (Festivals).
    """
    today_date = today()

    holiday_lists = frappe.db.get_value("Holiday List", {"from_date": ["<=", today_date], "to_date": [">=", today_date]}, "name")
    holiday_list_name = holiday_lists
    # print("HHHHHHHHHHHHHHHHHHHHHHHoliday List Name:", holiday_list_name)  # Debugging line
    start_date = today()
    end_date = add_days(start_date, 10)
    # print("Start Date:", start_date, "End Date:", end_date)  # Debugging line
    
    raw_holidays = frappe.get_all(
        "Holiday",
        filters={
            "parent": holiday_list_name,
            "holiday_date": ["between", [start_date, end_date]]
        },
        fields=["holiday_date", "description"],
        order_by="holiday_date asc"
    )

    filtered_list = []

    for h in raw_holidays:
        dt = getdate(h.holiday_date)
        day_of_month = dt.day
        weekday = dt.weekday() # 0=Monday, 5=Saturday, 6=Sunday

        # 1. Strictly Exclude Sunday
        if weekday == 6:
            continue

        # 2. Logic for Saturdays
        if weekday == 5:
            # Calculate which Saturday of the month it is (1st, 2nd, 3rd, etc.)
            week_num = (day_of_month - 1) // 7 + 1
            if week_num in [1, 3]:
                filtered_list.append(h)
            continue # Skip 2nd, 4th, or 5th Saturdays

        # 3. Include all other holidays (Labour Day, Festivals, etc.)
        filtered_list.append(h)

    return filtered_list


@frappe.whitelist()
def get_bank_transaction_summary():
    # security check for administrator or system manager
    if "System Manager" not in frappe.get_roles() and frappe.session.user != "Administrator":
        frappe.throw("you are not authorized to view bank summaries.", frappe.PermissionError)

    return frappe.db.sql("""
        select 
            bank_account as bankAccount,
            sum(deposit) as totalDeposit,
            count(case when deposit > 0 then 1 end) as depositCount,
            sum(withdrawal) as totalWithdrawal,
            count(case when withdrawal > 0 then 1 end) as withdrawalCount,
            max(date) as lastImportedDate
        from 
            `tabBank Transaction`
        where 
            status = 'Unreconciled' 
            and docstatus < 2
        group by 
            bank_account
    """, as_dict=True)


@frappe.whitelist()
def get_unapproved_leave_applications_hr():
    all_emp = frappe.get_all("Employee",fields=["name","employee_name","user_id"])
    emp_dict = {i.user_id: i.employee_name for i in all_emp}

    leave_applications = frappe.get_all(
        'Leave Application',
        filters={
            'docstatus': 0,
            "status": ("not in", ["Cancelled"]),
        },
        # CHANGED: 'leave_reason' to 'description'
        fields=['employee_name',"leave_approver",'posting_date','from_date', 'to_date', 'total_leave_days','name', 'description','leave_type']
    )
    
    for app in leave_applications:
        if app.leave_approver and app.leave_approver in emp_dict:
            app["leave_approver_name"] = emp_dict[app.leave_approver]
            app["leave_type_name"] = app.leave_type
    return leave_applications




# from mobile_app_360ithub.custom_employee import get_employees_with_absent


@frappe.whitelist()
def get_hr_absent_dashboard_data(from_date=None, to_date=None, employee=None, sort_order="desc"):
    if not from_date or not to_date or from_date == "undefined":
        to_date = today()
        from_date = str(add_days(to_date, -30))

    yesterday = add_days(today(), -1)
    # We shouldn't ask employees to regularize future dates
    end_date = min(getdate(to_date), getdate(yesterday))
    start_date = getdate(from_date)
    
    # Resolve Target Employee List
    employee_list = []
    if employee and employee not in ["", "undefined", "null"]:
        # kept from Beverich: an inactive employee has no absent days to show
        if frappe.db.get_value("Employee", employee, "status") != "Active":
            return {"data": [], "count": 0, "from_date": from_date, "to_date": to_date}
        employee_list.append(employee)
    else:
        user_roles = set(frappe.get_roles())
        clarity_settings = frappe.get_cached_doc("Mobile App Admin Settings")
        master_roles = set([row.role for row in clarity_settings.get("hr_admin_role", [])])
        additional_roles = {"System Manager", "HR User","HR Manager"}
        master_roles.update(additional_roles)
        if user_roles.intersection(master_roles):
            employee_list = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name")
        else:
            my_employee_id = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
            if my_employee_id:
                employee_list.append(my_employee_id)

    if not employee_list:
        return {"data": [], "count": 0}

    # -------------------------------------------------------------
    # 1. BULK DATABASE PRE-FETCHING (Exactly 7 clean queries total)
    # -------------------------------------------------------------
    
    # Q1: Employee Tenure & Profile Data
    employees_details = frappe.get_all("Employee",
        filters={"name": ["in", employee_list]},
        fields=["name", "employee_name", "date_of_joining", "relieving_date", "holiday_list", "company"]
    )
    emp_detail_map = {e.name: e for e in employees_details}

    # Q2: Resolve Multi-Employee Shifts and Metadata
    shifts_by_emp_and_date, shift_metadata = get_multi_employee_shifts_for_period(employee_list, start_date, end_date)
    # Q3: Pre-Fetch Holiday Map
    holiday_lists = list(set([e.holiday_list for e in employees_details if e.holiday_list]))
    holiday_map = {}
    if holiday_lists:
        holidays = frappe.get_all("Holiday",
            filters={"parent": ["in", holiday_lists], "holiday_date": ["between", [start_date, end_date]]},
            fields=["parent", "holiday_date"]
        )
        for h in holidays:
            hl = h.parent
            if hl not in holiday_map:
                holiday_map[hl] = {}
            holiday_map[hl][str(h.holiday_date)] = h.half_day
    
    # Q4: Pre-Fetch Attendance Records
    attendances = frappe.get_all("Attendance",
        filters={"employee": ["in", employee_list], "attendance_date": ["between", [start_date, end_date]], "docstatus": ["<", 2]},
        fields=["name", "employee", "attendance_date", "status", "docstatus", "working_hours"]
    )
    attendance_map = {emp: {} for emp in employee_list}
    for att in attendances:
        attendance_map[att.employee][str(att.attendance_date)] = att

    # Q5: Pre-Fetch Employee Check-ins
    start_dt, end_dt = f"{start_date} 00:00:00", f"{end_date} 23:59:59"
    checkins = frappe.get_all("Employee Checkin",
        filters={"employee": ["in", employee_list], "time": ["between", [start_dt, end_dt]], "skip_auto_attendance": 0, "system_generated": 0},
        fields=["employee", "time", "log_type"],
        order_by="time asc"
    )
    checkin_map = {emp: {} for emp in employee_list}
    for chk in checkins:
        emp = chk.employee
        date_str = str(chk.time.date())
        if date_str not in checkin_map[emp]:
            checkin_map[emp][date_str] = []
        checkin_map[emp][date_str].append(chk)

    # Q6: Pre-Fetch Leave Applications
    leaves = frappe.get_all("Leave Application",
        filters={"employee": ["in", employee_list], "docstatus": ["<", 2], "from_date": ["<=", end_date], "to_date": [">=", start_date]},
        fields=["name", "employee", "from_date", "to_date", "status", "half_day"]
    )
    leave_map = {emp: {} for emp in employee_list}
    for lv in leaves:
        emp = lv.employee
        lv_start = max(getdate(lv.from_date), start_date)
        lv_end = min(getdate(lv.to_date), end_date)
        curr = lv_start
        while curr <= lv_end:
            date_str = str(curr)
            if date_str not in leave_map[emp]:
                leave_map[emp][date_str] = []
            leave_map[emp][date_str].append(lv)
            curr = add_days(curr, 1)

    # Q7: Pre-Fetch Attendance Requests
    arqs = frappe.get_all("Attendance Request",
        filters={"employee": ["in", employee_list], "docstatus": ["<", 2], "from_date": ["between", [start_date, end_date]]},
        fields=["name", "employee", "from_date", "docstatus", "half_day", "custom_status"]
    )
    arq_map = {emp: {} for emp in employee_list}
    for arq in arqs:
        arq_map[arq.employee][str(getdate(arq.from_date))] = arq

    # Global Settings Fetch
    hrms_implementation_date = getdate("2020-01-01")
    try:
        implementation_date = frappe.db.get_single_value("Mobile App Admin Settings", "360_hrms_implementation")
        if implementation_date:
            hrms_implementation_date = getdate(implementation_date)
    except Exception as e:
        frappe.log_error(message=f"Unable to get HRMS Implementation Date: \n{e}", title="Mobile App Admin Settings")

    # -------------------------------------------------------------
    # 2. IN-MEMORY COMPILE STAGE (Ultra Fast O(E * D) Lookups)
    # -------------------------------------------------------------
    result_list = []
    
    for emp in employee_list:
        emp_meta = emp_detail_map.get(emp)
        
        if not emp_meta:
            
            continue
            
        emp_name = emp_meta.employee_name
        emp_holiday_list = emp_meta.holiday_list
        
        # Calculate Employee Specific Start/End Boundaries
        emp_start = start_date
        emp_end = end_date
        
        doj = emp_meta.get("date_of_joining")
        relieving = emp_meta.get("relieving_date")
        
        if doj and getdate(doj) > emp_start:
            emp_start = getdate(doj)
        if relieving and getdate(relieving) < emp_end:
            emp_end = getdate(relieving)
        if hrms_implementation_date and emp_start < hrms_implementation_date:
            emp_start = hrms_implementation_date
            
        if emp_start > emp_end:
            
            continue
            
        total_days = date_diff(emp_end, emp_start) + 1
        
        for i in range(total_days):
            
            current_date = add_days(emp_start, i)
            date_str = str(current_date)
            
            # Holiday Check
            is_holiday = False
            is_half_holiday = False
            if emp_holiday_list and emp_holiday_list in holiday_map:
                if date_str in holiday_map[emp_holiday_list]:
                    is_half_holiday = bool(holiday_map[emp_holiday_list][date_str])
                    is_holiday = not is_half_holiday
            
            # Fetch Attendance
            att = attendance_map[emp].get(date_str)
            if att and att.status in ["Present", "On Leave", "Work From Home"] and att.docstatus == 1:
                
                continue
                
            if not att and is_holiday:
                
                continue

            current_status = att.status if att else "Missing Record"

            # Resolve Shift & Thresholds
            
            shift = shifts_by_emp_and_date[emp].get(date_str)
            meta = shift_metadata.get(shift) if shift else None
            
            calc_rule = "Every Valid Check-in and Check-out"
            HALF_DAY_THRESHOLD = 4.0
            
            if meta:
                calc_rule = meta.get("working_hours_calculation_based_on") or calc_rule
                HALF_DAY_THRESHOLD = meta.get("working_hours_threshold_for_absent") or HALF_DAY_THRESHOLD

            # Checkins logic
            temp_logs = checkin_map[emp].get(date_str, [])
            # if temp_logs and len(temp_logs) % 2 != 0:
            #     if temp_logs[-1]["log_type"] == "IN":
            #         temp_logs.append({"time": temp_logs[-1]["time"] + timedelta(minutes=1), "log_type": "OUT"})

            total_seconds = 0
            display_hours = 0
            if temp_logs:
                if calc_rule == "First Check-in and Last Check-out":
                    first_in = next((l["time"] for l in temp_logs if l["log_type"] == "IN"), None)
                    last_out = next((l["time"] for l in reversed(temp_logs) if l["log_type"] == "OUT"), None)
                    if first_in and last_out and last_out > first_in:
                        total_seconds = (last_out - first_in).total_seconds()
                else:
                    last_in = None
                    for log in temp_logs:
                        if log["log_type"] == "IN" and not last_in: 
                            last_in = log["time"]
                        elif log["log_type"] == "OUT" and last_in:
                            total_seconds += (log["time"] - last_in).total_seconds()
                            last_in = None

            if att and att.get("working_hours"):
                display_hours = frappe.utils.flt(att.working_hours)
            else:
                display_hours = round(total_seconds / 3600, 2)

            # Documents
            all_leaves = leave_map[emp].get(date_str, [])
            arq_info = arq_map[emp].get(date_str)

            has_leave = len(all_leaves) > 0
            has_arq = bool(arq_info)

            leave_is_approved = has_leave and all(l.status == "Approved" for l in all_leaves)
            leave_is_draft = has_leave and any(l.status in ["Draft", "Open"] for l in all_leaves)
            is_full_day_leave = has_leave and (any(not l.half_day for l in all_leaves) or len(all_leaves) >= 2)
            
            arq_is_rejected = has_arq and arq_info.get("custom_status") == "Rejected"
            arq_is_submitted = has_arq and arq_info.get("docstatus") == 1 and not arq_is_rejected

            is_full_day_doc = is_full_day_leave or (has_arq and not arq_info.get("half_day") and not arq_is_rejected)

            # Math Resolvers
            day_value = 0.0
            if is_half_holiday:
                # print("HHHHHHHHHHHHHHHHHHDDDDDDDDDDDDDDD")
                day_value += 0.5
            if has_leave and leave_is_approved:
                # print("LLLLLLLLLLLLllllleave")
                day_value += 1.0 if is_full_day_leave else 0.5
            if has_arq and arq_is_submitted:
                # print("AAAAAAAAAAAAAAAAAAAaaaaaRRRRQQQQ")
                day_value += 1.0 if not arq_info.get("half_day") else 0.5
            if display_hours >= HALF_DAY_THRESHOLD:
                # print("DDDDDDDDDDDDDDDDDDDddddddddddisplay hours >= HALF_DAY_THRESHOLD")
                day_value += 0.5

            is_any_draft = leave_is_draft or (has_arq and arq_info.docstatus == 0)
            requires_action = is_any_draft or arq_is_rejected or day_value < 1.0

            # print("YYTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTTT",requires_action , day_value)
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
                        suffix = " (Remaining half pending)"
                    
                    remark = f"{combined}{suffix}"

                leave_names_str = ", ".join([l.name for l in all_leaves]) if has_leave else None
                leave_status_str = ", ".join([l.status for l in all_leaves]) if has_leave else None
                final_arq_status = "Rejected" if arq_is_rejected else ("Submitted" if arq_is_submitted else ("Draft" if has_arq else None))
                # print("AAAAAAAAAaaaaaaaaaaaaaaaa", final_arq_status)
                result_list.append({
                    "date": date_str,
                    "employee": emp,
                    "employee_name": emp_name,
                    "shift": shift,
                    "logs": temp_logs,
                    "hours": display_hours,
                    "remark": remark,
                    "current_status": current_status, 
                    "leave_name": leave_names_str,
                    "leave_status": leave_status_str,
                    "arq_name": arq_info.get("name") if has_arq else None,
                    "arq_status": final_arq_status,
                    "is_full_day_doc": is_full_day_doc
                })

    # Sort the global aggregated dataset
    if sort_order == "desc":
        result_list.sort(key=lambda x: x['date'], reverse=True)
    else:
        result_list.sort(key=lambda x: x['date'])

    

    return {"data": result_list, "count": len(result_list), "from_date": from_date, "to_date": to_date}
    
# @frappe.whitelist()
# def get_hr_absent_dashboard_data(from_date=None, to_date=None, employee=None, sort_order="desc"):
#     """
#     This is the single source of truth for both Employee and HR dashboards.
#     - If 'employee' is passed, it runs for that employee (for HR filter).
#     - If 'employee' is NOT passed, it runs for the logged-in user's employee record.
#     - An HR Manager (or user with read access to all Attendance) can pass an empty 'employee'
#       to fetch data for ALL employees.
#     """
#     if not from_date or not to_date or from_date == "undefined":
#         to_date = today()
#         from_date = str(add_days(to_date, -30))

#     end_date = min(getdate(to_date), getdate(today()))
#     start_date = getdate(from_date)
    
#     employee_list = []
#     if employee and employee not in ["", "undefined", "null"]:
#         # Case 1: HR has filtered for a specific employee
#         employee_list.append(employee)
#     else:
#         # Case 2: No specific employee filtered. Who is calling?
#         if frappe.has_permission("Attendance", "read"): # Check if user can see others' attendance
#             # User is likely HR/Manager. Fetch all active employees.
#             employee_list = frappe.get_all("Employee", filters={"status": "Active"}, pluck="name")
#         else:
#             # User is a regular employee. Fetch only their own record.
#             my_employee_id = frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name")
#             if my_employee_id:
#                 employee_list.append(my_employee_id)

#     if not employee_list:
#         return {"data": [], "count": 0}

#     result_list = []
    
#     # Iterate through the list of employees to process
#     for emp in employee_list:
        
#         resp_data = get_employees_with_absent(
#                                             from_date=from_date, 
#                                             to_date=to_date, 
#                                             employee=emp, 
#                                             sort_order=sort_order
#                                         )
#         emp_result_list = resp_data["data"]
#         result_list.extend(emp_result_list)
        

#     if sort_order == "desc":
#         result_list.sort(key=lambda x: x['date'], reverse=True)
#     else:
#         result_list.sort(key=lambda x: x['date'])

#     return {"data": result_list, "count": len(result_list), "from_date": from_date, "to_date": to_date}



# For Management Team auto attendance 13 march

from frappe.utils import get_first_day, today, add_days, getdate

def mark_management_attendance():
    """Run daily via scheduler to mark attendance for management (Month-to-Date)"""
    
    # Update these with actual Employee IDs
    management_employees =[
        "HR-EMP-00001", # Sridhar
        "HR-EMP-00003", # Swarup
        "HR-EMP-00007", # Sridevi
        "HR-EMP-00008", # Pathy
        "HR-EMP-00009"  # Shivalingu
    ]

    # Check from the 1st of the current month up to today
    start_date = get_first_day(today())
    end_date = today()

    for emp_id in management_employees:
        emp = frappe.get_doc("Employee", emp_id)
        if emp.status != "Active":
            continue

        holiday_list = emp.holiday_list or frappe.db.get_value("Company", emp.company, "default_holiday_list")

        current_date = getdate(start_date)
        while current_date <= getdate(end_date):
            date_str = str(current_date)

            # 1. Skip if on Approved Leave
            if frappe.db.exists("Leave Application", {"employee": emp_id, "docstatus": 1, "from_date":["<=", date_str], "to_date": [">=", date_str]}):
                current_date = add_days(current_date, 1)
                continue

            # 2. Skip if Holiday
            if holiday_list and frappe.db.exists("Holiday", {"parent": holiday_list, "holiday_date": date_str}):
                current_date = add_days(current_date, 1)
                continue

            # 3. Check existing attendance for this specific date
            existing_att = frappe.db.exists("Attendance", {"employee": emp_id, "attendance_date": date_str, "docstatus":["<", 2]})
            
            if existing_att:
                att_status = frappe.db.get_value("Attendance", existing_att, "status")
                if att_status == "Present":
                    # Already correct, move to the next day!
                    current_date = add_days(current_date, 1)
                    continue
                else:
                    # It is Absent or Half Day! We must cancel it to fix it.
                    doc = frappe.get_doc("Attendance", existing_att)
                    if doc.docstatus == 1:
                        doc.cancel()
                    else:
                        frappe.delete_doc("Attendance", existing_att)

            # 4. Create the correct "Present" Attendance
            att = frappe.get_doc({
                "doctype": "Attendance",
                "employee": emp_id,
                "attendance_date": date_str,
                "status": "Present",
                "company": emp.company
            })
            att.insert(ignore_permissions=True)
            att.submit()

            # Move to next day
            current_date = add_days(current_date, 1)





from frappe import _
# kept from Beverich
from frappe.utils import get_first_day, get_last_day, add_months, getdate, add_days, now_datetime
from frappe.utils import getdate, today, format_date

def clear_attendance_request_conflict(doc, method=None):
    """
    EXPERT PATH CLEARER (Corrected Permission Bypass):
    Cancels existing attendance so the ARQ can overwrite it.
    Uses flags.ignore_permissions to bypass user role restrictions.
    """
    # -------------------------------
    # 🔹 PART 1: Set Approver Employee
    # -------------------------------
    if doc.custom_attendance_request_approver:
        employee = frappe.db.get_value(
            "Employee",
            {"user_id": doc.custom_attendance_request_approver},
            "name"
        )

        if employee:
            doc.custom_attendance_request_approver_employee = employee
        else:
            doc.custom_attendance_request_approver_employee = None
            # Optional strict validation:
            # frappe.throw("No Employee found for selected Approver User")

    # Look for existing attendance (Draft or Submitted)
    existing_att = frappe.db.get_value("Attendance", {
        "employee": doc.employee,
        "attendance_date": doc.from_date,
        "docstatus": ["<", 2] 
    }, ["name", "docstatus"], as_dict=True)

    if existing_att:
        if existing_att.docstatus == 1:
            # For Submitted records: MUST use cancel()
            att_doc = frappe.get_doc("Attendance", existing_att.name)
            att_doc.flags.ignore_permissions = True
            att_doc.cancel()
        else:
            # For Draft records: Use delete_doc
            # delete_doc DOES accept ignore_permissions as a direct argument
            frappe.delete_doc("Attendance", existing_att.name, ignore_permissions=True)
        
        # CRITICAL: Force DB to save and clear cache 
        # so standard HRMS validation sees the record is GONE.
        frappe.db.commit()
        frappe.clear_cache()
        
        # frappe.msgprint(_("Note: Biometric record {0} cleared to allow regularization.").format(existing_att.name))


@frappe.whitelist()
def auto_submit_on_approval(doc, method=None):
    """
    Expert Hook: Triggered when a manager clicks 'Save'.
    If the status is 'Approved' and the user is the designated approver,
    the system forces a SUBMIT to bypass role permission limits.
    """
    # 1. Only run if the document is a Draft and the status is set to Approved
    if doc.docstatus == 0 and doc.custom_status == "Approved":
        
        current_user = frappe.session.user
        master_roles = set()
        master_roles.add("System Manager")
        try:
            clarity_settings = frappe.get_cached_doc("Mobile App Admin Settings")
            master_roles = set([row.role for row in clarity_settings.get("hr_admin_role", [])])
        except frappe.DoesNotExistError:
            # Fallback if settings document has not been initialized yet
            pass
        
        user_roles = set(frappe.get_roles(current_user))
        
        # 2. Authorization Evaluation
        is_admin = bool(user_roles.intersection(master_roles))
        is_approver = (current_user == doc.custom_attendance_request_approver)
        
        # If the user is neither an authorized admin nor the designated approver, block the action
        if not (is_admin or is_approver):
            approver_name = frappe.db.get_value("User", doc.custom_attendance_request_approver, "full_name") or doc.custom_attendance_request_approver
            frappe.throw(
                _("Only the designated approver ({0}) or an authorized HR Admin is permitted to approve this request.")
                .format(approver_name)
            )
        
            # 3. FORCE SUBMIT: This bypasses the need for the "Submit" checkbox in Role Permissions
        doc.flags.ignore_permissions = True
        doc.submit()
        
        # Add a comment for the audit trail
        frappe.msgprint(frappe._("Attendance Request for {0} has been officially Approved and Submitted.").format(doc.employee_name))

def validate_approver_authority(doc, method=None):
    """
    Expert Authority Hook:
    Prevents unauthorized users from changing the status to Approved or Rejected.
    """
    # 1. We only care if someone is trying to Approve or Reject
    if doc.custom_status in ["Approved", "Rejected"]:
        
        current_user = frappe.session.user
        
        # 2. Bypass check for Administrator (System override)
        if current_user == "Administrator":
            return
        
        user_roles = set(frappe.get_roles())
        clarity_settings = frappe.get_cached_doc("Mobile App Admin Settings")
        master_roles = set([row.role for row in clarity_settings.get("hr_admin_role", [])])
        if user_roles.intersection(master_roles):
            return

        # 3. Check if the logged-in user is NOT the designated approver
        if current_user != doc.custom_attendance_request_approver:
            
            # Fetch the actual Name of the designated approver for the message
            approver_full_name = frappe.db.get_value("User", doc.custom_attendance_request_approver, "full_name") or doc.custom_attendance_request_approver
            
            # 4. Throw a hard error to block the save
            frappe.throw(
                frappe._("Only the designated approver ({0}) is authorized to {1} this request.").format(
                    frappe.bold(approver_full_name), 
                    doc.custom_status.lower()
                )
            )


# ---- Beverich-only (mobile_app_360ithub) ----

def get_dt_fmt(d):
    """Formats date strictly as DD-MM-YYYY (e.g., 17-04-2026)"""
    return getdate(d).strftime("%d-%m-%Y")

def get_user_full_name(user_id):
    """Fetches the actual Full Name of a User ID (Email)"""
    return frappe.db.get_value("User", user_id, "full_name") or "User"

def get_hr_manager_emails():
    """Fetches all emails of users with the HR Manager role"""
    return [u.parent for u in frappe.get_all("Has Role", filters={"role": "HR Manager"}, fields=["parent"])]

def get_employee_email(employee):
    """Fetches employee email from master"""
    return frappe.db.get_value("Employee", employee, "prefered_email") or \
           frappe.db.get_value("Employee", employee, "user_id")

def handle_leave_email_triggers(doc, method=None):
    # Rule: Backdated applications do NOT trigger mail
    if getdate(doc.from_date) < getdate(today()):
        return

    # A. On Application -> Send to Approver
    if method == "after_insert" and doc.leave_approver:
        approver_name = get_user_full_name(doc.leave_approver)
        subject = _("New Leave Application: {0}").format(doc.employee_name)
        message = f"""
            <div style="font-family: sans-serif; color: #333;">
                <p>Dear <b>{approver_name}</b>,</p>
                <p>A new leave request from <b>{doc.employee_name}</b> is pending your approval.</p>
                <p><b>Dates:</b> {get_dt_fmt(doc.from_date)} to {get_dt_fmt(doc.to_date)}</p>
                <p><b>Type:</b> {doc.leave_type}</p>
                <p><a href="{frappe.utils.get_url_to_form(doc.doctype, doc.name)}"style="background-color: #3498DB; color: white; padding: 10px 20px; text-decoration: none; border-radius: 4px; display: inline-block;">Click here to View & Approve</a></p>
            </div>
        """
        frappe.sendmail(recipients=[doc.leave_approver], subject=subject, message=message, now=True)

    # B. On Approval -> Send to Everyone
    elif method == "on_submit" and doc.status == "Approved":
        recipients = list(set([get_employee_email(doc.employee), doc.leave_approver] + get_hr_manager_emails()))
        subject = _("Leave Approved: {0}").format(doc.employee_name)
        message = f"""
            <div style="font-family: sans-serif;">
                <p>Dear Team,</p>
                <p>The leave application for <b>{doc.employee_name}</b> has been <b>Approved</b>.</p>
                <p><b>Period:</b> {get_dt_fmt(doc.from_date)} to {get_dt_fmt(doc.to_date)}</p>
            </div>
        """
        frappe.sendmail(recipients=recipients, subject=subject, message=message, now=True)

def handle_arq_email_triggers(doc, method=None):
    if method == "after_insert" and doc.custom_attendance_request_approver:
        approver_name = get_user_full_name(doc.custom_attendance_request_approver)
        subject = _("On-Duty Request: {0}").format(doc.employee_name)
        message = f"""
            <div style="font-family: sans-serif;">
                <p>Dear <b>{approver_name}</b>,</p>
                <p><b>{doc.employee_name}</b> has submitted an On-Duty/Regularization request.</p>
                <p><b>Date:</b> {get_dt_fmt(doc.from_date)}</p>
                <p><b>Reason:</b> {doc.reason}</p>
                <p><a href="{frappe.utils.get_url_to_form(doc.doctype, doc.name)}" style="background-color: #3498DB; color: white; padding: 10px 20px; text-decoration: none; border-radius: 4px; display: inline-block;">View Request</a></p>
            </div>
        """
        frappe.sendmail(recipients=[doc.custom_attendance_request_approver], subject=subject, message=message, now=True)

def handle_ot_email_triggers(doc, method=None):
    # Requirement: Only trigger on Application (after_insert)
    if method == "after_insert":
        # FIX: Changed 'doc.approver' to 'doc.overtime_request_approver' 
        # to match your system's actual field name.
        approver = getattr(doc, "overtime_request_approver", None) or \
                   frappe.db.get_value("Employee", doc.employee, "leave_approver")
        
        if approver:
            approver_name = get_user_full_name(approver)
            subject = _("New OT Request: {0}").format(doc.employee_name)
            
            message = f"""
                <div style="font-family: sans-serif; color: #333;">
                    <p>Dear <b>{approver_name}</b>,</p>
                    <p>An Overtime request has been submitted by <b>{doc.employee_name}</b> and is awaiting your approval.</p>
                    <hr style="border: none; border-top: 1px solid #eee;">
                    <p><b>Date:</b> {get_dt_fmt(doc.date)}</p>
                    <p><b>Requested Hours:</b> {getattr(doc, 'overtime_hours', 'N/A')}</p>
                    <hr style="border: none; border-top: 1px solid #eee;">
                    <p><a href="{frappe.utils.get_url_to_form(doc.doctype, doc.name)}" 
                          style="background-color: #3498DB; color: white; padding: 10px 20px; text-decoration: none; border-radius: 4px; display: inline-block;">
                          Review OT Request
                       </a></p>
                </div>
            """
            
            frappe.sendmail(
                recipients=[approver], 
                subject=subject, 
                message=message, 
                now=True
            )

def send_salary_slip_with_pdf(doc, method=None):
    """
    Corrected Version:
    Derives Month and Year from start_date to avoid AttributeError.
    """
    # 1. Fetch Recipient Email
    emp_email = get_employee_email(doc.employee)
    
    if not emp_email:
        return

    try:
        # 2. Derive Month and Year from start_date (e.g., "April" and "2026")
        # doc.start_date is a date object or string like "2026-04-01"
        dt_obj = getdate(doc.start_date)
        month_name = dt_obj.strftime("%B")
        year_val = dt_obj.strftime("%Y")

        # 3. Generate PDF using your specific Print Format
        pdf_content = frappe.get_print(
            "Salary Slip", 
            doc.name, 
            print_format="Salary Slip Custom Print Format", 
            as_pdf=True
        )
        
        # 4. Format Dates for the Message
        period_start = get_dt_fmt(doc.start_date)
        period_end = get_dt_fmt(doc.end_date)
        
        subject = _("Salary Slip: {0} {1}").format(month_name, year_val)
        
        message = f"""
            <div style="font-family: sans-serif; color: #333;">
                <p>Dear <b>{doc.employee_name}</b>,</p>
                <p>Please find attached your salary slip for the period <b>{period_start}</b> to <b>{period_end}</b>.</p>
                <br>
                <p>Regards,<br>Shanthala Chits Pvt Ltd</p>
            </div>
        """
        
        # 5. Send Email with corrected Attachment Name
        frappe.sendmail(
            recipients=[emp_email], 
            subject=subject, 
            message=message, 
            attachments=[{
                "fname": f"Salary_Slip_{doc.employee_name}_{month_name}_{year_val}.pdf", 
                "fcontent": pdf_content
            }],
            now=True
        )
        
        # Optional: Log success for HR to see in Desk
        frappe.msgprint(_("Salary Slip for {0} has been emailed to {1}").format(doc.employee_name, emp_email))

    except Exception:
        # Log the error in the 'Error Log' list if it fails
        frappe.log_error(title="Salary Slip Email System Failure", message=frappe.get_traceback())
