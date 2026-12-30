# Custom plans

A custom plan is Creator with its own monthly price and minutes, for one account. An admin sets the two
numbers and gets a code. The person enters it in Settings and pays in Stripe.

Everything else is Creator's: 1080p, scheduling, live clipping, and the same limit on the length of one
video. A larger allowance does not raise that limit.

## Offer one

1. In `/admin`, open the account in the Users panel.
2. Under **Custom plan**, enter the price per month in USD and the minutes per month, then **Create code**.
3. Send the code (`SUPO-XXXX-XXXX`) to the customer. SupoClip does not email it.

The code works once, only for that account, and until you revoke it. An account has one open offer at a time:
to change the price or minutes, revoke it and create another. **Revoke** also closes a checkout the customer
has open. It does nothing to a plan that is already paid; cancel that subscription in Stripe.

## Redeem one

The customer opens **Settings → Plan & billing → Have a custom plan code?** and enters it.

| Their account | What happens |
| --- | --- |
| No subscription | Stripe Checkout at the agreed price. No sale or creator discount applies. |
| Pro or Creator through Stripe | Stripe asks them to confirm the change. Unused time is credited, a new month starts that day, and the new price is charged. |
| Subscription with a discount | Refused, nothing charged. Stripe keeps a discount across the change, which would lower the agreed price. Remove the discount in Stripe, then they enter the code again. |
| Subscription through the App Store | Refused, like any other web checkout. They cancel in the App Store first. |
| Payment overdue | The code field is hidden until they've paid. |

The minutes change when Stripe says the invoice is paid. If the card is declined, they keep the plan they had
and the offer stays open. Cancelling ends the custom plan at the end of the month; coming back needs a new offer.

## How it works

- `custom_plans` holds the offers. A partial unique index allows one open offer per account.
- The Stripe price is made when the code is first used, as its own product, with the tax settings of the monthly
  Creator price. Its ID is saved before a checkout exists, so a webhook can always find the plan behind a payment.
- To the rest of the app the person has the `scale` plan, so every feature check is unchanged.
  `users.custom_minute_limit` holds the allowance. The Stripe sync writes it together with `plan`, and
  `BillingService` uses it only for `scale` through Stripe. The billing summary adds `custom_plan: true`.
- Any custom plan counts as higher than standard Creator, so moving to one waits for payment
  (`stripe-subscription-sync.ts`).
- A creator who brought the customer earns commission on a custom plan as on any other.

Code: `frontend/src/server/custom-plans.ts`, `api/admin/users/[id]/custom-plan`, `api/billing/checkout`.
It needs the Stripe variables the hosted plans already use, and nothing new. Self-hosted installs don't have it.

## Release

Run the database migration first, then update the API, every worker and the frontend before creating an offer.
A worker on the old release still counts 1,500 minutes.
