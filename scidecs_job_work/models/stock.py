# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError

from .compat import MOVE_LINE_UOM


class StockLocation(models.Model):
    _inherit = "stock.location"

    job_worker_id = fields.Many2one(
        "res.partner", string="Job Worker", readonly=True, copy=False, index="btree_not_null", ondelete="restrict",
        help="Stock in this location is with this job worker. It only moves through Job Work documents.")

    @api.model
    def _job_work_location(self, partner, company):
        """Location holding this company's goods at ``partner``; created on first use, outside every warehouse,
        so the goods stay yours and valued but are not offered for sale."""
        Location = self.sudo().with_context(active_test=False)
        location = Location.search([("job_worker_id", "=", partner.id), ("company_id", "=", company.id)], limit=1)
        if not location:
            parent = Location.search([
                ("usage", "=", "view"), ("company_id", "=", company.id), ("location_id", "=", False),
                ("name", "=", "Job Workers")], limit=1)
            if not parent:
                parent = Location.create({"name": "Job Workers", "usage": "view", "company_id": company.id})
            location = Location.create({
                "name": partner.display_name.replace("/", "-"), "usage": "internal", "location_id": parent.id,
                "company_id": company.id, "job_worker_id": partner.id})
        elif not location.active:
            location.active = True
        return location.sudo(self.env.su)


class StockWarehouse(models.Model):
    _inherit = "stock.warehouse"

    job_work_type_id = fields.Many2one("stock.picking.type", string="Job Work Type", copy=False, check_company=True)

    def _job_work_type(self):
        self.ensure_one()
        warehouse = self.sudo()
        if not warehouse.job_work_type_id:
            warehouse.job_work_type_id = self.env["stock.picking.type"].sudo().create({
                "name": "Job Work", "code": "internal", "sequence_code": "JOB", "warehouse_id": self.id,
                "company_id": self.company_id.id, "reservation_method": "manual",
                "default_location_src_id": self.lot_stock_id.id, "default_location_dest_id": self.lot_stock_id.id,
                "use_create_lots": True, "use_existing_lots": True,
            })
        return warehouse.job_work_type_id.sudo(self.env.su)


class StockMove(models.Model):
    _inherit = "stock.move"

    # Not copied: a move Odoo derives from ours (push rule, return) is not part of the job-work ledger.
    job_work_line_id = fields.Many2one(
        "job.work.challan.line", string="Job Work Challan Line", readonly=True, copy=False, index="btree_not_null")
    job_work_challan_id = fields.Many2one(
        "job.work.challan", string="Job Work Challan", readonly=True, copy=False, index="btree_not_null")
    job_work_receipt_id = fields.Many2one(
        "job.work.receipt", string="Job Work Receipt", readonly=True, copy=False, index="btree_not_null")

    def _action_done(self, *args, **kwargs):
        for move in self:
            if move.job_work_line_id or move.state in ("done", "cancel"):
                continue
            lines = move.move_line_ids
            workers = (move.location_id | move.location_dest_id | lines.location_id | lines.location_dest_id).job_worker_id
            if workers:
                raise UserError(self.env._(
                    "Goods at job worker %s move only through Job Work documents, so that challans, stock and ITC-04 "
                    "always agree. Use Job Work > Receipts to bring goods back or record a loss, or cancel the challan.",
                    workers[0].display_name))
        return super()._action_done(*args, **kwargs)


class StockMoveLine(models.Model):
    _inherit = "stock.move.line"

    def write(self, vals):
        locked = {"quantity", "lot_id", "location_id", "location_dest_id", "product_id", "owner_id", MOVE_LINE_UOM}
        if locked & set(vals) and any(l.state == "done" and l.move_id.job_work_line_id for l in self):
            raise UserError(self.env._(
                "This transfer belongs to a Job Work document and cannot be edited. Cancel the document instead."))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        moves = self.env["stock.move"].browse([v["move_id"] for v in vals_list if v.get("move_id")])
        if any(m.state == "done" and m.job_work_line_id for m in moves):
            raise UserError(self.env._(
                "This transfer belongs to a Job Work document and cannot be edited. Cancel the document instead."))
        return super().create(vals_list)
