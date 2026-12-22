# Evidence viewer (post-rc3 source proposal)

Design thesis: a quiet paper-toned evidence workbench inside a dark technical frame. Use one restrained pointer/accent color, compact source references, explicit connection and snapshot context, no fabricated metrics or claims of live runtime observation. This is the optional viewer, not a new conversational model or a production-security claim.

The UI preserves the existing authorized HTTP paths, source excerpts permission, separate human review and static SQL analysis. Connection/application/analysis changes immediately clear old source content, query text, coverage, review and graph state. An aborted or late response cannot repaint the old scope. Partial snapshots are labeled, denied access requires a reconnect, and empty/loading states are explicit. Graph nodes support Enter and Space and an equivalent text list; coverage/SQL-inventory pagination is explicit, while overview limitations remain visible. No external fonts, scripts, images, model calls or new application dependencies.

Suggested design principles came from the user-selected public MengTo/Skills references (MIT, source revision e822e1e038c94172ed35ecf986c81249795bb7a8): no-ai-design-slop, operational-enterprise-ai, and light-mode-paper-technical. Only design guidance was used; original implementation, no copied code, brand, layout or assets.

## Reproduce acceptance

- `node scripts/verify_viewer_state.mjs`: no-network synthetic DOM/API state regression that runs the actual viewer script. Tests partial/ready context, source details, late search response from previous scope, no-snapshot app, clearing data/excerpts/SQL, denied identity and no persistent client fetch cache/cookies. This is not a browser or server integration result.
- `python scripts/verify_viewer.py`: optional actual local Starlette/uvicorn engine + Playwright browser, synthetic source fixture and token only. Includes scope clearing, keyboard node detail, mobile 320/390px clipping, separate human review, static SQL and evidence. Requires installed project dependencies and an installed browser; no model or customer data. Screenshots/results are local only.

Local development qualification at this proposal: Node syntax and the synthetic state harness passed. Actual browser qualification is pending because the selected host lacks the Chromium executable and the default Python environment lacks SQLAlchemy; Playwright profile creation also hit read-only temporary storage. No visual, accessibility-conformance or actual HTTP/browser pass is claimed. Do not promote this change into the already reviewed rc3 release source; independently qualify a later source revision.
