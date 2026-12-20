"""Integration test: pass the built server path in AGENT_QUOTA_SERVER (test dependency: mcp)."""
import asyncio
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from build_support import VERSION  # noqa: E402


async def check():
    from mcp import ClientSession, StdioServerParameters, stdio_client
    server = StdioServerParameters(command=os.environ['AGENT_QUOTA_SERVER'], args=['--mcp'])
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as client:
            init = (await client.initialize()).model_dump(by_alias=True)
            assert init['serverInfo']['name'] == 'agent-quota' and init['serverInfo']['version'] == VERSION
            await client.send_ping()
            tools = (await client.list_tools()).tools
            assert [t.name for t in tools] == ['acc_usage']
            assert tools[0].annotations.model_dump(by_alias=True)['readOnlyHint']
            props = tools[0].model_dump(by_alias=True)['inputSchema']['properties']
            assert 'language' in props and 'layout' in props, 'Missing optional layout parameter'
            assert set(props['layout']['enum']) == {'chat', 'monospace'}
            assert props['layout']['default'] == 'chat'
            bad = await client.call_tool('acc_usage', {'layout':'wide'})
            error = bad.model_dump(by_alias=True)
            assert error['isError'] and 'layout' in error['content'][0]['text']
            for params in ({'language':'en', 'layout':'monospace'}, {'language':'zh', 'layout':'chat'}):
                result = await client.call_tool('acc_usage', params)
                assert not result.model_dump(by_alias=True).get('isError')
                text = result.content[0].text
                assert all(s in text for s in ('Codex', 'Claude Code', 'Antigravity'))
                assert ('\u2800' not in text or params['layout'] == 'chat') and '```' not in text and 'GMT' not in text
                header = text.splitlines()[0]
                rows = [line for line in text.splitlines() if '% · ' in line]
                assert rows, 'No quota rows returned'
                raw_labels = [row.split()[0] for row in rows]
                labels = [label.rstrip('\u2800') if params['layout'] == 'chat' else label for label in raw_labels]
                assert all(re.fullmatch(r'(?:[𝟶-𝟿]+[𝚍𝚑𝚖]|\?\?)',label) for label in labels)
                width = max(map(len,labels))
                if params['layout'] == 'monospace':
                    assert header == 'Remaining' + ' ' * (8 + width) + 'Resets in'
                    assert all(line.index('%') == 13 + width and line.index('·') == 15 + width for line in rows)
                    assert all(not c.isspace() or c in ' \n' for c in text)
                else:
                    assert all(len(raw) == width for raw in raw_labels)
                    assert header.replace('\u2800', ' ').split() == ['剩余额度', '距重置'] and '\u2800' in header and '  ' not in text
                print('OK: acc_usage', params['language'], params['layout'])

if __name__ == '__main__':
    asyncio.run(check())
