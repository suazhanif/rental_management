 # -*- coding: utf-8 -*-
# Copyright 2026-Baramej®.
# Part of Baramej®. See LICENSE file for full copyright and licensing details.
"""Restrict a user to one or more kinds of compound (Rent / Employee Family /
Bachelor / Sale).

* ``res.users.property_access_type_ids`` — empty means no restriction.
* Global record rules (security/property_access_type_rules.xml) filter
  Compounds, Buildings and Properties on that value, for every user it is
  set on (officers and managers alike).
* Users restricted to employee accommodation see the property status
  "On Rent" labelled "Occupied".
"""
from odoo import _, api, fields, models

PROPERTY_ACCESS_TYPES = [
    ("rent", "Rent"),
    ("employee_family", "Employee Family Accommodation"),
    ("bachelor", "Bachelor Accommodation"),
    ("sale", "Sale"),
]

# Users of these types see "Occupied" instead of "On Rent".
OCCUPIED_LABEL_TYPES = ("employee_family", "bachelor")


# property.access.type code -> property.details.sale_lease value
ACCESS_TO_SALE_LEASE = {
    "rent": "for_tenancy",
    "employee_family": "employee_family",
    "bachelor": "bachelor",
    "sale": "for_sale",
}


class PropertyAccessType(models.Model):
    _name = "property.access.type"
    _description = "Property Type Access"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    code = fields.Selection(PROPERTY_ACCESS_TYPES, required=True)
    sale_lease = fields.Char(
        string="Property For Value",
        compute="_compute_sale_lease",
        store=True,
        help="Matching value of the property's 'Property For' field.",
    )
    sequence = fields.Integer(default=10)

    _code_unique = models.Constraint("UNIQUE(code)", "Each property type access exists once.")

    @api.depends("code")
    def _compute_sale_lease(self):
        for rec in self:
            rec.sale_lease = ACCESS_TO_SALE_LEASE.get(rec.code, rec.code)


class ResUsersPropertyAccessType(models.Model):
    _inherit = "res.users"

    property_access_type_ids = fields.Many2many(
        "property.access.type",
        "res_users_property_access_type_rel",
        "user_id",
        "access_type_id",
        string="Property Type Access",
        help="Limit this user to compounds, buildings and properties of the selected "
        "types. Leave empty to keep the normal access.",
    )
    # Old single-value field, kept only so existing values can be migrated.
    property_access_type = fields.Selection(
        PROPERTY_ACCESS_TYPES,
        string="Property Type Access (old)",
    )

    def _property_access_codes(self):
        """Codes the user is limited to; empty list = no restriction."""
        self.ensure_one()
        return self.sudo().property_access_type_ids.mapped("code")

    @api.model
    def _migrate_property_access_type(self):
        """Copy the old single value into the new many2many and remove the old
        single-value record rules (runs on every upgrade, safe to repeat)."""
        for xmlid in (
            "rental_management.rule_property_project_access_type",
            "rental_management.rule_property_sub_project_access_type",
            "rental_management.rule_property_details_access_type",
        ):
            rule = self.env.ref(xmlid, raise_if_not_found=False)
            if rule:
                rule.sudo().unlink()
        Type = self.env["property.access.type"].sudo()
        users = self.sudo().with_context(active_test=False).search(
            [("property_access_type", "!=", False)]
        )
        for user in users:
            access = Type.search([("code", "=", user.property_access_type)], limit=1)
            vals = {"property_access_type": False}
            if access:
                vals["property_access_type_ids"] = [(4, access.id)]
            user.write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        if any(vals.get("property_access_type_ids") for vals in vals_list):
            # Record-rule domains are cached per user.
            self.env.registry.clear_cache()
        return users

    def write(self, vals):
        res = super().write(vals)
        if {"property_access_type", "property_access_type_ids"} & set(vals):
            self.env.registry.clear_cache()
        return res


class PropertyDetailsStageLabel(models.Model):
    _inherit = "property.details"

    # Same values as before; only the label of 'on_lease' depends on the user.
    stage = fields.Selection(selection="_selection_stage")

    @api.model
    def _selection_stage(self):
        codes = self.env.user._property_access_codes()
        occupied = bool(codes) and all(code in OCCUPIED_LABEL_TYPES for code in codes)
        return [
            ("draft", _("Draft")),
            ("available", _("Available")),
            ("booked", _("In Booking")),
            ("on_lease", _("Occupied") if occupied else _("On Rent")),
            ("sale", _("In Sale")),
            ("sold", _("Sold")),
        ]