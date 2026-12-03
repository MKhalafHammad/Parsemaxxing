"""Provider presets (design 7.6): data that fills a new provider's form. The admin still sets the
model, key and prices; an Azure base URL is a template the admin completes."""

from typing import NamedTuple

from parsemaxxing.llm.types import Hosting, Kind


class Preset(NamedTuple):
    name: str
    kind: Kind
    base_url: str
    hosting: Hosting


PRESETS: dict[str, Preset] = {
    p.name: p
    for p in (
        Preset("Meta Model API", "openai_compatible", "https://api.meta.ai/v1", "hosted"),
        Preset("OpenAI", "openai_compatible", "https://api.openai.com/v1", "hosted"),
        Preset("Azure OpenAI", "azure_openai", "https://<resource>.openai.azure.com", "hosted"),
        Preset("Anthropic", "anthropic", "https://api.anthropic.com", "hosted"),
        Preset(
            "Google Gemini (OpenAI-compatible)",
            "openai_compatible",
            "https://generativelanguage.googleapis.com/v1beta/openai/",
            "hosted",
        ),
        Preset("Mistral", "openai_compatible", "https://api.mistral.ai/v1", "hosted"),
        Preset("vLLM (self-hosted)", "openai_compatible", "http://localhost:8000/v1", "on_prem"),
        Preset("Ollama", "openai_compatible", "http://localhost:11434/v1", "on_prem"),
        Preset("LM Studio", "openai_compatible", "http://localhost:1234/v1", "on_prem"),
    )
}
