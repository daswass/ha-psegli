# Changelog

## 2.4.9

- Stop unattended login/MFA on startup and half-hour updates; retain manual recovery.
- Keep pending verification idempotent and serialize browser authentication.
- Retain validated Playwright identity privately and try saved SSO before credentials.
- Honor rotated/deleted scoped cookies and preserve validated session state on restart.
- Apply options cookies to the running client; cancel per-entry background tasks.
- Preserve measured chart series and declare recorder energy unit metadata.
- Remove authentication secrets from diagnostics.

### Release / deployment

After merging, create GitHub release/tag v2.4.9 for HACS. Both the integration
manifest and Supervisor app metadata use 2.4.9. Refresh the Supervisor app store
and update the PSEG app: its Dockerfile builds/copies the versioned source, so an
integration-only update cannot activate browser-state persistence. Update both
components, then restart Core once for the Python code. Keep /data private.

One explicit login/MFA may be needed to establish retained browser state. Verify
saved-session reuse across an app restart before claiming end-to-end persistence.
PSEG may still require MFA; no OAuth refresh-token exchange is implemented.
