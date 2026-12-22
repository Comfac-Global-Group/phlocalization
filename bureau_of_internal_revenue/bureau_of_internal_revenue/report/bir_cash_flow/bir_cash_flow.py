# Copyright (c) 2013, Frappe Technologies Pvt. Ltd. and contributors
# Copyright (c) 2026, Ambibuzz Technologies LLP and contributors
# For license information, please see license.txt


import json
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import escape_html, flt, formatdate

BALANCE_SHEET_ROOTS = ("Asset", "Liability", "Equity")

# line -> (account types, root types it may belong to). "profit" is picked by root type alone.
LINE_ACCOUNT_TYPES = {
	"depreciation": (("Accumulated Depreciation",), BALANCE_SHEET_ROOTS),
	"receivable": (("Receivable",), BALANCE_SHEET_ROOTS),
	"payable": (("Payable", "Stock Received But Not Billed"), BALANCE_SHEET_ROOTS),
	"inventory": (("Stock", "Stock Adjustment", "Capital Work in Progress"), BALANCE_SHEET_ROOTS),
	"tax": (("Tax",), BALANCE_SHEET_ROOTS),
	"fixed_asset": (("Fixed Asset",), BALANCE_SHEET_ROOTS),
	"equity": (("Equity",), ("Equity",)),
}

OPERATIONS = ("profit", "depreciation", "receivable", "payable", "inventory", "tax")


def execute(filters=None):
	filters = frappe._dict(filters or {})

	amounts, accounts = get_movements(filters)
	opening, closing, cash_accounts = get_cash_balances(filters)

	return get_columns(), get_data(filters, amounts, accounts, opening, closing, cash_accounts)


def get_movements(filters):
	"""Net movement (credit - debit) of each cash flow line within the period (indirect method)."""
	rows = frappe.db.sql(
		"""
		select gl.account, a.root_type, a.account_type, sum(gl.credit - gl.debit) as amount
		from `tabGL Entry` gl
		inner join `tabAccount` a on a.name = gl.account
		where gl.company = %(company)s
			and gl.posting_date between %(from_date)s and %(to_date)s
			and gl.is_cancelled = 0
			and gl.voucher_type != 'Period Closing Voucher'
		group by gl.account, a.root_type, a.account_type
		order by gl.account
		""",
		filters,
		as_dict=True,
	)

	amounts = dict.fromkeys(("profit", *LINE_ACCOUNT_TYPES), 0.0)
	accounts = {line: [] for line in amounts}

	for row in rows:
		lines = [
			line
			for line, (account_types, root_types) in LINE_ACCOUNT_TYPES.items()
			if row.account_type in account_types and row.root_type in root_types
		]
		if row.root_type in ("Income", "Expense"):
			lines.append("profit")

		for line in lines:
			amounts[line] += flt(row.amount)
			accounts[line].append(row.account)

	return amounts, accounts


def get_cash_balances(filters):
	"""Opening and closing balance of Cash and Bank accounts, straight from the ledger."""
	rows = frappe.db.sql(
		"""
		select gl.account,
			sum(case when gl.posting_date < %(from_date)s then gl.debit - gl.credit else 0 end) as opening,
			sum(gl.debit - gl.credit) as closing
		from `tabGL Entry` gl
		inner join `tabAccount` a on a.name = gl.account
		where gl.company = %(company)s
			and gl.is_cancelled = 0
			and gl.posting_date <= %(to_date)s
			and a.account_type in ('Cash', 'Bank')
		group by gl.account
		order by gl.account
		""",
		filters,
		as_dict=True,
	)

	opening = sum(flt(row.opening) for row in rows)
	closing = sum(flt(row.closing) for row in rows)

	return opening, closing, [row.account for row in rows]


def get_data(filters, amounts, accounts, opening, closing, cash_accounts):
	currency = frappe.get_cached_value("Company", filters.company, "default_currency")

	def row(section, amount=None):
		return {
			"section": section,
			"amount": None if amount is None else flt(amount, 2),
			"currency": currency,
		}

	def detail(line, label):
		return row("&nbsp;" * 4 + gl_link(filters, accounts[line], label), amounts[line])

	operations = sum(amounts[line] for line in OPERATIONS)
	net_change = operations + amounts["fixed_asset"] + amounts["equity"]
	end_label = _("Cash at End of Period ({0})").format(formatdate(filters.to_date, "dd MMM yyyy"))

	return [
		row(bold(_("CASH FLOW FROM OPERATIONS"))),
		detail("profit", _("Profit for the Period")),
		detail("depreciation", _("Depreciation")),
		detail("receivable", _("Net Change in Accounts Receivable")),
		detail("payable", _("Net Change in Accounts Payable")),
		detail("inventory", _("Net Change in Inventory")),
		detail("tax", _("Net Change in Taxes Payable")),
		row(bold(_("Net Cash from Operations")), operations),
		row(""),
		row(bold(_("CASH FLOW FROM INVESTING"))),
		detail("fixed_asset", _("Net Change in Fixed Asset")),
		row(bold(_("Net Cash from Investing")), amounts["fixed_asset"]),
		row(""),
		row(bold(_("CASH FLOW FROM FINANCING"))),
		detail("equity", _("Net Change in Equity")),
		row(bold(_("Net Cash from Financing")), amounts["equity"]),
		row(""),
		row(bold(_("NET CHANGE IN CASH")), net_change),
		row(gl_link(filters, cash_accounts, bold(_("Cash at Beginning of Period"))), opening),
		row(gl_link(filters, cash_accounts, bold(end_label)), closing),
		row(""),
		row(
			"<i>{0}</i>".format(_("Unreconciled Difference (should be 0.00)")),
			closing - (opening + net_change),
		),
	]


def bold(text):
	return f"<b>{text}</b>"


def gl_link(filters, accounts, label):
	"""Link the label to the General Ledger of the accounts behind the line, if there are any."""
	if not accounts:
		return label

	params = {
		"company": filters.company,
		"from_date": str(filters.from_date),
		"to_date": str(filters.to_date),
		"account": json.dumps(accounts, separators=(",", ":"), ensure_ascii=False),
	}
	query = "&".join(f"{key}={quote(value, safe='')}" for key, value in params.items())
	url = escape_html(f"/app/query-report/General%20Ledger?{query}")

	return f'<a href="{url}" target="_blank">{label}</a>'


def get_columns():
	return [
		{"fieldname": "section", "label": _("Section"), "fieldtype": "Data", "width": 340},
		{
			"fieldname": "amount",
			"label": _("Amount"),
			"fieldtype": "Currency",
			"options": "currency",
			"width": 200,
		},
		{
			"fieldname": "currency",
			"label": _("Currency"),
			"fieldtype": "Link",
			"options": "Currency",
			"hidden": 1,
		},
	]