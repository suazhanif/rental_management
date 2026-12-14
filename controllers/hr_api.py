# -*- coding: utf-8 -*-
"""Pull API for HR systems: employee family / bachelor accommodation
occupancies (CILH data) for housing-allowance processing.

GET /api/v1/hr/accommodation/occupancies
Header:  X-API-Key: <value of system parameter rental_management.hr_api_key>
"""
import hmac
import logging

from odoo import fields, http
from odoo.http import request

_logger = logging.getLogger(__name__)

API_KEY_PARAM = "rental_management.hr_api_key"
MAX_LIMIT = 2000


class HrAccommodationApi(http.Controller):

    def _json(self, data, status=200):
        response = request.make_json_response(data)
        response.status_code = status
        return response

    def _check_api_key(self):
        sent = request.httprequest.headers.get("X-API-Key") or ""
        expected = request.env["ir.config_parameter"].sudo().get_param(API_KEY_PARAM) or ""
        return bool(expected) and bool(sent) and hmac.compare_digest(sent, expected)

    @staticmethod
    def _iso(value):
        return value.isoformat() if value else None

    @http.route("/api/v1/hr/accommodation/occupancies", type="http", auth="public",
                methods=["GET"], csrf=False)
    def accommodation_occupancies(self, **kw):
        """Query parameters (all optional):
        type            family | bachelor | all (default all)
        status          running (default) | all  (all = also vacated / shifted-out)
        date_from       YYYY-MM-DD  occupancy date on/after
        date_to         YYYY-MM-DD  occupancy date on/before
        updated_since   YYYY-MM-DD[ HH:MM:SS]  only records changed since (UTC)
        company_code    e.g. B
        employee_code   e.g. 34929 (or "B 34929")
        limit / offset  paging (default 500, max 2000)
        """
        if not self._check_api_key():
            return self._json({"error": "Unauthorized: invalid or missing X-API-Key header."}, 401)

        try:
            date_from = fields.Date.to_date(kw["date_from"]) if kw.get("date_from") else None
            date_to = fields.Date.to_date(kw["date_to"]) if kw.get("date_to") else None
            updated_since = fields.Datetime.to_datetime(kw["updated_since"]) if kw.get("updated_since") else None
            limit = min(max(int(kw.get("limit", 500)), 1), MAX_LIMIT)
            offset = max(int(kw.get("offset", 0)), 0)
        except (ValueError, TypeError):
            return self._json({"error": "Invalid parameter. Dates must be YYYY-MM-DD; "
                                        "limit/offset must be numbers."}, 400)

        acc_type = {"family": "employee_family", "bachelor": "bachelor"}.get((kw.get("type") or "all").lower())
        if (kw.get("type") or "all").lower() not in ("family", "bachelor", "all"):
            return self._json({"error": 'type must be "family", "bachelor" or "all".'}, 400)
        status = (kw.get("status") or "running").lower()
        if status not in ("running", "all"):
            return self._json({"error": 'status must be "running" or "all".'}, 400)

        Occupy = request.env["occupy.details"].sudo()
        domain = Occupy._cilh_domain(date_from=date_from, date_to=date_to,
                                     accommodation_type=acc_type, include_closed=status == "all")
        if updated_since:
            domain.append(("write_date", ">=", updated_since))
        if kw.get("employee_code"):
            domain.append(("employee_id.employee_code", "=", kw["employee_code"].split()[-1]))
        if kw.get("company_code"):
            cc = kw["company_code"].strip()
            Employee = request.env["hr.employee"]
            if "emp_company_code" in Employee._fields and \
                    "legacy_company_code" in request.env["res.company"]._fields:
                domain += ["|", ("employee_id.emp_company_code", "=ilike", cc),
                           "&", ("employee_id.emp_company_code", "in", [False, ""]),
                           ("employee_id.company_id.legacy_company_code", "=ilike", cc)]
            elif "legacy_company_code" in request.env["res.company"]._fields:
                domain.append(("employee_id.company_id.legacy_company_code", "=ilike", cc))
            else:
                return self._json({"error": "company_code filter is not available (no legacy "
                                            "company code configured)."}, 400)

        total = Occupy.search_count(domain)
        records = Occupy.search(domain, order="start_date, id", limit=limit, offset=offset)
        data = []
        for rec in records:
            v = rec._get_cilh_values()
            data.append({
                "company_code": v["company_code"],
                "employee_code": v["employee_code"],
                "employee_no": v["employee_no"],
                "employee_name": v["employee_name"],
                "accommodation_type": v["accommodation_type_code"],
                "accommodation": v["accommodation"],
                "accommodation_transfer_from": v["transfer_from"] or None,
                "accommodation_transfer_to": v["transfer_to"] or None,
                "transfer_date": self._iso(v["transfer_date"]),
                "occupancy_date": self._iso(v["occupancy_date"]),
                "vacate_date": self._iso(v["end_date"]),
                "status": v["status_code"],
                "occupancy_ref": v["occupancy_ref"],
                "company": v["company"],
                "last_updated": self._iso(v["last_updated"]),
            })
        return self._json({
            "total": total,
            "count": len(data),
            "offset": offset,
            "limit": limit,
            "generated_at": self._iso(fields.Datetime.now()),
            "data": data,
        })