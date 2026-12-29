"""Read-only finite DOM decisions. No page text or identifiers cross this boundary."""
from typing import NamedTuple, Literal


class DocumentDecision(NamedTuple):
    document_class: Literal['identity', 'account_bootstrap', 'unknown']
    matched_category: Literal['none', 'otp', 'factor', 'captcha', 'auth_error', 'generic_alert', 'unknown']
    form_ready: bool

    @property
    def stop_stage(self):
        if self.matched_category in {'otp', 'factor', 'captcha'}:
            return 'human_action_required'
        if self.matched_category == 'auth_error':
            return 'authentication_error'
        if self.matched_category != 'none':
            return 'document_unclassified'
        return None


# One synchronous DOM observation: no English-text allowlists, DOM exports,
# challenge interaction or inferred permission from role=alert. Generic alerts
# are deliberately unresolved even when a login form is otherwise ready.
OBSERVE_DOCUMENT = r"""() => {
 const visible = e => !!(e && e.isConnected &&
   getComputedStyle(e).visibility !== 'hidden' &&
   getComputedStyle(e).visibility !== 'collapse' && e.getClientRects().length &&
   (e.getBoundingClientRect().width || e.getBoundingClientRect().height));
 const all = s => Array.from(document.querySelectorAll(s)).filter(visible);
 const has = s => all(s).length > 0;
 let category = 'none';
 if (has('input[autocomplete="one-time-code"],input[name="credentials.passcode"],input[name="passcode"]')) category='otp';
 else if (has('[data-se="authenticator-verification"],[data-se="authenticator-enroll-list"]')) category='factor';
 else if (has('iframe[title*="challenge" i],iframe[src*="/bframe"]')) category='captcha';
 else if (has('.o-form-error-container')) category='auth_error';
 else if (has('[role="alert"]')) category='generic_alert';
 else if (has('[aria-invalid="true"]')) category='unknown';
 const users=all('input[name="username"],input[type="email"]');
 const passwords=all('input[name="password"],input[type="password"]');
 const buttons=all('button,[role="button"],input[type="submit"]').filter(
   e => (e.getAttribute('aria-label') || e.innerText || e.value || '').trim()==='LOG IN');
 if (category==='none' && (users.length>1 || passwords.length>1 || buttons.length>1)) category='unknown';
 const ready=users.length===1 && passwords.length===1 && buttons.length===1 &&
   !users[0].disabled && !passwords[0].disabled && !buttons[0].disabled &&
   buttons[0].getAttribute('aria-disabled')!=='true';
 return {matched_category:category,form_ready:ready};
}"""


async def observe_document(page, document_class):
    value = await page.evaluate(OBSERVE_DOCUMENT)
    if (type(value) is not dict or value.get('matched_category') not in
            {'none', 'otp', 'factor', 'captcha', 'auth_error', 'generic_alert', 'unknown'} or
            type(value.get('form_ready')) is not bool):
        return DocumentDecision(document_class, 'unknown', False)
    return DocumentDecision(document_class, value['matched_category'], value['form_ready'])
