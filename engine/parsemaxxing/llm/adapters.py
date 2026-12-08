"""One adapter per provider kind, one interface: `complete(schema, messages, budget)`.

Errors are classified here, so the client can decide on fallback:
- `InfraError`: the provider could not answer (connection, timeout, HTTP 408, 409, 429, 5xx),
  after the SDK's own bounded retries with backoff. The only error that may use a fallback.
- `ProviderError`: the provider refused the request (401, 403, 404, 400, 422, ...). A key or
  configuration problem the admin must see; never hidden behind a fallback.
- `BadOutput`: an answer that is cut off or fails the schema. Never infra, never a fallback.
Messages carry the error class and HTTP status only, never the response body (it can echo the
key or the prompt), and the SDK exception is not chained.
"""

import copy
import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

import anthropic
import openai
from pydantic import BaseModel, ValidationError

from parsemaxxing.llm.types import Mode, Provider, Usage

Messages = list[dict[str, str]]  # [{"role": "system" | "user", "content": str}, ...]
KeyOpener = Callable[[str], AbstractContextManager[str]]
SDK_RETRIES = 2  # the SDKs retry connection errors, 408, 409, 429 and 5xx with backoff


class BadOutput(RuntimeError):
    def __init__(self, problem: str, usage: Usage | None = None):
        super().__init__(problem)
        self.usage = usage or Usage()


class InfraError(RuntimeError):
    pass


class ProviderError(RuntimeError):
    pass


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic schema in strict form: every object closed and every property required."""
    schema = copy.deepcopy(model.model_json_schema())

    def close(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
                for prop in node["properties"].values():
                    # Defaults only let stored objects load; strict mode needs every field.
                    if isinstance(prop, dict):
                        prop.pop("default", None)
            for value in node.values():
                close(value)
        elif isinstance(node, list):
            for value in node:
                close(value)

    close(schema)
    return schema


def safe_error(e: BaseException) -> str:
    status = getattr(e, "status_code", None)
    return type(e).__name__ + (f" (HTTP {status})" if status else "")


def classify(provider: Provider, e: Exception) -> Exception:
    """The client-facing error for an SDK exception."""
    msg = f"provider {provider.id}: {safe_error(e)}"
    if isinstance(e, (openai.APIConnectionError, anthropic.APIConnectionError)):
        return InfraError(msg)
    status = getattr(e, "status_code", None)
    if isinstance(status, int) and (status in (408, 409, 429) or status >= 500):
        return InfraError(msg)
    return ProviderError(msg)


def _json_instruction(schema: dict) -> str:
    # Code-generated schema, no data: safe to place in the system prompt.
    return "\n\nReply with one JSON object only, matching this JSON schema:\n" + json.dumps(schema)


def _worst_case(messages: Messages, budget: int) -> tuple[int, int]:
    # No usage reported: assume the worst, so the ceilings still hold (T6.6).
    return sum(len(m["content"]) for m in messages) // 3, budget


class _Adapter:
    def __init__(self, provider: Provider, client: Any):
        self.provider, self._client = provider, client

    def complete[T: BaseModel](
        self, schema: type[T], messages: Messages, budget: int, mode: Mode | None = None
    ) -> tuple[T, Usage]:
        """One schema-validated object and its usage; budget is the output-token cap.
        mode: the structured-output mode, by default the one the provider's probe chose."""
        mode = mode or (self.provider.probe and self.provider.probe.mode) or "json_schema"
        if self.provider.max_output_tokens:
            budget = min(budget, self.provider.max_output_tokens)
        try:
            text, cut, tokens = self._call(schema, messages, budget, mode)
        except (openai.OpenAIError, anthropic.AnthropicError) as e:
            raise classify(self.provider, e) from None
        usage = Usage(
            input_tokens=tokens[0],
            output_tokens=tokens[1],
            cost_usd=self.provider.cost(*tokens),
        )
        if cut:
            raise BadOutput("reply cut off at the output token cap", usage)
        try:
            return schema.model_validate_json(text or ""), usage
        except (ValidationError, json.JSONDecodeError) as e:
            raise BadOutput(f"invalid output: {str(e).splitlines()[0]}", usage) from None

    def _call(
        self, schema: type[BaseModel], messages: Messages, budget: int, mode: Mode
    ) -> tuple[str | None, bool, tuple[int, int]]:
        raise NotImplementedError


class OpenAIAdapter(_Adapter):
    """`openai_compatible` and `azure_openai` (chat completions)."""

    def _call(self, schema, messages, budget, mode):
        strict, name = strict_schema(schema), schema.__name__
        args: dict[str, Any] = {}
        if mode == "json_schema":
            args["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": name, "schema": strict, "strict": True},
            }
        elif mode == "tool_call":
            fn = {"name": name, "parameters": strict, "strict": True}
            args["tools"] = [{"type": "function", "function": fn}]
            args["tool_choice"] = {"type": "function", "function": {"name": name}}
        else:
            args["response_format"] = {"type": "json_object"}
            messages = [
                {**messages[0], "content": messages[0]["content"] + _json_instruction(strict)},
                *messages[1:],
            ]
        resp = self._client.chat.completions.create(
            model=self.provider.azure_deployment or self.provider.model,
            messages=messages,
            max_tokens=budget,
            timeout=self.provider.timeout_s,
            **args,
        )
        u = getattr(resp, "usage", None)
        tokens = (u.prompt_tokens, u.completion_tokens) if u else _worst_case(messages, budget)
        if not resp.choices:
            return None, False, tokens
        choice = resp.choices[0]
        cut = getattr(choice, "finish_reason", None) == "length"
        if mode == "tool_call":
            calls = getattr(choice.message, "tool_calls", None) or []
            return (calls[0].function.arguments if calls else None), cut, tokens
        return choice.message.content, cut, tokens


class AnthropicAdapter(_Adapter):
    """`anthropic` (messages API). The system prompt goes in `system`."""

    def _call(self, schema, messages, budget, mode):
        strict, name = anthropic.transform_schema(strict_schema(schema)), schema.__name__
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        rest = [m for m in messages if m["role"] != "system"]
        args: dict[str, Any] = {}
        if mode == "json_schema":
            args["output_config"] = {"format": {"type": "json_schema", "schema": strict}}
        elif mode == "tool_call":
            args["tools"] = [{"name": name, "input_schema": strict, "strict": True}]
            args["tool_choice"] = {"type": "tool", "name": name}
        else:
            system += _json_instruction(strict)
        resp = self._client.messages.create(
            model=self.provider.model,
            system=system,
            messages=rest,
            max_tokens=budget,
            timeout=self.provider.timeout_s,
            **args,
        )
        u = getattr(resp, "usage", None)
        tokens = (u.input_tokens, u.output_tokens) if u else _worst_case(messages, budget)
        cut = getattr(resp, "stop_reason", None) == "max_tokens"
        for block in resp.content or []:
            if mode == "tool_call" and block.type == "tool_use":
                return json.dumps(block.input), cut, tokens
            if mode != "tool_call" and block.type == "text":
                return block.text, cut, tokens
        return None, cut, tokens


def build_sdk_client(provider: Provider, open_key: KeyOpener, retries: int = SDK_RETRIES) -> Any:
    """The SDK client, built inside the vault block; the key lives only in the SDK client.
    Every value is passed explicitly, so the SDKs never fall back to their environment
    variables (OPENAI_API_KEY, ANTHROPIC_BASE_URL, ...). Redirects are never followed: a
    307/308 to another host would re-send the key and the samples there (appsec M1); the SDK
    turns the 3xx into a status error, which `classify` makes a ProviderError (no fallback).
    TLS verification stays at the SDK default (on)."""
    common = {"timeout": provider.timeout_s, "max_retries": retries}
    url = str(provider.base_url)
    if provider.api_key_secret is None:  # a local server without a key
        return _sdk(provider, "", url, common)
    with open_key(provider.api_key_secret) as key:
        return _sdk(provider, key, url, common)


def _sdk(provider: Provider, key: str, url: str, common: dict) -> Any:
    if provider.kind == "anthropic":
        http = anthropic.DefaultHttpxClient(follow_redirects=False)
        return anthropic.Anthropic(api_key=key, base_url=url, http_client=http, **common)
    common = {**common, "http_client": openai.DefaultHttpxClient(follow_redirects=False)}
    if provider.kind == "azure_openai":
        return openai.AzureOpenAI(
            api_key=key,
            azure_endpoint=url,
            azure_deployment=provider.azure_deployment,
            api_version=provider.azure_api_version,
            **common,
        )
    return openai.OpenAI(api_key=key, base_url=url, **common)


def adapter_for(provider: Provider, client: Any) -> _Adapter:
    return (AnthropicAdapter if provider.kind == "anthropic" else OpenAIAdapter)(provider, client)
