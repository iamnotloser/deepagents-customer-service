"""Small live connectivity check; never prints the API key or endpoint."""
import asyncio

from app.agent import answer
from app.config import settings


async def main():
    try:
        result = await asyncio.wait_for(answer('model-smoke-test', [{'role': 'user', 'content': '你好，请用一句话介绍你自己。'}]), timeout=90)
        print(f'Deep Agent returned a non-empty answer ({len(result)} characters).')
    except Exception as exc:
        message = str(exc)
        for value in (settings.model_api_key, settings.model_base_url):
            if value:
                message = message.replace(value, '[redacted]')
        print(f'Model check failed: {type(exc).__name__}: {message[:500]}')
        raise SystemExit(1)


asyncio.run(main())
