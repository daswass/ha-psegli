"""Bounded recovery evidence wire contract. No provider/account data is admissible.

Kept identical in app and integration (separately packaged); tested for parity.
"""
from datetime import datetime, timezone
import re
from uuid import uuid4

STAGES = frozenset({
    "unknown", "preflight", "load_state", "browser_setup", "browser_setup_failed",
    "energy_dashboard", "account_sso_bootstrap", "account_energy_redirect",
    "account_login_navigation", "account_bootstrap_wait", "energy_redirect",
    "credential_completion_wait", "verified", "protected_data_unavailable",
    "human_action_required", "authentication_error", "document_unclassified", "unexpected_location", "authentication_incomplete",
    "login_readiness_timeout", "protected_data", "gate_write",
})
REASONS = frozenset({
    "unknown", "authentication_busy", "verification_pending", "gate_blocked",
    "no_saved_identity", "saved_session_rejected", "recovery_stopped", "verified",
    "timeout", "operation_error", "gate_write_failed", "protected_status",
    "protected_untrusted", "protected_json", "protected_schema", "protected_transport",
    "protected_unavailable", "http_error", "invalid_response", "transport_error",
    "diagnostics_unavailable",
})
ENUMS = {"event": frozenset({"resume", "recover", "manual_rearm"}),
         "stage": STAGES, "reason": REASONS,
         "outcome": frozenset({"verified", "denied", "unknown"})}
DETAIL_ENUMS = {
    "document_class": frozenset({"identity", "account_bootstrap", "unknown"}),
    "matched_category": frozenset({"none", "otp", "factor", "captcha", "auth_error", "generic_alert", "unknown"}),
    "precredential_step": frozenset({
        "initial_goto", "account_location_inspection", "human_action_inspection",
        "credential_form_inspection", "credential_fill",
    }),
    "precredential_error": frozenset({
        "timeout", "navigation", "page_closed", "locator_ambiguity",
        "inspection_exception",
    }),
}


def sanitize(value):
    """Rebuild, never forward a dict. Exact types avoid bool/int confusion."""
    if type(value) is not dict:
        return {}
    result = {}
    for key, allowed in {**ENUMS, **DETAIL_ENUMS}.items():
        item = value.get(key)
        if type(item) is str and item in allowed:
            result[key] = item
    for key in ("credential_post_observed", "credential_response_completed",
                "protected_verified", "storage_persisted", "submission_uncertain",
                "credential_duplicate_blocked"):
        if type(value.get(key)) is bool:
            result[key] = value[key]
    count = value.get("credential_clicks")
    if type(count) is int and count in (0, 1):
        result["credential_clicks"] = count
    timestamp = value.get("server_time_utc")
    if type(timestamp) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[.][0-9]{6}Z", timestamp):
        try:
            datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%fZ")
            result["server_time_utc"] = timestamp
        except ValueError:
            pass
    operation = value.get("operation_id")
    if type(operation) is str and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", operation):
        result["operation_id"] = operation
    correlation = value.get("correlation_id")
    if type(correlation) is str and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", correlation):
        result["correlation_id"] = correlation
    return result


def evidence(event, reason, stage="unknown", outcome="unknown", details=None):
    """Server-owned UTC and ephemeral random UUID; never derived from account."""
    result = sanitize(details)
    # Details cannot inject envelope metadata or change the operation outcome.
    for key in (*ENUMS, "server_time_utc", "correlation_id"):
        result.pop(key, None)
    envelope = sanitize({"event": event, "reason": reason, "stage": stage, "outcome": outcome})
    for key in ("reason", "stage", "outcome"):
        envelope.setdefault(key, "unknown")
    result.update(envelope)
    result["server_time_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    result["correlation_id"] = str(uuid4())
    return result
