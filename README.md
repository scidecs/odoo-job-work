# Job Work and ITC-04

Track material at job workers and prepare ITC-04. Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise.
Published by [Scidecs](https://www.scidecs.com).

**It prepares data. It does not file ITC-04 and it is not tax advice.** Have the figures checked by your tax adviser.

## What it does

- **Challan**: send goods to a job worker. Real stock moves to a location for that job worker, outside your warehouses, so the
  goods stay yours and valued but are not offered for sale. Prints a delivery challan in three marked copies.
- **Receipt**: record what came back: part quantities, a different finished product, several materials used in one product,
  loss and waste, goods supplied to a customer from the job worker's premises, or goods sent on to another job worker.
- **At Job Workers**: pending quantity and value per job worker, age, and the date the goods must be back.
- **Alerts**: a to-do for the responsible person before the time limit and again when it passes.
- **Vendor bill**: the job-work charge on one or more receipts becomes one draft vendor bill.
- **ITC-04**: tables 4, 5A, 5B and 5C for the period, rows that need a check, and an Excel file to copy into GSTN's offline tool.

The manufacturing app is not needed. It can be installed alongside; job-work goods then move only through this app.

## Install

1. Copy `scidecs_job_work` into your addons folder, restart Odoo, update the apps list and install *Job Work and ITC-04*.
   The `main` branch is in Odoo 19 form; `python3 scripts/make_series.py <17|18|19|20> <folder>` writes the form each version needs.
2. Open *Job Work > Settings*: how often you file, days of warning, challan prefix, service for vendor bills.
3. Fill in your company's GSTIN and state, and the GSTIN (or state, if unregistered) of each job worker.

Goods already with a job worker when you start: make sure they are in your stock in Odoo, then issue a challan with the
original number and date. The time limit counts from that date.

## Rules used, and where they come from

| Rule | Source |
|---|---|
| Challan particulars, serial number of at most 16 characters, three marked copies | CGST Rules, rule 55(1) and (2) |
| Challan needed also when a vendor sends goods directly to the job worker | Rule 45(1) |
| ITC-04 every six months above 5 crore turnover in the preceding year, otherwise yearly; due on the 25th of the next month | Rule 45(3) and its Explanation, inserted by Notification 35/2021-Central Tax from 1 October 2021 |
| Goods sent between job workers are tracked but not reported | Notification 74/2018-Central Tax removed them from rule 45(3); the form has no table for them |
| One year for inputs, three years for capital goods; none for moulds, dies, jigs, fixtures and tools; extension by the Commissioner of up to one and two years | CGST Act, section 143(1) |
| Counting from receipt when goods go directly to the job worker | CGST Act, section 19(3) and 19(6) |
| Columns of tables 4, 5A, 5B, 5C, allowed characters and lengths | [GSTN ITC-04 offline utility manual](https://tutorial.gst.gov.in/downloads/formgstitc04.pdf), tool v2.11 |

The rule and Act texts were read in the ICAI *Handbook on Job Work under GST* (June 2026 edition), which reprints them with
their amendments, because the CBIC site refused automated reading. The official pages are
[section 143](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter21/section143_v1.00.html) and
[rule 45](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule45_v1.00.html).
Check gst.gov.in for changes and extended due dates.

Choices we made where the sources leave room:

- "Return by" is the last day inside the period: goods sent on 1 April 2026 show 31 March 2027.
- Moulds, dies, jigs, fixtures and tools are listed as capital goods in table 4, because section 143 names them as such.
- Material used in a product on another line is listed with its own quantity and marked for a check. The form does not say how
  to report several materials in one finished product; ask your tax adviser.
- The wording of the quantity code (UQC) is a setting, because we could not see the full list in the current offline tool.
- The manual describes *Cess* as an amount and the form as a rate. The app copies the figure you enter.

## Limits

- The printed challan was checked in the browser, not as a PDF made on a normal Odoo server. Print one before you rely on it.
- Not tested by uploading to the GST portal or by running GSTN's Excel tool. Compare the headings before you copy rows.
- No JSON file and no filing. No e-way bill or e-invoice; you can note the e-way bill number on the challan.
- One GSTIN per Odoo company. Quantities are in the product's own unit of measure. Track Inventory must be on.
- Lots and serial numbers work, one line per lot or serial number.
- Finished products enter stock at the product's cost in Odoo. The cost of material and job-work charge is not added up for you.
- A challan or receipt takes effect in one step, straight between the chosen stock location and the job worker. Pick, pack and
  quality steps are skipped on the way out; on the way in you can choose the input or quality location.
- Rows already saved on the GST portal are not changed when you cancel a document. Correct them in the portal.
- Stock at job workers cannot be moved with ordinary transfers or inventory counts. Use a receipt, or cancel the document.

## Tests

`python3 .github/store_checks.py scidecs_job_work`, and Odoo tests with `--test-tags /scidecs_job_work`. They cover quantity
conservation over random sequences, cancellations, lots, access rights, two companies and multi-step warehouses.

## Usage reporting and update alerts

The app checks once a day for updates and critical fixes and shows them in *Job Work > Updates & Alerts*. The daily report
contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts,
record counts for this app and an alert contact if you entered one. Never job workers, products, quantities, challans or amounts.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and
set-up help. *Skip* sends no contact details and you are not asked again. The daily usage report is separate: see it, or turn it off, in Updates & Alerts.

## Help

hello@scidecs.com, WhatsApp +91 80951 95951, www.scidecs.com/contact
