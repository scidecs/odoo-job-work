# -*- coding: utf-8 -*-
from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.tests import TransactionCase

from ..models.compat import ODOO_MAJOR, STORABLE_VALS

UNTRACKED = {"type": "consu", "is_storable": False} if ODOO_MAJOR >= 18 else {"type": "consu"}


class JobWorkCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.india = env.ref("base.in")
        cls.ka = env.ref("base.state_in_ka")
        cls.tn = env.ref("base.state_in_tn")
        cls.company = env["res.company"].create({
            "name": "Job Work Test Co", "country_id": cls.india.id, "state_id": cls.ka.id, "vat": "29AAAAA0000A1ZY",
            "currency_id": env.ref("base.INR").id})
        cls.env.ref("base.INR").active = True
        cls.env.user.company_ids |= cls.company
        cls.env.user.company_id = cls.company
        cls.env = env = env(context=dict(env.context, allowed_company_ids=cls.company.ids, tz="Asia/Kolkata"))
        cls.company = cls.company.with_env(env)
        cls.warehouse = env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1)
        if not cls.warehouse:
            cls.warehouse = env["stock.warehouse"].create({"name": "Test WH", "code": "JWT", "company_id": cls.company.id})
        cls.stock = cls.warehouse.lot_stock_id
        cls.worker = env["res.partner"].create({
            "name": "Shree Dyeing Works", "country_id": cls.india.id, "state_id": cls.ka.id, "vat": "29AAAAA0000B1ZW"})
        cls.worker2 = env["res.partner"].create({
            "name": "Kovai Finishers", "country_id": cls.india.id, "state_id": cls.tn.id})
        cls.customer = env["res.partner"].create({"name": "Retail Buyer"})
        cls.kg = env.ref("uom.product_uom_kgm")
        cls.unit = env.ref("uom.product_uom_unit")
        cls.yarn = cls._product("Grey Yarn", cls.kg, 200)
        cls.buttons = cls._product("Buttons", cls.unit, 2)
        cls.shirt = cls._product("Shirt", cls.unit, 500)
        cls.mould = cls._product("Mould", cls.unit, 50000)
        cls._stock(cls.yarn, 1000)
        cls._stock(cls.buttons, 5000)
        cls._stock(cls.mould, 2)
        cls.today = fields.Date.context_today(cls.warehouse)

    @classmethod
    def _product(cls, name, uom, cost, **kw):
        return cls.env["product.product"].create(dict({
            "name": name, "uom_id": uom.id, "standard_price": cost}, **dict(STORABLE_VALS, **kw)))

    @classmethod
    def _stock(cls, product, qty, lot=None, location=None):
        cls.env["stock.quant"]._update_available_quantity(product, location or cls.stock, qty, lot_id=lot)

    def _challan(self, *lines, issue=True, **kw):
        """lines: (product, quantity) or (product, quantity, extra values)"""
        challan = self.env["job.work.challan"].create(dict({
            "job_worker_id": self.worker.id, "nature": "Dyeing", "company_id": self.company.id,
            "line_ids": [(0, 0, dict({"product_id": l[0].id, "quantity": l[1], "gst_rate": 5}, **(l[2] if len(l) > 2 else {})))
                         for l in lines]}, **kw))
        if issue:
            challan.action_issue()
        return challan

    def _receipt(self, *lines, done=True, **kw):
        """lines: dicts of line values; challan_line_id may be a record"""
        receipt = self.env["job.work.receipt"].create(dict({
            "job_worker_id": self.worker.id, "company_id": self.company.id,
            "line_ids": [(0, 0, {k: getattr(v, "id", v) for k, v in l.items()}) for l in lines]}, **kw))
        if done:
            receipt.action_done()
        return receipt

    def _worker_location(self, worker=None):
        return self.env["stock.location"].search([
            ("job_worker_id", "=", (worker or self.worker).id), ("company_id", "=", self.company.id)])

    def _qty(self, product, location=None, lot=None):
        location = location or self.stock
        if not location:
            return 0.0
        domain = [("product_id", "=", product.id), ("location_id", "child_of", location.ids)]
        return sum(self.env["stock.quant"].search(domain + ([("lot_id", "=", lot.id)] if lot else [])).mapped("quantity"))

    def assertConserved(self):
        """Documents, the pending screen and real stock agree for every product at every job worker."""
        self.env.flush_all()
        self.env["job.work.pending"].invalidate_model()  # a database view: re-read it, as each new request does
        pending = self.env["job.work.pending"].search([("company_id", "=", self.company.id)])
        self.assertTrue(all(p.quantity > 0 for p in pending))
        self.assertEqual(len(pending), len(set(pending.ids)))
        for location in self.env["stock.location"].search([
                ("job_worker_id", "!=", False), ("company_id", "=", self.company.id)]):
            for product in self.env["job.work.challan.line"].search([("company_id", "=", self.company.id)]).product_id:
                rows = pending.filtered(lambda p: p.job_worker_id == location.job_worker_id and p.product_id == product)
                self.assertAlmostEqual(sum(rows.mapped("quantity")), self._qty(product, location), 4,
                                       "%s at %s" % (product.name, location.name))
        for line in self.env["job.work.challan.line"].search([
                ("company_id", "=", self.company.id), ("state", "in", ("issued", "done"))]):
            self.assertAlmostEqual(line.quantity, line.qty_back + line.qty_lost + line.qty_pending, 4)
            rows = pending.filtered(lambda p: p.challan_line_id == line)
            self.assertAlmostEqual(line.qty_pending, sum(rows.mapped("quantity")), 4)
            for row in rows:
                self.assertAlmostEqual(row.quantity, line._pending_at(row.job_worker_id), 4)

    @classmethod
    def _ago(cls, **kw):
        return cls.today - relativedelta(**kw)
