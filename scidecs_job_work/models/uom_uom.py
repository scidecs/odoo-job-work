# -*- coding: utf-8 -*-
from odoo import models

from .gst import UNIT_UQC


class UomUom(models.Model):
    _inherit = "uom.uom"

    def _job_work_uqc(self):
        """GST quantity code of the unit as CODE-NAME: from the Indian localisation, else for Odoo's own units."""
        self.ensure_one()
        if "l10n_in_code" in self._fields and self.l10n_in_code:
            return self.l10n_in_code
        return UNIT_UQC.get(self.sudo().get_external_id().get(self.id) or "", "")
