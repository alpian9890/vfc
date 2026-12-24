"""Application-scoped UA policy shared by HTTP and browser contexts."""

# Chrome Android Stable, verified against Google's Version History API.
# This snapshot is updated with vie releases; reading a UA never makes a request.
# Use the broadly deployed Stable release, rather than the limited early rollout.
CHROME_ANDROID_STABLE = "159.0.8154.112"
CHROME_STABLE_CHECKED_AT = "2026-12-24"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
    f"(KHTML, like Gecko) Chrome/{CHROME_ANDROID_STABLE} Mobile Safari/537.36"
)


def effective_user_agent(policy: str) -> str:
    return DEFAULT_USER_AGENT if policy == "auto" else policy
