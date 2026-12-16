# One-day SIGMETRICS review

The revised draft is an evidence-backed review candidate. Submission readiness remains open. The threshold audit strengthens the systems result, but an intervention that changes the rate or duration of receive starvation would be needed for a causal capacity claim. A practical same-build crossover is supported for forecasting the two tested frame sizes only. The simplest modern ONVM adapter has yet to be benchmarked, concurrent Linux/NF performance is unmeasured, and the realistic workload evidence establishes correctness only. These gaps matter more than the historical KNI margin.

| Decisive question | Evidence-backed result |
|---|---|
| What limits the mixed-chain PDR? | Ingress receive-buffer unavailability is the dominant observed loss site in 13 archived failures. Root cause remains open. |
| When does transfer help? | 1.477× at 1024 B and 0.971× at 64 B in the tested same-build configurations. At 1.20 Mpps, 1024 B cache misses and latency improve while cycle cost changes by about −0.6%. |
| What is the strongest alternative? | The same-build copy switch is the strongest measured control. An ONVM PMD plus in-process mbuf adapter is a credible unmeasured alternative. The slower KNI case includes recirculation. |
| Can Linux coexist under load? | Driver retention and a narrow pass-through classifier are evidenced. Concurrent Linux performance and interference are open. |
| Does a real NF benefit? | Payload scan plus AES passed a 1,000-packet correctness fixture with 750 expected encrypted deliveries and 250 policy drops. Performance and working-set effects are open. |

The existing recovery trials support best-effort behavior for the tested trusted fail-stop cases. The local production-helper test reproduced a tag-clear/free ownership gap. Epoch/park handling, hung survivors, MP ring publication, the allocator and arbitrary NF operations have incomplete coverage. Keep known limitations prominent and avoid inferring uniqueness from balanced aggregate counts.

The registered H1/H2 model variants remain failed under the tested perturbations. H3 is a calibrated local model of intentionally saturated NF response, with maximum reported error 3.1%. It does not explain the ingress starvation mechanism or establish a predictive general model. The prior attempt that used low-load useful-work estimates undershot measured rates. The revised manuscript distinguishes useful activity and allocated versus active CPU budgets.

## Submission checks and public artifact plan

The SIGMETRICS 2027 winter registration deadline is **January 4, 2027 at 23:59 AoE** and the paper deadline is **January 11, 2027 at 23:59 AoE**. Technical content including tables and figures is limited to 20 pages in single-column `acmsmall`, with unrestricted references and optional appendix. The current PDF starts references on page 20. The CFP requires double anonymity, a reproducibility declaration, a Methods disclosure of AI use and, with listed exceptions, a qualified senior coauthor nomination. Check conflicts and any resubmission restrictions. A rejection normally triggers a 12-month bar from the initial submission; an explicit resubmit decision permits one of the next three deadlines. [Official SIGMETRICS 2027 CFP](https://www.sigmetrics.org/sigmetrics2027/pages/cfp.html)

The CFP links to the ACM authorship policy. The official policy page was inaccessible from the research browser during this pass; the CFP page and ACM conference explanations corroborate authorship responsibility and disclosure of research-related AI use. The revised Methods disclosure names Codex's role. Authors should verify the full linked policy, the disclosure and scientific claims before submission. [ACM policy link](https://www.acm.org/publications/policies/new-acm-policy-on-authorship) · [ACM IUI 2027 policy summary](https://iui.acm.org/2027/call-for-papers/)

For author approval after review, preserve code, exact baseline patches, build recipes, sanitized run configurations and per-run measurements in a versioned long-lived archive such as Zenodo. Record code and upstream licenses, commit IDs and SHA-256 manifests. Publish the compact audit, run-selection rules and scripts to regenerate the paper. Keep machine-specific trace dumps and archive identifiers that could deanonymize the submission in internal storage pending review. The current anonymous PDF does not link to a repository or use host paths. Authors should confirm that for any accompanying material and confirm the release commitment in the submission form.
