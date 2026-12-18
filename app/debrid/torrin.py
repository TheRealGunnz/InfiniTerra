
from .stremthru import StremThruService

class TorrinService(StremThruService):
    name = "torrin"
    short = "TR"

    def __init__(self, api_key, store_name=None, base_url=None):
        super().__init__(api_key, store_name="torrin",
                         base_url=base_url or "https://api.torrin.app")
        self.short = "TR"

    def _h(self) -> dict:
        h = super()._h()
        h["Authorization"] = f"Bearer {self.api_key}"
        return h
