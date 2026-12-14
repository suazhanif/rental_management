# -*- coding: utf-8 -*-
import base64
import io

import xlsxwriter

from odoo import _, fields, models
from odoo.exceptions import UserError


class CilhReportWizard(models.TransientModel):
    _name = "cilh.report.wizard"
    _description = "CILH Report (Employee Family / Bachelor Accommodation)"

    accommodation_type = fields.Selection(
        [("all", "Family & Bachelor"),
         ("employee_family", "Employee Family Accommodation"),
         ("bachelor", "Bachelor Accommodation")],
        string="Accommodation", default="all", required=True)
    date_from = fields.Date(string="Occupancy Date From")
    date_to = fields.Date(string="Occupancy Date To")
    include_closed = fields.Boolean(
        string="Include Vacated / Shifted-out",
        help="Also list occupancies that are closed or expired (e.g. to see both "
             "sides of a shift). By default only running occupancies are listed.")
    company_ids = fields.Many2many(
        "res.company", string="Companies", default=lambda self: self.env.companies)
    file_name = fields.Char(readonly=True)
    report_file = fields.Binary(readonly=True)

    def action_generate_report(self):
        self.ensure_one()
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise UserError(_("'Occupancy Date From' must be before 'Occupancy Date To'."))
        Occupy = self.env["occupy.details"].sudo()
        domain = Occupy._cilh_domain(
            date_from=self.date_from, date_to=self.date_to,
            accommodation_type=None if self.accommodation_type == "all" else self.accommodation_type,
            include_closed=self.include_closed, company_ids=self.company_ids.ids)
        records = Occupy.search(domain, order="start_date, id")
        lines = [rec._get_cilh_values() for rec in records]
        lines.sort(key=lambda l: (l["company_code"], l["employee_code"], l["occupancy_date"] or fields.Date.today()))

        output = io.BytesIO()
        wb = xlsxwriter.Workbook(output, {"in_memory": True})
        ws = wb.add_worksheet("CILH Report")
        title = wb.add_format({"bold": True, "font_size": 14})
        head = wb.add_format({"bold": True, "bg_color": "#714B67", "font_color": "#FFFFFF",
                              "border": 1, "align": "center", "valign": "vcenter", "text_wrap": True})
        cell = wb.add_format({"border": 1, "valign": "vcenter"})
        date = wb.add_format({"border": 1, "valign": "vcenter", "num_format": "dd-mm-yyyy"})

        ws.write(0, 0, "CILH Report - Employee Family / Bachelor Accommodation", title)
        period = " to ".join(d.strftime("%d-%m-%Y") for d in (self.date_from, self.date_to) if d) or "All dates"
        ws.write(1, 0, f"Occupancy date: {period}   |   Printed: {fields.Date.today():%d-%m-%Y}")

        # The 5 CILH columns first, then reference columns.
        columns = [
            ("Company Code", "company_code", 12, cell),
            ("Employee Code", "employee_code", 14, cell),
            ("Accommodation Transfer From", "transfer_from", 42, cell),
            ("Accommodation Transfer To", "transfer_to", 42, cell),
            ("Occupancy Date", "occupancy_date", 14, date),
            ("Employee Name", "employee_name", 30, cell),
            ("Accommodation Type", "accommodation_type", 26, cell),
            ("Current Accommodation", "accommodation", 42, cell),
            ("Transfer Date", "transfer_date", 14, date),
            ("Vacate Date", "end_date", 14, date),
            ("Status", "status", 10, cell),
            ("Occupancy Ref.", "occupancy_ref", 16, cell),
        ]
        for col, (label, _key, width, _fmt) in enumerate(columns):
            ws.write(3, col, label, head)
            ws.set_column(col, col, width)
        ws.set_row(3, 30)
        ws.freeze_panes(4, 0)

        for r, line in enumerate(lines, 4):
            for col, (_label, key, _w, fmt) in enumerate(columns):
                val = line.get(key)
                if fmt is date:
                    if val:
                        ws.write_datetime(r, col, fields.Datetime.to_datetime(val), date)
                    else:
                        ws.write(r, col, "", cell)
                else:
                    ws.write(r, col, val or "", cell)
        if lines:
            ws.autofilter(3, 0, 3 + len(lines), len(columns) - 1)
        ws.write(5 + len(lines), 0, f"Total employees: {len(lines)}")
        wb.close()

        self.write({
            "report_file": base64.b64encode(output.getvalue()),
            "file_name": f"CILH_Report_{fields.Date.today():%Y%m%d}.xlsx",
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/?model=cilh.report.wizard&id={self.id}&field=report_file"
                   f"&filename_field=file_name&download=true",
            "target": "self",
        }