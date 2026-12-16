01M9XWWGGDVSMAKWTAB0WBQBDT

CrustTrace checkpoint for commit d6f32f1 (Entire session f94102a4-5e71-4fee-8881-80c4d83990bb): Reddit in the collector.

Decision: collect complaints from both X and Reddit through AIsa, not X alone. search_reddit maps Reddit results to the same Post shape as X posts (platform "reddit", author stored only as a short hash). search_social runs both searches together, interleaves the results, and keeps working if one source fails, so a Reddit outage does not stop incident detection.
