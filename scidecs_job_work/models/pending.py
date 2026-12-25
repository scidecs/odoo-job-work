# -*- coding: utf-8 -*-
from odoo import _
from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import drop_view_if_exists

from .challan import GOODS_TYPES
from .compat import UOM_DIGITS, aggregate


class JobWorkPending(models.Model):
    """What is at which job worker today: one row per challan line and job worker holding the goods."""
    _name = "job.work.pending"
    _description = "Goods at Job Workers"
    _auto = False
    _order = "days_left, sent_date, id"
    _rec_name = "challan_line_id"

    company_id = fields.Many2one("res.company", readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    job_worker_id = fields.Many2one("res.partner", string="Job Worker", readonly=True)
    challan_id = fields.Many2one("job.work.challan", string="Challan", readonly=True)
    challan_line_id = fields.Many2one("job.work.challan.line", string="Challan Line", readonly=True)
    product_id = fields.Many2one("product.product", readonly=True)
    lot_id = fields.Many2one("stock.lot", string="Lot / Serial", readonly=True)
    goods_type = fields.Selection(GOODS_TYPES, readonly=True)
    sent_date = fields.Date(readonly=True)
    quantity = fields.Float(string="Pending Quantity", readonly=True, digits=UOM_DIGITS, **aggregate(None))
    uom_id = fields.Many2one("uom.uom", string="Unit", readonly=True)
    value = fields.Monetary(string="Pending Value", readonly=True)
    limit_date = fields.Date(string="Return By", readonly=True)
    days_out = fields.Integer(string="Days Out", readonly=True, **aggregate("max"))
    days_left = fields.Integer(string="Days Left", readonly=True, **aggregate("min"))
    bucket = fields.Selection([
        ("1", "0 to 90 days"), ("2", "91 to 180 days"), ("3", "181 to 270 days"), ("4", "271 to 365 days"),
        ("5", "More than 1 year")], string="Age", readonly=True)
    limit_state = fields.Selection(
        [("none", "No limit"), ("ok", "In time"), ("soon", "Due soon"), ("over", "Overdue")], string="Time Limit", readonly=True)

    _depends = {
        "job.work.challan.line": ["quantity", "state", "job_worker_id", "taxable_value", "limit_date", "product_id", "lot_id",
                                  "goods_type", "date", "uom_id", "company_id", "challan_id"],
        "job.work.receipt": ["job_worker_id", "to_worker_id"],
        "job.work.receipt.line": ["qty_used", "qty_loss", "state", "operation", "challan_line_id", "receipt_id"],
        "res.company": ["job_work_alert_days"],
    }

    def init(self):
        drop_view_if_exists(self.env.cr, self._table)
        # Ids stay the same while a row exists: even = original job worker, odd = first receipt that sent goods on.
        self.env.cr.execute("""
            CREATE VIEW job_work_pending AS (
                WITH entry AS (
                    SELECT l.id AS line_id, l.job_worker_id AS worker_id, l.quantity::float8 AS qty, l.id * 2 AS row_id
                      FROM job_work_challan_line l WHERE l.state IN ('issued', 'done')
                    UNION ALL
                    SELECT rl.challan_line_id, r.job_worker_id, -(COALESCE(rl.qty_used, 0) + COALESCE(rl.qty_loss, 0))::float8, NULL
                      FROM job_work_receipt_line rl JOIN job_work_receipt r ON r.id = rl.receipt_id WHERE rl.state = 'done'
                    UNION ALL
                    SELECT rl.challan_line_id, r.to_worker_id, rl.qty_used::float8, rl.id * 2 + 1
                      FROM job_work_receipt_line rl JOIN job_work_receipt r ON r.id = rl.receipt_id
                     WHERE rl.state = 'done' AND rl.operation = 'forward'
                ), balance AS (
                    SELECT line_id, worker_id, ROUND(SUM(qty)::numeric, 6)::float8 AS qty,
                           COALESCE(MIN(row_id) FILTER (WHERE row_id % 2 = 0), MIN(row_id)) AS row_id
                      FROM entry GROUP BY line_id, worker_id
                ), today AS (SELECT (NOW() AT TIME ZONE 'Asia/Kolkata')::date AS day)
                SELECT b.row_id AS id, l.company_id, b.worker_id AS job_worker_id, l.challan_id, l.id AS challan_line_id,
                       l.product_id, l.lot_id, l.goods_type, l.date AS sent_date, b.qty AS quantity, l.uom_id,
                       ROUND((COALESCE(l.taxable_value, 0) * b.qty / l.quantity)::numeric, 2) AS value, l.limit_date,
                       t.day - l.date AS days_out,
                       l.limit_date - t.day AS days_left,
                       CASE WHEN t.day - l.date <= 90 THEN '1' WHEN t.day - l.date <= 180 THEN '2'
                            WHEN t.day - l.date <= 270 THEN '3' WHEN t.day - l.date <= 365 THEN '4' ELSE '5' END AS bucket,
                       CASE WHEN l.limit_date IS NULL THEN 'none' WHEN l.limit_date < t.day THEN 'over'
                            WHEN l.limit_date - t.day <= COALESCE(c.job_work_alert_days, 60) THEN 'soon' ELSE 'ok' END AS limit_state
                  FROM balance b
                  JOIN job_work_challan_line l ON l.id = b.line_id
                  JOIN res_company c ON c.id = l.company_id
                 CROSS JOIN today t
                 WHERE b.qty > 0.000001
            )""")

    def action_receive(self):
        """One draft receipt for the selected rows of a single job worker."""
        if len(self.job_worker_id) != 1 or len(self.company_id) != 1:
            raise UserError(_("Select goods at one job worker at a time."))
        return self.challan_line_id._open_receipt(self.job_worker_id)

    def action_open_challan(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "job.work.challan", "view_mode": "form", "res_id": self.challan_id.id}
