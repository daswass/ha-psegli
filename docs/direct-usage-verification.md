# Explicit secondary-user verification (app 2.4.17)

This diagnostic does not enable unattended login or change the HA integration.
Integration version remains 2.4.17. Primary /login, MFA and saved-SSO endpoints
are unchanged. Deploy only after normal review/merge approval.

POST /verify/direct-usage accepts username and password in a private JSON body.
Use an explicitly authorized usage-only MySmartEnergy account. Use protected
local/Ingress transport; never put credentials in URLs, shell arguments, logs,
issues or chat. The existing app network exposure/authentication policy is not
changed by this endpoint. Treat native browser profiles as credentials.

One request performs one ordinary direct MySmartEnergy Login button activation,
with Remember Me checked. It observes the normal /Home/Login POST/response and
waits boundedly for navigation. It never invokes a CAPTCHA callback, submits a
form through JavaScript, solves a challenge, selects an MFA factor, requests a
code, or falls back to the primary-account IdP. Visible challenges/verification
require human action. A button activation without its normal response is
submission_incomplete, not proof of an invalid password.

Success additionally requires a fresh trusted /Dashboard/ChartData response with
actual Meter column/areaspline observations with plausible millisecond timestamps
and finite numeric usage values, matching the existing integration chart schema.
HTTP 200, cookies and a dashboard shell
alone are not sufficient. The response contains fixed status/boolean diagnostics,
not cookies, account identifiers, page text or full URLs.

Direct-only persistent profiles are scoped by normalized account hash under
/data/direct-verification, separate from primary /data/sessions state. Browser
resources close after each request. A later explicitly requested check may find
saved_session_verified without another credential submission. There are no new
timers, retries, keepalives, integration credential updates or automatic jobs.
Shared app authentication locking rejects this diagnostic while other auth or
pending primary MFA is active.

Statuses include verified, saved_session_verified, human_action_required,
credentials_rejected, submission_incomplete, authentication_incomplete,
protected_data_unavailable, unexpected_location and verification_error.
No status demonstrates indefinite unattended operation. A successful login on
the deployed HA host proves only that particular protected-data check.

Official references (provider login behavior remains unverified on the HA host):
- https://www.psegliny.com/en/myaccount/serviceandrates/MySmartEnergy documents
  Connect User / Usage Data, independent credentials and sharing durations.
- https://mysmartenergy.psegliny.com/ publicly offers Remember Me and normal
  direct login. It does not publish an unattended renewal guarantee.

Offline fixtures must run without real credentials or provider traffic. The
selector-level HTML fixture uses BeautifulSoup4/SoupSieve (test dependencies).
Live
verification is a separate explicitly authorized, bounded operation after merge.
