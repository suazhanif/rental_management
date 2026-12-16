# -*- coding: utf-8 -*-
# Copyright 2026-Baramej®.
# Part of Baramej®. See LICENSE file for full copyright and licensing details.
from dateutil.relativedelta import relativedelta
from odoo import _, api, fields, models


class OccupyDetailsDualApproval(models.Model):
    """Adds dual-accommodation chairman-approval fields to occupy.details,
    and expiry reminders for both dual-accommodation and non-company contracts."""

    _inherit = "occupy.details"

    # Dual Accommodation (Bachelor) Fields
    dual_accommodation_approval_number = fields.Char(
        string="Chairman Approval No.",
        readonly=True,
        copy=False,
        help="Populated automatically when a bed is assigned under dual-accommodation approval.",
    )
    dual_accommodation_notes = fields.Text(
        string="Dual Accommodation Notes",
        readonly=True,
        copy=False,
    )
    dual_accommodation_document_ids = fields.Many2many(
        "ir.attachment",
        "occupy_dual_accom_attachment_rel",
        "occupy_id",
        "attachment_id",
        string="Approval Documents",
        readonly=True,
        copy=False,
        help="Supporting documents submitted with the chairman dual-accommodation approval.",
    )
    is_dual_accommodation = fields.Boolean(
        string="Dual Accommodation",
        compute="_compute_is_dual_accommodation",
        store=True,
        help="True when this contract was created under a chairman dual-accommodation approval.",
    )
    dual_accommodation_reminder_sent = fields.Boolean(
        string="Dual Accommodation Expiry Reminder Sent",
        default=False,
        copy=False,
        help="Prevents sending the one-month-before-expiry reminder more than once.",
    )

    dual_accommodation_end_date = fields.Date(
        string="Dual Accommodation End Date",
        tracking=True,
        copy=False,
        help="Date the chairman approval for dual accommodation ends and must be renewed.",
    )
    dual_reminder_days = fields.Integer(
        string="Notify Before (Days)",
        default=30,
        tracking=True,
        copy=False,
        help="Number of days before the end date to notify the responsible user.",
    )
    dual_reminder_date = fields.Date(
        string="Renewal Reminder Date",
        compute="_compute_dual_reminder_date",
        store=True,
    )
    dual_days_to_expiry = fields.Integer(
        string="Days to Approval Expiry",
        compute="_compute_dual_days_to_expiry",
    )
    dual_renewal_ids = fields.One2many(
        "occupy.dual.renewal", "occupy_id", string="Approval Renewals", readonly=True
    )

    # Non-Company Reminder
    non_company_reminder_sent = fields.Boolean(
        string="Non-Company Expiry Reminder Sent",
        default=False,
        copy=False,
        help="Prevents sending the one-month-before-expiry reminder more than once.",
    )

    @api.depends("dual_accommodation_approval_number")
    def _compute_is_dual_accommodation(self):
        for rec in self:
            rec.is_dual_accommodation = bool(rec.dual_accommodation_approval_number)

    @api.depends("dual_accommodation_end_date", "dual_reminder_days")
    def _compute_dual_reminder_date(self):
        for rec in self:
            rec.dual_reminder_date = (
                rec.dual_accommodation_end_date - relativedelta(days=rec.dual_reminder_days or 0)
                if rec.dual_accommodation_end_date
                else False
            )

    def _compute_dual_days_to_expiry(self):
        today = fields.Date.today()
        for rec in self:
            rec.dual_days_to_expiry = (
                (rec.dual_accommodation_end_date - today).days
                if rec.dual_accommodation_end_date
                else 0
            )

    def write(self, vals):
        # A new end date / notice period means a new reminder is due.
        if {"dual_accommodation_end_date", "dual_reminder_days"} & set(vals):
            vals = dict(vals, dual_accommodation_reminder_sent=False)
        return super().write(vals)

    def action_renew_dual_accommodation(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Renew Dual Accommodation Approval"),
            "res_model": "dual.accommodation.renew.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_occupy_id": self.id,
                "default_reminder_days": self.dual_reminder_days or 30,
            },
        }

    def _schedule_dual_renewal_activity(self):
        activity_type = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        for rec in self:
            user = rec.responsible_id or self.env.user
            rec.activity_schedule(
                activity_type_id=activity_type.id if activity_type else False,
                date_deadline=rec.dual_accommodation_end_date,
                summary=_("Dual accommodation renewal request"),
                note=_(
                    "Chairman approval %(number)s for %(occupant)s ends on %(date)s. "
                    "Raise a renewal request or vacate the second accommodation.",
                    number=rec.dual_accommodation_approval_number or "",
                    occupant=rec.occupant_id.name or "",
                    date=rec.dual_accommodation_end_date,
                ),
                user_id=user.id,
            )

    # Mail Reminders
    def action_send_dual_accommodation_expiry_reminder(self):
        """Send dual-accommodation expiry reminder to the responsible user"""
        mail_template = self.env.ref(
            "rental_management.dual_accommodation_expiry_reminder_template",
            raise_if_not_found=False,
        )
        if mail_template:
            mail_template.send_mail(
                self.id,
                email_values={"author_id": self.company_id.partner_id.id},
                force_send=True,
            )

    def action_send_non_company_expiry_reminder(self):
        """Send non-company occupant expiry reminder to the responsible user"""
        mail_template = self.env.ref(
            "rental_management.non_company_expiry_reminder_template",
            raise_if_not_found=False,
        )
        if mail_template:
            mail_template.send_mail(
                self.id,
                email_values={"author_id": self.company_id.partner_id.id},
                force_send=True,
            )

    # Scheduler
    @api.model
    def cron_send_occupy_expiry_reminder(self):
        """Scheduled Action: notify responsible users 1 month before
        (a) a dual-accommodation bachelor bed contract expires, and
        (b) a non-company occupation contract expires."""
        today = fields.Date.today()
        target_date = today + relativedelta(months=1)

        # Dual Accommodation: custom notice period before the approval end date
        dual_records = self.sudo().search(
            [
                ("is_dual_accommodation", "=", True),
                ("state", "in", ("draft", "running")),
                ("dual_reminder_date", "<=", today),
                ("dual_accommodation_reminder_sent", "=", False),
            ]
        )
        for rec in dual_records:
            rec.action_send_dual_accommodation_expiry_reminder()
            rec._schedule_dual_renewal_activity()
            rec.with_context(tracking_disable=True).dual_accommodation_reminder_sent = True

        # Non-Company Occupants
        non_company_records = self.sudo().search(
            [
                ("partner_type", "=", "non_company"),
                ("state", "=", "running"),
                ("expected_end_date", "=", target_date),
                ("non_company_reminder_sent", "=", False),
            ]
        )
        for rec in non_company_records:
            rec.action_send_non_company_expiry_reminder()
            rec.non_company_reminder_sent = True


class OccupyDualRenewal(models.Model):
    """History of chairman-approval renewals for a dual accommodation."""

    _name = "occupy.dual.renewal"
    _description = "Dual Accommodation Approval Renewal"
    _order = "renewal_date desc, id desc"

    occupy_id = fields.Many2one("occupy.details", required=True, ondelete="cascade")
    renewal_date = fields.Date(string="Renewed On", default=fields.Date.context_today)
    approval_number = fields.Char(string="Chairman Approval No.", required=True)
    previous_approval_number = fields.Char(string="Previous Approval No.")
    previous_end_date = fields.Date(string="Previous End Date")
    new_end_date = fields.Date(string="New End Date", required=True)
    notes = fields.Text(string="Notes")
    document_ids = fields.Many2many(
        "ir.attachment",
        "occupy_dual_renewal_attachment_rel",
        "renewal_id",
        "attachment_id",
        string="Documents",
    )
    user_id = fields.Many2one("res.users", string="Renewed By", default=lambda self: self.env.user)
