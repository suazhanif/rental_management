# -*- coding: utf-8 -*-
# Copyright 2026-Baramej®.
# Part of Baramej®. See LICENSE file for full copyright and licensing details.
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import clean_context


class PropertyPayment(models.TransientModel):
    """Rent contract extra payment"""

    _name = "property.payment.wizard"
    _description = "Create Invoice For Rent"

    # Wizard "Payment For" -> rent.invoice.type
    _RENT_INVOICE_TYPE_MAP = {
        "deposit": "deposit",
        "maintenance": "maintenance",
        "penalty": "penalty",
        "extra_service": "extra_service",
        "other": "other",
    }

    tenancy_id = fields.Many2one("tenancy.details", string="Tenancy No.")
    customer_id = fields.Many2one(related="tenancy_id.tenancy_id", string="Customer")
    company_id = fields.Many2one(
        "res.company", string="Company", default=lambda self: self.env.company
    )
    currency_id = fields.Many2one(
        "res.currency", related="company_id.currency_id", string="Currency"
    )
    type = fields.Selection(
        [
            ("deposit", "Deposit"),
            ("maintenance", "Maintenance"),
            ("penalty", "Penalty"),
            ("extra_service", "Extra Service"),
            ("other", "Other"),
        ],
        string="Payment For",
    )
    description = fields.Char(string="Description", translate=True)
    # context_today: evaluated per wizard, not once at server start
    invoice_date = fields.Date(string="Date", default=fields.Date.context_today)
    rent_amount = fields.Monetary(string="Rent Amount", related="tenancy_id.total_rent")
    amount = fields.Monetary(string="Amount")
    rent_invoice_id = fields.Many2one("account.move", string="Invoice")
    # service
    service_id = fields.Many2one(
        "product.product",
        string="Service",
        default=lambda self: self.env.ref(
            "rental_management.property_product_1", raise_if_not_found=False
        ),
    )
    tax_ids = fields.Many2many("account.tax", string="Taxes")

    is_invoice = fields.Boolean()
    is_bill = fields.Boolean()
    bill_type = fields.Char(string="Payment For ")
    vendor_id = fields.Many2one("res.partner", string="Vendor")
    vendor_phone = fields.Char(string="Phone", related="vendor_id.phone")
    vendor_email = fields.Char(string="Email", related="vendor_id.email")

    # Default Get
    @api.model
    def default_get(self, fields_list):
        """Default get"""
        # The tenancy form can carry a leaked ``default_type`` (e.g. a property
        # type such as 'residential' coming from CRM/property actions). It must
        # never reach this wizard's own ``type`` selection.
        res = super(PropertyPayment, self).default_get(fields_list)
        if "type" in fields_list and res.get("type") not in dict(
            self._fields["type"].selection
        ):
            res["type"] = False
        ctx = self.env.context
        active_id = ctx.get("active_id")
        if ctx.get("active_model") not in (None, "tenancy.details"):
            active_id = False
        tenancy = self.env["tenancy.details"].sudo().browse(active_id).exists()
        res["tenancy_id"] = tenancy.id or False
        res["is_invoice"] = bool(ctx.get("is_invoice"))
        res["is_bill"] = bool(ctx.get("is_bill"))
        if tenancy:
            res["vendor_id"] = tenancy.property_landlord_id.id
        return res

    @api.constrains("amount")
    def _check_amount_not_negative(self):
        """Raise validation if amount is negative"""
        for rec in self:
            if rec.amount and rec.amount < 0:
                raise ValidationError(_("Please enter a valid (non-negative) amount."))

    @api.onchange("type")
    def _onchange_type_service(self):
        """Onchange service type"""
        for rec in self:
            if rec.type == "extra_service":
                rec.service_id = False
            else:
                rec.service_id = self.env.ref(
                    "rental_management.property_product_1", raise_if_not_found=False
                )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _check_payment_values(self, for_bill=False):
        """Fail early with a readable message instead of a crash / no invoice"""
        self.ensure_one()
        if not self.tenancy_id:
            raise UserError(_("No rent contract is linked to this payment."))
        if not for_bill and not self.type:
            raise UserError(_("Please select what this payment is for."))
        if not for_bill and not self.customer_id:
            raise UserError(_("The rent contract has no tenant (customer) set."))
        if for_bill and not self.vendor_id:
            raise UserError(_("Please select a vendor for the bill."))
        if not self.service_id:
            raise UserError(_("Please select a service / product."))
        if not self.amount or self.amount <= 0:
            raise UserError(_("Please enter an amount greater than zero."))

    def _prepare_move_line_vals(self):
        self.ensure_one()
        return {
            "product_id": self.service_id.id,
            "name": self.description or self.service_id.display_name,
            "quantity": 1,
            "price_unit": self.amount,
            # Command.set: replaces the product's default taxes with the
            # wizard's selection, even when the wizard has none.
            "tax_ids": [fields.Command.set(self.tax_ids.ids)],
        }

    def _create_move(self, move_type, partner):
        """Create (and optionally post) the customer invoice / vendor bill"""
        self.ensure_one()
        vals = {
            "partner_id": partner.id,
            "tenancy_id": self.tenancy_id.id,
            "move_type": move_type,
            "invoice_date": self.invoice_date or fields.Date.context_today(self),
            "invoice_line_ids": [fields.Command.create(self._prepare_move_line_vals())],
        }
        if move_type == "out_invoice" and self.type == "deposit":
            # Lets contract closing find it and refund the deposit
            vals["is_deposit_invoice"] = True
        move = (
            self.env["account.move"]
            .sudo()
            .with_context(clean_context(self.env.context))
            .create(vals)
        )
        invoice_post_type = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("rental_management.invoice_post_type")
        )
        if invoice_post_type == "automatically":
            move.action_post()
        return move

    def _action_open_move(self, move):
        """Open the created invoice / bill"""
        if not move:
            return {"type": "ir.actions.act_window_close"}
        return {
            "type": "ir.actions.act_window",
            "name": _("Invoice") if move.move_type == "out_invoice" else _("Bill"),
            "res_model": "account.move",
            "res_id": move.id,
            "view_mode": "form",
            "target": "current",
        }

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def property_payment_action(self):
        """Process rent contract payment"""
        self.ensure_one()
        self._check_payment_values()
        if self.type == "extra_service":
            invoice_id = self._process_extra_service_invoice()
        else:
            invoice_id = self.process_contract_invoice()
        return self._action_open_move(invoice_id)

    def _process_extra_service_invoice(self):
        """Extra service invoice: also logged on the contract's service lines"""
        invoice_id = self._create_move("out_invoice", self.customer_id)
        self.env["contract.extra.service.line"].sudo().create(
            {
                "contract_id": self.tenancy_id.id,
                "service_id": self.service_id.id,
                "price": invoice_id.amount_total,
                "invoice_id": invoice_id.id,
                "invoice_created": True,
            }
        )
        if not self.tenancy_id.is_added_services:
            self.tenancy_id.is_added_services = True
        self._create_rent_invoice_record(invoice_id)
        return invoice_id

    def process_contract_invoice(self):
        """Process contract payment invoice"""
        invoice_id = self._create_move("out_invoice", self.customer_id)
        self._create_rent_invoice_record(invoice_id)
        return invoice_id

    def _create_rent_invoice_record(self, invoice_id):
        """Installment line on the contract for this invoice"""
        rent_type = self._RENT_INVOICE_TYPE_MAP.get(self.type, "other")
        return (
            self.env["rent.invoice"]
            .with_context(clean_context(self.env.context))
            .create(
                {
                    "tenancy_id": self.tenancy_id.id,
                    "type": rent_type,
                    "invoice_date": invoice_id.invoice_date,
                    "amount": invoice_id.amount_total,
                    "rent_amount": invoice_id.amount_untaxed,
                    "description": self.description,
                    "rent_invoice_id": invoice_id.id,
                }
            )
        )

    def property_bill_action(self):
        """Property Rent contract bill"""
        self.ensure_one()
        self._check_payment_values(for_bill=True)
        bill_id = self._create_move("in_invoice", self.vendor_id)
        self.env["rent.bill"].with_context(clean_context(self.env.context)).create(
            {
                "tenancy_id": self.tenancy_id.id,
                "bill_type": self.bill_type,
                "invoice_date": bill_id.invoice_date,
                "amount": self.amount,
                "description": self.description,
                "rent_bill_id": bill_id.id,
                "vendor_id": self.vendor_id.id,
            }
        )
        return self._action_open_move(bill_id)
