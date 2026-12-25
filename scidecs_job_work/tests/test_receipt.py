# -*- coding: utf-8 -*-
import random

from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import JobWorkCommon


@tagged("post_install", "-at_install")
class TestReceipt(JobWorkCommon):

    def test_partial_returns_and_loss(self):
        challan = self._challan((self.yarn, 100))
        line = challan.line_ids
        first = self._receipt({"challan_line_id": line, "qty_done": 60})
        self.assertEqual((line.qty_back, line.qty_lost, line.qty_pending, challan.state), (60, 0, 40, "issued"))
        self.assertConserved()
        self._receipt({"challan_line_id": line, "qty_done": 37.5, "qty_loss": 2.5})
        self.assertEqual((line.qty_back, line.qty_lost, line.qty_pending, challan.state), (97.5, 2.5, 0, "done"))
        self.assertEqual(self._qty(self.yarn), 997.5)
        self.assertEqual(self._qty(self.yarn, self.company.job_work_loss_location_id), 2.5)
        self.assertConserved()
        first.action_cancel()
        self.assertEqual((line.qty_pending, challan.state), (60, "issued"))
        self.assertEqual(self._qty(self.yarn), 937.5)
        self.assertConserved()
        with self.assertRaises(UserError):
            challan.action_cancel()

    def test_never_more_than_pending(self):
        line = self._challan((self.yarn, 100)).line_ids
        for vals in ({"qty_done": 100.01}, {"qty_done": 99, "qty_loss": 1.01}):
            with self.assertRaisesRegex(UserError, "only 100"), self.env.cr.savepoint():
                self._receipt(dict(vals, challan_line_id=line))
        with self.assertRaisesRegex(UserError, "only 100"), self.env.cr.savepoint():
            self._receipt({"challan_line_id": line, "qty_done": 60}, {"challan_line_id": line, "qty_done": 60})
        draft = self._receipt({"challan_line_id": line, "qty_done": 100}, done=False)
        self._receipt({"challan_line_id": line, "qty_done": 1})
        with self.assertRaisesRegex(UserError, "only 99"), self.env.cr.savepoint():
            draft.action_done()
        self.assertConserved()

    def test_finished_product_with_two_materials(self):
        challan = self._challan((self.yarn, 100), (self.buttons, 600))
        yarn, buttons = challan.line_ids
        receipt = self._receipt(
            {"challan_line_id": yarn, "kind": "finished", "product_id": self.shirt, "qty_done": 50, "qty_used": 45, "qty_loss": 5},
            {"challan_line_id": buttons, "kind": "component", "qty_used": 500})
        self.assertEqual(self._qty(self.shirt), 50)
        self.assertEqual((yarn.qty_pending, buttons.qty_pending), (50, 100))
        self.assertEqual((self._qty(self.yarn), self._qty(self.buttons)), (900, 4400))
        self.assertConserved()
        receipt.action_cancel()
        self.assertEqual(self._qty(self.shirt), 0)
        self.assertEqual((yarn.qty_pending, buttons.qty_pending), (100, 600))
        self.assertConserved()

    def test_cancel_refused_when_goods_are_gone(self):
        line = self._challan((self.yarn, 100)).line_ids
        receipt = self._receipt({"challan_line_id": line, "kind": "finished", "product_id": self.shirt, "qty_done": 10, "qty_used": 100})
        self._stock(self.shirt, -8)
        with self.assertRaisesRegex(UserError, "Only 2"), self.env.cr.savepoint():
            receipt.action_cancel()
        self.assertEqual(receipt.state, "done")
        self.assertConserved()

    def test_finished_lot(self):
        product = self._product("Dyed Yarn", self.kg, 250, tracking="lot")
        line = self._challan((self.yarn, 100)).line_ids
        vals = {"challan_line_id": line, "kind": "finished", "product_id": product, "qty_done": 98, "qty_used": 100}
        with self.assertRaisesRegex(UserError, "new lot"), self.env.cr.savepoint():
            self._receipt(vals)
        self._receipt(dict(vals, lot_name="D-1"))
        lot = self.env["stock.lot"].search([("product_id", "=", product.id)])
        self.assertEqual((lot.name, self._qty(product, lot=lot)), ("D-1", 98))

    def test_bad_lines(self):
        challan = self._challan((self.yarn, 100), (self.buttons, 10))
        yarn, buttons = challan.line_ids
        bad = [
            [],
            [{"challan_line_id": yarn, "qty_done": 0}],
            [{"challan_line_id": yarn, "kind": "finished", "qty_done": 5, "qty_used": 5}],
            [{"challan_line_id": yarn, "kind": "finished", "product_id": self.shirt, "qty_done": 0, "qty_used": 5}],
            [{"challan_line_id": buttons, "kind": "component", "qty_used": 5}],
            [{"challan_line_id": yarn, "qty_done": 5, "qty_used": 4}],
            [{"challan_line_id": yarn, "qty_done": 0.001}],
        ]
        for lines in bad:
            with self.assertRaises(UserError, msg=str(lines)), self.env.cr.savepoint():
                self._receipt(*lines)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._receipt({"challan_line_id": yarn, "qty_done": 5}, date=self._ago(days=1))
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._receipt({"challan_line_id": yarn, "qty_done": 5}, job_worker_id=self.worker2.id)
        draft = self._challan((self.yarn, 5), issue=False)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._receipt({"challan_line_id": draft.line_ids, "qty_done": 5})
        self.assertConserved()

    def test_forward_to_second_worker(self):
        line = self._challan((self.yarn, 100)).line_ids
        forward = self._receipt({"challan_line_id": line, "qty_done": 70}, operation="forward", to_worker_id=self.worker2.id)
        self.assertEqual(line.qty_pending, 100, "Still out, only elsewhere")
        self.assertEqual((line._pending_at(self.worker), line._pending_at(self.worker2)), (30, 70))
        self.assertEqual(self._qty(self.yarn, self._worker_location(self.worker2)), 70)
        self.assertConserved()
        back = self._receipt({"challan_line_id": line, "qty_done": 60, "qty_loss": 1}, job_worker_id=self.worker2.id)
        self.assertEqual(back.line_ids._itc_table(), "5B")
        self.assertConserved()
        with self.assertRaisesRegex(UserError, "moved again"), self.env.cr.savepoint():
            forward.action_cancel()
        back.action_cancel()
        forward.action_cancel()
        self.assertEqual(line._pending_at(self.worker), 100)
        self.assertConserved()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self._receipt({"challan_line_id": line, "qty_done": 1}, operation="forward", to_worker_id=self.worker.id)

    def test_supply_from_worker_premises(self):
        line = self._challan((self.yarn, 100)).line_ids
        vals = {"challan_line_id": line, "kind": "finished", "product_id": self.shirt, "qty_done": 20, "qty_used": 100}
        with self.assertRaisesRegex(UserError, "invoice"), self.env.cr.savepoint():
            self._receipt(vals, operation="supply", customer_id=self.customer.id)
        receipt = self._receipt(vals, operation="supply", customer_id=self.customer.id, invoice_number="INV/26/1",
                                invoice_date=self.today)
        self.assertEqual(receipt.line_ids._itc_table(), "5C")
        self.assertEqual(self._qty(self.shirt), 0)
        self.assertEqual(self._qty(self.shirt, self.customer.property_stock_customer), 20)
        self.assertConserved()
        receipt.action_cancel()
        self.assertEqual(self._qty(self.shirt, self.customer.property_stock_customer), 0)
        self.assertConserved()

    def test_random_sequence_conserves_quantity(self):
        rng = random.Random(4)
        lines = self._challan((self.yarn, 200), (self.buttons, 300)).line_ids + self._challan((self.yarn, 150.75)).line_ids
        done = self.env["job.work.receipt"]
        for _step in range(40):
            worker, other = rng.sample([self.worker, self.worker2], 2)
            line = rng.choice(lines)
            whole = line.product_id == self.buttons
            pending = line._pending_at(worker)
            action = rng.choice(["same", "finished", "forward", "cancel"])
            if action == "cancel" and done:
                receipt = rng.choice(done)
                try:
                    with self.env.cr.savepoint():
                        receipt.action_cancel()
                    done -= receipt
                except UserError:
                    self.env.invalidate_all()
            elif pending and action != "cancel":
                qty = rng.randint(1, max(int(pending), 1)) if whole else round(pending * rng.random() * 0.6 + 0.01, 2)
                qty = min(qty, pending)
                loss = 0 if action == "forward" else min(round(pending - qty, 2), 1 if whole else 0.37)
                vals = {"challan_line_id": line, "qty_loss": loss}
                if action == "finished":
                    vals.update(kind="finished", product_id=self.shirt, qty_done=3, qty_used=qty)
                else:
                    vals["qty_done"] = qty
                kw = {"operation": "forward", "to_worker_id": other.id} if action == "forward" else {}
                done |= self._receipt(vals, job_worker_id=worker.id, **kw)
            self.assertConserved()
        self.assertGreater(len(done), 5)
        total = self._qty(self.yarn) + sum(self._qty(self.yarn, self._worker_location(w)) for w in (self.worker, self.worker2))
        used = sum(l.qty_used for l in done.line_ids if l.kind == "finished" and l.input_product_id == self.yarn)
        lost = sum(l.qty_loss for l in done.line_ids if l.input_product_id == self.yarn)
        self.assertAlmostEqual(total + used + lost, 1000, 4, "Every kilogram sent is somewhere")

    def test_multi_step_warehouse(self):
        self.warehouse.write({"reception_steps": "three_steps", "delivery_steps": "pick_pack_ship"})
        challan = self._challan((self.yarn, 100))
        self.assertEqual(challan.state, "issued")
        self.assertEqual(self._qty(self.yarn, self._worker_location()), 100)
        self._receipt({"challan_line_id": challan.line_ids, "qty_done": 40})
        self.assertEqual(self._qty(self.yarn, self.warehouse.lot_stock_id), 940)
        self.assertConserved()
        quality = self.warehouse.wh_qc_stock_loc_id
        receipt = self._receipt({"challan_line_id": challan.line_ids, "qty_done": 60}, location_dest_id=quality.id)
        self.assertEqual(self._qty(self.yarn, quality), 60)
        self.assertEqual(challan.state, "done")
        ours = self.env["stock.move"].search([("job_work_receipt_id", "=", receipt.id)])
        self.assertEqual(len(ours), 1, "Moves Odoo adds by its own rules are not counted as job work")
        self.assertConserved()

    def test_open_receipt_from_challan_and_pending(self):
        challan = self._challan((self.yarn, 100, {"charge_rate": 12}), (self.buttons, 10))
        receipt = self.env["job.work.receipt"].browse(challan.action_receive()["res_id"])
        self.assertEqual(receipt.line_ids.mapped("qty_done"), [100, 10])
        self.assertEqual(receipt.line_ids[0].nature, "Dyeing")
        self.assertEqual(receipt.charge_total, 1200)
        self.assertEqual(receipt.line_ids[0].qty_open, 100)
        rows = self.env["job.work.pending"].search([("challan_id", "=", challan.id)])
        other = self.env["job.work.receipt"].browse(rows[0].action_receive()["res_id"])
        self.assertEqual(len(other.line_ids), 1)
        other.action_fill_pending()
        self.assertEqual(len(other.line_ids), 2)
        other.action_done()
        self.assertEqual(challan.state, "done")
        with self.assertRaises(UserError):
            challan.action_receive()

    def test_form(self):
        challan = self._challan((self.yarn, 100))
        with Form(self.env["job.work.receipt"]) as form:
            form.job_worker_id = self.worker
            with form.line_ids.new() as line:
                line.challan_line_id = challan.line_ids
                self.assertEqual(line.qty_open, 100)
                self.assertEqual(line.product_id, self.yarn)
                line.qty_done = 30
                self.assertEqual(line.qty_used, 30)
            with form.line_ids.new() as line:
                line.challan_line_id = challan.line_ids
                line.kind = "finished"
                line.product_id = self.shirt
                line.qty_done = 4
                line.qty_used = 20
        receipt = form.save()
        receipt.action_done()
        self.assertEqual(challan.line_ids.qty_pending, 50)
        with Form(self.env["job.work.challan"]) as form:
            form.job_worker_id = self.worker2
            form.nature = "Cutting"
            with form.line_ids.new() as line:
                line.product_id = self.yarn
                line.quantity = 3
                self.assertEqual(line.taxable_value, 600)
        self.assertTrue(form.save().is_interstate)
