"""Fixed assets: the asset register, yearly depreciation and the small-investment deduction (KIA).

A company keeps one row per business asset it bought: what it cost, when it
was bought, how many years it lasts and what it is worth at the end. From
that register Ledgerax works out the straight-line depreciation of each
financial year and books it in one entry at the year end (4800 depreciation
to the asset accounts), and adds up the investments that qualify for the
kleinschaligheidsinvesteringsaftrek (KIA), a tax deduction for small
businesses in both income tax and Vpb. Buying the asset itself is booked as
usual, on a bill or expense, on the asset account.
"""
