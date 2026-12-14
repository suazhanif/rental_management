# -*- coding: utf-8 -*-
"""Configurable list of who receives / may decide rent-contract approvals."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

MANAGER_GROUP = "rental_management.property_rental_manager"


class RentalContractApprover(models.Model):
    _name = "rental.contract.approver"
    _description = "Rent Contract Approver"
    _order = "sequence, id"

    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    user_id = fields.Many2one(
        "res.users", string="Approver", required=True, ondelete="cascade",
        domain="[('share', '=', False)]",
        help="Must be a Rental Manager. Receives the approval activity and email.")
    company_id = fields.Many2one(
        "res.company", string="Company",
        help="Only contracts of this company. Leave empty for all companies.")
    property_project_ids = fields.Many2many(
        "property.project", string="Compounds",
        help="Only contracts for units in these compounds. Leave empty for all compounds.")
    note = fields.Char(string="Note / Department")

    _user_company_uniq = models.Constraint(
        "UNIQUE(user_id, company_id)", "This approver is already in the list for this company.")

    @api.constrains("user_id")
    def _check_user_is_manager(self):
        for rec in self:
            if not rec.user_id.has_group(MANAGER_GROUP):
                raise ValidationError(_(
                    "%(user)s is not a Rental Manager. Add the user to the Rental "
                    "Manager group first - only managers can approve contracts.",
                    user=rec.user_id.name))

    @api.model
    def _approvers_for(self, tenancy):
        """Approver users for one contract (empty recordset if none match)."""
        company = tenancy.company_id or self.env.company
        compound = tenancy.property_id.property_project_id
        lines = self.sudo().search([("company_id", "in", [company.id, False])])
        lines = lines.filtered(
            lambda l: not l.property_project_ids or compound in l.property_project_ids)
        return lines.user_id.filtered(lambda u: u.active)

    @api.model
    def _is_configured(self):
        return bool(self.sudo().search_count([]))


class TenancyDetailsApprovers(models.Model):
    _inherit = "tenancy.details"

    def _get_rental_manager_users(self):
        """Who receives the approval request.

        * Approver list configured  -> only the matching approvers
          (company + compound), nobody else.
        * List empty (not set up)   -> Rental Managers of the contract's company.
        """
        self.ensure_one()
        Approver = self.env["rental.contract.approver"]
        if Approver._is_configured():
            return Approver._approvers_for(self)
        group = self.env.ref(MANAGER_GROUP, raise_if_not_found=False)
        if not group:
            raise UserError(_("The Rental Manager security group is missing. "
                              "Please contact your administrator."))
        company = self.company_id or self.env.company
        return group.sudo().user_ids.filtered(
            lambda u: u.active and not u.share and u.company_id == company)

    def _check_can_approve(self):
        """Raise unless the current user may approve / reject this contract."""
        self.ensure_one()
        user = self.env.user
        if not user.has_group(MANAGER_GROUP):
            raise UserError(_("Only users in the Rental Manager group can approve or "
                              "reject rent contracts."))
        if user not in self._get_rental_manager_users():
            raise UserError(_(
                "You are not an approver for this contract (company %(company)s, "
                "compound %(compound)s). See Configurations > Contract Approvers.",
                company=(self.company_id or self.env.company).name,
                compound=self.property_id.property_project_id.name or "-"))