#!/bin/sh
# One-time step (about 1 minute): turns on the free GitHub timer that wakes the system every 15 minutes in market hours.
set -e
cd "$(dirname "$0")"
gh auth refresh -h github.com -s workflow          # approve in the browser when asked
vercel env pull .env.prod --environment production --yes >/dev/null
CRON=$(grep '^CRON_SECRET=' .env.prod | cut -d= -f2- | tr -d '"')
printf %s "$CRON" | gh secret set CRON_SECRET --repo chaitraapte/anchorline-pilot
printf %s "https://anchorline-pilot-roan.vercel.app" | gh secret set APP_URL --repo chaitraapte/anchorline-pilot
rm -f .env.prod
mkdir -p .github/workflows && cp timer/timer.yml .github/workflows/timer.yml
git add .github && git commit -m "Add timer workflow" && git push
echo "Done. Open the repo's Actions tab and click 'timer' -> Run workflow to test."
