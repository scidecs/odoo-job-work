# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from ..models.compat import ensure_access
from .common import JobWorkCommon


@tagged("post_install", "-at_install")
class TestAccess(JobWorkCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        kw = {"company_id": cls.company.id, "company_ids": [(6, 0, cls.company.ids)]}
        cls.storekeeper = new_test_user(cls.env, "jw_store", "stock.group_stock_user", **kw)
        cls.biller = new_test_user(cls.env, "jw_bill", "account.group_account_invoice", **kw)
        cls.employee = new_test_user(cls.env, "jw_emp", "base.group_user", **kw)

    def _as(self, user):
        return self.env(user=user, context={"allowed_company_ids": user.company_ids.ids})

    def test_storekeeper_does_the_whole_flow(self):
        env = self._as(self.storekeeper)
        challan = env["job.work.challan"].create({
            "job_worker_id": self.worker.id, "nature": "Dyeing", "line_ids": [(0, 0, {"product_id": self.yarn.id, "quantity": 10})]})
        challan.action_issue()
        self.assertEqual(challan.user_id, self.storekeeper)
        self.assertEqual(env["job.work.pending"].search([]).challan_id, challan)
        receipt = env["job.work.receipt"].browse(challan.action_receive()["res_id"])
        receipt.line_ids.write({"qty_done": 9, "qty_loss": 1, "charge_rate": 10})
        receipt.action_done()
        self.assertEqual(challan.state, "done")
        with self.assertRaises(AccessError):
            receipt.action_create_bill()
        with self.assertRaises(AccessError):
            env["job.work.itc04"].create({"year": 2025, "period": "h1"})
        receipt.action_cancel()
        challan.action_cancel()

    def test_other_users(self):
        challan = self._challan((self.yarn, 10))
        employee = self._as(self.employee)
        for model in ("job.work.challan", "job.work.receipt", "job.work.pending", "job.work.itc04"):
            with self.assertRaises(AccessError):
                employee[model].search([]).mapped("display_name") or ensure_access(employee[model], "read")
        biller = challan.with_env(self._as(self.biller))
        self.assertEqual(biller.name, challan.name)
        self.assertEqual(biller.receipt_count, 0)
        with self.assertRaises(AccessError):
            biller.write({"note": "x"})

    def test_vendor_bill(self):
        service = self.env["product.product"].create({"name": "Job Work Charges", "type": "service", "standard_price": 1})
        self.company.job_work_product_id = service
        self.env["account.journal"].search([("company_id", "=", self.company.id), ("type", "=", "purchase")]) or \
            self._purchase_journal()
        line = self._challan((self.yarn, 100, {"charge_rate": 12.5})).line_ids
        receipts = self._receipt({"challan_line_id": line, "qty_done": 60}) + self._receipt({"challan_line_id": line, "qty_done": 38, "qty_loss": 2})
        mine = receipts.with_env(self._as(self.biller))
        action = mine.action_create_bill()
        bill = self.env["account.move"].browse(action["res_id"])
        self.assertEqual((bill.move_type, bill.state, bill.partner_id), ("in_invoice", "draft", self.worker))
        self.assertEqual(bill.invoice_line_ids.mapped("quantity"), [60, 38])
        self.assertEqual(bill.invoice_line_ids.mapped("price_unit"), [12.5, 12.5], "Agreed charge, not the product cost")
        self.assertEqual(bill.amount_untaxed, 1225)
        self.assertEqual(bill.invoice_line_ids.product_id, service)
        with self.assertRaises(UserError):
            mine.action_create_bill()
        with self.assertRaisesRegex(UserError, "vendor bill"), self.env.cr.savepoint():
            receipts[0].action_cancel()
        with self.assertRaises(UserError):
            receipts[0].line_ids.charge_rate = 1
        bill.unlink()
        self.assertFalse(receipts.bill_id)
        receipts[0].action_cancel()
        self.assertConserved()

    def _purchase_journal(self):
        Account = self.env["account.account"]
        expense = Account.create({"name": "Job Work Expense", "code": "JW5000", "account_type": "expense"})
        payable = Account.create({"name": "Payable", "code": "JW2000", "account_type": "liability_payable", "reconcile": True})
        self.worker.property_account_payable_id = payable
        return self.env["account.journal"].create({
            "name": "Purchases", "code": "JWP", "type": "purchase", "company_id": self.company.id, "default_account_id": expense.id})

    def test_multi_company(self):
        other = self.env["res.company"].create({"name": "Second Co", "country_id": self.india.id, "state_id": self.tn.id})
        self.env.user.company_ids |= other
        both = self.env(context=dict(self.env.context, allowed_company_ids=(self.company + other).ids))
        warehouse = both["stock.warehouse"].search([("company_id", "=", other.id)], limit=1) or both["stock.warehouse"].create({
            "name": "Second", "code": "SEC", "company_id": other.id})
        self._stock(self.yarn, 100, location=warehouse.lot_stock_id)
        second = both["job.work.challan"].create({
            "company_id": other.id, "job_worker_id": self.worker.id, "nature": "Dyeing",
            "line_ids": [(0, 0, {"product_id": self.yarn.id, "quantity": 30})]})
        self.assertEqual(second.warehouse_id, warehouse)
        second.action_issue()
        first = self._challan((self.yarn, 10))
        self.assertEqual(first.name, second.name, "Each company has its own series")
        mine = self._as(self.storekeeper)
        self.assertEqual(mine["job.work.challan"].search([]), first)
        self.assertEqual(mine["job.work.pending"].search([]).challan_id, first)
        with self.assertRaises(AccessError):
            second.with_env(mine).read(["name"])
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._receipt({"challan_line_id": second.line_ids, "qty_done": 1})
        self.assertEqual(self._qty(self.yarn, self._worker_location()), 10)
        self.assertConserved()

    def test_company_settings(self):
        with self.assertRaises(UserError):
            self.company.job_work_prefix = "J/W"
        with self.assertRaises(UserError):
            self.company.job_work_alert_days = -1
        self.company.job_work_prefix = "ABCD"
        self.assertLessEqual(len(self._challan((self.yarn, 1)).name), 16)
