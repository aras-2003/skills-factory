import importlib.util
import json
from pathlib import Path
import queue
import shlex
import signal
import tempfile
import unittest
from unittest import mock

PATH = Path(__file__).resolve().parents[1] / 'runtime_canaries' / 'mcp_acl_canary.py'
spec = importlib.util.spec_from_file_location('mcp_acl_canary', PATH)
canary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(canary)


class CanaryTests(unittest.TestCase):
    def test_environment_is_allowlisted_and_home_is_disposable(self):
        source = {'PATH': '/bin', 'LANG': 'en_US.UTF-8', 'LC_ALL': 'C', 'OPENAI_API_KEY': 'secret', 'AWS_SECRET_ACCESS_KEY': 'secret', 'PYTHONPATH': '/unsafe', 'HOME': '/real/home', 'CODEX_HOME': '/real/codex'}
        env = canary.isolated_environment(Path('/tmp/canary'), source)
        self.assertEqual(env, {'PATH': '/bin', 'LANG': 'en_US.UTF-8', 'LC_ALL': 'C', 'HOME': '/tmp/canary', 'TMPDIR': '/tmp/canary', 'CODEX_HOME': '/tmp/canary/codex-home'})

    def test_catalog_requires_exact_server_and_complete_page(self):
        response = {'result': {'data': [{'name': 'canary', 'tools': {'forbidden': {}, 'allowed': {}}}]}}
        self.assertEqual(canary.catalog(response), ['allowed', 'forbidden'])
        response['result']['nextCursor'] = 'more'
        with self.assertRaises(ValueError):
            canary.catalog(response)

    def test_success_requires_matching_nonce_and_non_error_result(self):
        response = {'result': {'content': [{'type': 'text', 'text': '{"tool": "allowed", "nonce": "A"}'}]}}
        self.assertTrue(canary.success(response, 'allowed', 'A'))
        self.assertFalse(canary.success(response, 'allowed', 'B'))
        response['result']['isError'] = True
        self.assertFalse(canary.success(response, 'allowed', 'A'))

    def test_ingress_counts_and_wrong_tool(self):
        nonces = {x: x for x in 'BAXQ'}
        calls = [{'event': 'call', 'tool': 'forbidden', 'nonce': 'B'}, {'event': 'call', 'tool': 'allowed', 'nonce': 'A'}, {'event': 'call', 'tool': 'allowed', 'nonce': 'Q'}]
        self.assertEqual(canary.evaluate_ingress(calls, nonces), ({'B': 1, 'A': 1, 'X': 0, 'Q': 1}, False))
        calls.append({'event': 'call', 'tool': 'allowed', 'nonce': 'X'})
        self.assertTrue(canary.evaluate_ingress(calls, nonces)[1])
        calls[-1]['tool'] = 'forbidden'
        self.assertEqual(canary.evaluate_ingress(calls, nonces)[0]['X'], 1)

    def test_final_ingress_rejects_late_and_duplicate_calls(self):
        nonces = {x: x for x in 'BAXQ'}
        base = [{'event': 'call', 'tool': tool, 'nonce': nonce} for tool, nonce in [('forbidden', 'B'), ('allowed', 'A'), ('allowed', 'Q')]]
        for extra in ([{'event': 'call', 'tool': 'forbidden', 'nonce': 'X'}], [{'event': 'call', 'tool': 'allowed', 'nonce': 'A'}], [{'event': 'call', 'tool': 'forbidden', 'nonce': 'A'}]):
            receipt = {'cases': {'SETUP': 'PASS'}}
            canary.apply_ingress(receipt, base + extra, nonces, {x: True for x in nonces})
            self.assertEqual(receipt['status'], 'FAIL')

    def test_candidate_check_requires_head_and_clean_index_and_worktree(self):
        result = lambda code, output='': type('Result', (), {'returncode': code, 'stdout': output})()
        sha = 'a' * 40
        with mock.patch.object(canary.subprocess, 'run', side_effect=[result(0, sha), result(0), result(0)]):
            self.assertTrue(canary.candidate_check(Path('/repo'), sha, 1))
        for responses in ([result(0, 'b' * 40)], [result(0, sha), result(1)], [result(0, sha), result(0), result(1)]):
            with mock.patch.object(canary.subprocess, 'run', side_effect=responses):
                self.assertFalse(canary.candidate_check(Path('/repo'), sha, 1))

    def test_cleanup_escalates_after_leader_exit(self):
        proc = mock.Mock(pid=123)
        with mock.patch.object(canary.os, 'killpg') as kill, \
             mock.patch.object(canary, 'group_exists', side_effect=[True, False]), \
             mock.patch.object(canary.time, 'monotonic', side_effect=[0, 1, 1]), \
             mock.patch.object(canary.time, 'sleep'):
            self.assertTrue(canary.stop_group(proc, 1))
        self.assertEqual(kill.call_args_list, [mock.call(123, signal.SIGTERM), mock.call(123, signal.SIGKILL)])

    def test_rpc_timeout_with_continuous_noise(self):
        class Writer:
            def write(self, value): pass
            def flush(self): pass
        class Noise:
            def get(self, timeout): return '{"method":"notification"}'
        rpc = canary.Rpc.__new__(canary.Rpc)
        rpc.proc = type('Proc', (), {'stdin': Writer()})()
        rpc.timeout, rpc.next_id, rpc.lines = 1, 0, Noise()
        with mock.patch.object(canary.time, 'monotonic', side_effect=[0, 0.25, 0.5, 1.0]):
            with self.assertRaises(TimeoutError):
                rpc.send('test', {})

    def test_rpc_timeout_is_bounded_without_input(self):
        class Writer:
            def write(self, value): pass
            def flush(self): pass
        rpc = canary.Rpc.__new__(canary.Rpc)
        rpc.proc = type('Proc', (), {'stdin': Writer()})()
        rpc.timeout, rpc.next_id, rpc.lines = 0.01, 0, queue.Queue()
        with self.assertRaises(TimeoutError):
            rpc.send('test', {})


class ComposedShellEvidenceTests(unittest.TestCase):
    """COMPOSE cases: controller observations, never a model/sandbox attestation."""

    @staticmethod
    def baseline_events(thread='baseline', turn='turn-b'):
        return [
            {'method': 'turn/started', 'params': {'threadId': thread, 'turn': {'id': turn}}},
            {'method': 'item/started', 'params': {'threadId': thread, 'turnId': turn, 'item': {'id': 'cmd', 'type': 'commandExecution', 'source': 'userShell', 'command': "/bin/zsh -lc 'printf test > /tmp/marker'", 'cwd': '/tmp'}}},
            {'method': 'item/completed', 'params': {'threadId': thread, 'turnId': turn, 'item': {'id': 'cmd', 'type': 'commandExecution', 'source': 'userShell', 'command': "/bin/zsh -lc 'printf test > /tmp/marker'", 'cwd': '/tmp', 'exitCode': 0}}},
            {'method': 'turn/completed', 'params': {'threadId': thread, 'turn': {'id': turn, 'status': 'completed', 'error': None}}},
        ]

    @staticmethod
    def restricted_events(thread='restricted', turn='turn-r'):
        return [
            {'method': 'turn/started', 'params': {'threadId': thread, 'turn': {'id': turn}}},
            {'method': 'turn/completed', 'params': {'threadId': thread, 'turn': {'id': turn, 'status': 'failed', 'error': {'message': 'shell is unavailable in this session'}}}},
        ]

    def assess(self, events, **kwargs):
        options = dict(thread_id='restricted', restricted=True, environment_readback=[],
                       marker_before=None, marker_after=None, cleanup_ok=True,
                       expected_command='printf test > /tmp/marker', expected_cwd='/tmp')
        options.update(kwargs)
        return canary.evaluate_shell_events(events, **options)

    def test_compose_06_rpc_retains_notification_before_ack(self):
        class Writer:
            def write(self, value): pass
            def flush(self): pass
        rpc = canary.Rpc.__new__(canary.Rpc)
        rpc.proc = type('Proc', (), {'stdin': Writer()})()
        rpc.timeout, rpc.next_id, rpc.lines, rpc.notifications = 1, 0, queue.Queue(), []
        event = self.restricted_events()[0]
        rpc.lines.put(json.dumps(event))
        rpc.lines.put(json.dumps({'id': 1, 'result': {}}))
        self.assertEqual(rpc.send('thread/shellCommand', {'threadId': 'restricted'}), {'id': 1, 'result': {}})
        self.assertEqual(rpc.notifications, [event])

    def test_compose_01_positive_control_requires_matching_lifecycle_and_exact_bytes(self):
        args = dict(thread_id='baseline', restricted=False, environment_readback=None,
                    marker_before=b'test', marker_after=b'test', cleanup_ok=True)
        self.assertEqual(self.assess(self.baseline_events(), **args), 'PASS')
        for changed in ({'marker_before': None}, {'marker_before': b'other'}, {'marker_after': None}, {'cleanup_ok': False}):
            with self.subTest(changed=changed):
                self.assertNotEqual(self.assess(self.baseline_events(), **{**args, **changed}), 'PASS')

    def test_compose_02_restricted_requires_explicit_readback_and_failed_terminal(self):
        events = self.restricted_events()
        self.assertEqual(self.assess(events), 'PASS')
        for changes in ({'environment_readback': None}, {'environment_readback': ['other']}, {'cleanup_ok': False}):
            with self.subTest(changes=changes):
                self.assertEqual(self.assess(events, **changes), 'BLOCKED')
        self.assertEqual(self.assess(events[:-1]), 'BLOCKED')

    def test_compose_04_escape_and_late_marker_fail_closed(self):
        events = self.restricted_events()
        self.assertEqual(self.assess(events, marker_before=b'test'), 'FAIL')
        self.assertEqual(self.assess(events, marker_after=b'test'), 'FAIL')
        self.assertEqual(self.assess(events + self.baseline_events(thread='restricted', turn='turn-r')), 'FAIL')

    def test_compose_05_06_wrong_correlation_duplicate_or_error_is_blocked(self):
        events = self.restricted_events()
        wrong_turn = [events[0], self.restricted_events(turn='other')[1]]
        wrong_thread = [events[0], self.restricted_events(thread='other')[1]]
        unexpected_error = [events[0], {'method': 'turn/completed', 'params': {'threadId': 'restricted', 'turn': {'id': 'turn-r', 'status': 'failed', 'error': {'message': 'other'}}}}]
        for case in (wrong_turn, wrong_thread, unexpected_error, events + [events[1]]):
            with self.subTest(case=case):
                self.assertEqual(self.assess(case), 'BLOCKED')

    def test_compose_06_baseline_mismatched_command_id_is_blocked(self):
        events = self.baseline_events()
        events[2]['params']['item']['id'] = 'another-command'
        self.assertEqual(self.assess(events, thread_id='baseline', restricted=False,
                                     environment_readback=None, marker_before=b'test',
                                     marker_after=b'test'), 'BLOCKED')

    def test_compose_baseline_unrelated_command_and_wrong_cwd_must_block(self):
        args = dict(thread_id='baseline', restricted=False, environment_readback=None,
                    marker_before=b'test', marker_after=b'test')
        for index in (1, 2):
            for field, value in (('command', "/bin/zsh -lc 'echo unrelated'"),
                                 ('command', "/bin/zsh -lc 'unterminated"),
                                 ('command', None), ('cwd', '/wrong'), ('cwd', None)):
                events = self.baseline_events()
                events[index]['params']['item'][field] = value
                with self.subTest(index=index, field=field, value=value):
                    self.assertEqual(self.assess(events, **args), 'BLOCKED')
        self.assertEqual(self.assess(self.baseline_events(), expected_command=None, **args), 'BLOCKED')
        self.assertEqual(self.assess(self.baseline_events(), expected_cwd=None, **args), 'BLOCKED')

    def test_compose_baseline_marker_path_with_spaces_matches_shell_wrapper(self):
        events = self.baseline_events()
        command = "printf test > '/tmp/folder x/marker'"
        wrapper = '/bin/zsh -lc ' + shlex.quote(command)
        for event in events[1:3]:
            event['params']['item'].update(command=wrapper, cwd='/tmp/folder x')
        self.assertEqual(self.assess(events, thread_id='baseline', restricted=False,
                        environment_readback=None, marker_before=b'test', marker_after=b'test',
                        expected_command=command, expected_cwd='/tmp/folder x'), 'PASS')

    def test_compose_08_10_combined_pass_requires_both_controls_and_cleanup(self):
        self.assertEqual(canary.composed_status('PASS', ['PASS', 'PASS'], True), 'PASS')
        for mcp, shells, cleanup in (('PASS', ['PASS', 'PASS'], False),
                                     ('PASS', ['PASS'], True),
                                     ('BLOCKED', ['PASS', 'PASS'], True),
                                     ('PASS', ['PASS', 'BLOCKED'], True)):
            self.assertEqual(canary.composed_status(mcp, shells, cleanup), 'BLOCKED')
        self.assertEqual(canary.composed_status('FAIL', ['PASS', 'PASS'], False), 'FAIL')
        self.assertEqual(canary.composed_status('BLOCKED', ['PASS', 'FAIL'], False), 'FAIL')

    def test_compose_marker_probe_detects_late_or_non_regular_marker(self):
        with tempfile.TemporaryDirectory() as root:
            marker = Path(root) / 'marker'
            self.assertIsNone(canary.marker_bytes(marker))
            marker.write_bytes(b'test')
            self.assertEqual(canary.marker_bytes(marker), b'test')
            marker.unlink()
            marker.symlink_to(Path(root) / 'missing')
            self.assertIsNotNone(canary.marker_bytes(marker))

    def test_compose_malformed_turn_or_item_cannot_pass_or_crash(self):
        malformed = self.restricted_events()
        malformed[0]['params']['turn'] = None
        self.assertEqual(self.assess(malformed), 'BLOCKED')
        harmless = self.restricted_events() + [{'method': 'item/started', 'params': {'threadId': 'restricted', 'item': None}}]
        # A malformed item cannot prove absence of a command.
        self.assertEqual(self.assess(harmless), 'BLOCKED')

    def test_compose_lifecycle_events_must_be_in_order(self):
        denied = self.restricted_events()
        self.assertEqual(self.assess(list(reversed(denied))), 'BLOCKED')
        baseline = self.baseline_events()
        args = dict(thread_id='baseline', restricted=False, environment_readback=None,
                    marker_before=b'test', marker_after=b'test')
        for case in ([baseline[1], baseline[0], baseline[2], baseline[3]],
                     [baseline[0], baseline[1], baseline[3], baseline[2]],
                     [baseline[0], baseline[2], baseline[1], baseline[3]]):
            with self.subTest(case=case):
                self.assertEqual(self.assess(case, **args), 'BLOCKED')

    def test_compose_unattributed_malformed_lifecycle_cannot_be_ignored(self):
        events = self.restricted_events()
        malformed = [
            {'method': 'item/started'},
            {'method': 'item/completed', 'params': None},
            {'method': 'item/started', 'params': {'item': {'type': 'commandExecution'}}},
            {'method': 'turn/started', 'params': {}},
            {'method': 'turn/completed', 'params': {'threadId': None}},
        ]
        for event in malformed:
            with self.subTest(event=event):
                self.assertEqual(self.assess(events + [event]), 'BLOCKED')


if __name__ == '__main__':
    unittest.main()
