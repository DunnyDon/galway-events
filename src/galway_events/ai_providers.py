"""Provider adapters for the Galway Briefing editorial model.

The rest of the application calls generate_json() and does not depend on a
specific AI vendor. Groq is the default. Provider/model names are configured
in .env; API keys are never logged.
"""
import logging
import requests

from galway_events import config

OPENAI_COMPATIBLE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "openai": "https://api.openai.com/v1",
    # Gemini exposes an OpenAI-compatible Chat Completions endpoint.
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "openrouter": "https://openrouter.ai/api/v1",
}


def _read_choice(response):
    """Log how the model finished and return its text. A response cut off at the token cap is an error:
    reasoning tokens count toward the cap, so a small cap can leave the JSON unfinished."""
    choice = response.choices[0]
    usage = getattr(response, 'usage', None)
    completion = getattr(usage, 'completion_tokens', None)
    logging.info('AI response: finish_reason=%s completion_tokens=%s total_tokens=%s',
                 choice.finish_reason, completion, getattr(usage, 'total_tokens', None))
    if choice.finish_reason == 'length':
        raise RuntimeError(f'AI output cut off at the token cap (finish_reason=length, completion_tokens={completion})')
    if not choice.message.content:
        raise RuntimeError(f'AI returned an empty response (finish_reason={choice.finish_reason})')
    return choice.message.content.strip()


def generate_json(instructions, input_text, max_output_tokens=4200):
    """Generate JSON using the configured provider.

    Returns the raw JSON text. Schema validation remains in editorial/validate.py so all
    providers pass through the same application-level validation.
    """
    provider = config.AI_PROVIDER
    api_key = config.AI_API_KEY
    model = config.AI_MODEL

    if not api_key:
        logging.warning("AI provider '%s' has no API key configured; using Python fallback", provider)
        return None
    if not model:
        raise RuntimeError(f"No AI_MODEL configured for provider '{provider}'")

    system_prompt = (
        instructions
        + "\n\nOUTPUT CONTRACT: Return one valid JSON object only. "
          "Do not use Markdown fences, commentary, or text outside the JSON object."
    )

    if provider in OPENAI_COMPATIBLE_URLS or provider == "openai_compatible":
        base_url = config.AI_BASE_URL or OPENAI_COMPATIBLE_URLS.get(provider)
        if not base_url:
            raise RuntimeError("AI_BASE_URL is required when AI_PROVIDER=openai_compatible")

        # Import lazily so a no-key installation can still use the Python
        # fallback without importing an API SDK.
        from openai import OpenAI
        logging.info(
            "AI request configured: provider=%s model=%s endpoint=%s",
            provider, model, base_url
        )
        client = OpenAI(api_key=api_key, base_url=base_url, timeout=60, max_retries=2)
        kwargs = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": input_text},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
        }
        if provider == "groq":
            # GPT-OSS models support this parameter; hiding reasoning keeps the
            # response channel clean for the JSON parser.
            kwargs["max_completion_tokens"] = max_output_tokens
            if model.startswith("openai/gpt-oss-"):
                # The installed OpenAI Python SDK does not expose Groq's
                # reasoning_format parameter on Chat Completions. Passing it
                # raises TypeError before any request reaches Groq. reasoning_effort
                # is supported by the SDK and Groq's GPT-OSS endpoint.
                kwargs["reasoning_effort"] = "low"
        else:
            kwargs["max_tokens"] = max_output_tokens

        return _read_choice(client.chat.completions.create(**kwargs))

    if provider == "anthropic":
        response = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": max_output_tokens,
                "system": system_prompt,
                "messages": [{"role": "user", "content": input_text}],
            },
            timeout=60,
        )
        response.raise_for_status()
        data = response.json()
        text_parts = [part.get("text", "") for part in data.get("content", []) if part.get("type") == "text"]
        content = "\n".join(text_parts).strip()
        if not content:
            raise RuntimeError("Anthropic returned an empty response")
        return content

    raise RuntimeError(
        f"Unsupported AI_PROVIDER '{provider}'. Choose groq, openrouter, openai, "
        "gemini, anthropic, or openai_compatible."
    )
