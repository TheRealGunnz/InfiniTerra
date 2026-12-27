"""Torrin — https://api.torrin.app — open-source debrid service that
implements the StremThru store API directly (/v0/store, Bearer key)."""

from .stremthru import StremThruService


class TorrinService(StremThruService):
    name = "torrin"
    API = "https://api.torrin.app"

    def __init__(self, api_key):
        super().__init__(api_key, store_name="torrin", trusted_url=self.API)

    def _h(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}
