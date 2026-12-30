import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from minimal_harness import Harness, HarnessError
from v3_model_stream import StreamAdapter, read_reply


def chunk(delta=None, finish=None, *, rid='r1', usage=None):
    choices = [] if usage is not None else [
        {'index': 0, 'delta': delta or {}, 'finish_reason': finish}]
    body = {'id': rid, 'choices': choices}
    if usage is not None:
        body['usage'] = usage
    return b'data: ' + json.dumps(body, ensure_ascii=False).encode('utf-8') + b'\r\n\r\n'


def call(index, ident=None, name=None, args=''):
    entry = {'index': index, 'function': {'arguments': args}}
    if ident is not None:
        entry.update(id=ident, type='function')
    if name is not None:
        entry['function']['name'] = name
    return entry


DONE = b'data: [DONE]\n\n'
USAGE = {'prompt_tokens': 3, 'completion_tokens': 2, 'total_tokens': 5}


def tool_stream():
    return b''.join([
        chunk({'role': 'assistant', 'tool_calls': [
            call(0, 'c0', 'analyze', '{"text":"你')]}),
        chunk({'tool_calls': [call(1, 'c1', 'analyze', '{"text":"a'),
                              call(0, args=' 好"}')]}),
        chunk({'tool_calls': [call(1, args=' b"}')]}),
        chunk(finish='tool_calls'), chunk(usage=USAGE), DONE])


class ModelStreamTests(unittest.TestCase):
    def setUp(self):
        self.replies = []
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                outer.requests.append((self.path, body))
                data = outer.replies.pop(0)
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                # Deliberately split response across byte writes, including UTF-8.
                try:
                    for start in range(0, len(data), 7):
                        self.wfile.write(data[start:start + 7])
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        self.adapter = StreamAdapter(f'http://127.0.0.1:{server.server_port}/v1',
                                     'fixture-key', 'fixture-model')

    def harness(self, calls):
        return Harness(self.adapter, {'analyze': (
            lambda a: set(a) == {'text'} and isinstance(a['text'], str),
            lambda a: calls.append(a['text']) or len(a['text'].split()))})

    def test_real_http_interleaved_tool_calls_then_final(self):
        self.replies.extend([tool_stream(),
                             chunk({'role': 'assistant', 'content': 'done'}, rid='r2')
                             + chunk(finish='stop', rid='r2') + DONE])
        effects = []
        result = self.harness(effects).run('fixture')
        self.assertEqual((result, effects), ('done', ['你 好', 'a b']))
        self.assertEqual(self.requests[0][0], '/v1/chat/completions')
        self.assertTrue(self.requests[0][1]['stream'])
        messages = self.requests[1][1]['messages']
        self.assertEqual([m['tool_call_id'] for m in messages[-2:]], ['c0', 'c1'])

    def test_real_http_disconnect_after_valid_json_and_finish_never_dispatches(self):
        self.replies.append(tool_stream().removesuffix(DONE))
        effects = []
        with self.assertRaises(HarnessError):
            self.harness(effects).run('fixture')
        self.assertEqual(effects, [])
        self.assertEqual(len(self.requests), 1)

    def test_real_http_usage_preserved_before_disconnect(self):
        self.replies.append(tool_stream().removesuffix(DONE))
        usage = []
        with self.assertRaises(HarnessError):
            self.adapter([{'role': 'user', 'text': 'fixture'}],
                         lambda *v: usage.append(v))
        self.assertEqual(usage, [('r1', USAGE)])

    def test_json_complete_but_no_finish_rejected(self):
        data = chunk({'tool_calls': [call(0, 'c0', 'analyze', '{"text":"a"}')]}) + DONE
        with self.assertRaises(ValueError):
            read_reply(io.BytesIO(data))

    def test_wrong_end_reason_and_duplicate_keys(self):
        for args, reason in [('{"text":"a"}', 'length'),
                             ('{"text":"a","text":"b"}', 'tool_calls')]:
            data = chunk({'tool_calls': [call(0, 'c0', 'analyze', args)]}) + chunk(finish=reason) + DONE
            with self.assertRaises(ValueError):
                read_reply(io.BytesIO(data))

    def test_identity_mixing_and_mismatched_finish(self):
        for data in [
            chunk({'tool_calls':[call(0, 'c0', 'analyze', '{"text":')]})
            + chunk({'tool_calls':[call(0, 'changed', args='"a"}')]}) + chunk(finish='tool_calls') + DONE,
            chunk({'content':'x'}) + chunk(finish='stop', rid='different') + DONE,
            chunk({'tool_calls':[call(0, 'c0', 'analyze', '{"text":"a"}')]}) + chunk(finish='stop') + DONE,
            chunk({'tool_calls':[call(0, 'c0', 'analyze', '{"text":"a"}'),
                                 call(1, 'c0', 'analyze', '{"text":"b"}')]}) + chunk(finish='tool_calls') + DONE,
        ]:
            with self.assertRaises(ValueError):
                read_reply(io.BytesIO(data))

    def test_partial_frame_and_limit_rejected(self):
        with self.assertRaises(ValueError):
            read_reply(io.BytesIO(chunk({'content': 'x'}).removesuffix(b'\r\n')))
        with self.assertRaises(ValueError):
            read_reply(io.BytesIO(chunk({'content':'x'*200})), limit=64)

    def test_unknown_tool_and_unsupported_delta_rejected(self):
        for data in [
            chunk({'tool_calls':[call(0, 'c0', 'shell', '{}')]}) + chunk(finish='tool_calls') + DONE,
            chunk({'audio':'not supported'}) + chunk(finish='stop') + DONE,
        ]:
            with self.assertRaises(ValueError):
                read_reply(io.BytesIO(data))

    def test_complete_stream_still_requires_full_batch_schema_validation(self):
        self.replies.append(chunk({'tool_calls': [
            call(0, 'c0', 'analyze', '{"text":"a"}'),
            call(1, 'c1', 'analyze', '{"text":7}')]})
            + chunk(finish='tool_calls') + DONE)
        effects = []
        with self.assertRaises(HarnessError):
            self.harness(effects).run('fixture')
        self.assertEqual(effects, [])
        self.assertEqual(len(self.requests), 1)
