from app.llm.openai_compatible_client import OpenAICompatibleClient


class OllamaClient(OpenAICompatibleClient):
    """Ollama client using its OpenAI-compatible chat completions endpoint."""
