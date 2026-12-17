from pathlib import Path

from ingest.connectors.base import Connector
from ingest.models import Document


class GoogleDriveConnector(Connector):
    name = "google_drive"

    def __init__(self, service_account_json: Path | None, folder_id: str | None) -> None:
        self.service_account_json = service_account_json
        self.folder_id = folder_id

    def configured(self) -> bool:
        return bool(
            self.service_account_json
            and self.service_account_json.is_file()
            and self.folder_id
        )

    async def list_documents(self) -> list[Document]:
        if not self.configured():
            return []
        raise NotImplementedError(
            "Google Drive sync needs a service account JSON path — see SETUP_SECRETS.md"
        )