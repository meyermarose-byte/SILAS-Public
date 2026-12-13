# Security and privacy

Keep `.env`, provider keys, voice references, local memory databases, pairing tokens, TLS private keys, browser profiles, diagnostics and backups out of Git. The mobile companion is intended for trusted local networks; do not expose it directly to the internet. Provider requests transmit audio/text as needed; review their privacy policies. Optional field logs and persistent memory can contain sensitive data.

Before each public milestone, export a fresh source snapshot without `.git`, review configuration and fixtures, scan for secrets and personal identifiers, verify third-party asset permissions, and test with separate credentials and app data. Rotate any credentials previously exposed. Report issues privately to the maintainer; avoid posting secrets in public issues.
