# Account suspension

Admins suspend an account in `/admin` → Users → **Suspend**. It is reversible (**Lift suspension**) and
deletes nothing the person made.

| What | While suspended |
| --- | --- |
| Browser and app sessions | Deleted at once |
| Sign-in, password reset, email link | No new session: 403 `ACCOUNT_SUSPENDED` (`lib/auth.ts`, after the password check) |
| API keys and connected apps (MCP) | 403 `ACCOUNT_SUSPENDED` (`auth_headers.py`); they work again once lifted |
| Scheduled and queued social posts | Cancelled, and stay cancelled after lifting. Posts in someone else's team still go out |
| Live clipping, agent jobs | Paused until lifted |
| Jobs already rendering | Finish |

Admins can't be suspended (remove admin access first). Neither can anyone whose Stripe or App Store
subscription is still renewing, since they would keep paying: cancel it first.

With "Email them" ticked, the person gets one email per suspension (`suspension_email_service.py`), with
support as the reply address. The internal note is never sent. If the email fails, the account is still
suspended and the panel says so.

Stored on `users`: `suspended_at`, `suspended_by`, `suspension_reason`, `suspension_notified_at`. The
transaction is `frontend/src/server/account-suspension.ts`; the route is
`POST /api/admin/users/{id}/suspension` with `{"suspended": true, "reason"?, "notify"?}`.
