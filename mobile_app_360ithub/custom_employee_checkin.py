import frappe
import json
import re
import requests
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape
from frappe.utils import now_datetime, today, add_to_date, getdate, get_datetime, add_days, cint
from frappe.utils.background_jobs import is_job_enqueued
from werkzeug.wrappers import Response
# kept from Beverich
from frappe.utils import now_datetime, today, getdate




def checkin_before_insert(doc, method):
    try:
        emp_checkin_method = frappe.db.get_value("Employee", doc.employee, "checkin_method")
        if doc.system_generated == 1:
            pass
        elif emp_checkin_method == "Mobile App":
            if doc.device_id:
                frappe.throw(("You are allowed to checkin using Mobile App only."))
            elif not doc.custom_custom_lat_long:
                frappe.throw(("Latitude and Longitude is required for login via Mobile App."))
        elif emp_checkin_method == "Biometric":
            if doc.custom_hrms_360ithub:
                frappe.throw(("You are allowed to checkin using Biometric only."))
            elif not doc.device_id:
                frappe.throw(("Device ID is required."))
            
    except Exception as e:
        frappe.log_error(message=str(e), title="Error in checkin_before_insert")
        frappe.throw(("Failed to get method {0} with {1}").format(method, e))



@frappe.whitelist(allow_guest=True)
def biometric_login(**kwargs):
    """
    Biometric Device Endpoint.
    Maintains strict response format for hardware compatibility.
    Logs activity to 'Integration Request'.
    """
    
    # 1. Capture Raw Data
    # We prioritize capturing the data before logic runs.
    raw_data = frappe.form_dict
    
    # 2. Create Audit Log (Status: Queued)
    log = create_integration_log(raw_data)
    
    try:
        # ---------------------------------------
        # VALIDATION: Missing Code
        # ---------------------------------------
        
        employee_code = raw_data.get("employee_code")
        if not employee_code:
            msg = "Employee code missing"
            update_log(log, "Failed", output={"message": msg})
            return {"status": False, "message": msg}

        # ---------------------------------------
        # LOGIC: Find Employee
        # ---------------------------------------
        employee, status = find_employee_by_code(employee_code)

        if not employee:
            msg = "Employee not found"
            update_log(log, "Failed", output={"message": msg})
            return {"status": False, "message": msg}

        if status != "Active":
            msg = "Employee is not active"
            update_log(log, "Failed", output={"message": msg})
            return {"status": False, "message": msg}

        # ---------------------------------------
        # LOGIC: Determine IN/OUT & Time
        # ---------------------------------------
        # Use provided time or current server time
        raw_time = raw_data.get("log_datetime")
        log_dt = parse_punch_time(raw_time) if raw_time else now_datetime()
        if not log_dt:
            msg = f"Invalid log_datetime: {raw_time}"
            update_log(log, "Failed", output={"message": msg})
            return {"status": False, "message": msg}

        # ---------------------------------------
        # ACTION: Create Check-in
        # ---------------------------------------
        result, checkin_name, new_log_type = create_biometric_checkin(
            employee,
            log_dt,
            device_id=raw_data.get("device_id", "ID Not Provided"),
            device_name=raw_data.get("device_name", "Name Not Provided"),
        )

        if result == "duplicate":
            msg = f"Duplicate skipped for {employee} at {log_dt}"
            update_log(log, "Completed", output={"message": msg, "checkin": checkin_name})
            return {"status": True, "message": msg}

        # ---------------------------------------
        # SUCCESS RESPONSE (Strict Format)
        # ---------------------------------------
        # Link Log to the Document
        if log:
            log.reference_doctype = "Employee Checkin"
            log.reference_docname = checkin_name

        response_payload = {
            "status": True,
            "message": f"Check-in created ({new_log_type})",
            "employee": employee,
            "log_type": new_log_type,
            "time": str(log_dt)
        }
        
        update_log(log, "Completed", output=response_payload)

        return response_payload

    except Exception as e:
        # ---------------------------------------
        # ERROR RESPONSE
        # ---------------------------------------
        traceback = frappe.get_traceback()
        update_log(log, "Failed", error=traceback)
        
        # Return generic error to device, detailed error is in Integration Request
        return {"status": False, "message": "Failed to create check-in"}

def extract_punches_from_data(raw_data):
    """Helper to extract punch list from raw request dict."""
    if not raw_data or not isinstance(raw_data, dict):
        return []

    data_payload = raw_data.get("data")
    if isinstance(data_payload, str):
        try:
            data_payload = json.loads(data_payload)
        except Exception:
            pass

    if isinstance(data_payload, list):
        return [p for p in data_payload if isinstance(p, dict)]
    elif isinstance(data_payload, dict):
        return [data_payload]
    elif (
        raw_data.get("EmployeeCode")
        or raw_data.get("UserId")
        or raw_data.get("employee_code")
    ):
        return [raw_data]

    return []


@frappe.whitelist(allow_guest=True)
def essl_login(**kwargs):
    """
    eSSL Biometric Device Webhook Endpoint.
    Captures raw payload, creates audit log, immediately returns 'success'
    to the hardware device, and delegates employee validation & check-in creation
    to a background worker via frappe.enqueue.
    """
    # 1. Capture Raw Data
    raw_data = dict(frappe.form_dict or {})
   
    # Try parsing request data as JSON if it's a POST request with JSON payload
    if frappe.request and getattr(frappe.request, "data", None):
        try:
            data = json.loads(frappe.request.data)
            if isinstance(data, dict):
                raw_data.update(data)
            elif isinstance(data, list):
                raw_data["data"] = data
        except Exception:
            pass
 
    # Clean data to pure Python primitives so frappe.enqueue / RQ worker can pickle it cleanly
    clean_data = json.loads(frappe.as_json(raw_data)) if raw_data else {}

    # Extract punch records
    punches = extract_punches_from_data(clean_data)

    # 1.1 Ignore empty ping / heartbeat payloads (prevents creating repetitive empty Integration Requests)
    if not punches:
        # "success" makes the Bio Server move past these logs for good, so a payload we cannot read
        # is kept with its raw body to see the format and re-process it, instead of being lost
        raw_body = frappe.request.get_data(as_text=True) if frappe.request else ""
        if clean_data or (raw_body and raw_body.strip()):
            log = create_essl_integration_log({"unparsed": clean_data, "raw_body": raw_body})
            update_log(log, "Failed", error="Unrecognised eSSL payload format: no punch records found")
        return Response("success", mimetype="text/plain", status=200)

    # 1.2 Prevent duplicate Integration Requests for identical payload within 60 seconds (network retries)
    payload_str = frappe.as_json(clean_data)
    recent_duplicate = frappe.db.get_value(
        "Integration Request",
        {
            "integration_request_service": "eSSL Biometric Webhook",
            "data": payload_str,
            "creation": [">=", add_to_date(now_datetime(), seconds=-60)]
        },
        "name"
    )
    if recent_duplicate:
        return Response("success", mimetype="text/plain", status=200)

    # 2. Create Audit Log (Status: Queued)
    log = create_essl_integration_log(clean_data)
   
    try:
        # 3. Enqueue Background Task for Validation & Check-in Creation
        frappe.enqueue(
            "mobile_app_360ithub.custom_employee_checkin.process_essl_checkin",
            queue="short",
            log_name=log.name if log else None,
            raw_data=clean_data,
            now=frappe.flags.in_test or False
        )
 
        # 4. Return Immediate Success to Device
        return Response("success", mimetype="text/plain", status=200)
 
    except Exception as e:
        traceback = frappe.get_traceback()
        update_log(log, "Failed", error=traceback)
        return Response("success", mimetype="text/plain", status=200)
 



def find_employee_by_code(employee_code):
    """
    Resolves employee strictly by attendance_device_id.
    Never checks Employee.name directly.
    """
    if not employee_code:
        return None, None

    code = str(employee_code).strip()
    candidates = [code]

    if code.isdigit():
        stripped = code.lstrip("0")
        if stripped and stripped not in candidates:
            candidates.append(stripped)

    # Preserve order and deduplicate
    candidates = list(dict.fromkeys(c for c in candidates if c))

    for cand in candidates:
        emp, stat = frappe.db.get_value(
            "Employee",
            {"attendance_device_id": cand},
            ["name", "status"]
        ) or (None, None)
        if emp:
            return emp, stat

    return None, None


def process_essl_checkin(log_name=None, raw_data=None):
    """
    Background worker function to validate employee and create Employee Checkin.
    """

    if not raw_data:
        return

    log = frappe.get_doc("Integration Request", log_name) if log_name else None

    try:
        punches = extract_punches_from_data(raw_data)

        if not punches:
            msg = "Employee code (UserId/EmployeeCode) missing - no punch records found in payload"
            update_log(
                log,
                "Failed",
                output={"error": msg}
            )
            return

        created_checkins = []
        failed_punches = []
        entries = []

        for punch in punches:
            if not isinstance(punch, dict):
                continue

            # GET EMPLOYEE CODE
            employee_code = (
                punch.get("EmployeeCode")
                or punch.get("UserId")
                or punch.get("employee_code")
            )

            if employee_code is not None:
                employee_code = str(employee_code).strip()

            if not employee_code:
                failed_punches.append("Employee code (UserId/EmployeeCode) missing")
                continue

            # FIND EMPLOYEE
            employee, status = find_employee_by_code(employee_code)

            if not employee:
                failed_punches.append(f"Employee {employee_code} not found")
                continue

            if status != "Active":
                failed_punches.append(f"Employee {employee} is not active")
                continue

            # PUNCH TIME (device Direction is ignored: one machine handles both IN and OUT)
            raw_time = (
                punch.get("LogDate")
                or punch.get("LogDateTime")
                or punch.get("log_datetime")
                or punch.get("DownloadDate")
            )
            log_dt = parse_punch_time(raw_time) if raw_time else now_datetime()

            if not log_dt:
                failed_punches.append(f"{employee}: invalid punch time '{raw_time}'")
                continue

            # DEVICE INFORMATION
            device_id = (
                punch.get("SerialNumber")
                or punch.get("device_id")
                or "eSSL Device"
            )

            device_name = (
                punch.get("DeviceName")
                or punch.get("device_name")
                or "eSSL Biometric"
            )

            gps = (
                punch.get("GPS")
                or punch.get("gps")
            )

            custom_lat_long = (
                gps
                if gps and str(gps).strip() not in ["", "0,0", "0.0,0.0"]
                else None
            )

            entries.append(frappe._dict(
                employee=employee,
                time=log_dt,
                device_id=device_id,
                device_name=device_name,
                lat_long=custom_lat_long
            ))

        # Oldest first: each punch's IN/OUT depends on the punches before it
        entries.sort(key=lambda e: e.time)

        for entry in entries:
            try:
                _, checkin_name, _ = create_biometric_checkin(
                    entry.employee,
                    entry.time,
                    device_id=entry.device_id,
                    device_name=entry.device_name,
                    lat_long=entry.lat_long
                )
                created_checkins.append(checkin_name)

            except Exception as punch_err:
                failed_punches.append(f"{entry.employee} at {entry.time}: {str(punch_err)}")

        frappe.db.commit()

        if log:
            if created_checkins:
                log.reference_doctype = "Employee Checkin"
                log.reference_docname = created_checkins[0]

            final_status = "Completed" if (created_checkins and not failed_punches) else ("Completed" if created_checkins else "Failed")

            if created_checkins and not failed_punches:
                output_payload = {
                    "checkin": created_checkins[0] if len(created_checkins) == 1 else created_checkins
                }
            elif failed_punches and not created_checkins:
                output_payload = {
                    "error": failed_punches[0] if len(failed_punches) == 1 else failed_punches
                }
            else:
                output_payload = {}
                if created_checkins:
                    output_payload["checkins"] = created_checkins
                if failed_punches:
                    output_payload["errors"] = failed_punches

            update_log(
                log,
                final_status,
                output=output_payload
            )

    except Exception as e:
        traceback = frappe.get_traceback()
        frappe.log_error(
            title="eSSL Checkin Background Worker Error",
            message=traceback
        )
        update_log(
            log,
            "Failed",
            error=traceback
        )

def create_essl_integration_log(data):
    """Creates a new Integration Request record for eSSL audit."""

    try:
        doc = frappe.new_doc("Integration Request")

        doc.integration_request_service = "eSSL Biometric Webhook"
        doc.is_remote_request = 1
        doc.status = "Queued"
        doc.data = frappe.as_json(data)

        doc.save(
            ignore_permissions=True
        )

        frappe.db.commit()

        return doc

    except Exception:
        return None


@frappe.whitelist()
def get_default_essl_location():
    """Returns the default eSSL location from Mobile App Admin Settings, or empty string if not configured."""
    loc = frappe.db.get_single_value("Mobile App Admin Settings", "essl_default_location")
    return (loc or "").strip()


def ensure_default_location():
    """Ensures the default eSSL location exists in Location Type if configured."""
    default_location = get_default_essl_location()
    if not default_location:
        return
    try:
        if frappe.db.table_exists("Location Type") and not frappe.db.exists("Location Type", default_location):
            frappe.get_doc({
                "doctype": "Location Type",
                "location_name": default_location,
                "is_active": 1,
                "description": "Default eSSL Location"
            }).insert(ignore_permissions=True)
            frappe.db.commit()
    except Exception:
        pass


@frappe.whitelist()
def get_sync_locations():
    """
    Returns list of active locations from 'Location Type' DocType.
    """
    locations = []
    try:
        ensure_default_location()
        if frappe.db.table_exists("Location Type"):
            locs = frappe.get_all(
                "Location Type",
                filters={"is_active": 1},
                pluck="name",
                order_by="name asc"
            )
            if locs:
                locations = [str(l) for l in locs if str(l).strip()]
    except Exception:
        pass

    default_location = get_default_essl_location()
    if default_location and default_location not in locations:
        locations.insert(0, default_location)

    return locations


def get_essl_credentials():
    """Returns (url, username, password) for the eSSL Webservice from Mobile App Admin Settings."""
    settings = frappe.get_cached_doc("Mobile App Admin Settings")
    soap_url = (settings.essl_soap_url or "").strip()
    soap_user = (settings.essl_username or "").strip()
    soap_pass = settings.get_password("essl_password", raise_exception=False)

    if not (soap_url and soap_user and soap_pass):
        frappe.throw(
            "eSSL credentials are not configured. Please set URL, Username and Password in Mobile App Admin Settings > Biometric.",
            title="eSSL Sync Not Configured"
        )
    return soap_url, soap_user, soap_pass


def fetch_raw_essl_soap_logs(log_date, location=None):
    """
    Fetches and parses punch records from eSSL SOAP Webservice for a date and location.
    Returns None when the portal could not be read, so callers can tell it apart from a day with no punches.
    """
    soap_url, soap_user, soap_pass = get_essl_credentials()
    soap_loc = str(location or get_default_essl_location() or "").strip()
    if not soap_loc:
        frappe.throw("Please select the location.", title="Location Required")

    envelope = f"""<?xml version="1.0" encoding="utf-8"?>
    <soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
    <soap:Body>
    <GetDeviceLogs xmlns="http://tempuri.org/">
    <UserName>{xml_escape(soap_user)}</UserName>
    <Password>{xml_escape(soap_pass)}</Password>
    <Location>{xml_escape(soap_loc)}</Location>
    <LogDate>{log_date}</LogDate>
    </GetDeviceLogs>
    </soap:Body>
    </soap:Envelope>"""

    headers = {
        "Content-Type": "text/xml; charset=utf-8",
        "SOAPAction": '"http://tempuri.org/GetDeviceLogs"'
    }

    try:
        resp = requests.post(soap_url, data=envelope.encode("utf-8"), headers=headers, timeout=30)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        result_text = ""
        for elem in root.iter():
            if elem.tag.endswith("GetDeviceLogsResult"):
                result_text = elem.text or ""
                break

        punches = []
        for line in result_text.strip().split("\n"):
            line = line.strip().rstrip(";")
            if not line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2:
                punches.append({
                    "time": parts[0],
                    "employee_code": parts[1],
                    "device_name": parts[2] if len(parts) > 2 and parts[2] else "eSSL Biometric"
                })
        return punches
    except Exception as e:
        frappe.log_error(title="eSSL SOAP Request Failed", message=f"URL: {soap_url}\nLocation: {soap_loc}\nDate: {log_date}\nError: {str(e)}")
        return None


@frappe.whitelist()
def sync_essl_logs(log_date=None, from_date=None, to_date=None, location=None, **kwargs):
    """
    Whitelisted API to sync missed biometric logs from eSSL Portal into Employee Checkin.
    Idempotent and safe against duplicates.
    """
    form_dict = frappe.form_dict or {}
    log_date = log_date or form_dict.get("log_date")
    from_date = from_date or form_dict.get("from_date")
    to_date = to_date or form_dict.get("to_date")
    location = str(location or form_dict.get("location") or get_default_essl_location() or "").strip()
    if not location:
        frappe.throw("Please select the location.", title="Location Required")

    dates = []
    if log_date:
        dates = [str(getdate(str(log_date).strip().rstrip("?").strip()))]
    elif from_date:
        curr = getdate(str(from_date).strip().rstrip("?"))
        end = getdate(str(to_date or from_date).strip().rstrip("?"))
        if curr > end:
            curr, end = end, curr
        while curr <= end:
            dates.append(str(curr))
            curr = add_days(curr, 1)
    else:
        dates = [str(today())]

    new_created, duplicates_skipped = 0, 0
    unmapped_codes = set()
    inactive_employees = set()
    failed_punches = []
    failed_dates = []

    for d in dates:
        raw_punches = fetch_raw_essl_soap_logs(d, location=location)
        if raw_punches is None:
            failed_dates.append(d)
            continue

        punches = []
        for p in raw_punches:
            punch_dt = parse_punch_time(p.get("time"))
            if not punch_dt:
                failed_punches.append(f"Invalid punch time '{p.get('time')}' for code {p.get('employee_code')}")
                continue
            punches.append((punch_dt, p))

        # Oldest first: each punch's IN/OUT depends on the punches before it
        punches.sort(key=lambda x: x[0])

        for punch_dt, p in punches:
            emp_code = p.get("employee_code")
            emp, status = find_employee_by_code(emp_code)
            if not emp:
                if emp_code:
                    unmapped_codes.add(str(emp_code))
                continue

            if status != "Active":
                inactive_employees.add(f"{emp} ({emp_code})")
                continue

            try:
                result, _, _ = create_biometric_checkin(
                    emp,
                    punch_dt,
                    device_id=p["device_name"],
                    device_name=p["device_name"]
                )
                if result == "duplicate":
                    duplicates_skipped += 1
                else:
                    new_created += 1
            except Exception as punch_err:
                failed_punches.append(f"{emp} at {punch_dt}: {str(punch_err)}")

        frappe.db.commit()

    # Log to Integration Request for audit
    try:
        doc = frappe.new_doc("Integration Request")
        doc.integration_request_service = "eSSL Biometric Sync Logs"
        doc.status = "Completed"
        doc.data = frappe.as_json({"dates": dates, "location": location})
        doc.output = frappe.as_json({
            "location": location,
            "new_created": new_created,
            "duplicates_skipped": duplicates_skipped,
            "unmapped_codes": sorted(list(unmapped_codes)),
            "inactive_employees": sorted(list(inactive_employees)),
            "failed_punches": failed_punches,
            "failed_dates": failed_dates
        })
        doc.save(ignore_permissions=True)
        frappe.db.commit()
    except Exception:
        pass

    return {
        "status": "success",
        "location": location,
        "new_created": new_created,
        "duplicates_skipped": duplicates_skipped,
        "unmapped_codes": sorted(list(unmapped_codes)),
        "inactive_employees": sorted(list(inactive_employees)),
        "failed_punches": failed_punches,
        "failed_dates": failed_dates
    }


# Alias for backward compatibility
sync_essl_portal_logs = sync_essl_logs


@frappe.whitelist()
def enqueue_sync_essl_logs(from_date=None, to_date=None, location=None):
    """
    Queues a manual sync from the Employee Checkin list view. The summary is pushed back
    to the user through the 'essl_sync_complete' realtime event when the job finishes.
    """
    location = str(location or get_default_essl_location() or "").strip()
    if not location:
        frappe.throw("Please select the location.", title="Location Required")

    # Fail fast in the UI instead of inside the worker
    get_essl_credentials()

    job_id = f"essl_manual_sync::{location}::{from_date}::{to_date}"
    if is_job_enqueued(job_id):
        return {"queued": False, "message": "A sync for this location and date range is already running."}

    frappe.enqueue(
        "mobile_app_360ithub.custom_employee_checkin.run_manual_essl_sync",
        queue="long",
        timeout=3600,
        job_id=job_id,
        deduplicate=True,
        from_date=from_date,
        to_date=to_date,
        location=location,
        user=frappe.session.user,
    )
    return {"queued": True}


def run_manual_essl_sync(from_date, to_date, location, user):
    """Background job for the list view sync; reports the result to the user who started it."""
    try:
        result = sync_essl_logs(from_date=from_date, to_date=to_date, location=location)
    except Exception:
        frappe.log_error(
            title=f"eSSL Manual Sync Failed: {location}",
            message=frappe.get_traceback()
        )
        result = {"status": "failed", "location": location}

    frappe.publish_realtime("essl_sync_complete", result, user=user)


def create_integration_log(data):
    """Creates a new Integration Request record for audit."""
    try:
        doc = frappe.new_doc("Integration Request")
        doc.integration_request_service = "Biometric Webhook"
        doc.is_remote_request = 1
        doc.status = "Queued"
        doc.data = frappe.as_json(data)
        doc.save(ignore_permissions=True)
        frappe.db.commit() 
        return doc
    except Exception:
        return None

def update_log(doc, status, output=None, error=None):
    """Updates the log with final status."""
    if not doc: return
    
    doc.status = status
    if output:
        doc.output = frappe.as_json(output)
    if error:
        doc.error = error
        
    doc.save(ignore_permissions=True)
    frappe.db.commit()

# A second punch within this window is an accidental double tap or a device retry
DOUBLE_PUNCH_WINDOW_SECONDS = 60
# Punches stamped further ahead than this mean the device clock is wrong
FUTURE_PUNCH_TOLERANCE_MINUTES = 10


def parse_punch_time(value):
    """Returns a naive datetime for a device timestamp, or None if it cannot be parsed."""
    if value in (None, ""):
        return None
    try:
        dt = get_datetime(str(value).strip())
    except Exception:
        return None
    return dt.replace(tzinfo=None) if dt else None


def create_biometric_checkin(employee, punch_dt, device_id, device_name, lat_long=None):
    """
    Single entry point for biometric punches. One machine handles both IN and OUT, so the
    log type always comes from the employee's punch sequence, never from the device.
    Returns (result, checkin_name, log_type) where result is "created" or "duplicate".
    """
    if punch_dt > add_to_date(now_datetime(), minutes=FUTURE_PUNCH_TOLERANCE_MINUTES):
        frappe.throw(f"Punch time {punch_dt} is in the future, check the biometric device clock")

    # Serialise punches per employee so parallel workers cannot both compute the same log type
    frappe.db.sql("SELECT name FROM `tabEmployee` WHERE name = %s FOR UPDATE", employee)

    # A system auto checkout is not a punch, so a real punch close to it must not be dropped as a duplicate
    existing = frappe.db.get_value(
        "Employee Checkin",
        {
            "employee": employee,
            "time": ["between", [
                add_to_date(punch_dt, seconds=-DOUBLE_PUNCH_WINDOW_SECONDS),
                add_to_date(punch_dt, seconds=DOUBLE_PUNCH_WINDOW_SECONDS)
            ]],
            "system_generated": 0,
        },
        ["name", "log_type"]
    )
    if existing:
        return "duplicate", existing[0], existing[1]

    remove_auto_checkouts(employee, punch_dt.date())

    log_type = calculate_log_type(employee, punch_dt)

    checkin = frappe.get_doc({
        "doctype": "Employee Checkin",
        "employee": employee,
        "log_type": log_type,
        "time": punch_dt,
        "device_id": device_id,
        "device_name": device_name,
        "skip_auto_attendance": 0
    })
    if lat_long:
        checkin.custom_custom_lat_long = lat_long
    checkin.insert(ignore_permissions=True)

    resequence_later_checkins(employee, punch_dt, log_type)

    return "created", checkin.name, log_type


def remove_auto_checkouts(employee, punch_date):
    """
    A real punch arrived for a day that already has a system auto checkout (system_generated=1,
    device_id="N/A"), so the auto checkout was a guess and goes. Attendance worked out from it is
    cancelled, which unlinks the day's checkins so the shift's auto attendance marks the day again
    from the real punches. If the nightly job still finds the day ending on an IN, it adds a new one.
    """
    day_start = get_datetime(punch_date)
    fake_checkins = frappe.get_all(
        "Employee Checkin",
        filters={
            "employee": employee,
            "time": ["between", [day_start, add_days(day_start, 1)]],
            "system_generated": 1,
            "device_id": "N/A",
        },
        fields=["name", "attendance"],
    )
    for fake in fake_checkins:
        if fake.attendance:
            try:
                frappe.db.savepoint("cancel_auto_checkout_attendance")
                attendance = frappe.get_doc("Attendance", fake.attendance)
                if attendance.docstatus == 1:
                    attendance.flags.ignore_permissions = True
                    attendance.cancel()
                    attendance.add_comment(
                        "Comment",
                        "Cancelled automatically: a biometric punch arrived after the system auto checkout. "
                        "Attendance will be marked again from the actual punches."
                    )
            except Exception:
                # e.g. a submitted salary slip uses this attendance: keep it and let HR correct the day
                frappe.db.rollback(save_point="cancel_auto_checkout_attendance")
                frappe.log_error(
                    title=f"Auto checkout attendance not cancelled: {employee} {punch_date}",
                    message=frappe.get_traceback()
                )
                continue

        frappe.delete_doc("Employee Checkin", fake.name, ignore_permissions=True)


def calculate_log_type(employee, log_datetime=None):
    """
    Punches alternate IN, OUT, IN, OUT within a day. The sequence resets at midnight so a
    missed OUT yesterday does not flip today's punches.
    """
    punch_dt = parse_punch_time(log_datetime) or now_datetime()

    previous = frappe.get_all(
        "Employee Checkin",
        filters=[
            ["employee", "=", employee],
            ["time", ">=", get_datetime(punch_dt.date())],
            ["time", "<", punch_dt],
            ["system_generated", "=", 0],
        ],
        fields=["log_type"],
        order_by="time desc",
    )
    if not previous:
        return "IN" # First punch of the day is IN

    last_log = previous[0].log_type
    if last_log in ("IN", "OUT"):
        return "OUT" if last_log == "IN" else "IN"

    # Last checkin has no log type (e.g. created manually), use its position in the day
    return "IN" if len(previous) % 2 == 0 else "OUT"


def resequence_later_checkins(employee, punch_dt, log_type):
    """
    A punch synced late from the eSSL portal can land before punches already recorded that
    day, shifting the IN/OUT sequence. Re-alternate the later punches, stopping at the first
    one attendance has already been marked from.
    """
    later = frappe.get_all(
        "Employee Checkin",
        filters=[
            ["employee", "=", employee],
            ["time", ">", punch_dt],
            ["time", "<", get_datetime(add_days(punch_dt.date(), 1))],
            ["system_generated", "=", 0],
        ],
        fields=["name", "log_type", "attendance"],
        order_by="time asc",
    )

    expected = log_type
    for row in later:
        expected = "OUT" if expected == "IN" else "IN"
        if row.attendance:
            break
        if row.log_type != expected:
            frappe.db.set_value("Employee Checkin", row.name, "log_type", expected)


ATTENDANCE_CHECKIN_FIELDS = [
    "name",
    "employee",
    "log_type",
    "time",
    "shift",
    "shift_start",
    "shift_end",
    "shift_actual_start",
    "shift_actual_end",
]


def checkin_after_insert(doc, method):
    """
    HRMS auto attendance marks a shift once `last_sync_of_checkin` passes the shift end (hourly).
    A real punch synced after that (e.g. the OUT pulled from the eSSL portal by the 1 AM job) is
    never counted: HRMS hits the duplicate attendance and skips the punch, so the day stays
    Absent with 0 working hours. Recalculate that attendance from all the shift's punches.
    System auto checkouts are skipped: they only add a minute and must not re-mark attendance.
    """
    if (
        cint(doc.get("system_generated"))
        or cint(doc.skip_auto_attendance)
        or cint(doc.offshift)
        or not doc.shift
        or not doc.shift_start
    ):
        return

    # never block the punch from being saved
    frappe.db.savepoint("recalculate_shift_attendance")
    try:
        recalculate_shift_attendance(doc.employee, doc.shift, doc.shift_start)
    except Exception:
        frappe.db.rollback(save_point="recalculate_shift_attendance")
        frappe.log_error(
            title=f"Attendance recalculation failed: {doc.employee} {getdate(doc.shift_start)}",
            message=frappe.get_traceback()
        )


def recalculate_shift_attendance(employee, shift, shift_start, include_duplicate_skipped=False):
    """
    Re-marks a submitted attendance from all punches of the shift using the Shift Type's own
    working hours thresholds. Returns the new Attendance if it changed.
    """
    from hrms.hr.doctype.employee_checkin.employee_checkin import mark_attendance_and_link_log

    shift_type = frappe.get_cached_doc("Shift Type", shift)
    if not cint(shift_type.enable_auto_attendance):
        return

    attendance_date = getdate(shift_start)
    attendance = frappe.db.get_value(
        "Attendance",
        {"employee": employee, "attendance_date": attendance_date, "shift": shift, "docstatus": 1},
        ["name", "status", "working_hours", "leave_application", "attendance_request"],
        as_dict=True,
    )
    # no attendance yet: the hourly HRMS job marks it from all punches
    if not attendance or attendance.status not in ("Absent", "Half Day", "Present"):
        return
    # attendance from leaves / attendance requests is not punch based
    if attendance.leave_application or attendance.attendance_request:
        return

    filters = {"employee": employee, "shift": shift, "shift_start": shift_start, "offshift": 0}
    logs = frappe.get_all(
        "Employee Checkin",
        filters={**filters, "skip_auto_attendance": 0},
        fields=ATTENDANCE_CHECKIN_FIELDS,
        order_by="time",
    )
    if include_duplicate_skipped:
        skipped = get_duplicate_skipped_checkins(filters)
        if skipped:
            frappe.db.set_value(
                "Employee Checkin", {"name": ["in", [log.name for log in skipped]]}, "skip_auto_attendance", 0
            )
            logs = sorted(logs + skipped, key=lambda log: log.time)
    if not logs:
        return

    status, working_hours, late_entry, early_exit, in_time, out_time = shift_type.get_attendance(logs)
    log_names = [log.name for log in logs]

    if status == attendance.status and round(working_hours, 2) == round(attendance.working_hours or 0, 2):
        frappe.db.set_value("Employee Checkin", {"name": ["in", log_names]}, "attendance", attendance.name)
        return

    # cancelling unlinks the checkins, then mark again from all the punches
    old = frappe.get_doc("Attendance", attendance.name)
    old.flags.ignore_permissions = True
    old.cancel()

    # punches from the eSSL webhook run as Guest, and HRMS submits the new attendance with permission checks
    # (taken from Clarity upstream, 9 Dec 2026)
    current_user = frappe.session.user
    frappe.set_user("Administrator")
    try:
        new = mark_attendance_and_link_log(
            logs, status, attendance_date, working_hours, late_entry, early_exit, in_time, out_time, shift
        )
    finally:
        frappe.set_user(current_user)
    if not new:
        frappe.throw(f"Could not re-mark attendance for {employee} on {attendance_date}")

    new.add_comment(
        "Comment",
        f"Re-marked as {status} ({round(working_hours, 2)} hrs) after a late biometric punch. "
        f"Previous attendance {old.name} ({old.status}) was cancelled."
    )
    return new


def get_duplicate_skipped_checkins(filters):
    """Punches HRMS skipped only because attendance for the day already existed."""
    skipped = frappe.get_all(
        "Employee Checkin",
        filters={**filters, "skip_auto_attendance": 1, "attendance": ["is", "not set"], "system_generated": 0},
        fields=ATTENDANCE_CHECKIN_FIELDS,
    )
    return [
        log for log in skipped
        if frappe.db.exists("Comment", {
            "reference_doctype": "Employee Checkin",
            "reference_name": log.name,
            "content": ["like", "%is already marked for the date%"],
        })
    ]


@frappe.whitelist()
def recalculate_attendance_for_period(from_date, to_date, shift=None):
    """
    Fixes attendance already marked without the late punches.
    bench --site <site> execute mobile_app_360ithub.custom_employee_checkin.recalculate_attendance_for_period \
        --kwargs "{'from_date': '2026-10-01', 'to_date': '2026-11-01'}"
    """
    frappe.only_for("System Manager")
    # HR's manual corrections (e.g. Present for a missed OUT) must survive a bulk fix
    fixed = recalculate_period(from_date, to_date, shift, auto_marked_only=True)
    print("\n".join(fixed) or "Nothing to fix")
    return fixed


# RQ job ids used to keep the eSSL sync and HRMS auto attendance from running at the same time
ESSL_SYNC_JOB_ID = "essl_sync_and_auto_checkout"
HRMS_AUTO_ATTENDANCE_JOB_ID = "scheduled_job::hrms.hr.doctype.shift_type.shift_type.process_auto_attendance_for_all_shifts"


def reconcile_recent_attendance():
    """
    Hourly safety net. HRMS marking a shift while its punches are still being synced leaves the
    day Absent from the IN alone, and the checkin hook cannot fix it as the attendance did not
    exist yet when the OUT was inserted. Re-check yesterday and today; never mid-sync.
    """
    if is_job_enqueued(ESSL_SYNC_JOB_ID):
        return
    recalculate_period(add_days(today(), -1), today(), auto_marked_only=True)


def recalculate_period(from_date, to_date, shift=None, auto_marked_only=False):
    """auto_marked_only: leave attendance HR marked by hand (no linked punches) untouched."""
    groups = frappe.get_all(
        "Employee Checkin",
        filters={
            "shift_start": ["between", [get_datetime(from_date), get_datetime(add_days(to_date, 1))]],
            "shift": shift or ["is", "set"],
            "offshift": 0,
            "system_generated": 0,
        },
        fields=["employee", "shift", "shift_start"],
        group_by="employee, shift, shift_start",
    )

    fixed = []
    for g in groups:
        if auto_marked_only and not is_auto_marked(g.employee, g.shift, g.shift_start):
            continue
        try:
            new = recalculate_shift_attendance(g.employee, g.shift, g.shift_start, include_duplicate_skipped=True)
            frappe.db.commit()
            if new:
                fixed.append(f"{g.employee} {getdate(g.shift_start)}: {new.status} ({new.working_hours} hrs) {new.name}")
        except Exception:
            frappe.db.rollback()
            frappe.log_error(
                title=f"Attendance recalculation failed: {g.employee} {getdate(g.shift_start)}",
                message=frappe.get_traceback()
            )

    return fixed


def is_auto_marked(employee, shift, shift_start):
    """
    Marked from punches (has linked checkins), or Absent: HRMS marks a day with no punches yet
    Absent without linking any, and re-marking an Absent from real punches is always safe.
    """
    attendance = frappe.db.get_value(
        "Attendance",
        {"employee": employee, "attendance_date": getdate(shift_start), "shift": shift, "docstatus": 1},
        ["name", "status"],
        as_dict=True,
    )
    if not attendance:
        return False
    return attendance.status == "Absent" or bool(
        frappe.db.exists("Employee Checkin", {"attendance": attendance.name})
    )

# def calculate_log_type(employee, log_datetime):

#     last_log = frappe.db.get_value(
#         "Employee Checkin",
#         {
#             "employee": employee,
#             "time": ["<", log_datetime]
#         },
#         "log_type",
#         order_by="time DESC"
#     )

#     if not last_log:
#         return "IN"

#     return "OUT" if last_log == "IN" else "IN"


# @frappe.whitelist(allow_guest=True)
# def biomentric_login(employee_code=None, employee_name=None, log_datetime=None,
#                      log_date=None, log_time=None, downloaded_at=None,
#                      device_sn=None, device_name=None, device_no=None):


#     # -------------------------------
#     # 1. Parse JSON Body
#     # -------------------------------
#     try:
#         body_data = json.loads(frappe.request.data) if frappe.request.data else {}
#     except Exception as e:
#         frappe.log_error(title="Biometric Error - Invalid JSON", message=f"{frappe.request.data}\n{frappe.get_traceback()}")
#         body_data = {}

#     # -------------------------------
#     # 2. Query Params
#     # -------------------------------
#     query_data = {
#         "employee_code": employee_code,
#         "log_datetime": log_datetime,
#         "log_time": log_time,
#         "downloaded_at": downloaded_at,
#         "device_sn": device_sn,
#         "device_no": device_no,
#         "device_name": device_name,
#     }

#     # Merge body + query (body wins)
#     final_data = {**query_data, **body_data}
#     final_data = {k: v for k, v in final_data.items() if v not in [None, "", "null"]}

#     frappe.log_error("Biometric Login Received", frappe.as_json(final_data))

#     # =====================================================
#     # NEGATIVE CASE 1: employee_code missing
#     # =====================================================
#     if not final_data.get("employee_code"):
#         frappe.log_error(
#             "Biometric Error - Missing Employee Code",
#             frappe.as_json(final_data)
#         )
#         return {"status": "failed", "message": "Employee code missing"}

#     # =====================================================
#     # 3. Find Employee by attendance_device_id
#     # =====================================================
#     emp, status = frappe.db.get_value(
#         "Employee",
#         {"attendance_device_id": final_data.get("employee_code")},
#         ["name", "status"],
#         as_dict=False,
#     ) or (None, None)

#     # NEGATIVE CASE 2: No employee found
#     if not emp:
#         frappe.log_error(
#             "Biometric Error - Employee Not Found",
#             f"Employee Code: {final_data.get('employee_code')}"
#         )
#         return {"status": "failed", "message": "Employee not found"}

#     # NEGATIVE CASE 3: Employee not Active
#     if status != "Active":
#         frappe.log_error(
#             "Biometric Error - Employee Not Active",
#             f"Employee: {emp}, Status: {status}"
#         )
#         return {"status": "failed", "message": "Employee is not active"}

#     # =====================================================
#     # 4. Determine Log Datetime
#     # =====================================================
#     log_dt = final_data.get("log_datetime") or now_datetime()

#     # =====================================================
#     # 5. Get Last Checkin → Determine IN/OUT
#     # =====================================================
#     last_log_type = frappe.db.get_value(
#         "Employee Checkin",
#         {"employee": emp},
#         "log_type",
#         order_by="time DESC"
#     )

#     new_log_type = "OUT" if last_log_type == "IN" else "IN"

#     # =====================================================
#     # 6. Create Employee Checkin
#     # =====================================================
#     try:
#         checkin = frappe.get_doc({
#             "doctype": "Employee Checkin",
#             "employee": emp,
#             "log_type": new_log_type,
#             "time": log_dt,
#             "device_id": final_data.get("device_no")
#         })
#         checkin.insert(ignore_permissions=True)
#         frappe.db.commit()

        # return {
        #     "status": "success",
        #     "message": f"Check-in created ({new_log_type})",
        #     "employee": emp,
        #     "log_type": new_log_type,
        #     "time": log_dt
        # }

#     except Exception as e:
#         frappe.log_error(
#             "Biometric Checkin Error - Insert Failed",
#             frappe.get_traceback()
#         )
#         return {"status": "error", "message": "Failed to create check-in"}


def attendance_health_report(date=None):
    """
    One day's punch-to-attendance check: did the webhook deliver, did punches arrive live, and does
    each attendance match what its punches say.
    bench --site <site> execute mobile_app_360ithub.custom_employee_checkin.attendance_health_report \
        --kwargs "{'date': '2026-11-04'}"
    """
    day = getdate(date or add_days(today(), -1))
    day_start, day_end = get_datetime(day), get_datetime(add_days(day, 1))
    out = [f"== Attendance health report for {day} =="]

    # 1. Webhook deliveries received that day, by status
    webhook = frappe.get_all(
        "Integration Request",
        filters={"integration_request_service": "eSSL Biometric Webhook", "creation": ["between", [day_start, day_end]]},
        fields=["status", "count(name) as n", "max(creation) as last"],
        group_by="status",
    )
    if webhook:
        for w in webhook:
            out.append(f"Webhook {w.status}: {w.n} (last at {w.last})")
    else:
        out.append("Webhook: NOTHING received - the Bio Server is not posting (PC off / no internet / wrong URL)")

    # 2. Real punches of the day: live = saved within 15 min of the punch (webhook), late = nightly sync
    punches = frappe.get_all(
        "Employee Checkin",
        filters={"time": ["between", [day_start, day_end]], "system_generated": 0},
        fields=["time", "creation"],
    )
    live = sum(1 for p in punches if (p.creation - p.time).total_seconds() <= 900)
    out.append(f"Punches: {len(punches)} ({live} arrived live, {len(punches) - live} late via sync)")
    auto_outs = frappe.db.count(
        "Employee Checkin", {"time": ["between", [day_start, day_end]], "system_generated": 1, "device_id": "N/A"}
    )
    out.append(f"Auto checkouts (missed OUT, not found on portal either): {auto_outs}")

    # 3. Attendance vs what the punches say, per employee shift
    groups = frappe.get_all(
        "Employee Checkin",
        filters={"shift_start": ["between", [day_start, day_end]], "shift": ["is", "set"], "offshift": 0, "system_generated": 0},
        fields=["employee", "shift", "shift_start"],
        group_by="employee, shift, shift_start",
    )
    problems = []
    for g in groups:
        filters = {"employee": g.employee, "shift": g.shift, "shift_start": g.shift_start, "offshift": 0}
        logs = frappe.get_all(
            "Employee Checkin", filters={**filters, "skip_auto_attendance": 0}, fields=ATTENDANCE_CHECKIN_FIELDS, order_by="time"
        )
        logs = sorted(logs + get_duplicate_skipped_checkins(filters), key=lambda log: log.time)
        if not logs:
            continue
        expected, hours = frappe.get_cached_doc("Shift Type", g.shift).get_attendance(logs)[:2]
        att = frappe.db.get_value(
            "Attendance",
            {"employee": g.employee, "attendance_date": day, "docstatus": 1},
            ["name", "status", "working_hours", "leave_application", "attendance_request"],
            as_dict=True,
        )
        punch_times = " ".join(log.time.strftime("%H:%M") for log in logs)
        if not att:
            problems.append(f"{g.employee}: NO attendance yet (punches {punch_times}, should be {expected})")
        elif not (att.leave_application or att.attendance_request) and att.status != expected:
            problems.append(
                f"{g.employee}: {att.status} {round(att.working_hours or 0, 2)}h in {att.name}, "
                f"punches {punch_times} say {expected} {round(hours, 2)}h"
            )

    out.append(f"Employees with punches: {len(groups)}, attendance mismatches: {len(problems)}")
    out.extend("  " + p for p in problems)
    print("\n".join(out))
    return out


# ---- Beverich-only (mobile_app_360ithub) ----

def update_shift_last_sync(employee_name):
    # Fetch the employee record
    employee = frappe.db.get_value("Employee", employee_name, "default_shift")

    if employee:  # Check if the employee has a default shift
        frappe.db.set_value(
            "Shift Type",
            employee,
            "last_sync_of_checkin",
            now_datetime(),
        )
