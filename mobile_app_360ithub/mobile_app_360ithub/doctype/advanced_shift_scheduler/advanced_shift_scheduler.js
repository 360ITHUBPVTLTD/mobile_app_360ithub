
// Copyright (c) 2026, Lead Developer and contributors
// For license information, please see license.txt

frappe.ui.form.on('Advanced Shift Scheduler', {
    onload: function(frm) {
        frm.active_edit_key = null;
        frm.shift_types = [];

        // Pre-fetch active Shift Types once for dropdown menus
        frappe.db.get_list('Shift Type', { fields: ['name'], limit: 100 }).then(records => {
            frm.shift_types = records.map(r => r.name);
            frm.trigger('render_rules_html');
        });
    },

    refresh: function(frm) {
        frm.trigger('render_rules_html');

        if (frm.doc.docstatus === 0) {
            frm.add_custom_button(__('Add Multiple Employees'), function() {
                const dialog = new frappe.ui.Dialog({
                    title: __('Add Employees by Filter'),
                    fields: [
                        {
                            label: __('Branch'),
                            fieldname: 'branch',
                            fieldtype: 'Link',
                            options: 'Branch'
                        },
                        {
                            label: __('Department'),
                            fieldname: 'department',
                            fieldtype: 'Link',
                            options: 'Department'
                        },
                        {
                            label: __('Designation'),
                            fieldname: 'designation',
                            fieldtype: 'Link',
                            options: 'Designation'
                        },
                        {
                            label: __('Status'),
                            fieldname: 'status',
                            fieldtype: 'MultiSelect',
                            options: ['Active', 'Suspended', 'Left'],
                            default: 'Active, '
                        }
                    ],
                    primary_action_label: __('Add'),
                    primary_action(values) {
                        let statuses = ['Active'];
                        if (values.status) {
                            statuses = values.status.split(',').map(s => s.trim()).filter(Boolean);
                        }

                        const filters = {
                            status: ['in', statuses]
                        };
                        if (values.branch) filters.branch = values.branch;
                        if (values.department) filters.department = values.department;
                        if (values.designation) filters.designation = values.designation;

                        frappe.db.get_list('Employee', {
                            filters: filters,
                            fields: ['name', 'employee_name'],
                            limit: 1000
                        }).then(records => {
                            if (!records || records.length === 0) {
                                frappe.msgprint(__('No employees found matching the selected filters.'));
                                return;
                            }

                            const existing_employees = new Set(
                                (frm.doc.employees || []).map(row => row.employee)
                            );

                            let added_count = 0;
                            records.forEach(emp => {
                                if (!existing_employees.has(emp.name)) {
                                    const row = frm.add_child('employees');
                                    row.employee = emp.name;
                                    row.employee_name = emp.employee_name;
                                    added_count++;
                                }
                            });

                            if (added_count > 0) {
                                frm.refresh_field('employees');
                                frappe.show_alert({
                                    message: __('{0} employees added.', [added_count]),
                                    indicator: 'green'
                                });
                            } else {
                                frappe.msgprint(__('All matching employees are already in the list.'));
                            }
                            dialog.hide();
                        });
                    }
                });
                dialog.show();
            });
        }
    },

    before_save: function(frm) {
        if (!frm.doc.rules || frm.doc.rules.length === 0) {
            frappe.throw({
                message: __('Please configure at least one Day Override rule before saving.'),
                title: __('Validation Error')
            });
        }

        // Validate unique employees in child table
        const seen_employees = new Set();
        (frm.doc.employees || []).forEach(row => {
            if (!row.employee) return;
            if (seen_employees.has(row.employee)) {
                frappe.throw({
                    message: __('Employee {0} is added multiple times in the employees list.', [row.employee]),
                    title: __('Duplicate Employee Detected')
                });
            }
            seen_employees.add(row.employee);
        });

        const seen_assignments = new Set();

        frm.doc.rules.forEach(row => {
            if (!row.shift_type) {
                frappe.throw({
                    message: __('Please select a Shift Type for all configured rules.'),
                    title: __('Missing Shift Type')
                });
            }
            if (!row.week_number) {
                frappe.throw({
                    message: __('Invalid configuration found. All rule lines must have a week assigned.'),
                    title: __('Missing Week Selection')
                });
            }

            // Guard against duplicate week assignments for the same day across different shifts
            const compound_assignment = `${row.day_of_week}::W${row.week_number}`;
            if (seen_assignments.has(compound_assignment)) {
                frappe.throw({
                    message: `Conflict Detected: Week ${row.week_number} on <strong>${row.day_of_week}</strong> has been assigned to multiple shifts.`,
                    title: __('Validation Error')
                });
            }
            seen_assignments.add(compound_assignment);
        });
    },

    render_rules_html: function(frm) {
        const wrapper = frm.fields_dict.rules_html.$wrapper;
        wrapper.empty();


        // 1. Group rules by compound key (day_of_week + shift_type)
        const grouped_rules = {};

        (frm.doc.rules || []).forEach(row => {
            const shift_key = row.shift_type || 'unassigned';
            const group_key = `${row.day_of_week}::${shift_key}`;
            
            if (!grouped_rules[group_key]) {
                grouped_rules[group_key] = {
                    key: group_key,
                    day_of_week: row.day_of_week,
                    shift_type: row.shift_type || '',
                    weeks: []
                };
            }
            if (row.week_number) {
                grouped_rules[group_key].weeks.push(parseInt(row.week_number));
            }
        });

        // Ensure newly added/edited row does not vanish during empty draft state
        if (frm.active_edit_key && !grouped_rules[frm.active_edit_key]) {
            const [day, shift] = frm.active_edit_key.split('::');
            grouped_rules[frm.active_edit_key] = {
                key: frm.active_edit_key,
                day_of_week: day,
                shift_type: shift === 'unassigned' ? '' : shift,
                weeks: []
            };
        }

        // 2. Build UI Container
        const container = $(`
            <div class="custom-scheduler-container" style="border: 1px solid #d1d8dd; border-radius: 4px; padding: 15px; background: #f8f9fa;">
                <div class="header-action" style="margin-bottom: 15px; text-align: right;">
                    ${frm.doc.docstatus === 0 ? `
                        <button class="btn btn-primary btn-sm btn-add-day">
                            <i class="fa fa-plus"></i> ${__('Add Override Rule')}
                        </button>
                    ` : ''}
                </div>
                <div class="rules-list"></div>
            </div>
        `);

        const list_container = container.find('.rules-list');
        const day_order = {
            "Monday": 1,
            "Tuesday": 2,
            "Wednesday": 3,
            "Thursday": 4,
            "Friday": 5,
            "Saturday": 6,
            "Sunday": 7
        };

        const configured_keys = Object.keys(grouped_rules).sort((a, b) => {
            const day_a = a.split('::')[0];
            const day_b = b.split('::')[0];
            
            const day_diff = (day_order[day_a] || 99) - (day_order[day_b] || 99);
            if (day_diff !== 0) return day_diff;

            // If on the same day, group and sort alphabetically by Shift Type
            const shift_a = a.split('::')[1] || '';
            const shift_b = b.split('::')[1] || '';
            return shift_a.localeCompare(shift_b);
        });

        if (configured_keys.length === 0) {
            list_container.append(`<div class="text-muted text-center py-4" style="padding: 20px 0;">${__('No day overrides configured. Relying on default shifts.')}</div>`);
        } else {
            configured_keys.forEach(key => {
                const day_data = grouped_rules[key];
                const is_editing = (frm.active_edit_key === key && frm.doc.docstatus === 0);
                const active_preset = get_active_preset(day_data.weeks);

                const row_html = $(`
                    <div class="rule-row" data-key="${key}" style="border: 1px solid #e2e8f0; border-radius: 4px; background: #ffffff; padding: 12px; margin-bottom: 10px; display: flex; flex-direction: column; gap: 8px;">
                        <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;">
                            <div style="font-weight: bold; font-size: 14px; width: 120px;">${__(day_data.day_of_week)}</div>
                            
                            <div class="shift-selector-container" style="flex-grow: 1; max-width: 300px;">
                                ${is_editing ? `
                                    <select class="form-control input-sm select-shift-type" style="height: 30px; font-size: 12px;">
                                        <option value="">${__('Select Shift Type')}...</option>
                                        ${frm.shift_types.map(st => `<option value="${st}" ${st === day_data.shift_type ? 'selected' : ''}>${st}</option>`).join('')}
                                    </select>
                                ` : `
                                    <span class="badge badge-info" style="font-size: 12px; padding: 6px 10px;">${day_data.shift_type || __('No Shift Selected')}</span>
                                `}
                            </div>

                            <div class="action-buttons-container" style="text-align: right; width: 120px;">
                                ${frm.doc.docstatus === 0 ? (is_editing ? `
                                    <button class="btn btn-success btn-xs btn-done-row" title="${__('Lock Row')}">
                                        <i class="fa fa-check"></i> ${__('Done')}
                                    </button>
                                    <button class="btn btn-danger btn-xs btn-delete-row" title="${__('Delete Row')}" style="margin-left: 5px;">
                                        <i class="fa fa-trash"></i>
                                    </button>
                                ` : `
                                    <button class="btn btn-default btn-xs btn-edit-row" title="${__('Edit Row')}">
                                        <i class="fa fa-pencil"></i>
                                    </button>
                                    <button class="btn btn-danger btn-xs btn-delete-row" title="${__('Delete Row')}" style="margin-left: 5px;">
                                        <i class="fa fa-trash"></i>
                                    </button>
                                `) : ''}
                            </div>
                        </div>

                        <!-- Configured Weeks Visual Representation -->
                        <div style="display: flex; align-items: center; justify-content: space-between; border-top: 1px solid #f1f5f9; padding-top: 8px; flex-wrap: wrap; gap: 10px;">
                            <div style="display: flex; gap: 6px; align-items: center;">
                                <span style="font-size: 11px; color: #64748b; margin-right: 5px;">${__('Weeks:')}</span>
                                ${[1, 2, 3, 4, 5].map(w => {
                                    const is_active = day_data.weeks.includes(w);
                                    if (is_editing) {
                                        return `
                                            <button class="btn btn-xs btn-week-toggle ${is_active ? 'btn-primary' : 'btn-default'}" data-week="${w}" style="width: 32px; height: 24px; font-weight: bold;">
                                                W${w}
                                            </button>
                                        `;
                                    } else {
                                        return `
                                            <span class="badge ${is_active ? 'badge-success' : 'badge-default'}" style="width: 32px; height: 20px; display: inline-flex; align-items: center; justify-content: center; opacity: ${is_active ? '1' : '0.4'}; font-size: 10px;">
                                                W${w}
                                            </span>
                                        `;
                                    }
                                }).join('')}
                            </div>

                            <!-- Presets - Visible only during active row edit -->
                            ${is_editing ? `
                                <div class="preset-container" style="display: flex; gap: 5px; align-items: center;">
                                    <span style="font-size: 11px; color: #64748b; margin-right: 5px;">${__('Presets:')}</span>
                                    <button class="btn btn-xs btn-preset ${active_preset === 'All' ? 'btn-info' : 'btn-default'}" data-preset="All">All</button>
                                    <button class="btn btn-xs btn-preset ${active_preset === 'Even' ? 'btn-info' : 'btn-default'}" data-preset="Even">Even</button>
                                    <button class="btn btn-xs btn-preset ${active_preset === 'Odd' ? 'btn-info' : 'btn-default'}" data-preset="Odd">Odd</button>
                                    <button class="btn btn-xs btn-preset ${active_preset === 'Clear' ? 'btn-info' : 'btn-default'}" data-preset="Clear">Clear</button>
                                </div>
                            ` : ''}
                        </div>
                    </div>
                `);

                list_container.append(row_html);
            });
        }

        wrapper.append(container);

        // 3. Bind Event Handlers
        bind_event_handlers(frm, wrapper);
    }
});

// Helper: Determine if a set of weeks matches a preset configuration
function get_active_preset(weeks) {
    const sorted = [...weeks].sort().join(',');
    if (sorted === '1,2,3,4,5') return 'All';
    if (sorted === '2,4') return 'Even';
    if (sorted === '1,3,5') return 'Odd';
    if (weeks.length === 0) return 'Clear';
    return ''; 
}

// Helper: Collision checker to see if a week is already claimed by another shift on the same day
function is_week_claimed_elsewhere(frm, day, week_num, current_key) {
    return (frm.doc.rules || []).some(r => 
        r.day_of_week === day && 
        parseInt(r.week_number) === week_num && 
        `${r.day_of_week}::${r.shift_type || 'unassigned'}` !== current_key
    );
}

// Helper: Rebuild child table representation for a specific day + shift combination
function sync_day_rules_to_child_table(frm, key, weeks) {
    const [day, shift_type] = key.split('::');
    const clean_shift = shift_type === 'unassigned' ? '' : shift_type;

    // Filter out only the matching day + shift rows
    frm.doc.rules = (frm.doc.rules || []).filter(r => 
        !(r.day_of_week === day && (r.shift_type || '') === clean_shift)
    );

    // Re-insert rows for active weeks
    weeks.forEach(w => {
        const child = frm.add_child('rules');
        child.day_of_week = day;
        child.week_number = w;
        child.shift_type = clean_shift;
    });

    frm.refresh_field('rules');
}

function bind_event_handlers(frm, wrapper) {
    // A. Add Override Rule Button
    wrapper.find('.btn-add-day').on('click', function() {
        const days_list = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

        const d = new frappe.ui.Dialog({
            title: __('Add Override Rule'),
            fields: [
                {
                    label: __('Select Day'),
                    fieldname: 'day',
                    fieldtype: 'Select',
                    options: days_list,
                    reqd: 1
                }
            ],
            primary_action_label: __('Add'),
            primary_action(values) {
                const new_key = `${values.day}::unassigned`;
                frm.active_edit_key = new_key;

                // Open empty default layout with all weeks checked for that new row
                sync_day_rules_to_child_table(frm, new_key, [1, 2, 3, 4, 5]);

                d.hide();
                frm.trigger('render_rules_html');
            }
        });
        d.show();
    });

    // B. Trigger Edit Row
    wrapper.find('.btn-edit-row').on('click', function() {
        const key = $(this).closest('.rule-row').data('key');
        frm.active_edit_key = key;
        frm.trigger('render_rules_html');
    });

    // C. Done/Lock Row
    // REPLACE: Click handler for Done Button
    wrapper.find('.btn-done-row').on('click', function() {
        const key = $(this).closest('.rule-row').data('key');
        const [day, shift_type] = key.split('::');

        const day_rules = (frm.doc.rules || []).filter(r => 
            r.day_of_week === day && (r.shift_type || 'unassigned') === shift_type
        );
        const has_shift_type = day_rules.length > 0 && day_rules[0].shift_type;
        const active_weeks = day_rules.filter(r => r.week_number).map(r => parseInt(r.week_number));

        // 1. Validate Shift Type and Week Selection
        if (!has_shift_type || active_weeks.length === 0) {
            frappe.msgprint({
                message: `Please select a Shift Type and at least one Week for <strong>${day}</strong>.`,
                title: __('Validation Error'),
                indicator: 'red'
            });
            return; // Prevent exiting edit mode
        }

        // 2. Validate Overlap Conflicts (No duplicate weeks for different shifts on same day)
        for (const w of active_weeks) {
            if (is_week_claimed_elsewhere(frm, day, w, key)) {
                frappe.msgprint({
                    message: `Conflict Detected: Week ${w} on <strong>${day}</strong> is already assigned to another shift type.`,
                    title: __('Validation Error'),
                    indicator: 'red'
                });
                return; // Prevent exiting edit mode
            }
        }

        // All validations passed: Safe to lock row
        frm.active_edit_key = null;
        frm.trigger('render_rules_html');
    });

    // D. Delete Day Rule Row
    wrapper.find('.btn-delete-row').on('click', function() {
        const key = $(this).closest('.rule-row').data('key');
        const [day, shift_type] = key.split('::');
        const clean_shift = shift_type === 'unassigned' ? '' : shift_type;

        frappe.confirm(
            __('Are you sure you want to completely remove this rule for {0}?', [__(day)]),
            () => {
                frm.doc.rules = (frm.doc.rules || []).filter(r => 
                    !(r.day_of_week === day && (r.shift_type || '') === clean_shift)
                );
                frm.refresh_field('rules');
                if (frm.active_edit_key === key) {
                    frm.active_edit_key = null;
                }
                frm.trigger('render_rules_html');
            }
        );
    });

    // E. Shift Type Selector Dropdown Change
    wrapper.find('.select-shift-type').on('change', function() {
        const key = $(this).closest('.rule-row').data('key');
        const [day, old_shift] = key.split('::');
        const selected_shift = $(this).val();

        if (!selected_shift) return;

        // Block if user attempts to select a shift type already assigned to this day in another row
        const is_already_assigned = (frm.doc.rules || []).some(r => 
            r.day_of_week === day && r.shift_type === selected_shift
        );

        if (is_already_assigned) {
            frappe.msgprint({
                message: `This Shift Type is already configured for ${day}. Please edit that row instead.`,
                title: __('Configuration Error'),
                indicator: 'orange'
            });
            $(this).val(old_shift === 'unassigned' ? '' : old_shift);
            return;
        }

        const clean_old_shift = old_shift === 'unassigned' ? '' : old_shift;

        // Rename shift types globally in the child table for this rule block
        (frm.doc.rules || []).forEach(r => {
            if (r.day_of_week === day && (r.shift_type || '') === clean_old_shift) {
                r.shift_type = selected_shift;
            }
        });

        // Update the active edit key to match new compound key
        frm.active_edit_key = `${day}::${selected_shift}`;
        frm.refresh_field('rules');
        frm.trigger('render_rules_html');
    });

    // F. Week Button Manual Toggle
    wrapper.find('.btn-week-toggle').on('click', function() {
        const key = $(this).closest('.rule-row').data('key');
        const [day, shift_type] = key.split('::');
        const week = parseInt($(this).data('week'));
        
        const day_rules = (frm.doc.rules || []).filter(r => 
            r.day_of_week === day && (r.shift_type || 'unassigned') === shift_type
        );
        const current_shift = day_rules.length > 0 ? day_rules[0].shift_type : '';
        const current_weeks = day_rules.map(r => parseInt(r.week_number));

        let updated_weeks = [];
        if (current_weeks.includes(week)) {
            updated_weeks = current_weeks.filter(w => w !== week);
        } else {
            // Check for week assignment collision across other shifts
            if (is_week_claimed_elsewhere(frm, day, week, key)) {
                frappe.msgprint({
                    message: `Week ${week} on <strong>${day}</strong> is already assigned to another shift in this list.`,
                    title: __('Overlap Collision'),
                    indicator: 'orange'
                });
                return;
            }
            updated_weeks = [...current_weeks, week];
        }

        sync_day_rules_to_child_table(frm, key, updated_weeks);
        frm.trigger('render_rules_html');
    });

    // G. Preset Macros Interaction
    wrapper.find('.btn-preset').on('click', function() {
        const key = $(this).closest('.rule-row').data('key');
        const [day, shift_type] = key.split('::');
        const preset = $(this).data('preset');

        const day_rules = (frm.doc.rules || []).filter(r => 
            r.day_of_week === day && (r.shift_type || 'unassigned') === shift_type
        );
        const current_shift = day_rules.length > 0 ? day_rules[0].shift_type : '';

        let target_weeks = [];
        if (preset === 'All') target_weeks = [1, 2, 3, 4, 5];
        else if (preset === 'Even') target_weeks = [2, 4];
        else if (preset === 'Odd') target_weeks = [1, 3, 5];
        else if (preset === 'Clear') target_weeks = [];

        // Check for collisions across all proposed preset weeks
        const valid_weeks = [];
        for (const w of target_weeks) {
            if (is_week_claimed_elsewhere(frm, day, w, key)) {
                frappe.msgprint({
                    message: `Week ${w} on <strong>${day}</strong> was skipped as it is already assigned to another shift.`,
                    title: __('Preset Partially Applied'),
                    indicator: 'orange'
                });
            } else {
                valid_weeks.push(w);
            }
        }

        sync_day_rules_to_child_table(frm, key, valid_weeks);
        frm.trigger('render_rules_html');
    });
}

frappe.ui.form.on('Shift Scheduler Employee', {
    employee: function(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (row.employee) {
            const duplicates = (frm.doc.employees || []).filter(r => r.employee === row.employee && r.name !== row.name);
            if (duplicates.length > 0) {
                frappe.msgprint({
                    message: __('Employee {0} has already been added.', [row.employee]),
                    title: __('Duplicate Employee'),
                    indicator: 'orange'
                });
                frappe.model.set_value(cdt, cdn, 'employee', '');
                frappe.model.set_value(cdt, cdn, 'employee_name', '');
            }
        }
    }
});

