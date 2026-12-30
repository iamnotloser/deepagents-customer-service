"""Exercise the live local API's MySQL session-creation lock."""
import asyncio
import secrets

import httpx


async def main():
    username = 'concurrency_' + secrets.token_hex(8)
    password = 'temporary-' + secrets.token_hex(16)
    async with httpx.AsyncClient(base_url='http://127.0.0.1:18100', timeout=20, trust_env=False) as client:
        response = await client.post('/api/customer/auth/register', json={'username': username, 'password': password})
        response.raise_for_status()
        response = await client.post('/api/customer/auth/login', json={'username': username, 'password': password})
        response.raise_for_status()
        headers = {'Authorization': 'Bearer ' + response.json()['token']}
        first, second = await asyncio.gather(client.post('/api/customer/user/sessions', headers=headers),
                                             client.post('/api/customer/user/sessions', headers=headers))
        assert sorted([first.status_code, second.status_code]) == [200, 409], 'Concurrent creation did not produce one session and one conflict'
        assert first.json()['sessionId'] == second.json()['sessionId'], 'Requests reported different active sessions'
        print('MySQL concurrency: one active session; duplicate request received 409.')


asyncio.run(main())
