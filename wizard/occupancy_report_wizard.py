import io
import base64
from collections import defaultdict

import xlsxwriter
from odoo import _, api, fields, models

SALE_LEASE = [
    ("for_tenancy", "Rent"),
    ("employee_family", "Employee Family Accommodation"),
    ("bachelor", "Bachelor Accommodation"),
]
ACCESS_TO_SALE_LEASE = {
    "rent": "for_tenancy",
    "employee_family": "employee_family",
    "bachelor": "bachelor",
}


def _labels(record, field_name):
    """Selection labels; works for list and method-based selections."""
    return dict(record._fields[field_name]._description_selection(record.env))


class OccupancyReportWizard(models.TransientModel):
    _name = "occupancy.report.wizard"
    _description = "Occupancy Report Wizard"

    @api.model
    def _default_sale_lease(self):
        codes = self.env.user._property_access_codes()
        # Pre-select only when the user is limited to exactly one type.
        return ACCESS_TO_SALE_LEASE.get(codes[0]) if len(codes) == 1 else False

    sale_lease = fields.Selection(SALE_LEASE, string="Property For", default=_default_sale_lease,
                                  help="Leave empty to include all types.")
    property_project_id = fields.Many2one("property.project", string="Compound")
    subproject_id = fields.Many2one(
        "property.sub.project", string="Building",
        domain="[('property_project_id', '=', property_project_id)]",
    )
    floor = fields.Integer(string="Floor", help="Leave 0 to include all floors.")
    property_type = fields.Selection(
        [("land", "Land"), ("residential", "Residential"),
         ("commercial", "Commercial"), ("industrial", "Industrial")],
        string="Property Type",
    )
    stage = fields.Selection(
        [("draft", "Draft"), ("available", "Available"), ("booked", "In Booking"),
         ("on_lease", "On Rent / Occupied"), ("sale", "In Sale"), ("sold", "Sold")],
        string="Status",
    )
    only_occupied = fields.Boolean(string="Only Occupied Units", default=False)
    file_name = fields.Char(string="File Name", readonly=True)
    report_file = fields.Binary(string="Report", readonly=True)

    def _get_domain(self):
        domain = [("sale_lease", "!=", "for_sale")]
        if self.sale_lease:
            domain.append(("sale_lease", "=", self.sale_lease))
        if self.property_project_id:
            domain.append(("property_project_id", "=", self.property_project_id.id))
        if self.subproject_id:
            domain.append(("subproject_id", "=", self.subproject_id.id))
        if self.floor:
            domain.append(("floor", "=", self.floor))
        if self.property_type:
            domain.append(("type", "=", self.property_type))
        if self.stage:
            domain.append(("stage", "=", self.stage))
        return domain

    def action_generate_report(self):
        self.ensure_one()
        properties = self.env["property.details"].sudo().search(
            self._get_domain(), order="property_project_id, subproject_id, floor, name")

        # running rent contracts / occupy contracts, fetched once
        tenancies = defaultdict(lambda: self.env["tenancy.details"])
        for t in self.env["tenancy.details"].sudo().search(
                [("property_id", "in", properties.ids), ("contract_type", "=", "running_contract")],
                order="start_date desc"):
            tenancies[t.property_id.id] |= t
        occupies = defaultdict(lambda: self.env["occupy.details"])
        for o in self.env["occupy.details"].sudo().search(
                [("property_id", "in", properties.ids), ("state", "=", "running")],
                order="start_date"):
            occupies[o.property_id.id] |= o

        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {"in_memory": True})
        sheet = workbook.add_worksheet("Occupancy Report")
        header_format = workbook.add_format({
            "bold": True, "bg_color": "#714B67", "font_color": "#FFFFFF",
            "border": 1, "align": "center", "valign": "vcenter", "text_wrap": True,
        })
        cell = workbook.add_format({"border": 1, "valign": "vcenter"})
        money = workbook.add_format({"border": 1, "valign": "vcenter", "num_format": "#,##0.000"})
        datef = workbook.add_format({"border": 1, "valign": "vcenter", "num_format": "dd-mm-yyyy"})

        headers = [
            "Compound", "Building", "Unit No.", "Floor", "Property For", "Unit Type", "Bed",
            "Tenant / Occupant", "Employee Code", "Area (SQM)", "Move in Date",
            "Lease From", "Lease To", "Payment Term", "Rent / Month", "Status",
        ]
        widths = [22, 22, 22, 7, 16, 18, 24, 32, 14, 10, 12, 12, 12, 14, 12, 12]
        for col, h in enumerate(headers):
            sheet.write(0, col, h, header_format)
            sheet.set_column(col, col, widths[col])
        sheet.freeze_panes(1, 0)

        Tenancy = self.env["tenancy.details"]
        term_labels = _labels(Tenancy, "payment_term")
        sl_labels = _labels(self.env["property.details"], "sale_lease")
        stage_labels = _labels(self.env["property.details"], "stage")

        def d(row, col, val):
            if val:
                sheet.write_datetime(row, col, fields.Datetime.to_datetime(val), datef)
            else:
                sheet.write(row, col, "", cell)

        row = 1
        for prop in properties:
            base = [
                prop.property_project_id.name or "", prop.subproject_id.name or "",
                prop.name or "", prop.floor or 0, sl_labels.get(prop.sale_lease, ""),
                prop.property_subtype_id.name or "",
            ]
            lines = []  # (bed, occupant, code, start, from, to, term, rent)
            if prop.sale_lease == "for_tenancy":
                for t in tenancies[prop.id][:1]:
                    lines.append(("", t.tenancy_id.name or "", "", t.start_date, t.start_date,
                                  t.end_date, term_labels.get(t.payment_term, ""), t.total_rent or 0.0))
            else:
                for o in occupies[prop.id]:
                    code = getattr(o, "employee_full_code", False) or (o.employee_id.employee_code if o.employee_id and "employee_code" in o.employee_id._fields else "")
                    lines.append((o.bed_id.name or "", o.occupant_id.name or o.employee_id.name or "",
                                  code or "", o.start_date, o.start_date, o.expected_end_date, "", None))
            if not lines:
                if self.only_occupied:
                    continue
                lines.append(None)
            for ln in lines:
                for col, v in enumerate(base):
                    sheet.write(row, col, v, cell)
                if ln is None:
                    for col in range(6, 15):
                        sheet.write(row, col, "-", cell)
                else:
                    bed, occ, code, mv, lf, lt, term, rent = ln
                    sheet.write(row, 6, bed, cell)
                    sheet.write(row, 7, occ, cell)
                    sheet.write(row, 8, code, cell)
                    sheet.write(row, 9, prop.total_area or 0.0, money)
                    d(row, 10, mv)
                    d(row, 11, lf)
                    d(row, 12, lt)
                    sheet.write(row, 13, term, cell)
                    if rent is None:
                        sheet.write(row, 14, "", cell)
                    else:
                        sheet.write(row, 14, rent, money)
                sheet.write(row, 15, stage_labels.get(prop.stage, ""), cell)
                row += 1

        workbook.close()
        output.seek(0)
        self.write({
            "report_file": base64.b64encode(output.read()),
            "file_name": "Occupancy_Report.xlsx",
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/?model=occupancy.report.wizard&id={self.id}&field=report_file&filename_field=file_name&download=true",
            "target": "self",
        }
