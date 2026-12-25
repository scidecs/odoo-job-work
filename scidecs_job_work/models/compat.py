# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 17, 18, 19 and 20."""
from odoo import models, release
from odoo.tools import float_compare, float_round

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 18. Both forms yield the same PostgreSQL constraint name.
HAS_CONSTRAINT = hasattr(models, "Constraint")

# ``type='json'`` is a deprecated alias of ``jsonrpc`` since Odoo 19.
JSON_ROUTE = "jsonrpc" if ODOO_MAJOR >= 19 else "json"


def sql_constraints(namespace, *specs):
    """Declare ``(key, definition, message)`` constraints in a model body."""
    if HAS_CONSTRAINT:
        for key, definition, message in specs:
            namespace["_%s" % key] = models.Constraint(definition, message)
    else:
        namespace["_sql_constraints"] = [tuple(spec) for spec in specs]


def has_field(env, model, field):
    return field in env[model]._fields


# Odoo 20 renamed the unit fields of stock moves; Odoo 18 still requires a move name.
MOVE_UOM = "uom_id" if ODOO_MAJOR >= 20 else "product_uom"
MOVE_LINE_UOM = "uom_id" if ODOO_MAJOR >= 20 else "product_uom_id"
MOVE_HAS_NAME = ODOO_MAJOR < 19


def uom_compare(uom, first, second):
    """-1, 0 or 1 at the precision of the unit (``rounding`` is gone from units in Odoo 20)."""
    if hasattr(uom, "compare"):
        return uom.compare(first, second)
    return float_compare(first, second, precision_rounding=uom.rounding)


def uom_round(uom, value):
    if hasattr(uom, "compare"):
        return uom.round(value)
    return float_round(value, precision_rounding=uom.rounding)


UOM_DIGITS = "Product Unit" if ODOO_MAJOR >= 19 else "Product Unit of Measure"

# Until Odoo 17 a product counted in stock had its own type; later it is a goods product with a switch.
STORABLE_DOMAIN = "[('is_storable', '=', True)]" if ODOO_MAJOR >= 18 else "[('type', '=', 'product')]"
STORABLE_VALS = {"type": "consu", "is_storable": True} if ODOO_MAJOR >= 18 else {"type": "product"}
STOCK_PRODUCT_TYPES = ("consu",) if ODOO_MAJOR >= 18 else ("consu", "product")


def is_storable(product):
    return product.is_storable if ODOO_MAJOR >= 18 else product.type == "product"


def aggregate(how):
    """Field parameter for the total in grouped lists: ``group_operator`` became ``aggregator`` in Odoo 18."""
    return {"aggregator" if ODOO_MAJOR >= 18 else "group_operator": how}


def ensure_access(records, operation):
    """Raise AccessError unless the user may do ``operation`` on every record (rights and rules)."""
    if ODOO_MAJOR >= 18:
        records.check_access(operation)
    else:
        records.check_access_rights(operation)
        records.check_access_rule(operation)
