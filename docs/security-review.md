# Security review

This file records the pre-release source assessment. Production commissioning and the complete ASVS Level 2 audit remain release gates.

| Area | Evidence | Status |
| --- | --- | --- |
| Access control and OAuth | Fixture tests exercise missing browser identity, cross-origin form submissions, wrong token issuer or audience, expired tokens, scope checks, and owner-filtered records. | Source controls tested. Hosted sign-in and proxy header replacement require live verification. |
| Untrusted web content | Question searches retain the workflow origin allowlist. Direct links use a credential-free fetcher that validates every redirect, rejects private or reserved addresses, pins the public IP used for the connection, and limits response size and duration. | Source tests cover mixed DNS answers, redirects, IP pinning, and extraction of plain text. The lab deployment applies a separate egress policy to the fetcher. |
| LLM output and data handling | Provider requests contain bounded question and source text. Tests verify citation identifiers, escaped template and Markdown output, provider routing preferences, and disabled OpenAI response storage. | Fixture evidence recorded. Confirm both providers and n8n execution retention live. |
| Resource use | Tests verify concurrent duplicate submissions, quota, interruption detection and SQLite restore. The memory check runs 100 fixture jobs against a 32 MiB post-warm-up RSS drift budget. | Local evidence. A live WebDAV smoke passed with a dedicated account. Verify application export, pod memory, and an actual backup restore before release. |
| Supply chain | Review the exact commit, scan history for key material and credentials, audit dependencies, and scan the built image for high and critical findings. | Required for the release revision. |

Review against [OWASP ASVS 5.0](https://asvs.owasp.org/) and the [OWASP GenAI Top 10](https://genai.owasp.org/llm-top-10/). Keep sensitive evidence in the private deployment tracker.
