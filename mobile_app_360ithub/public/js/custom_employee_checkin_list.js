frappe.listview_settings['Employee Checkin'] = frappe.listview_settings['Employee Checkin'] || {};

let prev_refresh = frappe.listview_settings['Employee Checkin'].refresh;

frappe.listview_settings['Employee Checkin'].refresh = function (listview) {
    if (prev_refresh) {
        prev_refresh(listview);
    }

    const has_access = frappe.session.user === 'Administrator' ||
        frappe.user.has_role('System Manager') ||
        frappe.user.has_role('HR Manager') ||
        frappe.user.has_role('HR User');

    if (has_access) {
        // 1. Sync Missed Logs button (eSSL Biometric portal sync)
        listview.page.add_inner_button(__('Sync Missed Logs'), function () {
            let dialog = new frappe.ui.Dialog({
                title: __('Sync Missed Biometric Logs'),
                fields: [
                    {
                        label: __('Date Selection'),
                        fieldname: 'date_selection',
                        fieldtype: 'Select',
                        options: ['Single Date', 'Multi Date Range'],
                        default: 'Single Date',
                        reqd: 1
                    },
                    {
                        label: __('From Date'),
                        fieldname: 'from_date',
                        fieldtype: 'Date',
                        default: frappe.datetime.now_date(),
                        reqd: 1
                    },
                    {
                        label: __('To Date'),
                        fieldname: 'to_date',
                        fieldtype: 'Date',
                        default: frappe.datetime.now_date(),
                        reqd: 1
                    },
                    {
                        label: __('Location'),
                        fieldname: 'location',
                        fieldtype: 'Link',
                        options: 'Location Type',
                        reqd: 1,
                        get_query: function () {
                            return {
                                filters: {
                                    is_active: 1
                                }
                            };
                        }
                    }
                ],
                primary_action_label: __('Sync Now'),
                primary_action: function (values) {
                    if (!values.location) {
                        frappe.msgprint({
                            title: __('Location Required'),
                            indicator: 'orange',
                            message: __('Please select the location.')
                        });
                        return;
                    }

                    dialog.hide();

                    let from_d = values.from_date;
                    let to_d = (values.date_selection === 'Single Date') ? from_d : values.to_date;

                    frappe.call({
                        method: 'mobile_app_360ithub.custom_employee_checkin.enqueue_sync_essl_logs',
                        args: {
                            from_date: from_d,
                            to_date: to_d,
                            location: values.location
                        },
                        callback: function (r) {
                            if (r.exc) return;
                            let res = r.message || {};
                            if (res.queued) {
                                frappe.show_alert({
                                    message: __('Sync started in the background. The summary will appear when it finishes.'),
                                    indicator: 'blue'
                                }, 7);
                            } else {
                                frappe.show_alert({
                                    message: __(res.message || 'Sync could not be started.'),
                                    indicator: 'orange'
                                }, 7);
                            }
                        }
                    });
                }
            });

            // Safe helper to toggle read_only and auto-mirroring
            function sync_date_mode() {
                let is_single = dialog.get_value('date_selection') === 'Single Date';
                if (is_single) {
                    let from_val = dialog.get_value('from_date');
                    if (from_val) {
                        dialog.set_value('to_date', from_val);
                    }
                    dialog.set_df_property('to_date', 'read_only', 1);
                    dialog.set_df_property('to_date', 'description', __('Auto-matched with From Date for Single Date'));
                } else {
                    dialog.set_df_property('to_date', 'read_only', 0);
                    dialog.set_df_property('to_date', 'description', '');
                }
            }

            // Bind events safely after dialog is fully constructed
            dialog.get_input('date_selection').on('change', function () {
                sync_date_mode();
            });

            dialog.get_input('from_date').on('change', function () {
                if (dialog.get_value('date_selection') === 'Single Date') {
                    dialog.set_value('to_date', dialog.get_value('from_date'));
                }
            });

            dialog.show();
            sync_date_mode();

            // Default location comes from Mobile App Admin Settings > Biometric
            frappe.call({
                method: 'mobile_app_360ithub.custom_employee_checkin.get_default_essl_location',
                callback: function (r) {
                    if (r.message && !dialog.get_value('location')) {
                        dialog.set_value('location', r.message);
                    }
                }
            });
        });

        // Helper to display sync results in a premium UI
        function show_sync_summary(res_data, fallback_loc) {
            let loc = res_data.location || fallback_loc || '';
            let new_created = res_data.new_created || 0;
            let duplicates_skipped = res_data.duplicates_skipped || 0;
            let unmapped_codes = res_data.unmapped_codes || [];
            let inactive_employees = res_data.inactive_employees || [];

            let unmapped_html = '';
            if (unmapped_codes.length > 0) {
                let pills = unmapped_codes.map(c =>
                    `<span style="display:inline-block; padding:2px 8px; margin:2px; background:#f8fafc; color:#1e293b; border:1px solid #e2e8f0; border-radius:12px; font-size:11px; font-weight:600; font-family:monospace;">${frappe.utils.escape_html(String(c))}</span>`
                ).join('');

                unmapped_html = `
                    <div style="margin-top: 14px; border: 1px solid #fed7aa; background: #fffaf5; border-radius: 8px; padding: 12px;">
                        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
                            <span style="font-size:13px; font-weight:700; color:#c2410c;">
                                ⚠️ Unmapped Biometric Codes (${unmapped_codes.length})
                            </span>
                            <button class="btn btn-xs btn-default btn-copy-unmapped" style="font-size:11px; padding:2px 8px;">
                                Copy All Codes
                            </button>
                        </div>
                        <div style="font-size:11px; color:#9a3412; margin-bottom:8px;">
                            These punch codes exist on the biometric device but are not linked to any Employee's <i>Attendance Device ID</i>.
                        </div>
                        <div style="max-height: 120px; overflow-y: auto; padding: 6px; background: #ffffff; border: 1px solid #fed7aa; border-radius: 6px; display: flex; flex-wrap: wrap;">
                            ${pills}
                        </div>
                    </div>
                `;
            }

            let inactive_html = '';
            if (inactive_employees.length > 0) {
                let inactive_pills = inactive_employees.map(e =>
                    `<span style="display:inline-block; padding:2px 8px; margin:2px; background:#fef2f2; color:#991b1b; border:1px solid #fecaca; border-radius:12px; font-size:11px;">${frappe.utils.escape_html(String(e))}</span>`
                ).join('');

                inactive_html = `
                    <div style="margin-top: 12px; border: 1px solid #fecaca; background: #fff5f5; border-radius: 8px; padding: 12px;">
                        <div style="font-size:12px; font-weight:700; color:#b91c1c; margin-bottom:4px;">
                            ⚠️ Inactive Employees Skipped (${inactive_employees.length})
                        </div>
                        <div style="max-height: 80px; overflow-y: auto; padding: 4px;">
                            ${inactive_pills}
                        </div>
                    </div>
                `;
            }

            let failed_dates = res_data.failed_dates || [];
            let failed_dates_html = '';
            if (failed_dates.length > 0) {
                failed_dates_html = `
                    <div style="margin-top: 12px; border: 1px solid #fecaca; background: #fff5f5; border-radius: 8px; padding: 12px;">
                        <div style="font-size:12px; font-weight:700; color:#b91c1c; margin-bottom:4px;">
                            ⚠️ Portal Not Reachable (${failed_dates.length})
                        </div>
                        <div style="font-size:11px; color:#991b1b;">
                            Punches for ${frappe.utils.escape_html(failed_dates.join(', '))} could not be read from the eSSL portal. Sync these dates again.
                        </div>
                    </div>
                `;
            }

            let summary_html = `
                <div style="padding: 4px 0;">
                    <!-- Top Stat Cards -->
                    <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px;">
                        <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 8px; padding: 12px; text-align: center;">
                            <div style="font-size: 26px; font-weight: 700; color: #15803d; line-height: 1.1;">
                                ${new_created}
                            </div>
                            <div style="font-size: 11px; font-weight: 600; color: #166534; text-transform: uppercase; margin-top: 4px;">
                                New Checkins
                            </div>
                        </div>

                        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; text-align: center;">
                            <div style="font-size: 26px; font-weight: 700; color: #475569; line-height: 1.1;">
                                ${duplicates_skipped}
                            </div>
                            <div style="font-size: 11px; font-weight: 600; color: #64748b; text-transform: uppercase; margin-top: 4px;">
                                Duplicates Skipped
                            </div>
                        </div>

                        <div style="background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; padding: 12px; text-align: center;">
                            <div style="font-size: 16px; font-weight: 700; color: #1d4ed8; line-height: 1.8; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" title="${frappe.utils.escape_html(loc)}">
                                ${frappe.utils.escape_html(loc)}
                            </div>
                            <div style="font-size: 11px; font-weight: 600; color: #1e40af; text-transform: uppercase;">
                                Location
                            </div>
                        </div>
                    </div>

                    ${failed_dates_html}
                    ${unmapped_html}
                    ${inactive_html}
                </div>
            `;

            let result_dialog = new frappe.ui.Dialog({
                title: __('Biometric Sync Summary'),
                fields: [
                    {
                        fieldtype: 'HTML',
                        fieldname: 'summary_html',
                        options: summary_html
                    }
                ],
                primary_action_label: __('Close'),
                primary_action: function () {
                    result_dialog.hide();
                }
            });

            result_dialog.show();

            if (unmapped_codes.length > 0) {
                result_dialog.$wrapper.find('.btn-copy-unmapped').on('click', function () {
                    frappe.utils.copy_to_clipboard(unmapped_codes.join(', '));
                    frappe.show_alert({
                        message: __('Unmapped codes copied to clipboard'),
                        indicator: 'green'
                    }, 3);
                });
            }
        }

        // Background sync finished: show its summary (off first so list refreshes don't stack handlers)
        frappe.realtime.off('essl_sync_complete');
        frappe.realtime.on('essl_sync_complete', function (res_data) {
            res_data = res_data || {};
            if (res_data.status === 'failed') {
                frappe.msgprint({
                    title: __('Biometric Sync Failed'),
                    indicator: 'red',
                    message: __('Sync for {0} failed. Check the Error Log for details.', [frappe.utils.escape_html(res_data.location || '')])
                });
                return;
            }
            show_sync_summary(res_data, res_data.location);
            listview.refresh();
        });

        // 2. Process Missed Logs button (Auto checkout for missed punches)
        listview.page.add_inner_button(__('Process Missed Logs'), function () {
            // 1. Prompt for Year, Month, and Day
            frappe.prompt([
                {
                    label: 'Year',
                    fieldname: 'year',
                    fieldtype: 'Int',
                    default: frappe.datetime.now_date().split("-")[0],
                    reqd: 1
                },
                {
                    label: 'Month',
                    fieldname: 'month',
                    fieldtype: 'Int',
                    default: frappe.datetime.now_date().split("-")[1],
                    reqd: 1
                },
                {
                    label: 'Day',
                    fieldname: 'day',
                    fieldtype: 'Int',
                    default: frappe.datetime.now_date().split("-")[2],
                    reqd: 1
                }
            ], (values) => {
                // 2. Call the server-side function
                frappe.call({
                    method: 'mobile_app_360ithub.custom_attendance.checkin_out_for_missed_logs',
                    args: {
                        year: values.year,
                        month: values.month,
                        day: values.day
                    },
                    freeze: true,
                    freeze_message: __("Updating Logs..."),
                    callback: function (r) {
                        if (!r.exc) {
                            frappe.show_alert({
                                message: __('Missed logs processed successfully'),
                                indicator: 'green'
                            });
                            // Refresh the list to show new entries
                            listview.refresh();
                        }
                    }
                });
            }, __('Select Date to Process'), __('Submit'));
        });
    }
};