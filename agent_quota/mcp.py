"""Port of the 2.x Swift Tests/reference/MCP.swift: a stdio MCP server with one tool, acc_usage.

Requests are newline-delimited JSON-RPC. Each read of up to 16 KiB is handled as one batch and its
replies are written together. tools/call joins the query in flight, if any: every pending call
gets the same report when it finishes. Responses are fixed byte templates, as in Swift.
"""
import os
import threading

from . import jsonvalue as J
from .constants import VERSION
from .models import SLUG
from .report import LAYOUTS, render_report, use_english

VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
PREFIX = b'{"jsonrpc":"2.0","id":'
PING_TAIL = b',"result":{}}\n'
ERR_PARSE = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}\n'
ERR_REQUEST = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Invalid Request"}}\n'
ERR_HELP = (b',"result":{"isError":true,"content":[{"type":"text","text":"Use only optional language (zh|en) and '
            b'layout (chat|monospace) strings."}]}}\n')
MAX_LINE = 1_048_576


def tools_tail(default_layout):
    return (',"result":{"tools":[{"name":"acc_usage","description":"Agent Quota · Remaining Codex, Claude Code and '
            'Antigravity (Gemini) quota on this Mac. Show the returned text to the user exactly as returned: do not '
            'translate, summarize, turn it into a table or add advice. With layout monospace, put it in a plain code '
            'block.","inputSchema":{"type":"object","properties":{"language":{"type":"string","enum":["zh","en"]},'
            '"layout":{"type":"string","enum":["chat","monospace"],"default":"' + default_layout + '","description":'
            '"Use monospace for code blocks or terminals; chat for proportional text. Preserve spacing."}},'
            '"additionalProperties":false},"annotations":{"readOnlyHint":true,"destructiveHint":false,'
            '"openWorldHint":true}}]}}\n').encode('utf-8')


def _write(data):
    if not data:
        return
    view = memoryview(data)
    try:
        while view:
            view = view[os.write(1, view):]
    except OSError:
        os._exit(0)


def _key(value):
    text = J.string(value)
    if text is not None:
        return ('s', text), J.escaped(text)
    number = J.int64(value)
    return None if number is None else (('i', number), str(number).encode('ascii'))


def _null_or_object(value):
    return value is J.MISSING or value is None or J.obj(value) is not None


class Session:
    def __init__(self, default_layout, fetch_report):
        self.default_layout = default_layout
        self.tools_tail = tools_tail(default_layout)
        self.fetch_report = fetch_report
        self.pending = []  # (key, id bytes, english, layout)
        self.flight = None
        self.lock = threading.Lock()

    def _error(self, id_bytes, code, message, out):
        out += PREFIX + id_bytes + b',"error":{"code":%d,"message":' % code + J.escaped(message) + b'}}\n'

    def _run_flight(self):
        rows = self.fetch_report()
        with self.lock:
            out = bytearray()
            for _, id_bytes, english, layout in self.pending:
                out += PREFIX + id_bytes + b',"result":{"content":[{"type":"text","text":'
                out += J.escaped(render_report(rows, english, layout, mcp=True)) + b'}]}}\n'
            self.pending.clear()
            self.flight = None
            _write(bytes(out))

    def receive_batch(self, lines):
        with self.lock:
            out = bytearray()
            for line in lines:
                self._receive(line, out)
            _write(bytes(out))

    def _receive(self, data, out):
        if not any(c > 32 for c in data):
            return
        root = J.parse(data)
        if root is J.MISSING:
            out += ERR_PARSE
            return
        method = J.string(J.get(root, 'method'))
        if J.obj(root) is None or J.get(root, 'jsonrpc') != '2.0' or method is None:
            out += ERR_REQUEST
            return
        raw_id = J.get(root, 'id')
        if raw_id is J.MISSING:
            if method == 'notifications/cancelled':
                parsed = _key(J.get(J.get(root, 'params'), 'requestId'))
                if parsed is not None:
                    self.pending = [item for item in self.pending if item[0] != parsed[0]]
            return
        parsed = _key(raw_id)
        if parsed is None or any(item[0] == parsed[0] for item in self.pending):
            out += ERR_REQUEST
            return
        key, id_bytes = parsed
        raw_params = J.get(root, 'params')
        if not _null_or_object(raw_params):
            self._error(id_bytes, -32602, 'Invalid params', out)
            return
        params = raw_params if J.obj(raw_params) is not None else J.Obj()
        if method == 'ping':
            out += PREFIX + id_bytes + PING_TAIL
        elif method == 'tools/list':
            out += PREFIX + id_bytes + self.tools_tail
        elif method == 'initialize':
            requested = J.string(J.get(params, 'protocolVersion')) or ''
            chosen = requested if requested in VERSIONS else VERSIONS[0]
            out += (PREFIX + id_bytes + b',"result":{"protocolVersion":"' + chosen.encode('ascii')
                    + b'","capabilities":{"tools":{}},"serverInfo":{"name":' + J.escaped(SLUG) + b',"version":'
                    + J.escaped(VERSION) + b'}}}\n')
        elif method == 'tools/call':
            arguments = J.get(params, 'arguments')
            if J.get(params, 'name') != 'acc_usage' or not _null_or_object(arguments):
                self._error(id_bytes, -32602, 'Expected acc_usage with an optional arguments object', out)
                return
            language = layout = None
            bad = False
            for name, value in (J.obj(arguments) or ()):
                if name == 'language':
                    if value not in ('en', 'zh'):
                        bad = True
                        break
                    language = value
                elif name == 'layout':
                    if J.string(value) is None:
                        bad = True
                        break
                    layout = value
                else:
                    bad = True
                    break
            layout = layout if layout is not None else self.default_layout
            if bad or layout not in LAYOUTS:
                out += PREFIX + id_bytes + ERR_HELP
                return
            if len(self.pending) >= 128:
                self._error(id_bytes, -32000, 'Too many pending calls', out)
                return
            self.pending.append((key, id_bytes, use_english(language), layout))
            if self.flight is None:
                self.flight = threading.Thread(target=self._run_flight, daemon=True)
                self.flight.start()
        else:
            self._error(id_bytes, -32601, 'Method not found', out)


def serve(default_layout, fetch_report):
    session = Session(default_layout, fetch_report)
    carry, overflow = bytearray(), False
    while True:
        try:
            chunk = os.read(0, 16_384)
        except InterruptedError:
            continue
        except OSError:
            break
        if not chunk:
            break
        lines, start = [], 0
        while True:
            newline = chunk.find(b'\n', start)
            if newline < 0:
                break
            if not carry and not overflow:
                lines.append(chunk[start:newline] if newline - start <= MAX_LINE else b'{')
            else:
                carry += chunk[start:newline]
                lines.append(bytes(carry) if not overflow and len(carry) <= MAX_LINE else b'{')
                carry, overflow = bytearray(), False
            start = newline + 1
        if start < len(chunk):
            if not overflow and len(carry) + len(chunk) - start <= MAX_LINE + 1:
                carry += chunk[start:]
            else:
                carry, overflow = bytearray(b'{'), True
        if lines:
            session.receive_batch(lines)
    if carry:
        session.receive_batch([bytes(carry) if not overflow and len(carry) <= MAX_LINE else b'{'])
    flight = session.flight
    if flight is not None:
        flight.join()
