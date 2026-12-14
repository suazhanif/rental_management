# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import UserError


class TenancyZeroRentWizard(models.TransientModel):
    _name = "tenancy.zero.rent.wizard"
    _description = "Confirm rent contract with zero rent"

    tenancy_id = fields.Many2one("tenancy.details", required=True, readonly=True)
    reason = fields.Text(string="Reason", required=True,
                         help="Why is this contract submitted with a rent of 0?")

    def action_confirm(self):
        self.ensure_one()
        reason = (self.reason or "").strip()
        if not reason:
            raise UserError(_("Please enter the reason for a zero rent."))
        tenancy = self.tenancy_id
        tenancy.message_post(
            body=_("<b>Rent amount is 0</b> - confirmed by %(user)s.<br/>Reason: %(reason)s",
                   user=self.env.user.name, reason=reason),
            subtype_xmlid="mail.mt_note")
        return tenancy.with_context(zero_rent_confirmed=True).action_submit_for_approval()