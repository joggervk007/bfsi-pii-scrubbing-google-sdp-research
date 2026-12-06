# BFSI Google SDP Prototype

Separate Google Sensitive Data Protection route for the dissertation prototype.
It inspects document text with Google SDP, adds custom BFSI infoTypes, generates
synthetic substitutes locally, and can write a layout-preserving scrubbed PDF.

## Setup

Use Application Default Credentials or a service account JSON file.

```powershell
$env:GOOGLE_CLOUD_PROJECT="your-project-id"
$env:GOOGLE_APPLICATION_CREDENTIALS="C:\path\to\service-account.json"
```

If you use `gcloud auth application-default login`, `GOOGLE_APPLICATION_CREDENTIALS`
is not required.

## Smoke Test

```powershell
python .\bfsi_google_sdp\src\bfsi_google_sdp\cli.py inspect-text .\sample.txt --project-id $env:GOOGLE_CLOUD_PROJECT
```

## Scrub The Sample PDF

```powershell
python .\bfsi_google_sdp\src\bfsi_google_sdp\cli.py scrub-pdf "<input-file>" --project-id $env:GOOGLE_CLOUD_PROJECT --output .\bfsi_google_sdp\out\GENERALMILLS_2018_10K_google_sdp_scrubbed.pdf --report-json .\bfsi_google_sdp\out\GENERALMILLS_2018_10K_google_sdp_report.json
```

## Evaluate Against Ground Truth

```powershell
python .\bfsi_google_sdp\src\bfsi_google_sdp\cli.py evaluate-pdf "<input-file>" "<input-file>" --project-id $env:GOOGLE_CLOUD_PROJECT --document-filename GENERALMILLS_2018_10K.pdf --output-json .\bfsi_google_sdp\out\GENERALMILLS_2018_10K_google_sdp_eval.json
```

## Launch Browser UI

```powershell
$env:GOOGLE_CLOUD_PROJECT="your-project-id"
$env:GOOGLE_APPLICATION_CREDENTIALS="C:\path\to\service-account.json"
python .\bfsi_google_sdp\src\bfsi_google_sdp\web_app.py
```

Then open `http://127.0.0.1:8770`. The UI accepts PDF uploads, runs live
Google Sensitive Data Protection inspection, shows detected values with infoType,
entity type, confidence, replacement value, replacement status, and provides
downloads for the scrubbed PDF and JSON report.
New uploads also provide a **Download Google SDP Raw Response** button. This
downloads the complete API responses as JSON, grouped by PDF page, captured
before local filtering. Each page includes raw and processed finding counts.
Older results do not have raw responses; upload the document again to capture them.
The sensitivity selector defaults to `VERY_UNLIKELY` (highest recall); select
`POSSIBLE` to compare with the earlier balanced setting. Higher recall can add
false positives. After SDP detection, other exact whole-value occurrences are
matched across all pages and labeled `local-exact-match`, without a Google
confidence score. These additions do not alter the raw response download or
count as Google detections. Python inspection callers retain `POSSIBLE` by default.

The UI also records local estimated usage in `out/pricing.sqlite3`. The estimate
uses Google Sensitive Data Protection content inspection pricing for
`projects.content.inspect`: first 1 GiB per month free, then $3/GiB from 1 GiB
to 1 TiB, then $2/GiB above 1 TiB, with a 1 KB minimum per content inspect
request. Pricing source: https://cloud.google.com/sensitive-data-protection/pricing

## Notes

- Ground-truth comparison counts full and partial matches as Found when page and
  entity type agree. The Match Type column and partial-match count retain the
  distinction. This scoring policy does not imply complete PII replacement.
- The inspection request enables ten built-in infoTypes, including
  `US_SOCIAL_SECURITY_NUMBER`, and five custom BFSI regex detectors. SSNs map to
  the `SSN` entity and retain their digit grouping in synthetic replacements.
- Physical addresses use `STREET_ADDRESS` and `LOCATION`. Both map to `ADDRESS`;
  `LOCATION` also identifies standalone cities and countries.
- Google SDP performs detection only in this prototype.
- Synthetic substitution and format validation are local research code.
- Email and URL substitutes preserve similar formatting without `.test` domains
  or fixed placeholder addresses. Public email providers are retained; private
  domains, URL hosts, and URL path identifiers are substituted locally.
- Each upload or PDF scrub uses a fresh random seed, keeping repeated values
  consistent within that run. Python callers can pass an explicit `seed` to
  reproduce replacements across runs.
- PDF scrubbing uses PyMuPDF redaction annotations, then draws replacement text
  inside the original bounding boxes, reducing font size and horizontally
  compressing complete replacements as needed. Inline text is replaced rather
  than skipped; overlapping placements are rendered together. Text that cannot
  be located is still reported as unmatched.
- For scanned PDFs, add an OCR step before calling `inspect-text` or `scrub-pdf`.
