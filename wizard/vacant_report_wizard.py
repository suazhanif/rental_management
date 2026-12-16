import io
import base64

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


class VacantReportWizard(models.TransientModel):
    _name = "vacant.report.wizard"
    _description = "Vacant Report Wizard"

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
        # Rent / family: the whole unit is vacant. Bachelor: any free bed counts.
        domain += ["|", ("stage", "=", "available"), ("sale_lease", "=", "bachelor")]
        return domain

    def _vacant_from(self, prop, bed=None):
        if prop.sale_lease == "for_tenancy":
            last = self.env["tenancy.details"].sudo().search(
                [("property_id", "=", prop.id),
                 ("contract_type", "in", ("close_contract", "cancel_contract", "expire_contract")),
                 ("terminate_date", "!=", False)],
                limit=1, order="terminate_date desc")
            return last.terminate_date
        dom = [("property_id", "=", prop.id), ("state", "in", ("close", "expire", "cancel")),
               ("terminate_date", "!=", False)]
        if bed:
            dom.append(("bed_id", "=", bed.id))
        last = self.env["occupy.details"].sudo().search(dom, limit=1, order="terminate_date desc")
        return last.terminate_date

    def action_generate_report(self):
        self.ensure_one()
        properties = self.env["property.details"].sudo().search(
            self._get_domain(), order="property_project_id, subproject_id, floor, name")

        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {"in_memory": True})
        sheet = workbook.add_worksheet("Vacant Report")
        header_format = workbook.add_format({
            "bold": True, "bg_color": "#714B67", "font_color": "#FFFFFF",
            "border": 1, "align": "center", "valign": "vcenter", "text_wrap": True,
        })
        cell = workbook.add_format({"border": 1, "valign": "vcenter"})
        datef = workbook.add_format({"border": 1, "valign": "vcenter", "num_format": "dd-mm-yyyy"})
        sl_labels = dict(self.env["property.details"]._fields["sale_lease"]._description_selection(self.env))

        headers = ["Compound", "Building", "Unit No.", "Floor", "Property For", "Unit Type",
                   "Bed", "Area (SQM)", "Vacant From", "Description"]
        widths = [22, 22, 22, 7, 16, 18, 24, 10, 12, 28]
        for col, h in enumerate(headers):
            sheet.write(0, col, h, header_format)
            sheet.set_column(col, col, widths[col])
        sheet.freeze_panes(1, 0)

        row = 1
        for prop in properties:
            if prop.sale_lease == "bachelor":
                beds = prop.bed_ids.filtered(lambda b: b.state == "available")
                items = [(b.name, self._vacant_from(prop, b)) for b in beds]
            else:
                items = [("", self._vacant_from(prop))]
            for bed_name, since in items:
                vals = [prop.property_project_id.name or "", prop.subproject_id.name or "",
                        prop.name or "", prop.floor or 0, sl_labels.get(prop.sale_lease, ""),
                        prop.property_subtype_id.name or "", bed_name or "", prop.total_area or 0.0]
                for col, v in enumerate(vals):
                    sheet.write(row, col, v, cell)
                if since:
                    sheet.write_datetime(row, 8, fields.Datetime.to_datetime(since), datef)
                else:
                    sheet.write(row, 8, "", cell)
                sheet.write(row, 9, "", cell)
                row += 1

        workbook.close()
        output.seek(0)
        self.write({
            "report_file": base64.b64encode(output.read()),
            "file_name": "Vacant_Report.xlsx",
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/?model=vacant.report.wizard&id={self.id}&field=report_file&filename_field=file_name&download=true",
            "target": "self",
        }
