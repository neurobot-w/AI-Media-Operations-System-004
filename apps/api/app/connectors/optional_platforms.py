from __future__ import annotations

from pydantic import SecretStr


class MetaInstagramConnector:
    """Official Meta Graph API boundary; Phase 2 does not infer private competitor insights."""

    name = "meta_instagram"

    def __init__(self, *, enabled: bool, access_token: SecretStr) -> None:
        self.enabled = enabled
        self._access_token = access_token

    @property
    def status(self) -> dict[str, object]:
        configured = bool(self._access_token.get_secret_value().strip())
        if not self.enabled:
            state = "disabled_by_configuration"
        elif not configured:
            state = "not_configured"
        else:
            state = "credentials_present_authorization_unverified"
        return {
            "name": self.name,
            "platform": "instagram",
            "status": state,
            "configured": self.enabled and configured,
            "available_data": [],
            "private_competitor_insights": False,
            "note": (
                "No Meta API calls are implemented in this phase; own-account insights require "
                "approved permissions and a tested integration."
            ),
        }


class TikTokResearchConnector:
    """TikTok Research API remains disabled unless explicit research approval is configured."""

    name = "tiktok_research"

    def __init__(
        self,
        *,
        enabled: bool,
        approved: bool,
        client_key: SecretStr,
        client_secret: SecretStr,
    ) -> None:
        self.enabled = enabled
        self.approved = approved
        self._client_key = client_key
        self._client_secret = client_secret

    @property
    def status(self) -> dict[str, object]:
        credentials_present = bool(
            self._client_key.get_secret_value().strip()
            and self._client_secret.get_secret_value().strip()
        )
        if not self.enabled:
            state = "disabled_by_configuration"
        elif not self.approved:
            state = "disabled_pending_eligibility_approval"
        elif not credentials_present:
            state = "not_configured"
        else:
            state = "credentials_present_authorization_unverified"
        return {
            "name": self.name,
            "platform": "tiktok",
            "status": state,
            "configured": self.enabled and self.approved and credentials_present,
            "available_data": [],
            "research_api_enabled": False,
            "note": (
                "This application does not call TikTok Research API; an ordinary creator account "
                "is not treated as proof of eligibility."
            ),
        }
