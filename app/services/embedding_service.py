from google import genai

from app.core.config import settings
from app.core.model_manager import model_manager


class EmbeddingService:
    def __init__(self):
        self._client = None

    @property
    def client(self):
        """Created on first use, so importing this module needs no key."""
        if self._client is None:
            self._client = genai.Client(api_key=settings.GEMINI_API_KEY)
        return self._client

    def create_embedding(self, text: str):
        response = self.client.models.embed_content(
            model="gemini-embedding-001",
            contents=text,
        )

        return response.embeddings[0].values


embedding_service = EmbeddingService()