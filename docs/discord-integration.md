# Store Discord notifications

Each store can connect its own Discord webhook URLs from **Integrations → Discord**. No Discord URL belongs in `.env` or frontend configuration.

The store owner can set up five independent destinations:

- **Basic:** subscription expiry reminders sent 30, 7, and 1 day before the plan ends.
- **Orders:** new order number, total, store name, and selected payment method.
- **Payments:** confirmation after a Khalti payment is verified as paid.
- **System alerts:** Khalti checkout start and payment verification problems.
- **Reports:** daily store performance and an optional weekly strategy summary.

Create a Discord webhook for each destination channel, paste its URL into the matching section, and use **Send test** to verify it. Disconnecting a section stops future messages to that webhook.

Webhook URLs are accepted only for HTTPS Discord webhook endpoints and encrypted in the tenant record using `PAYMENT_SECRETS_KEY`. The API returns connection status only; it never returns a saved URL. Tenant owners can manage their own store's destinations.

## Scheduled reports

Enable daily reports, weekly reports, or both in the Reports section. The protected `/v1/internal/billing-reminders` endpoint now handles these reports along with subscription reminders. Run it daily around 08:00 Nepal time:

- Daily reports cover the previous Nepal calendar day.
- Weekly reports cover Monday through Sunday and are sent on Monday.
- Reports include orders, non-cancelled order value, units sold, cancellations, average order value, paid order value, payment mix, change from the prior period, and leading products.
- The first daily report starts after the Reports webhook is configured; the first weekly report covers a full week after weekly delivery is enabled.

The endpoint uses `CRON_SECRET` and stores a delivery cursor per store. Failed sends are retried; if scheduled runs were missed, it catches up to seven daily or four weekly periods per invocation.
