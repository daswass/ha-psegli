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
 // Match maintained Playwright 1.54 visibility semantics, including contents
 // containers with visible element/text descendants and nonzero BOTH axes.
 const visible = e => {
   if (!e || !e.isConnected) return false;
   const style = getComputedStyle(e);
   if (style.display === 'contents') {
     return Array.from(e.childNodes).some(child => {
       if (child.nodeType === Node.ELEMENT_NODE) return visible(child);
       if (child.nodeType !== Node.TEXT_NODE) return false;
       const range = document.createRange();
       range.selectNode(child);
       const rect = range.getBoundingClientRect();
       return rect.width > 0 && rect.height > 0;
     });
   }
   if (e.checkVisibility && !e.checkVisibility()) return false;
   if (!e.checkVisibility) {
     const ancestor = e.closest('details,summary');
     if (ancestor !== e && ancestor?.nodeName === 'DETAILS' && !ancestor.open) return false;
   }
   if (style.visibility !== 'visible') return false;
   const rect = e.getBoundingClientRect();
   return rect.width > 0 && rect.height > 0;
 };
 const all = s => Array.from(document.querySelectorAll(s)).filter(visible);
 const has = s => all(s).length > 0;
 const users=all('input[name="username"],input[type="email"],input[name="identifier"][autocomplete="username"]');
 const passwords=all('input[name="password"],input[type="password"]');
 const buttons=all('button,[role="button"],input[type="submit"]').filter(
   e => (e.getAttribute('aria-label') || e.innerText || e.value || '').trim()==='LOG IN');
 // Okta names the actual password input credentials.passcode on this
 // documented sign-in form. Do not confuse it with a separate OTP control.
 const passwordAlias=passwords.length===1 && users.length===1 && buttons.length===1
   && passwords[0].matches('input[type="password"][name="credentials.passcode"][autocomplete="current-password"]')
   && passwords[0].form && passwords[0].form===users[0].form && passwords[0].form===buttons[0].form
   ? passwords[0] : null;
 let category = 'none';
 if (all('input[autocomplete="one-time-code"],input[name="credentials.passcode"],input[name="passcode"]')
       .some(e=>e!==passwordAlias)) category='otp';
 else if (has('[data-se="authenticator-verification"],[data-se="authenticator-enroll-list"]')) category='factor';
 else if (has('iframe[title*="challenge" i],iframe[src*="/bframe"]')) category='captcha';
 else if (has('.o-form-error-container')) category='auth_error';
 else if (has('[role="alert"]')) category='generic_alert';
 else if (has('[aria-invalid="true"]')) category='unknown';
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
