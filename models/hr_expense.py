from odoo import api, fields, models
from odoo.tools.sql import column_exists, create_column


class HrExpense(models.Model):
    _inherit = "hr.expense"

    vat_mode = fields.Selection(
        [("excluded", "Amount excludes VAT"), ("included", "Amount includes VAT")],
        string="VAT",
        default="excluded",
        required=True,
        tracking=True,
        help="Excludes VAT: type the amount before VAT, VAT is added on top.\n"
             "Includes VAT: type the receipt total, VAT is extracted from it.",
    )
    amount_excl_vat = fields.Monetary(
        string="Amount (excl. VAT)",
        currency_field="currency_id",
        copy=True,
    )

    def _auto_init(self):
        """Existing expenses were all entered VAT-included: create the new
        columns ourselves so old records get 'included' + their untaxed amount
        (instead of the 'excluded' default) and nothing is recomputed."""
        cr = self.env.cr
        if not column_exists(cr, "hr_expense", "vat_mode"):
            create_column(cr, "hr_expense", "vat_mode", "varchar")
            cr.execute("UPDATE hr_expense SET vat_mode = 'included'")
        if not column_exists(cr, "hr_expense", "amount_excl_vat"):
            create_column(cr, "hr_expense", "amount_excl_vat", "numeric")
            cr.execute("UPDATE hr_expense SET amount_excl_vat = untaxed_amount_currency")
        return super()._auto_init()

    # ------------------------------------------------------------------
    # Totals
    # ------------------------------------------------------------------
    def _get_total_from_excluded(self, amount, quantity=1.0):
        """Total incl. VAT for an amount typed *before* VAT."""
        self.ensure_one()
        AccountTax = self.env["account.tax"]
        base_line = self._prepare_base_line_for_taxes_computation(
            price_unit=amount, quantity=quantity, special_mode="total_excluded")
        AccountTax._add_tax_details_in_base_line(base_line, self.company_id)
        AccountTax._round_base_lines_tax_details([base_line], self.company_id)
        return base_line["tax_details"]["total_included_currency"]

    @api.depends("quantity", "price_unit", "tax_ids", "vat_mode")
    def _compute_total_amount_currency(self):
        """Products with a cost: cost x qty is treated as the untaxed amount
        when VAT is excluded (standard Odoo treats it as tax-included)."""
        super()._compute_total_amount_currency()
        for expense in self.filtered(
                lambda e: e.product_has_cost and e.vat_mode == "excluded" and e.company_id):
            expense.total_amount_currency = expense._get_total_from_excluded(
                expense.price_unit, expense.quantity)

    @api.onchange("amount_excl_vat", "tax_ids", "vat_mode", "product_id")
    def _onchange_amount_excl_vat(self):
        for expense in self:
            if expense.product_has_cost or not expense.company_id:
                continue
            if expense.vat_mode == "excluded":
                if not expense.amount_excl_vat and expense.total_amount_currency:
                    # switching from "included": keep the current untaxed value
                    expense.amount_excl_vat = expense.untaxed_amount_currency
                expense.total_amount_currency = expense._get_total_from_excluded(
                    expense.amount_excl_vat)
            else:
                expense.amount_excl_vat = expense.untaxed_amount_currency

    @api.onchange("total_amount_currency")
    def _onchange_total_keep_excl_vat(self):
        for expense in self:
            if expense.vat_mode == "included" and not expense.product_has_cost:
                expense.amount_excl_vat = expense.untaxed_amount_currency

    @api.model_create_multi
    def create(self, vals_list):
        expenses = super().create(vals_list)
        # Expenses created without the form (OCR, email, import): fill the
        # untaxed amount so the field isn't shown as 0.
        for expense in expenses.filtered(
                lambda e: not e.amount_excl_vat and e.untaxed_amount_currency):
            expense.amount_excl_vat = expense.untaxed_amount_currency
        return expenses