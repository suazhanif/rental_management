# -*- coding: utf-8 -*-
# Copyright 2026-Baramej®.
# Part of Baramej®. See LICENSE file for full copyright and licensing details.
"""Rent Buildings panel of the Executive Dashboard.

Only rent properties (Property For = Rent), never family / bachelor
accommodation. Filters: compound, building, unit and a date range.
"""
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

RENT_INVOICE_TYPES = ("rent", "full_rent")
MONTHLY_FACTOR = {"Month": 1.0, "Year": 1.0 / 12.0, "Day": 30.0}
STAGE_LABELS = {
    "draft": "Draft",
    "available": "Vacant",
    "booked": "Booked",
    "on_lease": "Occupied",
    "sale": "In Sale",
    "sold": "Sold",
}


class OwnerDashboardRent(models.Model):
    _inherit = "owner.property.dashboard"

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @api.model
    def _rent_int(self, value):
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    @api.model
    def _rent_unit_domain(self, filters):
        domain = [("sale_lease", "=", "for_tenancy")]
        if self._rent_int(filters.get("project_id")):
            domain.append(("property_project_id", "=", self._rent_int(filters["project_id"])))
        if self._rent_int(filters.get("subproject_id")):
            domain.append(("subproject_id", "=", self._rent_int(filters["subproject_id"])))
        if self._rent_int(filters.get("property_id")):
            domain.append(("id", "=", self._rent_int(filters["property_id"])))
        return domain

    @api.model
    def _rent_monthly(self, contract):
        factor = MONTHLY_FACTOR.get(contract.rent_unit or "Month", 1.0)
        return (contract.total_rent or 0.0) * factor

    @api.model
    def _rent_filter_options(self, filters):
        Project = self.env["property.project"]
        Sub = self.env["property.sub.project"]
        Prop = self.env["property.details"]
        projects = Project.search([("project_for", "=", "rent")], order="name")
        sub_domain = [("project_for", "=", "rent")]
        if self._rent_int(filters.get("project_id")):
            sub_domain.append(("property_project_id", "=", self._rent_int(filters["project_id"])))
        subs = Sub.search(sub_domain, order="name")
        units = Prop.browse()
        if self._rent_int(filters.get("subproject_id")):
            units = Prop.search([
                ("sale_lease", "=", "for_tenancy"),
                ("subproject_id", "=", self._rent_int(filters["subproject_id"])),
            ])
        return {
            "projects": [{"id": p.id, "name": p.name} for p in projects],
            "subprojects": [{"id": s.id, "name": s.name} for s in subs],
            "units": [{"id": u.id, "name": u.name} for u in units],
        }

    # ------------------------------------------------------------------
    # Main entry point (called from the dashboard JS)
    # ------------------------------------------------------------------
    @api.model
    def get_rent_dashboard_data(self, filters=None):
        filters = filters or {}
        today = fields.Date.context_today(self)
        date_from = fields.Date.to_date(filters.get("date_from") or False)
        date_to = fields.Date.to_date(filters.get("date_to") or False)
        expiry_days = self._rent_int(filters.get("expiry_days")) or 60
        currency = self.env.company.currency_id

        Prop = self.env["property.details"]
        Tenancy = self.env["tenancy.details"]
        RentInvoice = self.env["rent.invoice"]

        units = Prop.search(self._rent_unit_domain(filters))
        unit_ids = units.ids

        # ── Units ───────────────────────────────────────────────────────
        stage_count = defaultdict(int)
        for unit in units:
            stage_count[unit.stage] += 1
        total_units = len(units)
        occupied = stage_count["on_lease"]
        vacant = stage_count["available"]
        booked = stage_count["booked"]
        rentable = occupied + vacant + booked

        # ── Contracts ───────────────────────────────────────────────────
        contracts = Tenancy.search([("property_id", "in", unit_ids)]) if unit_ids else Tenancy
        running = contracts.filtered(lambda c: c.contract_type == "running_contract")
        if date_from or date_to:
            exp_from, exp_to = date_from or today, date_to or (today + relativedelta(days=expiry_days))
        else:
            exp_from, exp_to = today, today + relativedelta(days=expiry_days)
        expiring = running.filtered(
            lambda c: c.end_date and exp_from <= c.end_date <= exp_to
        ).sorted(lambda c: c.end_date)
        overdue_renewal = running.filtered(lambda c: c.end_date and c.end_date < today)
        expired = contracts.filtered(lambda c: c.contract_type == "expire_contract")
        draft = contracts.filtered(
            lambda c: c.contract_type in ("new_contract", "pending_approval", "approved")
        )

        def in_period(value):
            if not value:
                return False
            return (not date_from or value >= date_from) and (not date_to or value <= date_to)

        new_in_period = contracts.filtered(
            lambda c: c.contract_type != "cancel_contract" and in_period(c.start_date)
        )
        ended_in_period = contracts.filtered(
            lambda c: c.contract_type in ("close_contract", "expire_contract") and in_period(c.end_date)
        )

        monthly_rent_roll = sum(self._rent_monthly(c) for c in running)
        potential_vacant_rent = sum(
            (u.price or 0.0) * MONTHLY_FACTOR.get(u.rent_unit or "Month", 1.0)
            for u in units
            if u.stage == "available"
        )
        avg_rent = monthly_rent_roll / len(running) if running else 0.0
        expiring_rent = sum(self._rent_monthly(c) for c in expiring)

        # ── Invoices / collection ───────────────────────────────────────
        inv_domain = [("tenancy_id", "in", contracts.ids), ("type", "in", RENT_INVOICE_TYPES)]
        if date_from:
            inv_domain.append(("invoice_date", ">=", date_from))
        if date_to:
            inv_domain.append(("invoice_date", "<=", date_to))
        rent_invoices = RentInvoice.search(inv_domain) if contracts else RentInvoice
        moves = rent_invoices.mapped("rent_invoice_id").filtered(lambda m: m.state == "posted")
        invoiced = sum(moves.mapped("amount_total"))
        outstanding = sum(moves.mapped("amount_residual"))
        collected = invoiced - outstanding
        overdue_moves = moves.filtered(
            lambda m: m.amount_residual > 0 and m.invoice_date_due and m.invoice_date_due < today
        )
        overdue = sum(overdue_moves.mapped("amount_residual"))
        collection_rate = round(collected / invoiced * 100, 1) if invoiced else 0.0
        not_invoiced = rent_invoices.filtered(lambda r: not r.rent_invoice_id)

        debtors = defaultdict(float)
        for move in overdue_moves:
            debtors[move.partner_id.display_name or "-"] += move.amount_residual
        top_debtors = [
            {"name": name, "amount": round(amount, 3)}
            for name, amount in sorted(debtors.items(), key=lambda x: -x[1])[:10]
        ]

        # ── Per building ────────────────────────────────────────────────
        buildings = {}
        for unit in units:
            key = unit.subproject_id.id or 0
            row = buildings.setdefault(key, {
                "id": key,
                "name": unit.subproject_id.name or "No Building",
                "project": unit.property_project_id.name or "",
                "total": 0, "occupied": 0, "vacant": 0, "booked": 0,
                "rent": 0.0, "expiring": 0,
            })
            row["total"] += 1
            if unit.stage == "on_lease":
                row["occupied"] += 1
            elif unit.stage == "available":
                row["vacant"] += 1
            elif unit.stage == "booked":
                row["booked"] += 1
        for contract in running:
            row = buildings.get(contract.property_id.subproject_id.id or 0)
            if row:
                row["rent"] += self._rent_monthly(contract)
        for contract in expiring:
            row = buildings.get(contract.property_id.subproject_id.id or 0)
            if row:
                row["expiring"] += 1
        building_rows = []
        for row in buildings.values():
            row["rate"] = round(row["occupied"] / row["total"] * 100, 1) if row["total"] else 0.0
            row["rent"] = round(row["rent"], 3)
            building_rows.append(row)
        building_rows.sort(key=lambda r: (-r["total"], r["name"]))

        # ── Lease expiry profile (next 12 months) ───────────────────────
        start = today.replace(day=1)
        expiry_profile = []
        for i in range(12):
            m_start = start + relativedelta(months=i)
            m_end = m_start + relativedelta(months=1, days=-1)
            ending = running.filtered(lambda c: c.end_date and m_start <= c.end_date <= m_end)
            expiry_profile.append({
                "month": m_start.strftime("%b %Y"),
                "count": len(ending),
                "rent": round(sum(self._rent_monthly(c) for c in ending), 3),
            })

        # ── Lists ───────────────────────────────────────────────────────
        def contract_row(c):
            return {
                "id": c.id,
                "ref": c.tenancy_seq or "",
                "tenant": c.tenancy_id.display_name or "",
                "phone": c.tenancy_id.phone or "",
                "property": c.property_id.name or "",
                "building": c.property_id.subproject_id.name or "",
                "start": fields.Date.to_string(c.start_date) if c.start_date else "",
                "end": fields.Date.to_string(c.end_date) if c.end_date else "",
                "days_left": (c.end_date - today).days if c.end_date else 0,
                "rent": round(c.total_rent or 0.0, 3),
                "unit": c.rent_unit or "",
            }

        vacant_units = units.filtered(lambda u: u.stage == "available")[:50]

        return {
            "currency": currency.symbol or currency.name,
            "expiry_days": expiry_days,
            "expiry_from": fields.Date.to_string(exp_from),
            "expiry_to": fields.Date.to_string(exp_to),
            "options": self._rent_filter_options(filters),
            "kpi": {
                "total_units": total_units,
                "occupied": occupied,
                "vacant": vacant,
                "booked": booked,
                "draft_units": stage_count["draft"],
                "occupancy_rate": round(occupied / rentable * 100, 1) if rentable else 0.0,
                "vacancy_rate": round(vacant / rentable * 100, 1) if rentable else 0.0,
                "running": len(running),
                "expiring": len(expiring),
                "expiring_rent": round(expiring_rent, 3),
                "overdue_renewal": len(overdue_renewal),
                "expired": len(expired),
                "draft_contracts": len(draft),
                "new_in_period": len(new_in_period),
                "ended_in_period": len(ended_in_period),
                "monthly_rent_roll": round(monthly_rent_roll, 3),
                "annual_rent_roll": round(monthly_rent_roll * 12, 3),
                "avg_rent": round(avg_rent, 3),
                "potential_vacant_rent": round(potential_vacant_rent, 3),
                "invoiced": round(invoiced, 3),
                "collected": round(collected, 3),
                "outstanding": round(outstanding, 3),
                "overdue": round(overdue, 3),
                "collection_rate": collection_rate,
                "not_invoiced": len(not_invoiced),
                "tenants": len(running.mapped("tenancy_id")),
            },
            "unit_status": [
                {"status": STAGE_LABELS.get(stage, stage), "count": count}
                for stage, count in stage_count.items() if count
            ],
            "buildings": building_rows,
            "expiry_profile": expiry_profile,
            "expiring_contracts": [contract_row(c) for c in expiring[:100]],
            "overdue_renewals": [contract_row(c) for c in overdue_renewal.sorted("end_date")[:50]],
            "top_debtors": top_debtors,
            "vacant_units": [
                {
                    "id": u.id,
                    "name": u.name,
                    "building": u.subproject_id.name or "",
                    "project": u.property_project_id.name or "",
                    "price": round(u.price or 0.0, 3),
                    "unit": u.rent_unit or "",
                }
                for u in vacant_units
            ],
            "ids": {
                "units": unit_ids,
                "occupied": units.filtered(lambda u: u.stage == "on_lease").ids,
                "vacant": units.filtered(lambda u: u.stage == "available").ids,
                "running": running.ids,
                "expiring": expiring.ids,
                "overdue_renewal": overdue_renewal.ids,
                "expired": expired.ids,
                "overdue_moves": overdue_moves.ids,
            },
        }
