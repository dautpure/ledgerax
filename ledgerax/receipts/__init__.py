"""Receipt inbox: receipts and supplier invoices waiting to be booked.

Files come in by upload or the phone camera, are stored as proof right away,
and are read automatically: an e-invoice (UBL) inside the file exactly, any
other file by AI (Claude on Amazon Bedrock). The user checks the prefilled
expense or bill and presses Book; nothing is booked without that press.
"""
