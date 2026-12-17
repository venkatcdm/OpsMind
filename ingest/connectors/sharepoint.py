from ingest.connectors.base import Connector
from ingest.models import Document


class SharePointConnector(Connector):
    name = "sharepoint"

    def __init__(
        self,
        tenant_id: str | None,
        client_id: str | None,
        client_secret: str | None,
        site_url: str | None,
        drive_path: str | None,
    ) -> None:
        self.tenant_id = tenant_id
        self.client_id = client_id
        self.client_secret = client_secret
        self.site_url = site_url
        self.drive_path = drive_path

    def configured(self) -> bool:
        return all(
            [
                self.tenant_id,
                self.client_id,
                self.client_secret,
                self.site_url,
            ]
        )

    async def list_documents(self) -> list[Document]:
        if not self.configured():
            return []
        raise NotImplementedError(
            "SharePoint sync needs Microsoft Graph credentials in .env — see SETUP_SECRETS.md"
        )