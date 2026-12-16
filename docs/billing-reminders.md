# Subscription expiry reminders

Tenants renew Kinyo plans manually. The dashboard shows the end date and displays a warning during the final 30 days. The backend can email the store owner 30, 7, and 1 day before the end date.

## Enable scheduled emails

1. Set `RESEND_API_KEY` and a verified `EMAIL_FROM` address so the backend can deliver mail.
2. Set `CRON_SECRET` to a long, random value in the backend environment. Keep it private.
3. Configure the hosting provider's scheduler to call this endpoint once a day, preferably around 09:00 Nepal time:

   `GET https://<api-host>/v1/internal/billing-reminders`

   Send this header:

   `Authorization: Bearer <CRON_SECRET>`

The endpoint sends each reminder only once for a given subscription end date. If the email service reports a failure, the reminder remains eligible on the next daily run. Each successful renewal sets a new end date, which starts a new reminder sequence. It also runs configured Discord daily and weekly store reports; see [discord-integration.md](discord-integration.md).

On Vercel, `vercel.json` schedules this endpoint daily at 03:15 UTC (09:00 Nepal time). Vercel sends `Authorization: Bearer <CRON_SECRET>` itself once `CRON_SECRET` is set in the project's environment variables. On another host, configure its scheduler to make the same call.
