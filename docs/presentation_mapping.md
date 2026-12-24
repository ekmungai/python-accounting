# Presentation mapping: US GAAP and IFRS

The README says the library produces the primary financial statements
in a presentation consistent with US GAAP (ASC 205, 210, 220, 230,
505) and IFRS (IAS 1, IAS 7). This page maps each statement to the
paragraphs behind that claim, in three buckets: what the library
meets, where the gaps are, and what is left to the preparer. The
paragraph numbers are the citation; there is no summary file behind
this page.

From 2027, IFRS 18 Presentation and Disclosure in Financial Statements
replaces IAS 1. The mapping below is to IAS 1 as it stands for periods
before that change.

## The complete set

IAS 1.10 lists a complete set of financial statements: statement of
financial position, statement of profit or loss and other
comprehensive income, statement of changes in equity, statement of
cash flows, and notes, with comparative information (IAS 1.38).
ASC 205-10-45-1 lists the equivalent US GAAP set: statement of
financial position, statement of earnings, statement of comprehensive
income, statement of cash flows, and statement of changes in equity.

Met: the library produces four of the statements. `BalanceSheet`,
`IncomeStatement`, `CashflowStatement`, and
`StatementOfChangesInEquity` each take a period and print in the
presentation described below.

Gap: there is no comparative column. Any prior period can be re-run
from the ledger, since every report takes a start and end date, and
US GAAP does not require comparatives. IFRS does require comparative
information (IAS 1.38), including a third statement of financial
position on a retrospective restatement or reclassification
(IAS 1.40A), so an IFRS preparer presents the prior period alongside
the current one from a second run of the same report.

Left to the preparer: the notes, including significant accounting
policies (IAS 1.10(e)), and the judgements behind them: materiality,
aggregation, and the going concern assessment.

## Statement of financial position: `BalanceSheet`

Met: IAS 1.60 requires assets and liabilities classified as current
or non-current, unless liquidity order is more relevant and reliable.
The balance sheet prints current and non-current subtotals for both
assets and liabilities, and the classification of account types is
configuration (`reports.balance_sheet.classification` in
`config.toml`). By default `CONTROL` (tax) accounts are current
liabilities and `CONTRA_ASSET` accounts sit with non-current assets; a
deployment can move a type between the groups. Under US GAAP the
classified balance sheet is the common presentation under ASC 210,
and the same subtotals serve it.

Met: equity on the balance sheet is the equity and reconciliation
accounts plus the period's net profit, and it agrees with the closing
balance on the statement of changes in equity for the same end date.

## Statement of profit or loss: `IncomeStatement`

Met: expenses are presented by function (IAS 1.99 to 1.105). The
default labels say what each section holds: operating revenues, cost
of sales (`OPERATING_EXPENSE`), gross profit, other income
(`NON_OPERATING_REVENUE`), gross profit plus other income, operating
expenses (`DIRECT_EXPENSE`, `OVERHEAD_EXPENSE`, `OTHER_EXPENSE`), and
net profit. The labels are configuration, so a deployment can rename
a section without touching code.

Gap: the library has no other comprehensive income. Under US GAAP
that is inside the scope exception at ASC 220-10-15: an entity with no
items of other comprehensive income has nothing for ASC 220 to
present. Under IFRS the statement produced is profit or loss only,
where IAS 1.10(b) asks for profit or loss and other comprehensive
income, so an entity with OCI items reports them outside this
library.

## Statement of changes in equity: `StatementOfChangesInEquity`

Met: IAS 1.106 and ASC 505-10-50-2 both require the movement in
equity to be shown. The statement lists each `EQUITY` and
`RECONCILIATION` account with its opening balance, its movement in
the period, and its closing balance, and the period's net profit goes
into retained earnings as its own line. Opening balance plus
movements plus net profit equals the closing balance, which ties to
Total Equity on the balance sheet.

## Statement of cash flows: `CashflowStatement`

Met: cash flows are classified as operating, investing, and financing
(IAS 7.10; ASC 230). The operating section starts from net profit and
reconciles it to operating cash flow through receivables, payables,
current assets and liabilities, and taxation movements, which is the
indirect-method reconciliation ASC 230 requires, and the statement
reconciles opening cash plus net cash flow to closing cash
(IAS 7.45). The reconciliation is tested: beginning cash plus net
cash flow equals the ending cash balance, and the ending balance
agrees with the cashbook balance.

Gap: investing and financing activities that moved no cash should be
left out of the statement and disclosed separately (IAS 7.43;
ASC 230-10-50-3). The library does not leave them out, because each
section is calculated from movements in account balances. An asset
bought with a loan or for shares appears as an investing outflow and a
financing inflow; one bought on credit appears as an investing outflow
and an operating inflow under Payables. Net cash flow is not affected.
The preparer must remove these amounts from the sections they appear in
and disclose them.

Left to the preparer: interest paid and income taxes paid are disclosed
under ASC 230-10-50-2 and ASC 230-10-50-2A. They may sit in the notes
rather than on the face of the statement, and the library does not
produce them.

## No offsetting

Met: IAS 1.32 forbids offsetting assets against liabilities, or
income against expenses, unless another standard permits or requires
it, and ASC 210-20 permits setoff only where a right of setoff
exists. The reports do not net: a receivable and an equal payable
appear as separate lines in the assets and liabilities sections, and
revenue and an equal expense appear as separate lines in the income
statement. This is tested in `tests/test_presentation_mapping.py`,
along with the cashflow classification and reconciliation above.
