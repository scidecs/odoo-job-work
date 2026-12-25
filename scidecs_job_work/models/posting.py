# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import clean_context

from .compat import MOVE_HAS_NAME, MOVE_LINE_UOM, MOVE_UOM, is_storable, uom_compare


class JobWorkPosting(models.AbstractModel):
    """Posts and reverses real stock moves. A document is either fully posted or not at all."""
    _name = "job.work.posting"
    _description = "Job Work stock posting"

    def _today(self):
        return fields.Date.context_today(self.with_context(tz=self.env.context.get("tz") or "Asia/Kolkata"))

    def _check_period_open(self, day):
        """A period marked as filed is closed for documents dated in it."""
        filed = self.env["job.work.itc04"].sudo().search([
            ("company_id", "=", self.company_id.id), ("state", "=", "filed"),
            ("date_from", "<=", day), ("date_to", ">=", day)], limit=1)
        if filed:
            raise UserError(self.env._(
                "ITC-04 for %(period)s is marked as filed, so documents dated %(day)s are locked. "
                "Reopen the ITC-04 period first if the return has to be corrected.",
                period=filed.display_name, day=fields.Date.to_string(day)))

    def _lock_for_posting(self, state):
        """Serialise double clicks and parallel users on the same document."""
        self.ensure_one()
        self.flush_recordset()
        self.env.cr.execute('SELECT state FROM "%s" WHERE id = %%s FOR UPDATE' % self._table, [self.id])
        if self.env.cr.fetchone()[0] != state:
            raise UserError(self.env._("This document was already processed. Reload the page."))

    def _post_moves(self, specs, warehouse, partner, src, dest):
        """Create and complete the moves in ``specs`` (dicts: product, qty, src, dest, lot, lot_name, line, picking,
        returned). Specs with ``picking`` share one transfer; the others are stand-alone moves."""
        self.ensure_one()
        env = self.with_context(clean_context(self.env.context)).with_company(self.company_id).env
        Move = env["stock.move"]
        picking = env["stock.picking"]
        if any(s["picking"] for s in specs):
            picking = picking.create({
                "picking_type_id": warehouse._job_work_type().id, "partner_id": partner.id, "origin": self.name,
                "location_id": src.id, "location_dest_id": dest.id, "company_id": self.company_id.id,
                "move_type": "direct"})
        link = "job_work_challan_id" if self._name == "job.work.challan" else "job_work_receipt_id"
        moves = Move
        for spec in specs:
            product = spec["product"].with_env(env)
            vals = {
                "product_id": product.id, "product_uom_qty": spec["qty"], MOVE_UOM: product.uom_id.id,
                "location_id": spec["src"].id, "location_dest_id": spec["dest"].id, "company_id": self.company_id.id,
                "origin": self.name, "partner_id": partner.id, "job_work_line_id": spec["line"].id, link: self.id,
                "origin_returned_move_id": spec["returned"].id if spec.get("returned") else False,
                "picking_id": picking.id if spec["picking"] else False,
                "picking_type_id": picking.picking_type_id.id if spec["picking"] else False,
            }
            if MOVE_HAS_NAME:
                vals["name"] = self.name
            move = Move.create(vals)
            move._action_confirm(merge=False)
            move.move_line_ids.unlink()
            lot = spec.get("lot") or env["stock.lot"]
            if spec["src"].usage in ("internal", "transit") and is_storable(product):
                taken = move._update_reserved_quantity(spec["qty"], spec["src"], lot_id=lot or None, strict=False)
                if uom_compare(product.uom_id, taken or 0.0, spec["qty"]) < 0:
                    raise UserError(self.env._(
                        "Only %(have)s %(unit)s of %(product)s%(lot)s is free in %(location)s; %(need)s is needed. "
                        "Stock reserved for other orders is not counted.",
                        have=round(taken or 0.0, 6), need=spec["qty"], unit=product.uom_id.name, product=product.display_name,
                        lot=" (%s)" % lot.name if lot else "", location=spec["src"].display_name))
            else:
                env["stock.move.line"].create({
                    "move_id": move.id, "picking_id": move.picking_id.id, "product_id": product.id,
                    MOVE_LINE_UOM: product.uom_id.id, "quantity": spec["qty"], "lot_id": lot.id,
                    "location_id": spec["src"].id, "location_dest_id": spec["dest"].id, "company_id": self.company_id.id})
            move.picked = True
            if not spec["picking"]:
                move._action_done()
            moves |= move
        if picking:
            picking._action_done()
        if any(move.state != "done" for move in moves) or len(moves) != len(specs):
            raise UserError(self.env._("The stock transfer could not be completed. Nothing was saved."))
        return moves

    def _reverse_moves(self, moves, warehouse, partner):
        """Put everything back exactly where it came from, lot by lot."""
        specs = []
        for move in moves.filtered(lambda m: m.state == "done").sorted("id", reverse=True):
            for line in move.move_line_ids:
                specs.append({
                    "product": move.product_id, "qty": line.quantity, "src": line.location_dest_id,
                    "dest": line.location_id, "lot": line.lot_id, "line": move.job_work_line_id,
                    "picking": bool(move.picking_id), "returned": move})
        if not specs:
            return self.env["stock.move"]
        first = next((s for s in specs if s["picking"]), specs[0])
        return self._post_moves(specs, warehouse, partner, first["src"], first["dest"])
