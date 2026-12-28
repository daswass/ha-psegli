# PSEG Long Island Automation Addon

This Home Assistant addon provides automated login services for PSEG Long Island using Playwright. It runs in its own container and exposes a web API for cookie generation.

**Version**: 2.4.5

## Features

- 🚀 **Automated Login**: Uses Playwright to handle reCAPTCHA and login
- 🔐 **Cookie Generation**: Returns fresh authentication cookies
- 🌐 **Web API**: Simple HTTP endpoints for integration use
- 🐳 **Docker-based**: Runs in isolated container with all dependencies
- 📱 **Home Assistant Integration**: Works seamlessly with PSEG Long Island integration

## Installation

### **Option 1: Repository Installation (Recommended)**

1. **Add the custom repository:**

   - Go to **Settings** → **Add-ons** → **Add-on Store**
   - Click the three dots menu (⋮) → **Repositories**
   - Add: `https://github.com/daswass/ha-psegli`
   - Click **Add**

2. **Install the addon:**
   - Find **PSEG Long Island Automation** in the store
   - Click **Install**
   - Wait for installation to complete
   - Click **Start**

### **Option 2: Local Installation**

1. **Copy to Addons Directory**: Copy this folder to your Home Assistant `addons` directory
2. **Install Addon**: Go to Settings → Add-ons → Add-on Store → Local Add-ons
3. **Start Addon**: Click "Install" then "Start"

## API Endpoints

### Health Check

```
GET /health
```

### Login (JSON)

```
POST /login
Content-Type: application/json

{
  "username": "your_email@example.com",
  "password": "your_password"
}
```

### Login (Form Data)

```
POST /login-form
Content-Type: application/x-www-form-urlencoded

username=your_email@example.com&password=your_password
```

## Response Format

```json
{
  "success": true,
  "cookies": {
    "ASP.NET_SessionId": "abc123...",
    "__RequestVerificationToken": "xyz789...",
    "other_cookies": "..."
  }
}
```

## Integration Usage

The PSEG Long Island integration will automatically use this addon when available. No additional configuration needed.

## Multi-Factor Authentication (MFA)

PSEG Long Island added MFA in late 2024/early 2025. When MFA is required:

1. **POST /login** with username and password - the addon will return `mfa_required: true`
2. Check your email or phone for the verification code (sent by PSEG)
3. **POST /login/mfa** with `{"code": "123456"}` (your code) - the addon completes login and returns cookies

The addon keeps the browser session alive for a few minutes after step 1, so complete step 3 promptly.

## Troubleshooting

- **Port Conflicts**: Ensure port 8000 is available
- **Browser Issues**: Check addon logs for Playwright errors
- **Network Issues**: Verify addon can reach PSEG website
- **MFA Required**: If login fails with "still on login page", PSEG now requires MFA - use the two-step flow above

## Development

To build locally:

```bash
docker build -t psegli-automation .
docker run -p 8000:8000 psegli-automation
```

### Watch MFA flow in headed mode (visible browser)

To see the browser during login/MFA for debugging, run the addon locally (not in Docker/HA) with headed mode:

```bash
cd addons/psegli-automation
HEADED=1 python run.py
```

Then in another terminal:
1. `curl -X POST http://localhost:8000/login -H "Content-Type: application/json" -d '{"username":"your@email.com","password":"yourpass"}'`
2. When you get the SMS code, `curl -X POST http://localhost:8000/login/mfa -H "Content-Type: application/json" -d '{"code":"123456"}'`

A browser window will open so you can watch the MFA flow.

### Session retention and verification (unreleased source)

The app saves Playwright storage state only after an exact MySmartEnergy Dashboard
URL, a rendered anti-CSRF input, and a target-scoped MM_SID cookie are present.
Per-account files under the app's persistent /data/sessions use mode 0600;
the directory uses 0700. Writes are atomic. This state contains credentials:
exclude it from support bundles and never publish it. No public/config/www path
is used. Saved state is attempted before entering credentials. PSEG can still
expire sessions or require MFA; storage persistence cannot override provider policy.
Playwright storage state covers cookies/local storage, not sessionStorage.

Login/MFA operations are serialized. Repeated /login while verification is
pending returns its existing status without sending another code. To deliberately
abandon a stale challenge, POST /login with restart: true; this is an explicit
user action, not a scheduled retry. Complete verification with /login/mfa.

These changes require a newly built/released app image (Dockerfile copies source
at build time), followed by the normal Home Assistant app update. They are not
activated by reloading the integration. Deploy the matching integration source,
then perform one explicitly requested login/MFA and test saved-session reuse
across an app restart. Offline tests do not establish provider acceptance.

### 2.4.10 noninteractive renewal

POST /session/resume accepts only an account username, never a password or OTP.
It uses private saved Playwright state and tries existing Dashboard/SSO navigation;
it never invokes the credential-login flow, chooses an MFA delivery factor, or
clicks a code-send control. An existing pending verification prevents resume.
The browser attempt is capped at 75 seconds and shares the authentication lock;
the HA client timeout is 90 seconds. Failure returns without requesting a code.

HA tries this endpoint once on a scheduled expired-session tick. Cookies are
validated before success, persisted privately, and followed by the normal data
import. Otherwise a manual-authentication notice remains. Both app and integration
must be updated; an old app returns 404 without falling back to credential login.

### 2.4.15 saved-identity account bootstrap

Saved-only renewal now allows three seconds for direct energy Dashboard evidence,
then visits the canonical account `/user/login` SSO bootstrap. Only an exact HTTPS
account dashboard landing permits the energy widget redirect. A login/MFA challenge
or bootstrap timeout stops without credential entry, factor selection, or code
delivery. Final energy evidence remains required before private state is replaced.
The existing 75-second operation cap remains; final readiness is capped at seven
seconds to accommodate the added bootstrap within that budget.

This fixes a missing renewal navigation step, not a demonstrated provider session
lifetime. Browser state can still be rejected server-side even when cookie expiry
attributes are absent or in the future. Durable recovery must be verified live
after a normal session ages and after an app restart; offline tests are not proof.
Issue #17 also contains a separate public-homepage `#login` selector timeout before
credential submission, which this saved-only change does not alter.

### 2.4.16 privacy-safe failed-bootstrap evidence

Failed saved-only account bootstrap additionally reports HTTP status integers and
fixed booleans for password inputs, OTP inputs, and alert containers. No page text,
field values, provider URLs, arbitrary DOM identifiers, or tokens are exported.
These observations do not enter credentials, request verification, or change the
renewal navigation. An IdP landing alone is not proof of MFA or session expiry;
these extra observations distinguish a rendered sign-in form from transport and
page-loading failures without exposing the private browser profile.
