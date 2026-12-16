#!/bin/sh
# Gives the GitHub timer the system's address and its private timer key (copied from Vercel, never printed).
set -e
cd "$(dirname "$0")"
vercel env pull .env.prod --environment production --yes >/dev/null
CRON=$(grep '^CRON_SECRET=' .env.prod | cut -d= -f2- | tr -d '"')
printf %s "$CRON" | gh secret set CRON_SECRET --repo chaitraapte/anchorline-pilot
printf %s "https://anchorline-pilot-roan.vercel.app" | gh secret set APP_URL --repo chaitraapte/anchorline-pilot
rm -f .env.prod
echo "Timer secrets set."
