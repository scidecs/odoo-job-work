# -*- coding: utf-8 -*-
{
    "name": "Job Work and ITC-04",
    "summary": "Track material at job workers and prepare ITC-04",
    "description": """
Job Work and ITC-04
===================
Track material at job workers and prepare ITC-04. Free, for Odoo 18, 19 and 20, Community and Enterprise.
""",
    "version": "19.0.1.0.0",
    "category": "Inventory/Inventory",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-job-work",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["stock", "account", "mail"],
    "data": [
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
