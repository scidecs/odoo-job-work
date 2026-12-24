# -*- coding: utf-8 -*-
import io
from datetime import date

import xlsxwriter
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from . import gst
from .compat import sql_constraints

TABLES = [
    ("4", "Table 4: goods sent for job work"),
    ("5A", "Table 5A: received back from the same job worker"),
    ("5B", "Table 5B: received back from another job worker"),
    ("5C", "Table 5C: supplied from the job worker's premises"),
]
# Column headings as in GSTN's ITC-04 offline tool manual (v2.11); tax columns as in FORM GST ITC-04.
HEAD_4 = ["GSTIN of Job Worker (JW)", "State (in case of unregistered JW)", "Job Worker's Type", "Challan Number",
          "Challan Date (dd-mm-yyyy)", "Types of Goods", "Description of Goods", "Unique Quantity Code (UQC)", "Quantity",
          "Taxable Value", "Supplier's Type", "Central Tax Rate (%)", "State/UT Tax Rate (%)", "Integrated Tax Rate (%)", "Cess"]
HEAD_5 = ["GSTIN of Job Worker (JW)", "State (in case of unregistered JW)", "Original Challan Number issued by Principal",
          "Original Challan Date issued by Principal (dd-mm-yyyy)", "Nature of Job Work done",
          "Description of Goods", "Unique Quantity Code (UQC)", "Quantity", "Losses and wastes: UQC",
          "Losses and wastes: Quantity"]
DOC_HEADS = {
    "5A": ("Challan Number issued by Job worker", "Challan Date issued by Job worker (dd-mm-yyyy)"),
    "5B": ("Challan Number issued by Job worker", "Challan Date issued by Job worker (dd-mm-yyyy)"),
    "5C": ("Invoice Number issued by Principal", "Invoice Date issued by Principal (dd-mm-yyyy)"),
}
NUMERIC = {"Quantity", "Taxable Value", "Central Tax Rate (%)", "State/UT Tax Rate (%)", "Integrated Tax Rate (%)", "Cess",
           "Losses and wastes: Quantity"}


class JobWorkItc04(models.Model):
    _name = "job.work.itc04"
    _description = "ITC-04 Period"
    _inherit = ["mail.thread"]
    _order = "date_from desc, id desc"

    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    year = fields.Integer(string="Financial Year Starting", required=True, default=lambda self: self._default_period()[0],
                          help="2026 means the financial year April 2026 to March 2027.")
    period = fields.Selection([("h1", "April to September"), ("h2", "October to March"), ("fy", "Full year")],
                              required=True, default=lambda self: self._default_period()[1])
    date_from = fields.Date(compute="_compute_dates", store=True)
    date_to = fields.Date(compute="_compute_dates", store=True)
    due_date = fields.Date(compute="_compute_dates", store=True,
                           help="25th of the month after the period, rule 45(3). Check gst.gov.in for any extension.")
    state = fields.Selection([("draft", "To file"), ("filed", "Filed")], default="draft", required=True, readonly=True,
                             copy=False, tracking=True)
    arn = fields.Char(string="ARN", copy=False, tracking=True, help="Acknowledgement number from the GST portal.")
    prepared_on = fields.Datetime(readonly=True, copy=False)
    line_ids = fields.One2many("job.work.itc04.line", "itc04_id", string="Rows", readonly=True)
    row_count = fields.Integer(compute="_compute_counts")
    issue_count = fields.Integer(compute="_compute_counts")
    draft_count = fields.Integer(compute="_compute_counts", help="Draft documents dated in this period; they are not included.")

    sql_constraints(locals(), ("period_uniq", "unique(company_id, year, period)", "This period already exists."))

    @api.model
    def _default_period(self):
        """The last completed period, because that is the one to file next."""
        start = gst.fy_start(fields.Date.context_today(self))
        if self.env.company.job_work_frequency == "year":
            return start.year - 1, "fy"
        return (start.year, "h1") if fields.Date.context_today(self) >= date(start.year, 10, 1) else (start.year - 1, "h2")

    @api.depends("year", "period")
    def _compute_dates(self):
        for rec in self:
            if not rec.period or not 2017 <= rec.year <= 2100:
                rec.date_from = rec.date_to = rec.due_date = False
                continue
            rec.date_from = date(rec.year, 10 if rec.period == "h2" else 4, 1)
            rec.date_to = date(rec.year, 9, 30) if rec.period == "h1" else date(rec.year + 1, 3, 31)
            rec.due_date = rec.date_to + relativedelta(months=1, day=25)

    @api.depends("year", "period")
    def _compute_display_name(self):
        labels = dict(self._fields["period"]._description_selection(self.env))
        for rec in self:
            rec.display_name = "ITC-04 %s %s" % (gst.fy_label(date(min(max(rec.year, 2017), 2100), 4, 1), long=True), labels.get(rec.period, ""))

    @api.depends("line_ids.issue", "date_from", "date_to", "company_id")
    def _compute_counts(self):
        for rec in self:
            rec.row_count = len(rec.line_ids)
            rec.issue_count = len(rec.line_ids.filtered("issue"))
            domain = [("company_id", "=", rec.company_id.id), ("state", "=", "draft"),
                      ("date", ">=", rec.date_from), ("date", "<=", rec.date_to)]
            rec.draft_count = (self.env["job.work.challan"].search_count(domain)
                               + self.env["job.work.receipt"].search_count(domain)) if rec.date_from else 0

    @api.constrains("year", "period", "company_id")
    def _check_overlap(self):
        for rec in self:
            if not rec.date_from:
                raise UserError(self.env._("Enter the year in which the financial year starts, 2017 or later."))
            other = self.search([("id", "!=", rec.id), ("company_id", "=", rec.company_id.id),
                                 ("date_from", "<=", rec.date_to), ("date_to", ">=", rec.date_from)], limit=1)
            if other:
                raise UserError(self.env._("This period overlaps %s. Use half-years or the full year, not both.", other.display_name))

    def write(self, vals):
        if {"year", "period", "company_id"} & set(vals):
            if any(r.state == "filed" for r in self):
                raise UserError(self.env._("Reopen the period before changing it."))
            res = super().write(vals)
            self.line_ids.unlink()
            super().write({"prepared_on": False})
            return res
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_not_filed(self):
        if any(r.state == "filed" for r in self):
            raise UserError(self.env._("Reopen the period before deleting it."))

    # ----------------------------------------------------------------- actions
    def action_prepare(self):
        for rec in self:
            if rec.state == "filed":
                raise UserError(self.env._("This period is marked as filed. Reopen it to prepare it again."))
            domain = [("company_id", "=", rec.company_id.id), ("date", ">=", rec.date_from), ("date", "<=", rec.date_to)]
            sent = self.env["job.work.challan.line"].search(domain + [("state", "in", ("issued", "done"))], order="date, id")
            back = self.env["job.work.receipt.line"].search(
                domain + [("state", "=", "done"), ("operation", "!=", "forward")], order="date, id")
            rec.line_ids.unlink()
            self.env["job.work.itc04.line"].create([rec._sent_row(l) for l in sent] + [rec._back_row(l) for l in back])
            rec.prepared_on = fields.Datetime.now()
        return True

    def action_mark_filed(self):
        for rec in self:
            if not rec.prepared_on:
                raise UserError(self.env._("Prepare the data first."))
            if rec.date_to >= fields.Date.context_today(rec):
                raise UserError(self.env._("This period has not ended yet."))
            before = rec._snapshot()
            rec.action_prepare()
            if rec._snapshot() != before:
                # Raising here would undo the refresh, so show it instead.
                return {"type": "ir.actions.client", "tag": "display_notification", "params": {
                    "type": "warning", "sticky": True, "title": self.env._("Documents changed since you prepared this period"),
                    "message": self.env._("The rows were prepared again. Compare them with what you filed, then mark as filed."),
                    "next": {"type": "ir.actions.client", "tag": "soft_reload"}}}
            rec.state = "filed"
        return True

    def action_reopen(self):
        self.write({"state": "draft"})
        return True

    def _snapshot(self):
        return sorted(repr([line.table_code] + line._cells()) for line in self.line_ids)

    # -------------------------------------------------------------------- rows
    def _uqc(self, uom):
        full = uom._job_work_uqc() if uom else ""
        code, _sep, name = full.partition("-")
        return {"code": code, "full": full}.get(self.company_id.job_work_uqc_style, name or code)

    def _worker_values(self, doc):
        gstin, issues = doc.worker_gstin or "", []
        state = "" if gstin else gst.state_label(doc.worker_state_id)
        if gstin and not gst.valid_gstin(gstin):
            issues.append(self.env._("GSTIN of the job worker looks wrong"))
        elif not gstin and not state:
            issues.append(self.env._("Job worker has neither a GSTIN nor an Indian state"))
        return {"worker_gstin": gstin, "worker_state": state}, issues

    def _check_quantity(self, qty, issues):
        if abs(round(qty, 2) - qty) > 1e-6:
            issues.append(self.env._("Quantity is rounded to 2 decimals"))
        return round(qty, 2)

    def _sent_row(self, line):
        challan = line.challan_id
        vals, issues = self._worker_values(challan)
        description, uqc = gst.tool_text(line.description or line.product_id.name, 50), self._uqc(line.uom_id)
        if not description:
            issues.append(self.env._("Description has no letters or digits the tool accepts"))
        if not uqc:
            issues.append(self.env._("Unit %s has no GST quantity code", line.uom_id.name))
        if not line.taxable_value:
            issues.append(self.env._("Taxable value is zero"))
        if not line.gst_rate:
            issues.append(self.env._("GST rate is zero"))
        own = self.company_id.partner_id.state_id
        if not own or not challan.worker_state_id:
            issues.append(self.env._("Company or job worker state is missing, so the tax type may be wrong"))
        inter = challan.is_interstate
        vals.update({
            "itc04_id": self.id, "table_code": "4", "partner_id": challan.job_worker_id.id, "challan_id": challan.id,
            "worker_type": "SEZ" if challan.worker_sez else "Non SEZ",
            "challan_no": challan.name, "challan_date": challan.date,
            "goods_type": "Inputs" if line.goods_type == "input" else "Capital Goods",
            "description": description, "uqc": uqc, "quantity": self._check_quantity(line.quantity, issues),
            "taxable_value": line.taxable_value, "supplier_type": "SEZ" if self.company_id.job_work_sez else "Non SEZ",
            "rate_central": 0 if inter else line.gst_rate / 2, "rate_state": 0 if inter else line.gst_rate / 2,
            "rate_integrated": line.gst_rate if inter else 0, "cess": line.cess, "issue": "; ".join(issues)})
        return vals

    def _back_row(self, line):
        receipt, sent = line.receipt_id, line.challan_line_id
        vals, issues = self._worker_values(receipt)
        table = line._itc_table()
        component = line.kind == "component"
        product = sent.product_id if component else line.product_id
        qty = line.qty_used if component else line.qty_done
        description = gst.tool_text(product.name if line.kind == "finished" else (sent.description or product.name), 70)
        uqc, nature = self._uqc(product.uom_id), gst.tool_text(line.nature, 70)
        if component:
            issues.append(self.env._("Material used in another row's product: ask your tax adviser how to report it"))
        if not qty:
            issues.append(self.env._("Only a loss: the tool also asks for a quantity received"))
        if not description:
            issues.append(self.env._("Description has no letters or digits the tool accepts"))
        if not uqc:
            issues.append(self.env._("Unit %s has no GST quantity code", product.uom_id.name))
        if not nature:
            issues.append(self.env._("Nature of job work is missing"))
        if table == "5C":
            number, day = receipt.invoice_number, receipt.invoice_date
            if not receipt.worker_gstin:
                issues.append(self.env._("Supply from an unregistered job worker: the premises must be declared as your additional place of business"))
        else:
            number, day = receipt.worker_challan_no, receipt.worker_challan_date
            if bool(number) != bool(day):
                issues.append(self.env._("Job worker's challan needs both a number and a date"))
        vals.update({
            "itc04_id": self.id, "table_code": table, "partner_id": receipt.job_worker_id.id, "challan_id": sent.challan_id.id,
            "receipt_id": receipt.id, "challan_no": sent.challan_id.name, "challan_date": sent.challan_id.date,
            "document_no": number or "", "document_date": day, "nature": nature, "description": description, "uqc": uqc,
            "quantity": self._check_quantity(qty, issues), "loss_uqc": self._uqc(sent.uom_id) if line.qty_loss else "",
            "loss_quantity": self._check_quantity(line.qty_loss, issues), "issue": "; ".join(issues)})
        return vals

    # ------------------------------------------------------------------- excel
    def action_export(self):
        self.ensure_one()
        if self.state != "filed" and not self.prepared_on:
            self.action_prepare()
        name = "ITC-04_%s_%s.xlsx" % (gst.fy_label(self.date_from, long=True), self.period.upper())
        old = self.env["ir.attachment"].search([("res_model", "=", self._name), ("res_id", "=", self.id), ("name", "=", name)])
        old.unlink()
        attachment = self.env["ir.attachment"].create({
            "name": name, "raw": self._xlsx(), "res_model": self._name, "res_id": self.id,
            "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"})
        return {"type": "ir.actions.act_url", "url": "/web/content/%d?download=true" % attachment.id, "target": "self"}

    def _xlsx(self):
        self.ensure_one()
        env, buffer = self.env, io.BytesIO()
        book = xlsxwriter.Workbook(buffer, {"in_memory": True})
        bold = book.add_format({"bold": True})
        head = book.add_format({"bold": True, "text_wrap": True, "valign": "vcenter", "border": 1, "bg_color": "#E7E4FF"})
        number = book.add_format({"num_format": "0.00"})
        wrap = book.add_format({"text_wrap": True, "valign": "top"})
        sheet = book.add_worksheet("Read me")
        sheet.set_column(0, 0, 32)
        sheet.set_column(1, 1, 80)
        labels = dict(self._fields["period"]._description_selection(env))
        for row, (key, value) in enumerate([
                (env._("Company"), self.company_id.name),
                (env._("GSTIN of Manufacturer"), gst.clean_gstin(self.company_id.vat) or env._("Missing: add it on the company")),
                (env._("SEZ Unit/Developer"), "Yes" if self.company_id.job_work_sez else "No"),
                (env._("Financial Year"), gst.fy_label(self.date_from, long=True)),
                (env._("Tax Period"), labels[self.period]),
                (env._("Due date"), format_date(env, self.due_date)),
                (env._("Rows / rows to check"), "%d / %d" % (self.row_count, self.issue_count)),
                (env._("Draft documents not included"), str(self.draft_count)),
        ]):
            sheet.write_string(row, 0, key, bold)
            sheet.write_string(row, 1, value or "")
        for offset, text in enumerate([
                env._("This file prepares data. It does not file ITC-04 and it is not tax advice. Have it checked by your tax adviser."),
                env._("Copy the rows into GSTN's ITC-04 offline tool (gst.gov.in, Downloads, Offline Tools) as values, compare the "
                      "column headings first, then use Validate Sheet and Generate JSON in the tool."),
                env._("Pick the quantity code from the tool's own list if its wording differs. Goods sent from one job worker to "
                      "another are not in the form (Notification 74/2018-Central Tax)."),
        ]):
            sheet.merge_range(9 + offset, 0, 9 + offset, 1, text, wrap)
            sheet.set_row(9 + offset, 32)
        for table, _label in TABLES:
            sheet = book.add_worksheet("Table %s" % table)
            heads = self._heads(table)
            sheet.freeze_panes(1, 0)
            sheet.set_row(0, 48)
            sheet.set_column(0, len(heads) - 1, 18)
            for col, text in enumerate(heads):
                sheet.write_string(0, col, text, head)
            for row, line in enumerate(self.line_ids.filtered(lambda l: l.table_code == table), 1):
                for col, value in enumerate(line._cells()):
                    if heads[col] in NUMERIC:
                        if value is not None:
                            sheet.write_number(row, col, value, number)
                    else:  # always text, so nothing typed in Odoo can run as a formula
                        sheet.write_string(row, col, value or "")
        sheet = book.add_worksheet("To check")
        sheet.set_column(0, 3, 20)
        sheet.set_column(4, 4, 90)
        for col, text in enumerate([env._("Table"), env._("Job worker"), env._("Challan"), env._("Receipt"), env._("Check")]):
            sheet.write_string(0, col, text, head)
        for row, line in enumerate(self.line_ids.filtered("issue"), 1):
            for col, text in enumerate([line.table_code, line.partner_id.display_name, line.challan_no, line.receipt_id.name, line.issue]):
                sheet.write_string(row, col, text or "")
        book.close()
        return buffer.getvalue()

    @api.model
    def _heads(self, table):
        if table == "4":
            return HEAD_4
        docs = DOC_HEADS[table]
        return HEAD_5[:4] + list(docs) + HEAD_5[4:]


class JobWorkItc04Line(models.Model):
    _name = "job.work.itc04.line"
    _description = "ITC-04 Row"
    _order = "table_code, id"
    _rec_name = "challan_no"

    itc04_id = fields.Many2one("job.work.itc04", string="Period", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="itc04_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    table_code = fields.Selection(TABLES, string="Table", required=True)
    partner_id = fields.Many2one("res.partner", string="Job Worker")
    challan_id = fields.Many2one("job.work.challan", ondelete="set null")
    receipt_id = fields.Many2one("job.work.receipt", ondelete="set null")
    worker_gstin = fields.Char(string="GSTIN")
    worker_state = fields.Char(string="State")
    worker_type = fields.Char()
    challan_no = fields.Char(string="Challan No.")
    challan_date = fields.Date()
    document_no = fields.Char(string="Their Challan / Your Invoice")
    document_date = fields.Date()
    nature = fields.Char()
    goods_type = fields.Char()
    description = fields.Char()
    uqc = fields.Char(string="UQC")
    quantity = fields.Float(digits=(16, 2))
    taxable_value = fields.Monetary()
    supplier_type = fields.Char()
    rate_central = fields.Float(string="Central Tax %", digits=(6, 3))
    rate_state = fields.Float(string="State Tax %", digits=(6, 3))
    rate_integrated = fields.Float(string="Integrated Tax %", digits=(6, 3))
    cess = fields.Float(digits=(12, 2))
    loss_uqc = fields.Char(string="Loss UQC")
    loss_quantity = fields.Float(string="Loss / Waste", digits=(16, 2))
    issue = fields.Char(string="Check")

    def _cells(self):
        """Values in the order of the headings; dates as dd-mm-yyyy text."""
        self.ensure_one()

        def day(value):
            return value.strftime("%d-%m-%Y") if value else ""
        if self.table_code == "4":
            return [self.worker_gstin, self.worker_state, self.worker_type, self.challan_no, day(self.challan_date),
                    self.goods_type, self.description, self.uqc, self.quantity, self.taxable_value, self.supplier_type,
                    self.rate_central, self.rate_state, self.rate_integrated, self.cess]
        return [self.worker_gstin, self.worker_state, self.challan_no, day(self.challan_date), self.document_no,
                day(self.document_date), self.nature, self.description, self.uqc, self.quantity, self.loss_uqc,
                self.loss_quantity or None]
