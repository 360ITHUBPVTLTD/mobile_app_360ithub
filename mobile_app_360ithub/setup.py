import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

def after_migrate():
    """
    Triggered by 'bench migrate'.
    """
    create_custom_fields(get_custom_fields(), ignore_validate=True)





def get_custom_fields():
    """
    Exact field definitions extracted from Fixtures + Employee Config.
    """
    
    desired_fields = {
                                "Employee": [
                                    {
                                        "fieldname": "attendance_config_section",
                                        "label": "Attendance Configuration",
                                        "fieldtype": "Section Break",
                                        "insert_after": "approvers_section"
                                    },
                                    {
                                        "fieldname": "checkin_method",
                                        "label": "Check-in Method",
                                        "fieldtype": "Select",
                                        "options": "Mobile App\nBiometric",
                                        "default": "Biometric",
                                        "insert_after": "attendance_config_section",
                                        "reqd": "1" 
                                    },
                                    {
                                        "fieldname": "geo_fencing_applicable",
                                        "label": "Geo Fencing Applicable",
                                        "fieldtype": "Check",
                                        "default": "0",
                                        "insert_after": "checkin_method",
                                        "depends_on": "eval:doc.checkin_method == 'Mobile App'"
                                    }
                                ],
                                "Attendance": [
                                    {
                                        "fieldname": "custom_attendance_note",
                                        "label": "Attendance Note",
                                        "fieldtype": "Small Text",
                                        "insert_after": "status",
                                        "read_only": "1",
                                        # "is_system_generated": "0"
                                    },
                                    {
                                        "fieldname": "checkin_logs_html",
                                        "label": "Checkin Logs",
                                        "fieldtype": "HTML",
                                        "insert_after": "shift"
                                    }
                                ],
                                
                                "Employee Checkin": [
                                    {
                                        "fieldname": "device_name",
                                        "label": "Device Name",
                                        "fieldtype": "Data",
                                        "insert_after": "device_id",
                                        "read_only": "1",
                                        # "is_system_generated": "0"
                                    },
                                    {
                                        "fieldname": "system_generated",
                                        "label": "System Generated",
                                        "fieldtype": "Check",
                                        "insert_after": "attendance",
                                        "read_only": "1",
                                        # "is_system_generated": "0"
                                    }
                                ],
                                "Attendance Request":[
                                    {
                                        "fieldname": "custom_section_break_b3pre",
                                        "label": "",
                                        "fieldtype": "Section Break",
                                        "insert_after": "half_day_date"
                                    },
                                    {
                                        "fieldname": "custom_existing_checkins",
                                        "label": "Existing Check-ins",
                                        "fieldtype": "HTML",
                                        "insert_after": "custom_section_break_b3pre"
                                    },
                                    {
                                        "fieldname": "custom_attendance_request_approver",
                                        "label": "Attendance Request Approver",
                                        "fieldtype": "Link",
                                        "options": "User",
                                        "insert_after": "company"
                                    },
                                    {
                                        "fieldname": "custom_status",
                                        "label": "Status",
                                        "fieldtype": "Select",
                                        "options": "Applied\nApproved\nRejected",
                                        "insert_after": "include_holidays"
                                    },
                                    {
                                        "fieldname": "custom_check_in_time",
                                        "label": "Check In Time",
                                        "fieldtype": "Time",
                                        "insert_after": "from_date"
                                    }, 
                                    {
                                        "fieldname": "custom_check_out_time",
                                        "label": "Check Out Time",
                                        "fieldtype": "Time",
                                        "insert_after": "custom_check_in_time"
                                    }, 
                                    {
                                        "fieldname": "custom_threshold_calculator",
                                        "label": "Threshold Calculator",
                                        "fieldtype": "HTML",
                                        "insert_after": "half_day"
                                    },
                                    {
                                        "fieldname": "custom_attendance_request_approver_employee",
                                        "label": "Attendance Request Approver Employee",
                                        "fieldtype": "Link",
                                        "options": "Employee",
                                        "insert_after": "custom_threshold_calculator",
                                        "read_only": 1,
                                        "hidden": 1
                                    },
                                           

                                ],
                                "Leave Application": [
                                    {
                                        "fieldname": "custom_checkin_logs_html",
                                        "label": "Check-in Logs",
                                        "fieldtype": "HTML",
                                        "insert_after": "leave_type"
                                    }
                                ],
                                "Shift Type":[
                                    {
                                        "fieldname": "custom_is_half_day_shift",
                                        "label": "Is Half Day Shift",
                                        "fieldtype": "Check",
                                        "insert_after": "enable_auto_attendance"
                                    }
                                ],
                                "Shift Assignment":[
                                    {
                                        "fieldname": "custom_advanced_shift_schedule",
                                        "label": "Advanced Shift Scheduler",
                                        "fieldtype": "Link",
                                        "options": "Advanced Shift Scheduler",
                                        "insert_after": "shift_schedule_assignment"
                                    }
                                ]

                            }
    custom_fields_to_create = {}

    employee_fields = [df.fieldname for df in frappe.get_meta("Employee").fields]

    if "custom_anniversary_date" not in employee_fields:
        if "Employee" not in custom_fields_to_create:
            custom_fields_to_create["Employee"] = []
        custom_fields_to_create["Employee"].append(
            {
                "fieldname": "custom_anniversary_date",
                "label": "Anniversary Date",
                "fieldtype": "Date",
                "insert_after": "marital_status"
            }
        )

    

    for doctype, fields in desired_fields.items():
        try:
            # Get a list of all existing fieldnames for this DocType
            existing_fieldnames =[df.fieldname for df in frappe.get_meta(doctype).fields]
            
            # Keep only the fields that are NOT currently in the DocType
            valid_fields = [f for f in fields if f.get("fieldname") not in existing_fieldnames]
            
            # If there are fields left to create, add them to our final dict
            if valid_fields:
                custom_fields_to_create[doctype] = valid_fields
                
        except Exception:
            # If the DocType itself doesn't exist yet, we pass all fields
            custom_fields_to_create[doctype] = fields
    
    return custom_fields_to_create
    


