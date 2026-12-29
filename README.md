# waste-calendar

Publishes a [Recycle Coach](https://recyclecoach.com) pickup schedule as a calendar
feed that Google Calendar can subscribe to. Python standard library only.

## Run locally

Look up the zone for an address once, then export using only the zone:

```sh
python3 waste_calendar.py find-zone --street "123 Main St" --city "Your City" --state XX > .env
set -a; source .env; set +a
python3 waste_calendar.py export
```

Add `--include-events` to `export` to include city events such as drop-off days.

## Published feed

`.github/workflows/publish.yml` refreshes `public/waste-calendar.ics` monthly and deploys
it to GitHub Pages. It needs the four values from `.env` as repository secrets
(`gh secret set -f .env`), and never needs an address.

To refresh right away: `gh workflow run publish.yml`

If the city redraws its zones, run `find-zone` again and update the secrets.

The API is undocumented and may change without notice.
