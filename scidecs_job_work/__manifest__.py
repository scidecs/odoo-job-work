# -*- coding: utf-8 -*-
{
    "name": "Job Work and ITC-04",
    "summary": "Track material at job workers and prepare ITC-04",
    "description": """
Job Work and ITC-04
===================
Send goods to job workers on delivery challans, receive them back in parts or as finished products, record loss,
watch the section 143 time limits, bill the job-work charge and export ITC-04 data to Excel.
It prepares data for GSTN's offline tool; it does not file the form. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.
""",
    "version": "18.0.1.0.1",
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
        "data/job_work_data.xml",
        "report/challan_report.xml",
        "views/challan_views.xml",
        "views/receipt_views.xml",
        "views/pending_views.xml",
        "views/itc04_views.xml",
        "views/settings_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
