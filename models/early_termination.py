# -*- coding: utf-8 -*-
# Copyright 2026-Baramej®.
# Part of Baramej®. See LICENSE file for full copyright and licensing details.
"""Early termination of a rent contract.

When a contract is closed as "Early Termination" with a move-out date
before the contract end date, every rent installment is re-evaluated:

* installment fully used (period ends on/before move-out)  -> untouched
* installment partly used (move-out falls inside it)      -> pro-rated:
  the tenant only pays for the months/days actually used
* installment not used at all (starts after move-out)     -> cancelled

Pro-rating is month based: used = full months + extra days / days in that
month, divided by the months in the installment period. Example, quarterly
1 Jan - 31 Mar, move-out 10 Feb: used = 1 + 10/28 months out of 3.
Contracts rented per Day are pro-rated by days.
"""
import calendar

from dateutil.relativedelta import relativedelta
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class TenancyEarlyTermination(models.Model):
    _inherit = "tenancy.details"

    early_termination_done = fields.Boolean(copy=False, readonly=True)
    early_termination_credit = fields.Monetary(
        string="Unused Rent Credit",
        compute="_compute_early_termination_credit",
        help="Open credit from early termination (unused rent already paid), "
        "to be refunded to the tenant.",
    )

    def _compute_early_termination_credit(self):
        for rec in self:
            credits = self.env["account.move"].sudo().search(
                [
                    ("tenancy_id", "=", rec.id),
                    ("move_type", "=", "out_refund"),
                    ("is_early_termination_credit", "=", True),
                    ("state", "=", "posted"),
                ]
            )
            rec.early_termination_credit = sum(credits.mapped("amount_residual"))

    @api.depends(
        "deposit_amount",
        "final_maintenance_amount",
        "final_utility_amount",
        "rent_due_amount",
        "early_termination_credit",
    )
    def _compute_payment_due_to_tenant(self):
        super()._compute_payment_due_to_tenant()
        for rec in self:
            rec.payment_due_to_tenant += rec.early_termination_credit

    # ------------------------------------------------------------------
    # Period maths
    # ------------------------------------------------------------------
    @staticmethod
    def _et_months_between(start, end_exclusive):
        """Months between two dates as a float (1 month 10 days = 1.33..)"""
        if end_exclusive <= start:
            return 0.0
        delta = relativedelta(end_exclusive, start)
        months = delta.years * 12 + delta.months
        anchor = start + relativedelta(months=months)
        days_in_month = calendar.monthrange(anchor.year, anchor.month)[1]
        return months + delta.days / days_in_month

    def _et_used_ratio(self, start, end, move_out):
        """Share of the period [start, end] used up to move_out (inclusive)"""
        self.ensure_one()
        if move_out < start:
            return 0.0
        if move_out >= end:
            return 1.0
        one = relativedelta(days=1)
        if self.rent_unit == "Day":
            used = (move_out - start).days + 1
            total = (end - start).days + 1
        else:
            used = self._et_months_between(start, move_out + one)
            total = self._et_months_between(start, end + one)
        return max(0.0, min(1.0, used / total)) if total else 1.0

    def _get_early_termination_plan(self, move_out):
        """One dict per rent installment that changes on early termination"""
        self.ensure_one()
        lines = self.rent_invoice_ids.filtered(
            lambda l: l.type in ("rent", "full_rent") and l.invoice_date
        ).sorted(key=lambda l: (l.invoice_date, l.id))
        plan = []
        for idx, line in enumerate(lines):
            start = line.invoice_date
            if idx == 0 and self.start_date and self.start_date < start:
                start = self.start_date
            later = lines[idx + 1:].filtered(lambda l: l.invoice_date > line.invoice_date)
            end = (
                later[0].invoice_date - relativedelta(days=1)
                if later
                else self.end_date or line.invoice_date
            )
            if move_out >= end:
                continue  # fully used, nothing to change
            move = line.rent_invoice_id
            if move and move.state == "cancel":
                continue
            ratio = self._et_used_ratio(start, end, move_out)
            billed = move.amount_total if move else (line.rent_amount or line.amount)
            plan.append(
                {
                    "line": line,
                    "start": start,
                    "end": end,
                    "ratio": ratio,
                    "billed": billed,
                    "earned": self.currency_id.round(billed * ratio),
                    "action": "cancel" if ratio <= 0 else "prorate",
                }
            )
        return plan

    # ------------------------------------------------------------------
    # Processing
    # ------------------------------------------------------------------
    def _process_early_termination(self, move_out):
        """Cancel / pro-rate rent installments after move_out"""
        self.ensure_one()
        if self.early_termination_done:
            return
        if not move_out:
            raise UserError(_("Please set the move out date for an early termination."))
        if self.start_date and move_out < self.start_date:
            raise UserError(_("The move out date cannot be before the contract start date."))
        log = []
        for item in self._get_early_termination_plan(move_out):
            log.append(self._et_apply(item, move_out))
        self.early_termination_done = True
        if log:
            body = Markup(_("Early termination on %(date)s. Rent adjusted:")) % {
                "date": move_out
            }
            body += Markup("<ul>%s</ul>") % Markup("").join(
                Markup("<li>%s</li>") % escape(entry) for entry in log
            )
            self.message_post(body=body)

    def _et_period_label(self, item):
        return "%s - %s" % (item["start"], item["end"])

    def _et_apply(self, item, move_out):
        line = item["line"]
        move = line.rent_invoice_id
        ratio = item["ratio"]
        period = self._et_period_label(item)

        # 1. Scheduled installment, not invoiced yet
        if not move:
            if item["action"] == "cancel":
                desc = line.description or period
                line.unlink()
                return _("%(desc)s: cancelled (not invoiced)", desc=desc)
            return self._et_invoice_scheduled_line(item, move_out)

        # 2. Draft invoice: change it directly
        if move.state == "draft":
            if item["action"] == "cancel":
                move.button_cancel()
                line.write({"description": _("%s (cancelled - early termination)") % (line.description or period)})
                return _("%(inv)s: draft invoice cancelled", inv=move.display_name)
            for mline in self._et_creditable_lines(move):
                mline.price_unit = mline.price_unit * ratio
            line.write({
                "amount": move.amount_total,
                "rent_amount": self.currency_id.round((line.rent_amount or 0.0) * ratio),
                "description": _("%s (pro-rated to %s)") % (line.description or period, move_out),
            })
            return _("%(inv)s: draft invoice pro-rated to %(amt)s",
                     inv=move.display_name, amt=self.currency_id.format(move.amount_total))

        # 3. Posted invoice: credit note for the unused part
        credit = self._et_create_credit_note(move, 1.0 - ratio, period, move_out)
        line.write({
            "amount": move.amount_total - credit.amount_total,
            "rent_amount": self.currency_id.round((line.rent_amount or 0.0) * ratio),
            "description": _("%s (early termination - credited %s)")
            % (line.description or period, self.currency_id.format(credit.amount_total)),
        })
        return _("%(inv)s: credit note %(cn)s for %(amt)s",
                 inv=move.display_name, cn=credit.display_name,
                 amt=self.currency_id.format(credit.amount_total))

    def _et_creditable_lines(self, move):
        """Invoice lines that are time based (everything but the deposit)"""
        return move.invoice_line_ids.filtered(
            lambda l: l.display_type == "product"
            and (not self.deposit_item_id or l.product_id != self.deposit_item_id)
        )

    def _et_create_credit_note(self, move, unused_ratio, period, move_out):
        lines = []
        for mline in self._et_creditable_lines(move):
            amount = mline.price_unit * unused_ratio
            if self.currency_id.is_zero(amount * mline.quantity):
                continue
            lines.append(fields.Command.create({
                "product_id": mline.product_id.id,
                "name": _("Early termination (move out %(date)s) - unused part of: %(name)s",
                          date=move_out, name=mline.name or ""),
                "quantity": mline.quantity,
                "price_unit": amount,
                "tax_ids": [fields.Command.set(mline.tax_ids.ids)],
                "account_id": mline.account_id.id,
            }))
        if not lines:
            return self.env["account.move"]
        credit = self.env["account.move"].sudo().create({
            "move_type": "out_refund",
            "partner_id": move.partner_id.id,
            "tenancy_id": self.id,
            "invoice_date": fields.Date.context_today(self),
            "reversed_entry_id": move.id,
            "ref": _("Early termination credit for %s (%s)") % (move.name, period),
            "is_early_termination_credit": True,
            "invoice_line_ids": lines,
        })
        credit.action_post()
        # Settle the unpaid part of the invoice with the credit; what is left
        # of the credit (rent already paid) stays open as a refund.
        if not move.currency_id.is_zero(move.amount_residual):
            (move.line_ids | credit.line_ids).filtered(
                lambda l: l.account_id.account_type == "asset_receivable"
                and not l.reconciled
            ).reconcile()
        return credit

    def _et_invoice_scheduled_line(self, item, move_out):
        """Invoice the used part of a not-yet-invoiced installment now"""
        line = item["line"]
        rent = self.currency_id.round((line.rent_amount or line.amount) * item["ratio"])
        move = self.env["account.move"].sudo().create({
            "partner_id": self.tenancy_id.id,
            "move_type": "out_invoice",
            "invoice_date": fields.Date.context_today(self),
            "tenancy_id": self.id,
            "invoice_line_ids": [fields.Command.create({
                "product_id": self.installment_item_id.id,
                "name": _("Rent %(start)s to %(end)s (early termination)",
                          start=item["start"], end=move_out),
                "quantity": 1,
                "price_unit": rent,
                "tax_ids": [fields.Command.set(self.tax_ids.ids if self.instalment_tax else [])],
            })],
        })
        post_type = self.env["ir.config_parameter"].sudo().get_param(
            "rental_management.invoice_post_type"
        )
        if post_type == "automatically":
            move.action_post()
        line.write({
            "rent_invoice_id": move.id,
            "amount": move.amount_total,
            "rent_amount": rent,
            "description": _("%s (pro-rated to %s)") % (line.description or "", move_out),
        })
        return _("%(desc)s: invoiced %(amt)s for %(start)s - %(end)s",
                 desc=line.description, amt=self.currency_id.format(move.amount_total),
                 start=item["start"], end=move_out)


class AccountMoveEarlyTermination(models.Model):
    _inherit = "account.move"

    is_early_termination_credit = fields.Boolean(
        string="Early Termination Credit", readonly=True, copy=False
    )