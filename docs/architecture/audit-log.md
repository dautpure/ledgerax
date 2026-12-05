# Audit log

`ledgerax.core.audit` records an `AuditEvent` for:

* every create, update and delete of `Account`, `Company`, `AccountUser`,
  `Membership`, `Contact` and `LedgerAccount` (via model signals; add models
  to `AUDITED_MODELS`);
* every ledger posting (`post`), invoice finalisation, bill approval and
  expense void;
* sign-in, sign-out and failed sign-in;
* demo-data generation and deletion.

Each event stores the actor, client IP (from the load balancer's
`X-Forwarded-For`), the object and its field values. Tenant events are
visible only inside their account (row-level security). Platform events
(failed sign-ins, deleted accounts) are visible only in the admin console.
The admin console shows the log read-only; nobody can edit or delete events
from the app.
