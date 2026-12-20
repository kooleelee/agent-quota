"""Stdio JSON-RPC MCP server exposing acc_usage with in-flight report coalescing."""
import os, threading
from . import jsonvalue as J
from .constants import VERSION
from .models import SLUG
from .report import LAYOUTS, render_report, use_english

VERSIONS, PREFIX, PING_TAIL, MAX_LINE = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'), b'{"jsonrpc":"2.0","id":', b',"result":{}}\n', 1_048_576
ERR_PARSE = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}\n'
ERR_REQUEST = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Invalid Request"}}\n'
ERR_HELP = b',"result":{"isError":true,"content":[{"type":"text","text":"Use only optional language (zh|en) and layout (chat|monospace) strings."}]}}\n'


def tools_tail(default_layout):
    return (',"result":{"tools":[{"name":"acc_usage","description":"Agent Quota · Remaining Codex, Claude Code and '
            'Antigravity (Gemini) quota on this Mac. Show the returned text to the user exactly as returned: do not '
            'translate, summarize, turn it into a table or add advice. With layout monospace, put it in a plain code '
            'block.","inputSchema":{"type":"object","properties":{"language":{"type":"string","enum":["zh","en"]},'
            '"layout":{"type":"string","enum":["chat","monospace"],"default":"' + default_layout + '","description":'
            '"Use monospace for code blocks or terminals; chat for proportional text. Preserve spacing."}},'
            '"additionalProperties":false},"annotations":{"readOnlyHint":true,"destructiveHint":false,"openWorldHint":true}}]}}\n').encode('utf-8')


def _write(data):
    if not data: return
    view = memoryview(data)
    try:
        while view: view = view[os.write(1, view):]
    except OSError: os._exit(0)


def _key(value):
    if (text := J.string(value)) is not None: return ('s', text), J.escaped(text)
    return None if (num := J.int64(value)) is None else (('i', num), str(num).encode('ascii'))
def _null_or_obj(v): return v is J.MISSING or v is None or J.obj(v) is not None
class Session:
    def __init__(self, default_layout, fetch_report):
        self.default_layout, self.tools_tail, self.fetch_report = default_layout, tools_tail(default_layout), fetch_report
        self.pending, self.flight, self.lock = [], None, threading.Lock()
    def _error(self, id_b, code, msg, out):
        out += PREFIX + id_b + b',"error":{"code":%d,"message":' % code + J.escaped(msg) + b'}}\n'
    def _run_flight(self):
        rows = self.fetch_report()
        with self.lock:
            out = bytearray()
            for _, id_b, en, layout in self.pending:
                out += PREFIX + id_b + b',"result":{"content":[{"type":"text","text":' + J.escaped(render_report(rows, en, layout, mcp=True)) + b'}]}}\n'
            self.pending.clear(); self.flight = None; _write(bytes(out))
    def receive_batch(self, lines):
        with self.lock:
            out = bytearray()
            for line in lines: self._receive(line, out)
            _write(bytes(out))
    def _receive(self, data, out):
        if not any(c > 32 for c in data): return
        if (root := J.parse(data)) is J.MISSING: out += ERR_PARSE; return
        if J.obj(root) is None or J.get(root, 'jsonrpc') != '2.0' or (method := J.string(J.get(root, 'method'))) is None: out += ERR_REQUEST; return
        if (raw_id := J.get(root, 'id')) is J.MISSING:
            if method == 'notifications/cancelled' and (p := _key(J.get(J.get(root, 'params'), 'requestId'))) is not None:
                self.pending = [item for item in self.pending if item[0] != p[0]]
            return
        if (parsed := _key(raw_id)) is None or any(item[0] == parsed[0] for item in self.pending): out += ERR_REQUEST; return
        key, id_b = parsed; raw_params = J.get(root, 'params')
        if not _null_or_obj(raw_params): self._error(id_b, -32602, 'Invalid params', out); return
        params = raw_params if J.obj(raw_params) is not None else J.Obj()
        if method == 'ping': out += PREFIX + id_b + PING_TAIL
        elif method == 'tools/list': out += PREFIX + id_b + self.tools_tail
        elif method == 'initialize':
            req = J.string(J.get(params, 'protocolVersion')) or ''
            ver = req if req in VERSIONS else VERSIONS[0]
            out += PREFIX + id_b + b',"result":{"protocolVersion":"' + ver.encode('ascii') + b'","capabilities":{"tools":{}},"serverInfo":{"name":' + J.escaped(SLUG) + b',"version":' + J.escaped(VERSION) + b'}}}\n'
        elif method == 'tools/call':
            if J.get(params, 'name') != 'acc_usage' or not _null_or_obj(args := J.get(params, 'arguments')):
                self._error(id_b, -32602, 'Expected acc_usage with an optional arguments object', out); return
            language = layout = None; bad = False
            for name, val in (J.obj(args) or ()):
                if name == 'language' and val in ('en', 'zh'): language = val
                elif name == 'layout' and val in LAYOUTS: layout = val
                else: bad = True; break
            layout = layout if layout is not None else self.default_layout
            if bad or layout not in LAYOUTS: out += PREFIX + id_b + ERR_HELP; return
            if len(self.pending) >= 128: self._error(id_b, -32000, 'Too many pending calls', out); return
            self.pending.append((key, id_b, use_english(language), layout))
            if self.flight is None: self.flight = threading.Thread(target=self._run_flight, daemon=True); self.flight.start()
        else: self._error(id_b, -32601, 'Method not found', out)


def serve(default_layout, fetch_report):
    session, carry, overflow = Session(default_layout, fetch_report), bytearray(), False
    while True:
        try: chunk = os.read(0, 16_384)
        except InterruptedError: continue
        except OSError: break
        if not chunk: break
        lines, start = [], 0
        while (nl := chunk.find(b'\n', start)) >= 0:
            if not carry and not overflow: lines.append(chunk[start:nl] if nl - start <= MAX_LINE else b'{')
            else:
                carry += chunk[start:nl]; lines.append(bytes(carry) if not overflow and len(carry) <= MAX_LINE else b'{')
                carry, overflow = bytearray(), False
            start = nl + 1
        if start < len(chunk):
            if not overflow and len(carry) + len(chunk) - start <= MAX_LINE + 1: carry += chunk[start:]
            else: carry, overflow = bytearray(b'{'), True
        if lines: session.receive_batch(lines)
    if carry: session.receive_batch([bytes(carry) if not overflow and len(carry) <= MAX_LINE else b'{'])
    with session.lock: flight = session.flight
    if flight is not None: flight.join()
