# BMBooks Performance Baseline

## 2026-06-12 (real production, incognito)
| Metric | Value |
|--------|-------|
| Performance score | 81 |
| LCP | 4.0s |
| TBT | 50ms |
| CLS | 0 |
| FCP | 2.0s |
| DOM size | 5,846 |

## 2026-09-09 (PageSpeed Insights, CrUX field data — Aug 10–Sep 6, 2026 rolling window)
Not directly comparable to the entry above — field data from real Chrome users over a 28-day window, not a single Lighthouse lab run. No Performance score, TBT, or DOM size available from this source.

| Metric | Mobile | Desktop |
|--------|--------|---------|
| Core Web Vitals | Passed | **Failed** |
| LCP | 2.4s (Good) | 2.8s (Needs Improvement) |
| FCP | 2.4s (Good) | 2.4s (Good) |
| CLS | 0 (Good) | 0.28 (Poor) |
| TTFB | 2.2s (Poor) | 2.0s (Poor) |

**Open issue:** desktop is failing Core Web Vitals — CLS at 0.28 (layout shift) is the main driver. TTFB is poor on both mobile and desktop, consistent with the shared-hosting strain noted in the March/May 2026 notes. Not yet diagnosed.

## 2026-11-25 (CrUX origin field data, 27 Oct – 23 Nov 2026, p75) — WordPress pre-migration baseline
Captured during the SEO audit, before LiteSpeed page cache was re-enabled (26 Nov). Compare ~4 weeks after Shopify go-live.

| Metric | Value | Rating |
|--------|-------|--------|
| TTFB | 3.6s | Poor (56% of visits poor) |
| FCP | 3.5s | Poor |
| LCP | 4.0s | Needs Improvement — fails Core Web Vitals |
| INP | 79ms | Good |
| CLS | 0.03 | Good |

PSI lab, homepage mobile: Performance 77, LCP 3.5s, CLS 0.15. Root cause: server response time. After cache re-enabled (26 Nov, lab curl): homepage TTFB 12.1s miss → 0.03s hit; Fiction category 32.3s → 0.04s.
