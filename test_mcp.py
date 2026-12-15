"""Integration test: pass the built server path in ACC_SERVER (test dependency: mcp)."""
import asyncio
import os
from mcp import ClientSession, StdioServerParameters, stdio_client

async def check():
    server = StdioServerParameters(command=os.environ['ACC_SERVER'], args=['--mcp'])
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as client:
            init = (await client.initialize()).model_dump(by_alias=True)
            assert init['serverInfo']['name'] == 'agent-quota' and init['serverInfo']['version'] == '2.0.1'
            await client.send_ping()
            tools = (await client.list_tools()).tools
            assert [t.name for t in tools] == ['acc_usage']
            assert tools[0].annotations.model_dump(by_alias=True)['readOnlyHint']
            assert 'language' in tools[0].input_schema['properties']
            result = await client.call_tool('acc_usage', {'language':'en'})
            assert not result.model_dump(by_alias=True).get('isError')
            text = result.content[0].text
            assert all(s in text for s in ('Codex','Claude Code','Antigravity'))
            assert text.splitlines()[0].split() == ['Remaining', 'Resets', 'in'] and '\u2800' not in text and '```' not in text and 'GMT' not in text
            print(text)

if __name__ == '__main__':
    asyncio.run(check())