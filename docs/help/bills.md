# Bills

*Purchases → Bills* holds invoices you receive from suppliers and pay by
bank transfer.

1. **New bill**: the supplier, their invoice number and the date on their
   invoice. Ledgerax refuses the same supplier number twice.
2. Add a line per cost: description, the cost account, VAT rate and the
   amount **excluding VAT**. Picking a **product or service** fills these in;
   picking a cost account moves the VAT to that account's usual rate (meals
   at 9%, insurance without VAT). You can change each value on the line.
   VAT is calculated per line.
3. **Save draft** or **Save and approve**.

Approving posts the bill: costs and input VAT (voorbelasting) against
accounts payable, in the VAT quarter of the bill date.

For a supplier in another EU country, use *Purchase from EU business,
reverse charge*: the bill has no VAT to pay, and Ledgerax declares the 21%
VAT (box 4b) and deducts it again (box 5b) for you.

**Record payment** books the payment from the bank once you've paid. In
phase 3 bank matching does this automatically.
