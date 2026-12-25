# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from . import gst
from .compat import (
    STOCK_PRODUCT_TYPES, UOM_DIGITS, ensure_access, sql_constraints, uom_compare, uom_round)


class JobWorkReceipt(models.Model):
    _name = "job.work.receipt"
    _description = "Job Work Receipt"
    _inherit = ["mail.thread", "job.work.posting"]
    _order = "date desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="Reference", readonly=True, copy=False, index=True)
    state = fields.Selection([("draft", "Draft"), ("done", "Done"), ("cancel", "Cancelled")], string="Status", default="draft",
                             required=True, readonly=True, copy=False, index=True, tracking=True)
    operation = fields.Selection([
        ("receive", "Received back"),
        ("supply", "Supplied from the job worker's premises"),
        ("forward", "Sent on to another job worker"),
    ], string="What Happened", required=True, default="receive")
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    user_id = fields.Many2one("res.users", string="Responsible", default=lambda self: self.env.user)
    job_worker_id = fields.Many2one("res.partner", string="From Job Worker", required=True, check_company=True, index=True,
                                    tracking=True)
    worker_gstin = fields.Char(string="Job Worker GSTIN", compute="_compute_worker_details", store=True, readonly=False)
    worker_state_id = fields.Many2one("res.country.state", string="Job Worker State", compute="_compute_worker_details",
                                      store=True, readonly=False, domain="[('country_id.code', '=', 'IN')]")
    date = fields.Date(required=True, default=lambda self: self._today(), copy=False, tracking=True,
                       help="Day the goods came back, were supplied or were sent on. Decides the ITC-04 period.")
    worker_challan_no = fields.Char(string="Job Worker's Challan No.", copy=False,
                                    help="Challan the job worker issued for the return, if any. At most 16 characters.")
    worker_challan_date = fields.Date(string="Job Worker's Challan Date", copy=False)
    warehouse_id = fields.Many2one("stock.warehouse", required=True, check_company=True,
                                   compute="_compute_warehouse", store=True, readonly=False, precompute=True)
    location_dest_id = fields.Many2one(
        "stock.location", string="Put Goods In", check_company=True, compute="_compute_location_dest", store=True,
        readonly=False, precompute=True, domain="[('usage', '=', 'internal'), ('job_worker_id', '=', False)]")
    customer_id = fields.Many2one("res.partner", string="Customer", check_company=True)
    invoice_number = fields.Char(string="Your Invoice No.", copy=False)
    invoice_date = fields.Date(string="Your Invoice Date", copy=False)
    to_worker_id = fields.Many2one("res.partner", string="To Job Worker", check_company=True)
    line_ids = fields.One2many("job.work.receipt.line", "receipt_id", string="Goods", copy=False)
    charge_total = fields.Monetary(string="Job Work Charge", compute="_compute_charge_total", store=True)
    bill_id = fields.Many2one("account.move", string="Vendor Bill", readonly=True, copy=False, ondelete="set null",
                              groups="account.group_account_invoice,account.group_account_readonly")
    note = fields.Text()
    picking_count = fields.Integer(compute="_compute_picking_count")

    @api.depends("name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = rec.name or self.env._("Draft receipt")

    @api.depends("job_worker_id")
    def _compute_worker_details(self):
        for rec in self:
            rec.worker_gstin = gst.clean_gstin(rec.job_worker_id.vat) or False
            rec.worker_state_id = rec.job_worker_id.state_id

    @api.depends("company_id")
    def _compute_warehouse(self):
        for rec in self:
            if not rec.warehouse_id or rec.warehouse_id.company_id != rec.company_id:
                rec.warehouse_id = self.env["stock.warehouse"].search([("company_id", "=", rec.company_id.id)], limit=1)

    @api.depends("warehouse_id")
    def _compute_location_dest(self):
        for rec in self:
            rec.location_dest_id = rec.warehouse_id.lot_stock_id

    @api.depends("line_ids.charge_amount")
    def _compute_charge_total(self):
        for rec in self:
            rec.charge_total = sum(rec.line_ids.mapped("charge_amount"))

    def _pickings(self):
        return self.env["stock.move"].search([("job_work_receipt_id", "in", self.ids)]).picking_id

    def _compute_picking_count(self):
        allowed = self.env.user.has_group("stock.group_stock_user")
        for rec in self:
            rec.picking_count = len(rec._pickings()) if allowed else 0

    @api.constrains("worker_challan_no", "invoice_number")
    def _check_numbers(self):
        for rec in self:
            for number in (rec.worker_challan_no, rec.invoice_number):
                if number and not gst.CHALLAN_NO_RE.match(number):
                    raise ValidationError(self.env._(
                        "%s is not allowed as a challan or invoice number. Use at most 16 letters, digits, / or -.", number))

    # -------------------------------------------------------------------- crud
    @staticmethod
    def _clean(vals):
        for key in ("worker_challan_no", "invoice_number"):
            if vals.get(key):
                vals[key] = vals[key].strip()
        if vals.get("worker_gstin"):
            vals["worker_gstin"] = gst.clean_gstin(vals["worker_gstin"])
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._clean(dict(v, state="draft")) for v in vals_list])

    def write(self, vals):
        vals = self._clean(dict(vals))
        locked = {"operation", "company_id", "job_worker_id", "date", "warehouse_id", "location_dest_id", "customer_id",
                  "to_worker_id", "worker_gstin", "worker_state_id"}
        numbers = {"worker_challan_no", "worker_challan_date", "invoice_number", "invoice_date"}
        for rec in self:
            if rec.state != "draft" and locked & set(vals):
                raise UserError(self.env._("A completed receipt cannot be changed. Cancel it and enter a new one."))
            if rec.state == "done" and numbers & set(vals):  # often known only later
                rec._check_period_open(rec.date)
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(r.state != "draft" for r in self):
            raise UserError(self.env._("Only draft receipts can be deleted. Cancel a completed receipt instead."))

    # ----------------------------------------------------------------- actions
    def action_fill_pending(self):
        """Add every quantity still pending at this job worker."""
        self.ensure_one()
        if self.state != "draft":
            raise UserError(self.env._("This document was already processed. Reload the page."))
        known = self.line_ids.challan_line_id
        pending = self.env["job.work.pending"].search([
            ("company_id", "=", self.company_id.id), ("job_worker_id", "=", self.job_worker_id.id)])
        lines = pending.challan_line_id - known
        if not lines and not known:
            raise UserError(self.env._("Nothing is pending at this job worker."))
        self.line_ids = [(0, 0, {"challan_line_id": l.id, "qty_done": l._pending_at(self.job_worker_id)}) for l in lines]
        return True

    def action_done(self):
        for rec in self:
            rec._process()
        return True

    def _process(self):
        self._lock_for_posting("draft")
        env = self.env
        if not self.line_ids:
            raise UserError(env._("Add what came back. Use Add All Pending to start from everything at this job worker."))
        if self.date > self._today():
            raise UserError(env._("The date cannot be in the future."))
        self._check_period_open(self.date)
        if self.operation == "supply" and not (self.customer_id and self.invoice_number and self.invoice_date):
            raise UserError(env._("Enter the customer and your invoice number and date. ITC-04 table 5C needs them."))
        if self.operation == "forward" and (not self.to_worker_id or self.to_worker_id == self.job_worker_id):
            raise UserError(env._("Choose the other job worker the goods were sent on to."))
        if self.operation == "receive" and (
                not self.location_dest_id or self.location_dest_id.usage != "internal" or self.location_dest_id.job_worker_id):
            raise UserError(env._("Choose one of your own stock locations to put the goods in."))
        # Lock the challan lines so that two receipts can never settle the same quantity.
        challan_lines = self.line_ids.challan_line_id
        env.cr.execute("SELECT id FROM job_work_challan_line WHERE id IN %s ORDER BY id FOR UPDATE", [tuple(challan_lines.ids)])
        challan_lines.invalidate_recordset(["receipt_line_ids"])
        self.line_ids._check_ready()
        for line in challan_lines:
            used = sum(l.qty_used + l.qty_loss for l in self.line_ids if l.challan_line_id == line)
            pending = line._pending_at(self.job_worker_id)
            if uom_compare(line.uom_id, used, pending) > 0:
                raise UserError(env._(
                    "%(line)s: only %(pending)s %(unit)s is pending at %(worker)s, but this receipt accounts for %(used)s.",
                    line=line.display_name, pending=pending, unit=line.uom_id.name,
                    worker=self.job_worker_id.display_name, used=uom_round(line.uom_id, used)))
        if not self.name:
            self.name = self.company_id._job_work_next_number(
                "job.work.receipt", self.company_id.job_work_prefix + "R", self.date, self._name)
        source, dest = self._locations()
        self._post_moves(self.line_ids._move_specs(source, dest), self.warehouse_id, self.job_worker_id, source, dest)
        self.state = "done"
        challan_lines.challan_id._update_progress()

    def _locations(self):
        Location = self.env["stock.location"]
        source = Location._job_work_location(self.job_worker_id, self.company_id)
        if self.operation == "forward":
            return source, Location._job_work_location(self.to_worker_id, self.company_id)
        if self.operation == "supply":
            return source, self.customer_id.with_company(self.company_id).property_stock_customer
        return source, self.location_dest_id

    def action_cancel(self):
        for rec in self:
            if rec.state == "draft":
                rec.state = "cancel"
                continue
            rec._lock_for_posting("done")
            rec._check_period_open(rec.date)
            if rec.sudo().bill_id and rec.sudo().bill_id.state != "cancel":
                raise UserError(self.env._("%s has a vendor bill for the job-work charge. Cancel or delete that bill first.",
                                           rec.name))
            if rec.operation == "forward":
                for line in rec.line_ids:
                    have = line.challan_line_id._pending_at(rec.to_worker_id)
                    if uom_compare(line.uom_id, have, line.qty_used) < 0:
                        raise UserError(self.env._(
                            "Goods sent on with %s have already moved again. Cancel the later receipts first.", rec.name))
            moves = self.env["stock.move"].search([("job_work_receipt_id", "=", rec.id), ("state", "=", "done")])
            rec._reverse_moves(moves, rec.warehouse_id, rec.job_worker_id)
            rec.state = "cancel"
            rec.line_ids.challan_line_id.challan_id._update_progress()
        return True

    def action_view_pickings(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Transfers"), "res_model": "stock.picking",
            "view_mode": "list,form", "domain": [("id", "in", self._pickings().ids)]}

    def action_create_bill(self):
        """One draft vendor bill per job worker for the charges on the selected receipts."""
        ensure_access(self, "read")
        todo = self.filtered(lambda r: r.state == "done" and r.charge_total > 0
                             and (not r.bill_id or r.bill_id.state == "cancel"))
        if not todo:
            raise UserError(self.env._("Nothing to bill: choose completed receipts with a job-work charge and no bill yet."))
        bills = self.env["account.move"]
        for company, worker in {(r.company_id, r.job_worker_id): 1 for r in todo}:
            receipts = todo.filtered(lambda r: r.company_id == company and r.job_worker_id == worker)
            self.env.cr.execute("SELECT id FROM job_work_receipt WHERE id IN %s FOR UPDATE", [tuple(receipts.ids)])
            lines = []
            for line in receipts.sorted("id").line_ids.filtered(lambda l: l.charge_amount > 0):
                vals = {
                    "name": "%s: %s (%s, %s)" % (line.nature, line.product_id.display_name, line.challan_line_id.challan_id.name,
                                                 line.receipt_id.name),
                    "quantity": line.qty_done, "price_unit": line.charge_rate}
                if company.job_work_product_id:
                    vals["product_id"] = company.job_work_product_id.id
                lines.append((0, 0, vals))
            bill = self.env["account.move"].with_company(company).create({
                "move_type": "in_invoice", "partner_id": worker.id, "company_id": company.id,
                "currency_id": company.currency_id.id, "invoice_origin": ", ".join(receipts.mapped("name")),
                "invoice_line_ids": lines})
            # Accountants may not edit receipts; only this link is written on their behalf.
            receipts.sudo().write({"bill_id": bill.id})
            bills |= bill
        action = {"type": "ir.actions.act_window", "name": self.env._("Vendor Bills"), "res_model": "account.move",
                  "view_mode": "list,form", "domain": [("id", "in", bills.ids)], "context": {"default_move_type": "in_invoice"}}
        if len(bills) == 1:
            action.update(view_mode="form", res_id=bills.id)
        return action

    def action_view_bill(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "account.move", "view_mode": "form", "res_id": self.bill_id.id}


class JobWorkReceiptLine(models.Model):
    _name = "job.work.receipt.line"
    _description = "Job Work Receipt Line"
    _order = "receipt_id, id"
    _check_company_auto = True

    receipt_id = fields.Many2one("job.work.receipt", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="receipt_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    state = fields.Selection(related="receipt_id.state", string="Status", store=True)
    operation = fields.Selection(related="receipt_id.operation", store=True)
    job_worker_id = fields.Many2one(related="receipt_id.job_worker_id", store=True)
    date = fields.Date(related="receipt_id.date", store=True)
    challan_line_id = fields.Many2one("job.work.challan.line", string="Sent On", required=True, index=True, ondelete="restrict",
                                      check_company=True)
    input_product_id = fields.Many2one(related="challan_line_id.product_id", string="Goods Sent")
    uom_id = fields.Many2one(related="challan_line_id.uom_id", string="Unit Sent")
    qty_open = fields.Float(string="Pending", compute="_compute_qty_open", digits=UOM_DIGITS)
    kind = fields.Selection([
        ("same", "Same product"),
        ("finished", "Different finished product"),
        ("component", "Used in another product"),
    ], string="Came Back As", required=True, default="same")
    product_id = fields.Many2one("product.product", string="Goods Received", check_company=True,
                                 compute="_compute_product_id", store=True, readonly=False,
                                 domain=[("type", "in", STOCK_PRODUCT_TYPES)])
    product_uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    lot_name = fields.Char(string="New Lot / Serial", help="For a finished product tracked by lot or serial number.")
    qty_done = fields.Float(string="Received", digits=UOM_DIGITS)
    qty_used = fields.Float(string="Material Used", compute="_compute_qty_used", store=True, readonly=False, digits=UOM_DIGITS,
                            help="Quantity of the goods sent that this line accounts for, without loss.")
    qty_loss = fields.Float(string="Loss / Waste", digits=UOM_DIGITS, help="In the unit of the goods sent.")
    nature = fields.Char(string="Job Work Done", compute="_compute_defaults", store=True, readonly=False, size=70)
    charge_rate = fields.Monetary(string="Rate", compute="_compute_defaults", store=True, readonly=False)
    charge_amount = fields.Monetary(string="Charge", compute="_compute_charge_amount", store=True)

    sql_constraints(locals(), (
        "quantities_positive", "CHECK(qty_done >= 0 AND qty_used >= 0 AND qty_loss >= 0 AND charge_rate >= 0)",
        "Quantities and charges cannot be negative."))

    @api.depends("challan_line_id", "receipt_id.job_worker_id", "state")
    def _compute_qty_open(self):
        for line in self:
            sent = line.challan_line_id
            line.qty_open = sent._origin._pending_at(line.receipt_id.job_worker_id._origin) if sent else 0.0

    @api.depends("kind", "challan_line_id")
    def _compute_product_id(self):
        for line in self:
            sent = line.challan_line_id.product_id
            if line.kind == "same":
                line.product_id = sent
            elif line.kind == "component" or line.product_id == sent:
                line.product_id = False

    @api.depends("kind", "qty_done", "challan_line_id")
    def _compute_qty_used(self):
        for line in self:
            if line.kind == "same":
                line.qty_used = line.qty_done
            elif not line.qty_used:
                line.qty_used = max(line.qty_open - line.qty_loss, 0.0)

    @api.depends("challan_line_id")
    def _compute_defaults(self):
        for line in self:
            line.nature = line.challan_line_id.challan_id.nature
            line.charge_rate = line.challan_line_id.charge_rate

    @api.depends("qty_done", "charge_rate", "currency_id")
    def _compute_charge_amount(self):
        for line in self:
            amount = line.qty_done * line.charge_rate
            line.charge_amount = line.currency_id.round(amount) if line.currency_id else amount

    @api.onchange("kind")
    def _onchange_kind(self):
        if self.kind == "component":
            self.qty_done = 0.0

    def _itc_table(self):
        self.ensure_one()
        if self.operation == "supply":
            return "5C"
        if self.operation == "forward":
            return False  # Notification 74/2018 removed transfers between job workers from rule 45(3)
        return "5A" if self.job_worker_id == self.challan_line_id.job_worker_id else "5B"

    def _check_ready(self):
        env = self.env
        for line in self:
            sent, product, receipt = line.challan_line_id, line.product_id, line.receipt_id
            name = sent.display_name
            if sent.state not in ("issued", "done") or sent.company_id != receipt.company_id:
                raise UserError(env._("%s is not on an issued challan of this company.", name))
            if receipt.date < sent.date:
                raise UserError(env._("%s was sent after the date of this receipt.", name))
            if receipt.operation == "forward" and (line.kind != "same" or line.qty_loss):
                raise UserError(env._("Send goods on unchanged and without loss. Record finished goods and loss when they come back."))
            if line.kind == "same":
                if uom_compare(sent.uom_id, line.qty_used, line.qty_done):
                    raise UserError(env._("%s: for the same product, material used must equal the quantity received.", name))
            elif line.kind == "component":
                if line.qty_done:
                    raise UserError(env._("%s: material used in another line's product has no received quantity of its own.", name))
                if not receipt.line_ids.filtered(lambda l: l.kind == "finished" and l.qty_done > 0):
                    raise UserError(env._("%s is marked as used in another line's product, but no line has a finished product.", name))
            else:
                if not product or product == sent.product_id:
                    raise UserError(env._("%s: choose the finished product that came back.", name))
                if line.qty_done <= 0 or line.qty_used <= 0:
                    raise UserError(env._("%s: enter the finished quantity and the material used for it.", name))
                if product.type not in STOCK_PRODUCT_TYPES:
                    raise UserError(env._("%s is not a stockable product.", product.display_name))
                if product.tracking in ("lot", "serial") and not (line.lot_name or "").strip():
                    raise UserError(env._("Enter the new lot or serial number of %s.", product.display_name))
                if product.tracking == "serial" and line.qty_done != 1:
                    raise UserError(env._("%s is tracked by serial number: use one line of quantity 1 per serial number.",
                                          product.display_name))
            if line.qty_used + line.qty_loss <= 0:
                raise UserError(env._("%s: enter a quantity received, used or lost, or remove the line.", name))
            checks = [(sent.uom_id, line.qty_used), (sent.uom_id, line.qty_loss)]
            if product:
                checks.append((product.uom_id, line.qty_done))
            if any(abs(uom_round(uom, qty) - qty) > 1e-9 for uom, qty in checks):
                raise UserError(env._("%s: a quantity does not fit the precision of its unit.", name))

    def _new_lot(self):
        self.ensure_one()
        product, name = self.product_id, (self.lot_name or "").strip()
        if self.kind != "finished" or product.tracking not in ("lot", "serial"):
            return self.env["stock.lot"]
        lot = self.env["stock.lot"].search([
            ("name", "=", name), ("product_id", "=", product.id), ("company_id", "in", [False, self.company_id.id])], limit=1)
        return lot or self.env["stock.lot"].create({"name": name, "product_id": product.id, "company_id": self.company_id.id})

    def _move_specs(self, source, dest):
        """Material leaves the job worker first, then the finished goods come in."""
        out, back = [], []
        for line in self:
            sent = line.challan_line_id
            base = {"line": sent, "product": sent.product_id, "lot": sent.lot_id, "src": source}
            if line.qty_loss:
                out.append(dict(base, qty=line.qty_loss, dest=line.company_id._job_work_loss_location(), picking=False))
            if line.kind == "same":
                if line.qty_done:
                    back.append(dict(base, qty=line.qty_done, dest=dest, picking=True))
                continue
            production = sent.product_id.with_company(line.company_id).property_stock_production
            out.append(dict(base, qty=line.qty_used, dest=production, picking=False))
            if line.kind == "finished":
                back.append({
                    "line": sent, "product": line.product_id, "lot": line._new_lot(), "qty": line.qty_done, "dest": dest,
                    "src": line.product_id.with_company(line.company_id).property_stock_production, "picking": True})
        return out + back

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if any(l.receipt_id.state != "draft" for l in lines):
            raise UserError(self.env._("A completed receipt cannot be changed. Cancel it and enter a new one."))
        return lines

    def write(self, vals):
        if any(l.receipt_id.state != "draft" for l in self):
            if set(vals) - {"charge_rate"}:
                raise UserError(self.env._("A completed receipt cannot be changed. Cancel it and enter a new one."))
            if any(l.receipt_id.sudo().bill_id for l in self):
                raise UserError(self.env._("The charge is already on a vendor bill. Change it there."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(l.receipt_id.state != "draft" for l in self):
            raise UserError(self.env._("A completed receipt cannot be changed. Cancel it and enter a new one."))
