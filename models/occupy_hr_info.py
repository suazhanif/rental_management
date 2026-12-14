# -*- coding: utf-8 -*-
# Employee codes on accommodation + CILH data (report and HR pull API).
from odoo import _, api, fields, models

ACCOMMODATION_TYPES = ("employee_family", "bachelor")


class HrEmployeeAccommodationCode(models.Model):
    _inherit = "hr.employee"

    def _get_accommodation_company_code(self):
        """Company letter of the employee, e.g. 'B':
        1) the employee's Legacy Company Code (filled by the legacy HR sync),
        2) else the Legacy HR Company Code on the employee's company."""
        self.ensure_one()
        emp = self.sudo()
        code = ""
        if "emp_company_code" in emp._fields:
            code = (emp.emp_company_code or "").strip()
        if not code and "legacy_company_code" in emp.company_id._fields:
            code = (emp.company_id.legacy_company_code or "").strip()
        return code

    def _get_accommodation_full_code(self):
        """Employee number with its company letter, e.g. 'B 34929'."""
        self.ensure_one()
        code = (self.sudo().employee_code or "").strip()
        if not code:
            return ""
        prefix = self._get_accommodation_company_code()
        if prefix and not code[0].isalpha():
            return f"{prefix} {code}"
        return code


class OccupyDetailsHrInfo(models.Model):
    _inherit = "occupy.details"

    employee_company_code = fields.Char(
        string="Company Code", compute="_compute_employee_codes", compute_sudo=True)
    employee_full_code = fields.Char(
        string="Employee No.", compute="_compute_employee_codes", compute_sudo=True,
        search="_search_employee_full_code")
    occupant_display = fields.Char(
        string="Occupant (No. - Name)", compute="_compute_employee_codes", compute_sudo=True)

    @api.depends("employee_id", "employee_id.employee_code", "occupant_id")
    def _compute_employee_codes(self):
        for rec in self:
            emp = rec.employee_id
            rec.employee_company_code = emp._get_accommodation_company_code() if emp else ""
            rec.employee_full_code = emp._get_accommodation_full_code() if emp else ""
            name = rec.occupant_id.name or emp.name or ""
            rec.occupant_display = (
                f"{rec.employee_full_code} - {name}" if rec.employee_full_code else name)

    def _search_employee_full_code(self, operator, value):
        if isinstance(value, str):
            value = value.split()[-1] if value.strip() else value  # "B 34929" -> "34929"
        return [("employee_id.employee_code", operator, value)]

    # ------------------------------------------------------------------ #
    #  CILH (employee accommodation) data - shared by report and API      #
    # ------------------------------------------------------------------ #
    @api.model
    def _cilh_unit_label(self, prop, bed=False):
        if not prop:
            return ""
        parts = [prop.property_project_id.name, prop.subproject_id.name,
                 prop.building_no or prop.name, bed.name if bed else False]
        return " / ".join(p for p in parts if p)

    @api.model
    def _cilh_domain(self, date_from=None, date_to=None, accommodation_type=None,
                     include_closed=False, company_ids=None):
        types = [accommodation_type] if accommodation_type in ACCOMMODATION_TYPES \
            else list(ACCOMMODATION_TYPES)
        domain = [
            ("property_id.sale_lease", "in", types),
            ("employee_id", "!=", False),
            ("state", "in", ["running", "close", "expire"] if include_closed else ["running"]),
        ]
        if date_from:
            domain.append(("start_date", ">=", date_from))
        if date_to:
            domain.append(("start_date", "<=", date_to))
        if company_ids:
            domain.append(("company_id", "in", company_ids))
        return domain

    def _get_cilh_values(self):
        """One CILH line for this occupancy. Transfer From/To are filled only
        when the occupancy came from (or ended in) an accommodation shift."""
        self.ensure_one()
        rec = self.sudo()
        transfer_from = transfer_to = ""
        transfer_date = False
        if rec.shifted_from_occupy_id:
            prev = rec.shifted_from_occupy_id
            transfer_from = self._cilh_unit_label(prev.property_id, prev.bed_id)
            transfer_to = self._cilh_unit_label(rec.property_id, rec.bed_id)
            transfer_date = rec.shift_in_id.shift_date or rec.start_date
        elif rec.shifted_to_occupy_id:
            nxt = rec.shifted_to_occupy_id
            transfer_from = self._cilh_unit_label(rec.property_id, rec.bed_id)
            transfer_to = self._cilh_unit_label(nxt.property_id, nxt.bed_id)
            transfer_date = rec.shift_out_date
        emp = rec.employee_id
        type_labels = dict(rec.property_id._fields["sale_lease"]._description_selection(self.env))
        state_labels = dict(rec._fields["state"]._description_selection(self.env))
        return {
            "occupancy_ref": rec.occupy_seq or "",
            "company_code": rec.employee_company_code or "",
            "employee_code": (emp.employee_code or "").strip(),
            "employee_no": rec.employee_full_code or "",
            "employee_name": rec.occupant_id.name or emp.name or "",
            "accommodation_type": type_labels.get(rec.property_id.sale_lease, ""),
            "accommodation_type_code": "family" if rec.property_id.sale_lease == "employee_family" else "bachelor",
            "accommodation": self._cilh_unit_label(rec.property_id, rec.bed_id),
            "transfer_from": transfer_from,
            "transfer_to": transfer_to,
            "transfer_date": transfer_date,
            "occupancy_date": rec.start_date,
            "end_date": rec.terminate_date or False,
            "status": state_labels.get(rec.state, rec.state),
            "status_code": rec.state,
            "company": rec.company_id.name or "",
            "last_updated": rec.write_date,
        }