# -*- coding: utf-8 -*-
# Copyright 2026-Baramej®.
# Part of Baramej®. See LICENSE file for full copyright and licensing details.
"""Natural sort for property (unit) names.

Order inside a building / block:
    G01 … G11  →  101 … 111, 201 … 211 …  →  P01 … P11  →  anything else
Block or building prefixes ("A-", "SBHVT-C-", "AL-MAVELA / A Block-") are
sorted first, naturally (Block 2 before Block 10).
"""
import re

from odoo import api, fields, models

UNIT_RE = re.compile(r"(?i)(?:^|[\s\-/_.#(])(G|GF|P|PH)?[\s\-]?(\d+)([A-Z]?)\)?\s*$")
UNIT_RANK = {"G": 1, "GF": 1, "": 2, "P": 3, "PH": 3}


PREFIX_WIDTH = 60


def _natural(text):
    """Letters and digits only, upper-case, numbers zero-padded to 6 digits.

    Only [0-9A-Z] is kept so the key sorts the same under any PostgreSQL
    collation (en_US collations ignore spaces and punctuation).
    """
    text = re.sub(r"[^0-9A-Z]+", "", (text or "").upper())
    return re.sub(r"\d+", lambda m: m.group(0).zfill(6), text)


def property_name_sort_key(name):
    """Fixed-width key: prefix (60) + unit rank (1) + unit number (6) + suffix (1)."""
    name = (name or "").strip()
    match = UNIT_RE.search(name)
    if not match:
        return _natural(name)[:PREFIX_WIDTH].ljust(PREFIX_WIDTH, "0") + "9" + "0" * 7
    prefix = _natural(name[: match.start()])[:PREFIX_WIDTH].ljust(PREFIX_WIDTH, "0")
    letter = (match.group(1) or "").upper()
    return "%s%d%s%s" % (
        prefix,
        UNIT_RANK.get(letter, 9),
        match.group(2)[-6:].zfill(6),
        (match.group(3) or "0").upper(),
    )


class PropertyDetailsNameSort(models.Model):
    _inherit = "property.details"
    _order = "name_sort_key, id"

    name_sort_key = fields.Char(
        string="Name Sort Key",
        compute="_compute_name_sort_key",
        store=True,
        index=True,
        readonly=True,
        copy=False,
    )

    @api.depends("name")
    def _compute_name_sort_key(self):
        for rec in self:
            rec.name_sort_key = property_name_sort_key(rec.with_context(lang="en_US").name)
