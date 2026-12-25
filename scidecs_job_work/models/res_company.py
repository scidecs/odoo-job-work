# -*- coding: utf-8 -*-
from odoo import _
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from . import gst


class ResCompany(models.Model):
    _inherit = "res.company"

    job_work_frequency = fields.Selection(
        [("half", "Every six months (turnover above 5 crore)"), ("year", "Once a year (turnover up to 5 crore)")],
        string="ITC-04 Frequency", default="half", required=True,
        help="Rule 45(3): principals whose aggregate turnover in the preceding financial year exceeds five crore "
             "rupees report April to September and October to March; all others report the financial year.")
    job_work_alert_days = fields.Integer(string="Job Work Alert Days", default=60)
    job_work_prefix = fields.Char(string="Challan Prefix", default="JW", size=4)
    job_work_sez = fields.Boolean(string="SEZ Unit or Developer")
    job_work_uqc_style = fields.Selection(
        [("name", "Name (KILOGRAMS)"), ("code", "Code (KGS)"), ("full", "Code and name (KGS-KILOGRAMS)")],
        string="Quantity Code in the Export", default="name", required=True)
    job_work_product_id = fields.Many2one(
        "product.product", string="Job Work Service", domain="[('type', '=', 'service')]",
        help="Service used on vendor bills for job-work charges. Its vendor taxes and expense account apply.")
    job_work_loss_location_id = fields.Many2one("stock.location", string="Job Work Loss Location", copy=False)

    @api.constrains("job_work_prefix", "job_work_alert_days")
    def _check_job_work_settings(self):
        for company in self:
            if not re.match(r"^[A-Za-z0-9-]{1,4}$", company.job_work_prefix or ""):
                raise ValidationError(_("The challan prefix must be 1 to 4 letters, digits or dashes."))
            if not 0 <= company.job_work_alert_days <= 365:
                raise ValidationError(_("Alert days must be between 0 and 365."))

    def _job_work_next_number(self, code, prefix, day, model):
        """Next number of the financial year of ``day``, for example JW/26-27/00001."""
        self.ensure_one()
        Sequence = self.env["ir.sequence"].sudo()
        sequence = Sequence.search([("code", "=", code), ("company_id", "=", self.id)], limit=1, order="id")
        if not sequence:
            sequence = Sequence.create({
                "name": "%s (%s)" % (code, self.name), "code": code, "company_id": self.id,
                "padding": 5, "implementation": "no_gap", "use_date_range": True,
            })
        start = gst.fy_start(day)
        if not sequence.date_range_ids.filtered(lambda r: r.date_from == start):
            self.env["ir.sequence.date_range"].sudo().create({
                "sequence_id": sequence.id, "date_from": start, "date_to": start.replace(year=start.year + 1, month=3, day=31)})
        Model = self.env[model].sudo().with_context(active_test=False)
        while True:
            number = "%s/%s/%s" % (prefix, gst.fy_label(day), sequence.next_by_id(sequence_date=day))
            if not Model.search_count([("company_id", "=", self.id), ("name", "=", number)]):
                return number

    def _job_work_loss_location(self):
        self.ensure_one()
        company = self.sudo()
        if not company.job_work_loss_location_id:
            company.job_work_loss_location_id = self.env["stock.location"].sudo().create({
                "name": "Job Work Loss", "usage": "inventory", "company_id": self.id})
        return company.job_work_loss_location_id


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    job_work_frequency = fields.Selection(related="company_id.job_work_frequency", readonly=False, required=True)
    job_work_alert_days = fields.Integer(related="company_id.job_work_alert_days", readonly=False)
    job_work_prefix = fields.Char(related="company_id.job_work_prefix", readonly=False)
    job_work_sez = fields.Boolean(related="company_id.job_work_sez", readonly=False)
    job_work_uqc_style = fields.Selection(related="company_id.job_work_uqc_style", readonly=False, required=True)
    job_work_product_id = fields.Many2one(related="company_id.job_work_product_id", readonly=False)
