# tCF-data

This repository stores UVA course listings for theCourseForum. It calls SIS. The website does not.

`fetch_page.py` requests every class-search page for one term and writes `data/<year>_<season>.csv`. The term is the SIS code: `1`, the two-digit year, then a season digit (`8` fall, `6` summer, `2` spring, `1` january). Fall 2026 is `1268`, and that file is `data/2026_fall.csv`.

```bash
python fetch_page.py
python fetch_page.py 1268
```

With no argument, the script fetches whichever semester has started by today's date, then every later term the registrar has published. The registrar publishes January and spring on the second Friday of October (October 10, 2025 and October 9, 2026), and summer and fall on the second Friday of March (March 13, 2026). On December 1, 2026 the script fetches `1268`, `1271`, and `1272`. Before a term's publish date, SIS holds a copy of the previous year's schedule for it, so that term is not fetched. A published term with no sections in SIS is skipped. Today's term must have sections. Fall, January, and spring starts through Spring 2030 come from the [registrar academic calendar](https://registrar.virginia.edu/calendar/academic). Summers after 2027, and every season after Spring 2030, use January 2, January 15, May 18, and August 25. Pass a term to fetch only that one.

The file uses the same columns as `load_semester` (mnemonic, number, instructors, meeting times, enrollment, description, disciplines, cost). Known attribute codes fill Disciplines and Cost. An unknown code is read from ClassDetails, one section at a time. The daily run does not fetch descriptions, and a blank description does not replace one already in the file. Pass `--descriptions` to update every course from SIS. A blank result is not written, so the stored description stays. Class-search pages are requested one at a time. The script writes files only after every request for every term succeeds. A blank description, discipline, or cost leaves the previous value in the file.

## GitHub Action

**Update course data** runs on the schedule in `.github/workflows/update-data.yml`, and when someone starts it from the Actions tab. The cron line runs once a day at 07:30 UTC. Edit that line to change the time. A scheduled run fetches today's term and every later published term, and does not fetch descriptions. A manual run can pass a single term, and can turn on descriptions to refresh every catalog description. A blank result is left unchanged. The job commits only the `data/<year>_<season>.csv` files that changed, in one commit.

## Grade data

`fetch_grade_data.py` reads UVA's [FOIA grade distribution app](https://ira.virginia.edu/university-data-home/grade-distribution-last-5-years) and writes `data/grade_data/<year>_<season>.csv`.

```bash
uv run python fetch_grade_data.py
uv run python fetch_grade_data.py 2026_spring
uv run python fetch_grade_data.py --compare
uv run python fetch_grade_data.py 2026_spring --force
```

With no argument, the script fetches every term in the app and updates each file to match, because UVA can add or correct grades after a term first appears. Terms UVA no longer lists are left alone. Pass a term to fetch only that one. `--compare` prints the differences and writes nothing.

A file is kept as it is, with a warning, when UVA returns no grades for the term or when 5% or more of the sections in the file, or of those with grades, are missing from UVA's data. Pass a term with `--force` to accept the loss. If a term fails to load, the others are still updated and the job is marked as failed. Older versions of every file are in the Git history.

Instructor names come from the term's course file, because UVA's app uses legal names. When a section lists several instructors, the script picks the one closest to UVA's primary instructor. If neither source has a name, the name already in the file is kept.

**Update grade data** (`.github/workflows/update-grade-data.yml`) runs the script once a day at 08:00 UTC, commits any changed files, and deploys the site.

## Static site

Every CSV under `data/` except `data/grade_data/test/` is published to a static site on S3 behind CloudFront. `scripts/build_site.py` writes the site into `_site/` as plain HTML and text, so tools that do not run JavaScript can read it:

- `data/<year>_<season>.csv` and `data/course_data/` are both published under `data/course_data/`. The current terms stay at the top of `data/` in this repository because `fetch_course_csv` in theCourseForum2 downloads them from there.
- `index.html` lists every file, newest term first. `llms.txt` gives the URL patterns, the terms and what each column means. `manifest.json` lists the whole-term files and their sizes. `sitemap.xml` lists the pages, and `robots.txt` (from `site/`) points to it. `site/style.css` is the shared stylesheet.

Run `python scripts/build_site.py` to build into `_site/`.

`.github/workflows/deploy.yml` builds, syncs to S3, and invalidates CloudFront. It runs on a push to `main` that touches `data/`, `site/`, or the build script. The daily **Update course data** run calls it after committing, because a push made with `GITHUB_TOKEN` does not start other workflows.

### Infrastructure

`infra/` is OpenTofu. It creates a private S3 bucket, a CloudFront distribution with origin access control served at `data.course.forum`, a GitHub OIDC provider, and a deploy role limited to this repo's `main` branch. The certificate validation and alias records go in the `course.forum` zone in the Route 53 account (011713309463), through the `tcf-data-dns` role.

`infra/bootstrap/` creates `tcf-data-deployer` in the opendata account (852302874134). Only the AdministratorAccess SSO role in that account can assume it. It has `PowerUserAccess` plus the IAM permissions the site stack needs. Apply it once with an opendata AdministratorAccess profile:

```bash
cd infra/bootstrap
tofu init
AWS_PROFILE=<opendata-admin-profile> tofu apply
```

`tcf-data-dns` lives in the Route 53 account and is defined in the `dns/` module of `thecourseforum/infra`. It trusts only `tcf-data-deployer`, so apply it there after the bootstrap.

Then apply the site stack with the same profile. OpenTofu assumes `tcf-data-deployer`, and from it `tcf-data-dns` for the Route 53 records:

```bash
cd infra
tofu init
AWS_PROFILE=<opendata-admin-profile> tofu apply
```

If the AWS account already has a GitHub OIDC provider (`token.actions.githubusercontent.com`), run `tofu apply -var create_oidc_provider=false` to use it instead of creating one.

Then set these repository variables (Settings, Secrets and variables, Actions, Variables) from the outputs: `AWS_DEPLOY_ROLE_ARN` (`deploy_role_arn`), `AWS_REGION` (`region`), `SITE_BUCKET` (`bucket`), `CLOUDFRONT_DISTRIBUTION_ID` (`distribution_id`). State is local until a backend is configured.
