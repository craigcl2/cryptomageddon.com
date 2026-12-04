# cryptomageddon.com

A static news page about Q-Day and the move to post-quantum cryptography.
Every 3 hours a GitHub Actions job runs `build.py`. The script pulls headlines from public RSS/Atom
feeds, keeps the ones that are on topic and builds a single page. The page is then deployed to
Cloudflare Pages. The script uses only the Python standard library, so there is nothing to install.

```
build.py                 the generator
config/site.json         title, tagline, keywords, limits, for-sale contact
config/feeds.json        the feeds ("filter": true = keep only items matching the keywords)
data/timeline.json       "The road to Q-Day" milestones (hand-kept)
data/countdowns.json     the yellow deadline clock (first entry is the big one)
data/chains.json         "Are blockchains ready?" table (hand-kept)
templates/               page.html, style.css, script.js
static/                  copied as-is: favicon, robots.txt, Cloudflare _headers
tests/                   unit tests + offline feed fixtures
.github/workflows/       scheduled build and deploy
```

## One-time setup (about 20 minutes)

1. **Create a GitHub repo.** A private repo is the better choice: GitHub pauses scheduled workflows on
   *public* repos after 60 days with no commits. The job takes about a minute per run, which fits within
   the free Actions minutes. Push these files to the `main` branch.

2. **Get your Cloudflare details.** In the Cloudflare dashboard:
   - Copy your **Account ID** (shown on the account home page and on Workers & Pages).
   - Go to *My Profile → API Tokens → Create Token → Create Custom Token*. Give it one permission,
     **Account → Cloudflare Pages → Edit**, then create it and copy the token.

3. **Add two repo secrets.** In GitHub, go to *Settings → Secrets and variables → Actions → New repository secret*:
   - `CLOUDFLARE_API_TOKEN` = the token
   - `CLOUDFLARE_ACCOUNT_ID` = the account ID

4. **Run it once by hand.** Go to *Actions → Build and deploy → Run workflow*. The first run creates the
   Pages project and deploys it. The site is then live at `cryptomageddon.pages.dev` (Cloudflare
   adds a suffix if that name is taken; the run log shows the URL).

5. **Point the domain at it.** Go to *Workers & Pages → cryptomageddon → Custom domains* and add
   `cryptomageddon.com`, then `www.cryptomageddon.com`. For the bare domain, Cloudflare must run the domain's DNS:
   add the domain to Cloudflare (Free plan is fine) and switch the nameservers at your registrar
   to the two Cloudflare gives you. You can also transfer the registration to Cloudflare Registrar,
   but you don't have to.

6. **Optional but worth it for the sale:** turn on Cloudflare **Web Analytics** for the Pages project.
   It's free, uses no cookies, and gives you traffic numbers to show buyers. The CSP in `static/_headers`
   already allows its script.

7. **When you're ready to sell,** put your email in `"sale_contact"` (or a Sedo/Afternic listing URL in
   `"sale_url"`) in `config/site.json`. A one-line "available for acquisition" notice then appears in the footer.
   It stays hidden while both fields are empty.

## Day-to-day

- Headlines update themselves. A feed that fails is skipped for that run and logged. If *every*
  feed fails, the build stops and the previous version stays online instead of showing an empty page.
- To add a milestone, change a deadline or update the blockchain table, edit the JSON in `data/`
  and commit. Every push to `main` redeploys within about a minute.
- To add a feed, add an entry to `config/feeds.json`. Use `"filter": true` for general security or crypto
  feeds so only quantum/PQC items get through.
- On December 2, 2026, I confirmed that the Cloudflare, PostQuantum.com, IACR ePrint and Quantum Insider
  feeds were live and well-formed. The others are standard feed URLs; check the first run's log
  (`name: N items` or `! name: error`).

## Running it locally

```
python3 build.py                      # live build into dist/
python3 -m http.server -d dist 8000   # then open http://localhost:8000
python3 build.py --offline --max-age-days 400   # build from tests/fixtures, no network
python3 -m unittest discover -s tests -v
```

## Notes

- The page shows only each headline, its source and a link to the original. It never copies article text,
  which keeps the aggregator on the safe side of publishers' rights.
- Feed text is HTML-escaped. Only `http(s)` links are allowed, and tracking parameters (`utm_*` and similar) are removed.
- Fonts (Big Shoulders Display, Public Sans) load from Google Fonts. If they're blocked, the page
  falls back to system fonts and still works.
