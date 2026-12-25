# -*- coding: utf-8 -*-
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date

from . import gst
from .compat import STORABLE_DOMAIN, UOM_DIGITS, is_storable, sql_constraints, uom_compare, uom_round

GOODS_TYPES = [
    ("input", "Inputs (1 year)"),
    ("capital", "Capital goods (3 years)"),
    ("tool", "Moulds, dies, jigs, fixtures, tools (no limit)"),
]
LIMIT_YEARS = {"input": 1, "capital": 3}
EXTENSION_YEARS = {"input": 1, "capital": 2}


class JobWorkChallan(models.Model):
    _name = "job.work.challan"
    _description = "Job Work Challan"
    _inherit = ["mail.thread", "mail.activity.mixin", "job.work.posting"]
    _order = "date desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="Challan Number", copy=False, index=True, tracking=True,
                       help="Leave empty to number automatically. At most 16 letters, digits, / or -.")
    state = fields.Selection(
        [("draft", "Draft"), ("issued", "At Job Worker"), ("done", "Settled"), ("cancel", "Cancelled")],
        string="Status", default="draft", required=True, readonly=True, copy=False, index=True, tracking=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    user_id = fields.Many2one("res.users", string="Responsible", default=lambda self: self.env.user, tracking=True,
                              domain="[('share', '=', False)]", help="Gets the alerts before the time limit.")
    job_worker_id = fields.Many2one("res.partner", string="Job Worker", required=True, tracking=True, check_company=True,
                                    index=True)
    worker_gstin = fields.Char(string="Job Worker GSTIN", compute="_compute_worker_details", store=True, readonly=False,
                               help="Leave empty when the job worker is not registered.")
    worker_state_id = fields.Many2one("res.country.state", string="Job Worker State", compute="_compute_worker_details",
                                      store=True, readonly=False, domain="[('country_id.code', '=', 'IN')]")
    worker_sez = fields.Boolean(string="Job Worker in SEZ", compute="_compute_worker_details", store=True, readonly=False)
    date = fields.Date(string="Challan Date", required=True, default=lambda self: self._today(), copy=False, tracking=True)
    nature = fields.Char(string="Nature of Job Work", required=True, size=70,
                         help="For example Dyeing, Machining or Heat treatment. Reported in ITC-04.")
    warehouse_id = fields.Many2one("stock.warehouse", required=True, check_company=True,
                                   compute="_compute_warehouse", store=True, readonly=False, precompute=True)
    source_location_id = fields.Many2one(
        "stock.location", string="Take Goods From", required=True, check_company=True,
        compute="_compute_source_location", store=True, readonly=False, precompute=True,
        domain="[('usage', '=', 'internal'), ('job_worker_id', '=', False)]")
    direct_dispatch = fields.Boolean(
        string="Sent Directly by the Vendor",
        help="The vendor delivered the goods straight to the job worker. The time limit then runs from the day the job "
             "worker received them. Receive the purchase in Odoo first, then issue this challan.")
    worker_received_date = fields.Date(string="Received by Job Worker On", copy=False)
    vehicle_no = fields.Char(string="Vehicle / Transport")
    eway_bill_no = fields.Char(string="E-Way Bill Number", copy=False)
    note = fields.Text(string="Instructions")
    line_ids = fields.One2many("job.work.challan.line", "challan_id", string="Goods", copy=True)
    is_interstate = fields.Boolean(compute="_compute_is_interstate")
    amount_total = fields.Monetary(string="Taxable Value", compute="_compute_amount_total", store=True)
    limit_date = fields.Date(string="Return By", compute="_compute_limit", store=True)
    limit_state = fields.Selection(
        [("none", "No limit"), ("ok", "In time"), ("soon", "Due soon"), ("over", "Overdue")],
        string="Time Limit", compute="_compute_limit_state")
    alert_state = fields.Selection([("soon", "Due soon"), ("over", "Overdue")], readonly=True, copy=False)
    receipt_ids = fields.Many2many("job.work.receipt", compute="_compute_documents")
    receipt_count = fields.Integer(compute="_compute_documents")
    picking_count = fields.Integer(compute="_compute_documents")

    sql_constraints(locals(), ("name_company_uniq", "unique(company_id, name)", "This challan number is already used."))

    # ---------------------------------------------------------------- computes
    @api.depends("name")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = rec.name or self.env._("Draft challan")

    @api.depends("job_worker_id")
    def _compute_worker_details(self):
        for rec in self:
            partner = rec.job_worker_id
            rec.worker_gstin = gst.clean_gstin(partner.vat) or False
            rec.worker_state_id = partner.state_id
            rec.worker_sez = ("l10n_in_gst_treatment" in partner._fields
                              and partner.l10n_in_gst_treatment == "special_economic_zone")

    @api.depends("company_id")
    def _compute_warehouse(self):
        for rec in self:
            if not rec.warehouse_id or rec.warehouse_id.company_id != rec.company_id:
                rec.warehouse_id = self.env["stock.warehouse"].search([("company_id", "=", rec.company_id.id)], limit=1)

    @api.depends("warehouse_id")
    def _compute_source_location(self):
        for rec in self:
            rec.source_location_id = rec.warehouse_id.lot_stock_id

    @api.depends("worker_state_id", "worker_sez", "company_id")
    def _compute_is_interstate(self):
        for rec in self:
            own = rec.company_id.partner_id.state_id
            rec.is_interstate = bool(
                rec.worker_sez or rec.company_id.job_work_sez
                or (own and rec.worker_state_id and own != rec.worker_state_id))

    @api.depends("line_ids.taxable_value")
    def _compute_amount_total(self):
        for rec in self:
            rec.amount_total = sum(rec.line_ids.mapped("taxable_value"))

    @api.depends("line_ids.limit_date", "line_ids.qty_pending")
    def _compute_limit(self):
        for rec in self:
            rec.limit_date = min((l.limit_date for l in rec.line_ids if l.limit_date and l.qty_pending > 0), default=False)

    @api.depends("limit_date", "state")
    def _compute_limit_state(self):
        today = self._today()
        for rec in self:
            if rec.state != "issued" or not rec.limit_date:
                rec.limit_state = "none"
            elif rec.limit_date < today:
                rec.limit_state = "over"
            elif (rec.limit_date - today).days <= rec.company_id.job_work_alert_days:
                rec.limit_state = "soon"
            else:
                rec.limit_state = "ok"

    def _compute_documents(self):
        for rec in self:
            rec.receipt_ids = rec.line_ids.receipt_line_ids.receipt_id
            rec.receipt_count = len(rec.receipt_ids)
            rec.picking_count = len(rec._pickings()) if self.env.user.has_group("stock.group_stock_user") else 0

    def _pickings(self):
        return self.env["stock.move"].search([("job_work_challan_id", "in", self.ids)]).picking_id

    # ------------------------------------------------------------- constraints
    @api.constrains("name")
    def _check_name(self):
        for rec in self:
            if rec.name and not gst.CHALLAN_NO_RE.match(rec.name):
                raise ValidationError(self.env._(
                    "Challan number %s is not allowed. Use at most 16 letters, digits, / or -.", rec.name))

    @api.constrains("date", "worker_received_date", "direct_dispatch")
    def _check_dates(self):
        today = self._today()
        for rec in self:
            if rec.date > today or (rec.worker_received_date and rec.worker_received_date > today):
                raise ValidationError(self.env._("The challan date and received date cannot be in the future."))
            if rec.date < gst.GST_START:
                raise ValidationError(self.env._("The challan date cannot be before 1 July 2017."))
            if rec.direct_dispatch and rec.worker_received_date and rec.worker_received_date < rec.date:
                raise ValidationError(self.env._("The job worker cannot receive the goods before the challan date."))

    @api.constrains("source_location_id")
    def _check_source(self):
        for rec in self:
            if rec.source_location_id.job_worker_id or rec.source_location_id.usage != "internal":
                raise ValidationError(self.env._("Take the goods from one of your own stock locations."))

    # -------------------------------------------------------------------- crud
    _LOCKED = {"name", "company_id", "job_worker_id", "date", "warehouse_id", "source_location_id", "direct_dispatch",
               "worker_received_date", "nature", "worker_gstin", "worker_state_id", "worker_sez"}

    @staticmethod
    def _clean(vals):
        if vals.get("name"):
            vals["name"] = vals["name"].strip()
        if "name" in vals and not vals["name"]:
            vals["name"] = False
        if vals.get("worker_gstin"):
            vals["worker_gstin"] = gst.clean_gstin(vals["worker_gstin"])
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._clean(dict(v, state="draft")) for v in vals_list])

    def write(self, vals):
        vals = self._clean(dict(vals))
        if self._LOCKED & set(vals) and any(r.state != "draft" for r in self):
            raise UserError(self.env._("An issued challan cannot be changed. Cancel it and issue a new one."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(r.state != "draft" for r in self):
            raise UserError(self.env._("Only draft challans can be deleted. Cancel an issued challan instead."))

    # ----------------------------------------------------------------- actions
    def action_issue(self):
        for rec in self:
            rec._issue()
        return True

    def _issue(self):
        self._lock_for_posting("draft")
        if not self.line_ids:
            raise UserError(self.env._("Add the goods you are sending."))
        if self.direct_dispatch and not self.worker_received_date:
            raise UserError(self.env._("Enter the day the job worker received the goods. The time limit runs from it."))
        self._check_dates()
        self._check_period_open(self.date)
        self.line_ids._check_ready()
        if not self.name:
            self.name = self.company_id._job_work_next_number(
                "job.work.challan", self.company_id.job_work_prefix, self.date, self._name)
        location = self.env["stock.location"]._job_work_location(self.job_worker_id, self.company_id)
        self._post_moves([{
            "product": line.product_id, "qty": line.quantity, "src": self.source_location_id, "dest": location,
            "lot": line.lot_id, "line": line, "picking": True,
        } for line in self.line_ids], self.warehouse_id, self.job_worker_id, self.source_location_id, location)
        self.state = "issued"

    def action_cancel(self):
        for rec in self:
            if rec.state == "draft":
                rec.state = "cancel"
                continue
            rec._lock_for_posting("issued")
            if rec.line_ids.receipt_line_ids.filtered(lambda l: l.state == "done"):
                raise UserError(self.env._("Goods were already received against %s. Cancel those receipts first.", rec.name))
            rec._check_period_open(rec.date)
            moves = self.env["stock.move"].search([("job_work_challan_id", "=", rec.id), ("state", "=", "done")])
            rec._reverse_moves(moves, rec.warehouse_id, rec.job_worker_id)
            rec.state = "cancel"
            rec._clear_alerts()
        return True

    def action_receive(self):
        """Open a draft receipt filled with everything still pending at the job worker."""
        self.ensure_one()
        return self.line_ids._open_receipt(self.job_worker_id)

    def action_print(self):
        return self.env.ref("scidecs_job_work.action_report_challan").report_action(self)

    def action_view_receipts(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("scidecs_job_work.action_job_work_receipt")
        action["domain"] = [("id", "in", self.receipt_ids.ids)]
        action["context"] = {}
        return action

    def action_view_pickings(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.env._("Transfers"), "res_model": "stock.picking",
            "view_mode": "list,form", "domain": [("id", "in", self._pickings().ids)]}

    # ------------------------------------------------------- progress & alerts
    def _update_progress(self):
        for rec in self.filtered(lambda r: r.state in ("issued", "done")):
            pending = any(uom_compare(l.uom_id, l.qty_pending, 0) > 0 for l in rec.line_ids)
            rec.state = "issued" if pending else "done"
            # Any earlier alert may be out of date; the next daily check writes a new one if it still applies.
            if rec.alert_state and rec.limit_state != rec.alert_state:
                rec._clear_alerts()

    def _clear_alerts(self):
        self.activity_unlink(["scidecs_job_work.mail_activity_limit"])
        self.write({"alert_state": False})

    @api.model
    def _cron_limit_alerts(self):
        """Once per stage (due soon, overdue) and challan, tell the responsible person."""
        for company in self.env["res.company"].search([]):
            last = self._today() + relativedelta(days=company.job_work_alert_days)
            for rec in self.search([
                    ("company_id", "=", company.id), ("state", "=", "issued"), ("limit_date", "<=", last)]):
                if rec.limit_state == rec.alert_state or rec.limit_state not in ("soon", "over"):
                    continue
                rec._clear_alerts()
                overdue = rec.limit_state == "over"
                user = rec.user_id if rec.user_id.active else self.env.ref("base.user_admin")
                rec.activity_schedule(
                    "scidecs_job_work.mail_activity_limit", date_deadline=max(rec.limit_date, self._today()),
                    user_id=user.id,
                    summary=(self.env._("Job work time limit passed: %s", rec.name) if overdue
                             else self.env._("Goods due back from job worker: %s", rec.name)),
                    note=self.env._(
                        "Goods on challan %(challan)s at %(worker)s must come back or be supplied by %(date)s "
                        "(CGST Act, section 143). Goods still out after the limit are treated as supplied on the day "
                        "they were sent; ask your tax adviser what to report.",
                        challan=rec.name, worker=rec.job_worker_id.display_name, date=format_date(self.env, rec.limit_date)))
                rec.alert_state = rec.limit_state


class JobWorkChallanLine(models.Model):
    _name = "job.work.challan.line"
    _description = "Job Work Challan Line"
    _order = "challan_id, sequence, id"
    _check_company_auto = True

    challan_id = fields.Many2one("job.work.challan", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related="challan_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    state = fields.Selection(related="challan_id.state", string="Status", store=True)
    job_worker_id = fields.Many2one(related="challan_id.job_worker_id", store=True)
    date = fields.Date(related="challan_id.date", store=True)
    product_id = fields.Many2one("product.product", required=True, check_company=True, index=True,
                                 domain=STORABLE_DOMAIN)
    tracking = fields.Selection(related="product_id.tracking")
    lot_id = fields.Many2one("stock.lot", string="Lot / Serial", check_company=True, domain="[('product_id', '=', product_id)]")
    description = fields.Char(compute="_compute_product", store=True, readonly=False)
    hsn_code = fields.Char(string="HSN", compute="_compute_product", store=True, readonly=False)
    goods_type = fields.Selection(GOODS_TYPES, required=True, default="input")
    quantity = fields.Float(required=True, default=1.0, digits=UOM_DIGITS)
    uom_id = fields.Many2one("uom.uom", string="Unit", related="product_id.uom_id", store=True)
    taxable_value = fields.Monetary(compute="_compute_taxable_value", store=True, readonly=False,
                                    help="Value of the goods for the challan and ITC-04. Proposed from the product cost.")
    gst_rate = fields.Float(string="GST %", compute="_compute_product", store=True, readonly=False, digits=(6, 3),
                            help="Total GST rate of the goods, reported in ITC-04. No tax is charged on the challan.")
    cess = fields.Float(string="Cess", digits=(12, 2), help="Copied as entered to the Cess column of ITC-04 table 4.")
    charge_rate = fields.Monetary(string="Agreed Charge", help="Job-work charge per unit received back; proposed on the receipt.")
    limit_date = fields.Date(string="Return By", compute="_compute_limit_date", store=True)
    extended_until = fields.Date(
        string="Extended Until", copy=False,
        help="Only when the Commissioner extended the period: at most one more year for inputs, two for capital goods.")
    receipt_line_ids = fields.One2many("job.work.receipt.line", "challan_line_id")
    qty_back = fields.Float(string="Back / Used", compute="_compute_progress", store=True, digits=UOM_DIGITS,
                            help="Quantity that came back or was used in goods received or supplied.")
    qty_lost = fields.Float(string="Loss / Waste", compute="_compute_progress", store=True, digits=UOM_DIGITS)
    qty_pending = fields.Float(string="Pending", compute="_compute_progress", store=True, digits=UOM_DIGITS)

    sql_constraints(
        locals(),
        ("quantity_positive", "CHECK(quantity > 0)", "The quantity sent must be more than zero."),
        ("value_positive", "CHECK(taxable_value >= 0 AND gst_rate >= 0 AND cess >= 0 AND charge_rate >= 0)",
         "Values and rates cannot be negative."),
    )

    @api.depends("challan_id.name", "product_id", "lot_id")
    def _compute_display_name(self):
        for line in self:
            parts = [line.challan_id.name or self.env._("Draft"), line.product_id.display_name or ""]
            if line.lot_id:
                parts.append(line.lot_id.name)
            line.display_name = " - ".join(parts)

    @api.depends("product_id")
    def _compute_product(self):
        for line in self:
            product = line.product_id
            line.description = product.name or False
            line.hsn_code = product.l10n_in_hsn_code if "l10n_in_hsn_code" in product._fields else False
            tax = product.taxes_id.filtered(lambda t: t.company_id == (line.company_id or self.env.company))[:1]
            if tax.amount_type == "group":
                line.gst_rate = sum(t.amount for t in tax.children_tax_ids if t.amount_type == "percent" and t.amount > 0)
            else:
                line.gst_rate = tax.amount if tax.amount_type == "percent" and tax.amount > 0 else 0.0

    @api.depends("product_id", "quantity")
    def _compute_taxable_value(self):
        for line in self:
            company = line.company_id or self.env.company
            line.taxable_value = company.currency_id.round(line.product_id.with_company(company).standard_price * line.quantity)

    @api.depends("goods_type", "extended_until", "challan_id.date", "challan_id.direct_dispatch",
                 "challan_id.worker_received_date")
    def _compute_limit_date(self):
        for line in self:
            line.limit_date = line.goods_type in LIMIT_YEARS and (line.extended_until or line._base_limit())

    def _base_limit(self):
        """Last day inside the period: 1 April 2026 plus one year gives 31 March 2027."""
        challan = self.challan_id
        start = (challan.worker_received_date if challan.direct_dispatch else False) or challan.date
        years = LIMIT_YEARS.get(self.goods_type)
        return start and years and start + relativedelta(years=years, days=-1) or False

    @api.depends("quantity", "receipt_line_ids.state", "receipt_line_ids.operation", "receipt_line_ids.qty_used",
                 "receipt_line_ids.qty_loss")
    def _compute_progress(self):
        for line in self:
            settled = line.receipt_line_ids.filtered(lambda r: r.state == "done" and r.operation != "forward")
            line.qty_back = sum(settled.mapped("qty_used"))
            line.qty_lost = sum(settled.mapped("qty_loss"))
            pending = line.quantity - line.qty_back - line.qty_lost
            line.qty_pending = uom_round(line.uom_id, pending) if line.uom_id else pending

    def _pending_at(self, worker):
        """Quantity of this line physically at ``worker`` now, following goods forwarded between job workers."""
        self.ensure_one()
        qty = self.quantity if self.job_worker_id == worker and self.state in ("issued", "done") else 0.0
        for r in self.receipt_line_ids.filtered(lambda r: r.state == "done"):
            if r.receipt_id.job_worker_id == worker:
                qty -= r.qty_used + r.qty_loss
            if r.operation == "forward" and r.receipt_id.to_worker_id == worker:
                qty += r.qty_used
        return uom_round(self.uom_id, qty)

    @api.constrains("extended_until", "goods_type", "date")
    def _check_extension(self):
        for line in self.filtered("extended_until"):
            base = line._base_limit()
            if not base:
                raise ValidationError(self.env._("Moulds, dies, jigs, fixtures and tools have no time limit to extend."))
            latest = base + relativedelta(years=EXTENSION_YEARS[line.goods_type])
            if not base < line.extended_until <= latest:
                raise ValidationError(self.env._(
                    "The extended date for %(product)s must be after %(base)s and not after %(latest)s.",
                    product=line.product_id.display_name, base=format_date(self.env, base), latest=format_date(self.env, latest)))

    @api.constrains("lot_id", "product_id")
    def _check_lot(self):
        for line in self:
            if line.lot_id and line.lot_id.product_id != line.product_id:
                raise ValidationError(self.env._("Lot %(lot)s does not belong to %(product)s.",
                                                 lot=line.lot_id.name, product=line.product_id.display_name))

    def _check_ready(self):
        for line in self:
            product = line.product_id
            if not is_storable(product):
                raise UserError(self.env._("Turn on Track Inventory for %s first. Its quantity at the job worker cannot be "
                                           "followed otherwise.", product.display_name))
            if product.tracking in ("lot", "serial") and not line.lot_id:
                raise UserError(self.env._("Choose the lot or serial number of %s. Use one line per lot.", product.display_name))
            if product.tracking == "serial" and line.quantity != 1:
                raise UserError(self.env._("%s is tracked by serial number: use one line of quantity 1 per serial number.",
                                           product.display_name))
            if uom_compare(line.uom_id, line.quantity, 0) <= 0 or abs(uom_round(line.uom_id, line.quantity) - line.quantity) > 1e-9:
                raise UserError(self.env._("The quantity of %(product)s does not fit the precision of its unit %(unit)s.",
                                           product=product.display_name, unit=line.uom_id.name))

    def _open_receipt(self, worker, operation="receive"):
        """Create a draft receipt for the pending quantity of these lines at ``worker`` and open it."""
        lines = self.filtered(lambda l: uom_compare(l.uom_id, l._pending_at(worker), 0) > 0)
        if not lines:
            raise UserError(self.env._("Nothing is pending at this job worker."))
        challan = lines[0].challan_id
        receipt = self.env["job.work.receipt"].create({
            "company_id": challan.company_id.id, "job_worker_id": worker.id, "operation": operation,
            "warehouse_id": challan.warehouse_id.id,
            "line_ids": [(0, 0, {"challan_line_id": l.id, "qty_done": l._pending_at(worker)}) for l in lines]})
        return {"type": "ir.actions.act_window", "res_model": "job.work.receipt", "view_mode": "form", "res_id": receipt.id}

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if any(l.challan_id.state != "draft" for l in lines):
            raise UserError(self.env._("An issued challan cannot be changed. Cancel it and issue a new one."))
        return lines

    def write(self, vals):
        if set(vals) - {"extended_until", "charge_rate", "sequence"} and any(l.challan_id.state != "draft" for l in self):
            raise UserError(self.env._("An issued challan cannot be changed. Cancel it and issue a new one."))
        res = super().write(vals)
        if "extended_until" in vals:
            self.challan_id._update_progress()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(l.challan_id.state != "draft" for l in self):
            raise UserError(self.env._("An issued challan cannot be changed. Cancel it and issue a new one."))
