# -*- coding: utf-8 -*-
import io
import zipfile
from datetime import date
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models.itc04 import HEAD_4
from .common import JobWorkCommon


@tagged("post_install", "-at_install")
class TestItc04(JobWorkCommon):

    def _period(self, year, period, **kw):
        return self.env["job.work.itc04"].create(dict({"company_id": self.company.id, "year": year, "period": period}, **kw))

    def test_dates(self):
        expected = {
            "h1": (date(2025, 4, 1), date(2025, 9, 30), date(2025, 10, 25)),
            "h2": (date(2025, 10, 1), date(2026, 3, 31), date(2026, 4, 25)),
        }
        for period, dates in expected.items():
            rec = self._period(2025, period)
            self.assertEqual((rec.date_from, rec.date_to, rec.due_date), dates)
        full = self._period(2024, "fy")
        self.assertEqual((full.date_from, full.date_to, full.due_date), (date(2024, 4, 1), date(2025, 3, 31), date(2025, 4, 25)))
        self.assertIn("2024-25", full.display_name)
        with self.assertRaises(UserError):
            self._period(2025, "fy")
        with self.assertRaises(UserError):
            self._period(1999, "h1")

    def test_default_is_last_completed_period(self):
        Period = self.env["job.work.itc04"]
        for day, frequency, expected in [
                (date(2026, 12, 25), "half", (2026, "h1")), (date(2026, 5, 2), "half", (2025, "h2")),
                (date(2026, 2, 1), "half", (2025, "h1")), (date(2026, 12, 25), "year", (2025, "fy"))]:
            self.company.job_work_frequency = frequency
            with patch.object(fields.Date, "context_today", return_value=day):
                self.assertEqual(Period._default_period(), expected)

    def _sample(self):
        """Documents in April to September 2025, some rows outside it."""
        sent = date(2025, 5, 10)
        a = self._challan((self.yarn, 100, {"gst_rate": 5}), (self.mould, 1, {"goods_type": "tool", "gst_rate": 18}), date=sent)
        b = self._challan((self.yarn, 50, {"gst_rate": 5}), date=sent, job_worker_id=self.worker2.id)
        self._challan((self.yarn, 7), date=date(2025, 10, 1))
        self._challan((self.yarn, 9), date=sent).action_cancel()
        self._challan((self.yarn, 9), date=sent, issue=False)
        line = a.line_ids[0]
        self._receipt({"challan_line_id": line, "qty_done": 40, "qty_loss": 2}, date=date(2025, 6, 1),
                      worker_challan_no="SDW/11", worker_challan_date=date(2025, 6, 1))
        self._receipt({"challan_line_id": line, "qty_done": 30}, date=date(2025, 6, 2), operation="forward", to_worker_id=self.worker2.id)
        self._receipt({"challan_line_id": line, "qty_done": 30}, date=date(2025, 7, 1), job_worker_id=self.worker2.id)
        self._receipt({"challan_line_id": line, "qty_done": 5}, date=date(2025, 10, 5))
        self._receipt({"challan_line_id": b.line_ids, "kind": "finished", "product_id": self.shirt, "qty_done": 10, "qty_used": 50},
                      date=date(2025, 9, 30), job_worker_id=self.worker2.id, operation="supply", customer_id=self.customer.id,
                      invoice_number="INV/25/9", invoice_date=date(2025, 9, 30))
        return a, b

    def test_tables(self):
        a, b = self._sample()
        rec = self._period(2025, "h1")
        rec.action_prepare()
        rows = {t: rec.line_ids.filtered(lambda l: l.table_code == t) for t in ("4", "5A", "5B", "5C")}
        self.assertEqual({t: len(r) for t, r in rows.items()}, {"4": 3, "5A": 1, "5B": 1, "5C": 1})
        self.assertEqual(rec.draft_count, 1)
        first = dict(zip(HEAD_4, rows["4"].filtered(lambda l: l.challan_id == a and l.goods_type == "Inputs")._cells()))
        self.assertEqual(first, {
            "GSTIN of Job Worker (JW)": "29AAAAA0000B1ZW", "State (in case of unregistered JW)": "", "Job Worker's Type": "Non SEZ",
            "Challan Number": a.name, "Challan Date (dd-mm-yyyy)": "10-05-2025", "Types of Goods": "Inputs",
            "Description of Goods": "Grey Yarn", "Unique Quantity Code (UQC)": "KILOGRAMS", "Quantity": 100,
            "Taxable Value": 20000, "Supplier's Type": "Non SEZ", "Central Tax Rate (%)": 2.5, "State/UT Tax Rate (%)": 2.5,
            "Integrated Tax Rate (%)": 0, "Cess": 0})
        self.assertEqual(len(first), len(HEAD_4))
        self.assertTrue(rows["4"].filtered(lambda l: l.goods_type == "Capital Goods"), "Moulds are capital goods without a limit")
        inter = rows["4"].filtered(lambda l: l.challan_id == b)
        self.assertEqual((inter.worker_gstin or "", inter.worker_state, inter.rate_integrated, inter.rate_central), ("", "33-Tamil Nadu", 5, 0))
        self.assertEqual(rows["5A"]._cells(), [
            "29AAAAA0000B1ZW", "", a.name, "10-05-2025", "SDW/11", "01-06-2025", "Dyeing", "Grey Yarn", "KILOGRAMS", 40, "KILOGRAMS", 2])
        self.assertEqual((rows["5B"].worker_state, rows["5B"].challan_no, rows["5B"].quantity), ("33-Tamil Nadu", a.name, 30))
        self.assertEqual((rows["5C"].document_no, rows["5C"].description, rows["5C"].uqc, rows["5C"].quantity),
                         ("INV/25/9", "Shirt", "UNITS", 10))
        self.assertIn("additional place", rows["5C"].issue)
        for table, lines in rows.items():
            self.assertEqual(len(rec._heads(table)), len(lines[0]._cells()))
        later = self._period(2025, "h2")
        later.action_prepare()
        self.assertEqual(sorted(later.line_ids.mapped("table_code")), ["4", "5A"])

    def test_component_row_is_flagged(self):
        yarn, buttons = self._challan((self.yarn, 10), (self.buttons, 20), date=date(2025, 5, 1)).line_ids
        self._receipt({"challan_line_id": yarn, "kind": "finished", "product_id": self.shirt, "qty_done": 5, "qty_used": 10},
                      {"challan_line_id": buttons, "kind": "component", "qty_used": 20}, date=date(2025, 5, 5))
        rec = self._period(2025, "h1")
        rec.action_prepare()
        row = rec.line_ids.filtered(lambda l: l.table_code == "5A" and l.description == "Buttons")
        self.assertEqual(row.quantity, 20)
        self.assertIn("another row", row.issue)

    def test_export(self):
        self.yarn.name = "=HYPERLINK(1)"
        self._sample()
        rec = self._period(2025, "h1")
        action = rec.action_export()
        attachment = self.env["ir.attachment"].search([("res_model", "=", rec._name), ("res_id", "=", rec.id)])
        self.assertEqual(attachment.name, "ITC-04_2025-26_H1.xlsx")
        self.assertIn(str(attachment.id), action["url"])
        book = zipfile.ZipFile(io.BytesIO(attachment.raw))
        names = book.read("xl/workbook.xml").decode()
        for sheet in ("Read me", "Table 4", "Table 5A", "Table 5B", "Table 5C", "To check"):
            self.assertIn('name="%s"' % sheet, names)
        self.assertNotIn("<f>", "".join(book.read(n).decode() for n in book.namelist() if "worksheets/sheet" in n))
        self.assertIn("not tax advice", book.read("xl/sharedStrings.xml").decode())
        rec.action_export()
        self.assertEqual(self.env["ir.attachment"].search_count([("res_model", "=", rec._name), ("res_id", "=", rec.id)]), 1)

    def test_empty_period(self):
        rec = self._period(2019, "fy")
        rec.action_export()
        self.assertEqual(rec.row_count, 0)

    def test_filed_period_is_locked(self):
        a, _b = self._sample()
        rec = self._period(2025, "h1")
        with self.assertRaises(UserError):
            rec.action_mark_filed()
        rec.action_prepare()
        late = self._challan((self.yarn, 1), date=date(2025, 8, 1))
        rec.action_mark_filed()
        self.assertEqual(rec.state, "draft", "Something changed: shown again before it can be marked")
        rec.action_mark_filed()
        self.assertEqual(rec.state, "filed")
        with self.assertRaisesRegex(UserError, "filed"), self.env.cr.savepoint():
            self._challan((self.yarn, 1), date=date(2025, 8, 2))
        with self.assertRaisesRegex(UserError, "filed"), self.env.cr.savepoint():
            late.action_cancel()
        with self.assertRaisesRegex(UserError, "filed"), self.env.cr.savepoint():
            self._receipt({"challan_line_id": a.line_ids[0], "qty_done": 1}, date=date(2025, 9, 1))
        with self.assertRaises(UserError):
            rec.unlink()
        self._receipt({"challan_line_id": a.line_ids[0], "qty_done": 1}, date=date(2025, 11, 1))
        rec.action_reopen()
        late.action_cancel()

    def test_running_period_cannot_be_filed(self):
        rec = self._period(self.today.year if self.today.month >= 4 else self.today.year - 1, "fy")
        rec.action_prepare()
        with self.assertRaises(UserError):
            rec.action_mark_filed()
