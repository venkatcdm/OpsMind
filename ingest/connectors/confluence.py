from ingest.connectors.base import Connector
from ingest.models import Document


class ConfluenceConnector(Connector):
    name = "confluence"

    def __init__(
        self,
        base_url: str | None,
        email: str | None,
        api_token: str | None,
        space_key: str | None,
    ) -> None:
        self.base_url = base_url
        self.email = email
        self.api_token = api_token
        self.space_key = space_key

    def configured(self) -> bool:
        return all([self.base_url, self.email, self.api_token])

    async def list_documents(self) -> list[Document]:
        if not self.configured():
            return []
        raise NotImplementedError(
            "Confluence sync needs URL, email, and API token — see SETUP_SECRETS.md"
        )