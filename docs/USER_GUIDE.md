# BMS — System User Guide

A complete guide to using your Business Management System, from first
login to daily operations. This guide is written for everyday users
(owners, accounts staff, sales staff, warehouse staff) — no accounting
or technical background assumed, though accounting terms are explained
where they matter.

---

## Contents

1. [Getting started](#1-getting-started)
2. [Company Profile](#2-company-profile)
3. [Startup / Opening Balances](#3-startup--opening-balances)
4. [Masters (your reference data)](#4-masters-your-reference-data)
5. [Sales](#5-sales)
6. [Sales Pipeline (Quotation → Sales Order)](#6-sales-pipeline-quotation--sales-order)
7. [Purchase](#7-purchase)
8. [Stock](#8-stock)
9. [General Transactions](#9-general-transactions)
10. [Reports](#10-reports)
11. [Team / Users and roles](#11-team--users-and-roles)
12. [Day-to-day workflow examples](#12-day-to-day-workflow-examples)
13. [Frequently asked questions / troubleshooting](#13-frequently-asked-questions--troubleshooting)

---

## 1. Getting started

### 1.1 Registering your business

Go to the system's web address and click **Register**. You'll be asked for:

- **Business/Company name**
- **Base currency** (the currency your books are kept in — e.g. GBP, USD)
- **Admin name, email and password** — this becomes your first user account,
  with full Admin access.

Once registered, you're automatically logged in and taken to the
**Startup / Opening Balances** wizard (see section 3) — this is where
you tell the system what your business looked like on the day you
start using it: cash in the bank, who owes you money, who you owe
money to, and what stock you're holding.

You can skip this step and come back to it later from the sidebar
(**Startup / Opening Balances**, Admin only) — nothing else in the
system is blocked by it, but your reports won't be fully accurate
until it's done.

### 1.2 Logging in / out

Use the **Login** page with your email and password. Click your name
or **Logout** in the top corner to sign out.

### 1.3 Finding your way around

The left-hand sidebar is organised by module: **Sales**, **Purchase**,
**Stock**, **General**, **Master**, **Reports**, and (Admin only)
**Startup**, **Team/Users**, **Company Profile**. Everything in this
guide follows that same grouping.

---

## 2. Company Profile

*(Admin only — sidebar: Company Profile)*

This is where you record:

- **Business name**
- **Address** — three lines, plus **Country**
- **Telephone**, **Email**, **Website**
- **Financial year start month** — e.g. January, April — this tells
  the system which month your accounting year begins, for period
  reporting.

Fill this in once when you set up, and update it any time your
details change. These details will appear on reports and (in future)
printed customer-facing documents.

---

## 3. Startup / Opening Balances

*(Admin only — sidebar: Startup / Opening Balances)*

This is the single most important page to get right before you start
trading on the system, because it tells the system your starting
position. You can return to this page at any time to add more opening
items (for example, a bank account or customer you forgot).

The page is split into sections. For each one, you can either fill in
an amount against something that already exists, **or** create a brand
new one right there on the page — you do not need to visit Masters
first.

### 3.1 Banks

- If you already have a default bank account listed, enter its
  opening balance (how much money is in that account on your
  go-live date) and whether that's a **Debit** (money you have) —
  this is almost always Debit for a bank account.
- To add **another** bank account (e.g. you bank with two different
  banks), use the "Create a new bank account" row: type the account
  name (e.g. "Barclays Current Account") and its opening balance.
  Click **+ Add another bank account** for more rows.

### 3.2 Capital invested by shareholders

This is where you record who owns the business and how much capital
each person put in.

- Type the shareholder's **name**, their **shares %** (optional — e.g.
  50 for a 50% owner), and the **capital invested** amount.
- Click **+ Add another shareholder** to add more owners.
- Each shareholder you add here also becomes available afterwards
  under **Master → Shareholder**, where you can see all shareholders
  and their details.

### 3.3 Customers owing you (debit)

If, on your go-live date, a customer already owes you money from
before you started using the system:

- Type the customer's **name**, **phone**, and the **amount they
  owe you**.
- Click **+ Add another customer** for more.
- This creates the customer record and posts their opening balance in
  one step — you'll find them afterwards under **Master → Customer**.

### 3.4 Suppliers you owe (credit)

Same idea, in reverse — if you already owe a supplier money:

- Type the supplier's **name**, **phone**, and the **amount you owe
  them**.
- Click **+ Add another supplier** for more.

### 3.5 Opening stock

For stock you're already holding on day one:

- Type the **item name**, its **unit** (e.g. pcs, kg — defaults to
  "pcs"), choose the **location** (warehouse or outlet) it's sitting
  in, the **quantity**, and the **cost price** per unit.
- Click **+ Add another item** for more.
- This creates the item and records its opening quantity and value in
  one step.

### 3.6 Posting

Once you've filled in what you need, click **Post opening balances**.
The system:

1. Creates every new bank account, shareholder, customer, supplier and
   stock item you typed in.
2. Posts a single balanced accounting entry behind the scenes, so your
   Trial Balance balances from day one.
3. Marks your company as "set up" (this just removes a reminder banner
   — you can still come back to this page later to add more).

If you come back to this page later and add **more** new items, that's
fine — just be careful not to re-enter an amount against something you
already posted a balance for previously, or it will be counted twice.

---

## 4. Masters (your reference data)

*(Sidebar: Master)*

Masters are the reference lists everything else in the system is
built on. You can also create most of these inline from the Startup
page (section 3) or from inside a transaction form, but the Master
pages are where you manage and review them directly.

- **Item** — products you buy/sell/stock: code, name, unit, category,
  cost price, sale price, reorder level.
- **Customer** — who you sell to: code, name, phone, email, address,
  credit limit.
- **Supplier** — who you buy from: code, name, phone, email, address,
  country, default currency.
- **Deposit** (Depositor) — someone who deposits money with the
  business (e.g. a family member or investor) for safekeeping or
  working capital — tracked separately from trade suppliers.
- **Shareholder** — an owner of the business. Records name, phone,
  email and shares %. Their capital-invested balance is tracked
  against the equity section of your books, the same way customer and
  supplier balances are tracked.
- **Stock Locations** — your warehouse(s) and outlet(s). The system
  comes with "Main Warehouse" and "Retail Outlet" by default; add more
  if you open additional branches.
- **Chart of Account** — the full list of accounts your books are
  built from (assets, liabilities, equity, income, expenses). Most
  day-to-day users won't need to touch this — it comes pre-seeded
  with everything a trading business needs.

---

## 5. Sales

*(Sidebar: Sales)*

### 5.1 Sales Invoice

The main way you record a sale.

1. Choose the **customer** and the **location** stock is coming out of.
2. Choose whether it's a **credit sale** (customer pays later — ticked)
   or a **cash sale** (choose which bank/cash account the money lands
   in).
3. Add one or more **line items**: pick the item, quantity, unit
   price and VAT rate.
4. Save. The system automatically reduces your stock and posts the
   accounting entries (sales revenue, VAT, cost of goods sold) for
   you — you don't need to do any of that yourself.

### 5.2 Proforma Invoice

A proforma invoice is a **pre-sale** document — useful when a
customer needs a formal-looking document before they commit (for an
advance payment, or for customs/shipping purposes), but the sale isn't
final yet. It does **not** affect your stock or your accounts.

1. **Sales → Proforma Invoice → New proforma invoice.**
2. Choose the customer, add line items, optionally set a "valid
   until" date.
3. Save — this just records the document.
4. When the customer confirms, open the proforma and click **Convert
   to Sales Invoice**: choose the location to issue stock from and
   whether it's a cash or credit sale. This creates a real Sales
   Invoice (exactly as if you'd entered it directly), reduces stock
   and posts the accounts — the proforma is then marked "converted"
   and linked to the resulting invoice.

### 5.3 Sales Return Invoice

When a customer returns goods:

1. **Sales → Sales Return Invoice → New.**
2. Choose the customer and location, add the returned line items.
3. Save. The system restocks the returned items (at their original
   cost) and reverses the appropriate sales/VAT/COGS accounting
   entries.

### 5.4 Receipt Entry

Record money received from a customer against their outstanding
balance (for credit sales). Choose the customer, the bank/cash
account it's going into, and the amount.

---

## 6. Sales Pipeline (Quotation → Sales Order)

*(Sidebar: Quotation, Sales Order)*

For sales that go through a negotiation stage before they're final:

1. **Quotation** — record what you've quoted a customer (items,
   prices). No accounting or stock impact.
2. When the customer agrees, **convert the quotation to a Sales
   Order** — this confirms the deal is going ahead, still with no
   stock/accounting impact yet.
3. When you're ready to deliver, **convert the sales order to a Sales
   Invoice** — at this final step, stock is issued and the sale is
   posted to your accounts, exactly like an ordinary sales invoice.

This pipeline is optional — for a straightforward walk-in sale, just
use the Sales Invoice directly (section 5.1).

---

## 7. Purchase

*(Sidebar: Purchase)*

### 7.1 Purchase Invoice

The main way you record a purchase (e.g. a container of goods from a
supplier in China, or a local purchase).

1. Choose the **supplier**, the **location** goods are arriving into,
   and the **currency** and **exchange rate** if it's a foreign
   purchase.
2. Add line items: item, quantity, unit cost, VAT rate.
3. Optionally add **transport** and **other charges** — these get
   automatically spread across your line items by value, so your
   stock is valued at its true *landed cost* (purchase price +
   transport + other charges), not just the supplier's invoice price.
4. Save. Stock is received into the chosen location at its landed
   cost, and the accounting entries (stock, VAT, payable to supplier)
   are posted automatically.

### 7.2 Purchase Order

A purchase order is a **pre-purchase** document — record what you've
ordered from a supplier before the goods actually arrive. It does
**not** affect your stock or accounts.

1. **Purchase → Purchase Order → New purchase order.**
2. Choose the supplier, add the line items you're ordering, and
   optionally an expected delivery date.
3. Save — this just records the order.
4. When the goods actually arrive, open the purchase order and click
   **Convert to Purchase Invoice**: choose the receiving location and
   any transport/other charges. This creates a real Purchase Invoice
   (receiving the stock and posting the accounts, with landed cost
   apportioned exactly as in section 7.1) and marks the order as
   "converted".

### 7.3 Payment Entry

A Purchase Invoice always books the cost as a payable to the supplier,
whether you'll pay immediately or later — that's standard practice, and
it's also what drives your stock and VAT postings. Use **Payment Entry**
to then record paying that supplier (whether straight away, in full,
part-paid, or weeks later):

1. **Purchase → Payment Entry → New payment.**
2. Choose the **supplier**, which **bank/cash account** it's paid from,
   and the **amount**.
3. Save. This reduces that bank/cash account and clears down what you
   owe the supplier, and shows correctly on their Supplier Statement.
4. Open any payment to **Print / Export PDF** it.

So for an everyday cash purchase, the two-step process is: **Purchase
Invoice** (receives the stock, posts the payable and VAT) → **Payment
Entry** (settles it from cash/bank straight away). For a credit purchase
you'll pay later, just leave the second step until you actually pay.

### 7.4 Purchase Return Invoice

When you return goods to a supplier (e.g. defective items):

1. **Purchase → Purchase Return Invoice → New.**
2. Choose the supplier, location, and the returned line items.
3. Save. Stock is removed and the accounting entries are reversed.

---

## 8. Stock

*(Sidebar: Stock)*

- **Stock on Hand** — a live report of what you're holding, by item
  and location.
- **Stock Transfer** — move stock between your warehouse and outlet
  (or any two locations). No accounting impact (it's the same
  business, just moving between its own locations) but your stock
  records follow the goods.
- **Landed Cost Voucher** — if a cost (e.g. customs duty) arrives on
  its own invoice *after* the original purchase invoice was posted,
  use this to apportion that extra cost across the original
  purchase's items by value, so your stock valuation stays accurate.
- **Stock Reconciliation** — do a physical stock count and compare it
  to what the system thinks you have. Enter the counted quantity; the
  system posts the difference (a shortage or surplus) to a Stock
  Adjustment account, so your books match reality.

---

## 9. General Transactions

*(Sidebar: General)*

- **Expense Entry** — record and pay an expense in one step (e.g. you
  paid for something immediately out of the bank).
- **Expense Invoice** — record a bill you need to pay *later* (e.g. a
  utility bill). Post it when you receive the bill, then use the
  **Pay** action on the list page once you actually pay it. This
  keeps track of what you owe in the meantime.
- **Fund Transfer** — move money between your own bank/cash accounts
  (e.g. cash deposited into the bank).
- **Journal Entry** — a manual accounting entry for anything that
  doesn't fit one of the other forms (for accounts-savvy users; use
  with care, as it posts directly to the general ledger).
- **DC Book** (Delivery Challan) — record goods sent out to a customer
  *before* an invoice is raised (e.g. goods sent "on approval", or a
  sample). This reduces stock but has **no accounting impact** until
  you later mark it as invoiced (which creates the real sale) or
  returned (which brings the stock back).

---

## 10. Reports

*(Sidebar: Reports)*

- **Trial Balance** — the full list of every account and its balance;
  total debits must always equal total credits. Can be exported to
  Excel.
- **Profit & Loss** — your income, expenses, and net profit/loss for
  the period.
- **Balance Sheet** — your assets, liabilities and equity as at a
  point in time; assets must always equal liabilities + equity.
- **Customer Statement** / **Supplier Statement** — a running ledger
  of everything posted against one customer or supplier, with a
  running balance — useful for chasing payments or checking what you
  owe.
- **Bank/Cash Book** — everything that's gone through a particular
  bank or cash account.

If the Trial Balance or Balance Sheet ever show as "out of balance" or
"does not balance", something has gone wrong with a posting — this
should not normally happen, since every transaction form posts
balanced entries automatically; contact your system administrator.

---

## 11. Team / Users and roles

*(Admin only — sidebar: Team / Users)*

Add a teammate with their name, email, a password, and a **role**:

- **Admin** — full access to everything, including Startup, Company
  Profile, and Team/Users.
- **Accounts** — the general ledger side: expenses, expense invoices,
  fund transfers, journal entries, depositors/shareholders, chart of
  accounts, opening balances.
- **Sales** — sales invoices/returns/proforma, quotations, sales
  orders, receipts, and customers.
- **Warehouse** — purchase invoices/returns/orders, stock transfers,
  landed cost, stock reconciliation, items and suppliers.

Everyone, regardless of role, can view Reports. A user outside the
right role for an action simply won't be able to post that particular
transaction — the system will tell them it's not permitted.

You can deactivate a user (e.g. when someone leaves) from the same
page — they'll no longer be able to log in, but their historical
transactions stay in the system exactly as they were.

---

## 12. Day-to-day workflow examples

**A container of goods arrives from China:**
Purchase → Purchase Invoice → New (or convert an existing Purchase
Order) → choose supplier, location, currency/rate, line items,
transport/other charges → Save.

**A walk-in customer buys from the outlet:**
Sales → Sales Invoice → New → choose customer (or create one on the
fly under Master → Customer first), location = Retail Outlet, untick
credit, choose the till's bank/cash account, add items → Save.

**A customer wants a formal quote before committing, with an advance
payment:**
Sales → Proforma Invoice → New → once confirmed, open it and Convert
to Sales Invoice.

**You need to restock the outlet from the warehouse:**
Stock → Stock Transfer → New → from Main Warehouse to Retail Outlet.

**Month-end stock count finds a shortage:**
Stock → Stock Reconciliation → New → enter the counted quantity per
item → Save (the variance posts automatically).

**You want to see if the business made a profit this month:**
Reports → Profit & Loss.

---

## 13. Frequently asked questions / troubleshooting

**Q: I posted something and now the Trial Balance looks wrong — what
do I do?**
A: This shouldn't happen through normal use, since every form posts a
balanced entry. If you do see it, note down what you just did and
contact your administrator/developer before posting anything further.

**Q: Can I edit or delete a posted invoice?**
A: Posted transactions are not editable or deletable, by design — this
keeps your accounting trail intact. To correct a mistake, post the
opposite transaction (e.g. a Sales Return for a wrongly-entered Sales
Invoice) or a Journal Entry adjustment, and ask an Accounts/Admin user
for help if unsure.

**Q: I created a customer/supplier/item from the Startup page by
mistake — can I fix it?**
A: Yes — go to the relevant Master page (Customer, Supplier, Item) and
edit or deactivate it there; it behaves exactly like one created
directly from Masters.

**Q: What's the difference between a Quotation/Sales Order and a
Proforma Invoice?**
A: Both are "no accounting impact yet" documents, but a Quotation/
Sales Order is for a negotiation that hasn't been invoiced yet; a
Proforma Invoice is a formal pre-invoice document, often needed for an
advance payment or for shipping/customs purposes. Use whichever fits
how your customer works — both ultimately convert into a real Sales
Invoice.

**Q: What's the difference between a Purchase Order and a Purchase
Invoice?**
A: A Purchase Order records what you've ordered and are expecting — no
stock or accounting impact. A Purchase Invoice is the real purchase:
stock arrives and the accounting is posted. Convert a Purchase Order
into a Purchase Invoice once the goods actually arrive.

**Q: Why can't I post a particular transaction?**
A: Check your role (section 11) — some actions are restricted to
Admin, Accounts, Sales or Warehouse users. If you believe you should
have access, ask an Admin user to check your role under Team/Users.

**Q: Where do I update my business address/phone/financial year?**
A: Company Profile, in the sidebar (Admin only — see section 2).
