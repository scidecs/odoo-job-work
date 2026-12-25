# -*- coding: utf-8 -*-
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from ..models import gst
from .common import UNTRACKED, JobWorkCommon


@tagged("post_install", "-at_install")
class TestChallan(JobWorkCommon):

    def test_issue_moves_stock_and_numbers(self):
        challan = self._challan((self.yarn, 100), (self.mould, 1, {"goods_type": "tool"}))
        self.assertEqual(challan.state, "issued")
        self.assertEqual(challan.name, "JW/%s/00001" % gst.fy_label(self.today))
        self.assertLessEqual(len(challan.name), 16)
        self.assertEqual(self._qty(self.yarn), 900)
        self.assertEqual(self._qty(self.yarn, self._worker_location()), 100)
        self.assertEqual(challan.line_ids[0].taxable_value, 20000)
        self.assertEqual(challan.picking_count, 1)
        self.assertEqual(challan._pickings().state, "done")
        self.assertConserved()
        self.assertEqual(self._challan((self.yarn, 1)).name[-5:], "00002")

    def test_goods_at_worker_are_not_for_sale(self):
        self._challan((self.yarn, 100))
        self.yarn.invalidate_recordset()
        self.assertEqual(self.yarn.with_context(warehouse_id=self.warehouse.id).qty_available, 900)

    def test_numbering_restarts_in_april_and_skips_used(self):
        last_year = gst.fy_start(self.today) - relativedelta(days=10)
        old = self._challan((self.yarn, 1), date=last_year)
        self.assertEqual(old.name, "JW/%s/00001" % gst.fy_label(last_year))
        manual = "JW/%s/00001" % gst.fy_label(self.today)
        self._challan((self.yarn, 1), name=manual)
        self.assertEqual(self._challan((self.yarn, 1)).name, "JW/%s/00002" % gst.fy_label(self.today))

    def test_bad_input(self):
        with self.assertRaises(UserError):
            self._challan()
        for name in ("X" * 17, "JW 1", "JW#1"):
            with self.assertRaises(ValidationError):
                self._challan((self.yarn, 1), issue=False, name=name)
        with self.assertRaises(ValidationError):
            self._challan((self.yarn, 1), issue=False, date=self.today + relativedelta(days=1))
        with self.assertRaises(ValidationError):
            self._challan((self.yarn, 1), issue=False, date=date(2017, 6, 30))
        self.assertEqual(self._challan((self.yarn, 1.0001), issue=False).line_ids.quantity, 1, "Stored as Odoo rounds it")
        service = self._product("Consumable", self.unit, 1, **UNTRACKED)
        with self.assertRaises(UserError):
            self._challan((service, 1))
        with mute_logger("odoo.sql_db"), self.assertRaises(Exception), self.env.cr.savepoint():
            self._challan((self.yarn, -5), issue=False)

    def test_not_enough_stock(self):
        challan = self._challan((self.yarn, 600), (self.yarn, 600), issue=False)
        with self.assertRaisesRegex(UserError, "Only 400"), self.env.cr.savepoint():
            challan.action_issue()
        self.assertEqual(challan.state, "draft")
        self.assertFalse(challan.name, "No number is used up by a failed issue")
        self.assertEqual(self._qty(self.yarn), 1000)

    def test_reserved_stock_is_not_taken(self):
        self.env["stock.quant"]._update_reserved_quantity(self.yarn, self.stock, 950)
        with self.assertRaisesRegex(UserError, "Only 50"):
            self._challan((self.yarn, 51))

    def test_issue_twice(self):
        challan = self._challan((self.yarn, 10))
        with self.assertRaises(UserError):
            challan.action_issue()
        self.assertEqual(self._qty(self.yarn), 990)

    def test_issued_is_locked(self):
        challan = self._challan((self.yarn, 10))
        with self.assertRaises(UserError):
            challan.date = self._ago(days=1)
        with self.assertRaises(UserError):
            challan.line_ids.quantity = 5
        with self.assertRaises(UserError):
            challan.line_ids = [(0, 0, {"product_id": self.yarn.id, "quantity": 1})]
        with self.assertRaises(UserError):
            challan.line_ids.unlink()
        with self.assertRaises(UserError):
            challan.unlink()
        challan.vehicle_no = "KA01AB1234"

    def test_cancel_puts_goods_back(self):
        challan = self._challan((self.yarn, 100), (self.buttons, 50))
        name = challan.name
        challan.action_cancel()
        self.assertEqual(challan.state, "cancel")
        self.assertEqual(challan.name, name)
        self.assertEqual((self._qty(self.yarn), self._qty(self.buttons)), (1000, 5000))
        self.assertEqual(self._qty(self.yarn, self._worker_location()), 0)
        self.assertFalse(self.env["job.work.pending"].search([("challan_id", "=", challan.id)]))
        self.assertConserved()

    def test_cancel_goes_back_to_the_shelf_it_came_from(self):
        shelf = self.env["stock.location"].create({"name": "Shelf", "location_id": self.stock.id, "company_id": self.company.id})
        silk = self._product("Silk", self.kg, 900)
        self._stock(silk, 10, location=shelf)
        challan = self._challan((silk, 10))
        self.assertEqual(self._qty(silk, shelf), 0)
        challan.action_cancel()
        self.assertEqual(self._qty(silk, shelf), 10)

    def test_time_limits(self):
        day = self._ago(months=2)
        challan = self._challan((self.yarn, 1), (self.buttons, 1, {"goods_type": "capital"}),
                                (self.mould, 1, {"goods_type": "tool"}), date=day)
        inputs, capital, tool = challan.line_ids
        self.assertEqual(inputs.limit_date, day + relativedelta(years=1, days=-1))
        self.assertEqual(capital.limit_date, day + relativedelta(years=3, days=-1))
        self.assertFalse(tool.limit_date)
        self.assertEqual(challan.limit_date, inputs.limit_date)
        inputs.extended_until = inputs.limit_date + relativedelta(years=1)
        self.assertEqual(challan.limit_date, day + relativedelta(years=1, days=-1) + relativedelta(years=1))
        with self.assertRaises(ValidationError):
            inputs.extended_until = day + relativedelta(years=2, days=5)
        with self.assertRaises(ValidationError):
            tool.extended_until = self.today

    def test_direct_dispatch_counts_from_receipt(self):
        with self.assertRaises(UserError):
            self._challan((self.yarn, 1), date=self._ago(days=20), direct_dispatch=True)
        challan = self._challan((self.yarn, 1), date=self._ago(days=20), direct_dispatch=True,
                                worker_received_date=self._ago(days=15))
        self.assertEqual(challan.limit_date, self._ago(days=15) + relativedelta(years=1, days=-1))

    def test_alerts_once_per_stage(self):
        Challan = self.env["job.work.challan"]
        keeper = new_test_user(self.env, "jw_alert", groups="stock.group_stock_user", company_id=self.company.id,
                               company_ids=[(6, 0, self.company.ids)])
        soon = self._challan((self.yarn, 10), date=self._ago(years=1) + relativedelta(days=30), user_id=keeper.id)
        over = self._challan((self.yarn, 10), date=self._ago(years=1, days=5))
        fine = self._challan((self.yarn, 10))
        tool = self._challan((self.mould, 1, {"goods_type": "tool"}), date=self._ago(years=2))
        self.assertEqual((soon.limit_state, over.limit_state, fine.limit_state, tool.limit_state), ("soon", "over", "ok", "none"))
        Challan._cron_limit_alerts()
        Challan._cron_limit_alerts()
        self.assertEqual([len(c.activity_ids) for c in (soon, over, fine, tool)], [1, 1, 0, 0])
        self.assertEqual(soon.activity_ids.user_id, keeper)
        self.assertEqual(over.activity_ids.user_id, self.env.ref("base.user_admin"), "The responsible user is inactive")
        self._receipt({"challan_line_id": over.line_ids, "qty_done": 10})
        self.assertFalse(over.activity_ids, "Settled: the to-do is removed")
        rows = self.env["job.work.pending"].search([("challan_id", "in", (soon + fine + tool).ids)])
        self.assertEqual({r.challan_id: r.limit_state for r in rows}, {soon: "soon", fine: "ok", tool: "none"})
        fine_row = rows.filtered(lambda r: r.challan_id == fine)
        self.assertEqual((fine_row.days_out, fine_row.bucket), (0, "1"))

    def test_stock_at_worker_only_moves_through_documents(self):
        self._challan((self.yarn, 100))
        location = self._worker_location()
        quant = self.env["stock.quant"].search([("product_id", "=", self.yarn.id), ("location_id", "=", location.id)])
        with self.assertRaises(UserError), self.env.cr.savepoint():
            quant.with_context(inventory_mode=True).write({"inventory_quantity": 50})
            quant.action_apply_inventory()
        line = self.env["job.work.challan"].search([("company_id", "=", self.company.id)])._pickings().move_line_ids
        with self.assertRaises(UserError), self.env.cr.savepoint():
            line.quantity = 60
        self.assertConserved()

    def test_lots(self):
        product = self._product("Dye", self.kg, 10, tracking="lot")
        lots = self.env["stock.lot"].create([
            {"name": n, "product_id": product.id, "company_id": self.company.id} for n in ("A", "B")])
        for lot in lots:
            self._stock(product, 50, lot=lot)
        with self.assertRaisesRegex(UserError, "lot or serial"):
            self._challan((product, 10))
        challan = self._challan((product, 40, {"lot_id": lots[1].id}))
        self.assertEqual((self._qty(product, lot=lots[0]), self._qty(product, lot=lots[1])), (50, 10))
        with self.assertRaises(UserError):
            self._challan((product, 11, {"lot_id": lots[1].id}))
        receipt = self._receipt({"challan_line_id": challan.line_ids, "qty_done": 35, "qty_loss": 5})
        self.assertEqual(self._qty(product, lot=lots[1]), 45)
        self.assertEqual(self._qty(product, self.company.job_work_loss_location_id, lots[1]), 5)
        self.assertEqual(challan.state, "done")
        receipt.action_cancel()
        self.assertEqual(self._qty(product, self._worker_location(), lots[1]), 40)
        self.assertConserved()

    def test_serials(self):
        product = self._product("Machine", self.unit, 1000, tracking="serial")
        serial = self.env["stock.lot"].create({"name": "S1", "product_id": product.id, "company_id": self.company.id})
        self._stock(product, 1, lot=serial)
        with self.assertRaises(UserError):
            self._challan((product, 2, {"lot_id": serial.id}))
        challan = self._challan((product, 1, {"lot_id": serial.id, "goods_type": "capital"}))
        self._receipt({"challan_line_id": challan.line_ids, "qty_done": 1})
        self.assertEqual(self._qty(product, lot=serial), 1)
        self.assertConserved()

    def test_report(self):
        challan = self._challan((self.yarn, 100, {"hsn_code": "5205"}), job_worker_id=self.worker2.id, note="<b>Handle</b>")
        html = self.env["ir.actions.report"]._render_qweb_html("scidecs_job_work.report_challan", challan.ids)[0].decode()
        for text in ("ORIGINAL FOR CONSIGNEE", "DUPLICATE FOR TRANSPORTER", "TRIPLICATE FOR CONSIGNER", challan.name, "5205",
                     "29AAAAA0000A1ZY", "Kovai Finishers", "Place of supply", "Tamil Nadu", "Grey Yarn", "Authorised signatory",
                     "20,000.00", "Not registered"):
            self.assertIn(text, html)
        self.assertNotIn("<b>Handle</b>", html)

    def test_gst_helpers(self):
        self.assertEqual(gst.fy_start(date(2027, 3, 31)), date(2026, 4, 1))
        self.assertEqual(gst.fy_label(date(2099, 5, 1)), "99-00")
        self.assertTrue(gst.valid_gstin("29AAAAA0000A1ZY"))
        self.assertFalse(gst.valid_gstin("29AAAAA0000A1Z"))
        self.assertEqual(gst.tool_text("Yarn 40's, 2/40 (Grey) & Co", 50), "Yarn 40 s 2/40 Grey Co")
        self.assertEqual(gst.state_label(self.ka), "29-Karnataka")
        self.assertEqual(self.kg._job_work_uqc(), "KGS-KILOGRAMS")
        missing = [s.code for s in self.india.state_ids if s.code not in gst.STATES and s.code not in ("OT", "OC")]
        self.assertFalse(missing)

    def test_dates_default(self):
        self.assertEqual(self.env["job.work.challan"].new({}).date, fields.Date.context_today(self.yarn))
