"""Electronic signatures: their words and messages (TM-4 A5). Pure: no session, no I/O."""
from __future__ import annotations

CASE, STRATEGY = "test_case", "test_strategy"
BASELINE, PLAN_RUN = "test_baseline", "test_plan_run"
ENTITY_TYPES: tuple[str, ...] = (CASE, STRATEGY, BASELINE, PLAN_RUN)

APPROVE, REJECT, CREATE, CLOSE = "approve", "reject", "create", "close"
ACTIONS: tuple[str, ...] = (APPROVE, REJECT, CREATE, CLOSE)

REVIEWED, APPROVED, VERIFIED = "reviewed", "approved", "verified"
MEANINGS: tuple[str, ...] = (REVIEWED, APPROVED, VERIFIED)

#: How the signer proved who they are: the account's own sign-in, or a code
#: from an authenticator app.
SIGN_IN, AUTHENTICATOR = "password", "totp"
METHODS: tuple[str, ...] = (SIGN_IN, AUTHENTICATOR)
#: What a signed action and a method are called in a document.
ACTION_LABELS = {APPROVE: "Approval", REJECT: "Rejection", CREATE: "Creation", CLOSE: "Close"}
METHOD_LABELS = {SIGN_IN: "password", AUTHENTICATOR: "authenticator code"}

#: Counted in the account's lockout like a failed sign-in, under this reason.
ATTEMPT_REASON = "electronic_signature"

#: How many of an item's signatures a page shows, newest first, and the most it can ask for.
LIST_LIMIT, LIST_MAX = 50, 200

REQUIRED_CODE = "signature_required"
REQUIRED = (
    "This project requires an electronic signature for this. Choose what your signature means and enter "
    "your password or authenticator code."
)
PERSON_ONLY = "Only a signed-in person can sign. An API key or a connected assistant cannot."
WRONG_SIGN_IN = "The password is not correct. Nothing was signed."
WRONG_CODE = "The code is not correct or was already used. Wait for the next code and try again. Nothing was signed."
LOCKED = (
    "Your account is locked for about {minutes} minute(s) after repeated wrong attempts. Nothing was signed."
)
NO_LOCAL_SIGN_IN = (
    "Your account signs in through your identity provider and has no password in TestLookup to sign with. "
    "Set one with the forgot-password link on the sign-in page, if your organization allows it."
)
NO_AUTHENTICATOR = "Two-factor authentication is not set up on your account. Sign with your password instead."
AUTHENTICATOR_UNAVAILABLE = "Authenticator codes cannot be checked right now. Sign with your password instead."
NOT_SIGNED = "This change is not one that is signed. Send it without a signature."
REJECT_IS_NOT_APPROVED = "A rejection cannot be signed as approved. Choose reviewed or verified."
NEEDS_VERSION = "Send expected_version, the version you read, with a signature."
NEEDS_DIGEST = "Send expected_digest, the digest of what you read, with a signature."
BASELINE_CHANGED = (
    "The test cases changed after they were counted. Check the new number, then sign again. Nothing was created."
)
RUN_CHANGED = "Results were recorded after you opened this form. Check them, then sign again. The run is still open."
SETTING_NEEDS_A_PERSON = "Only a signed-in person can change whether signatures are required."
