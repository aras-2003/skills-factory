#!/usr/bin/env python3
"""Local App Server 0.159.1 direct-RPC ACL canary. No model turn is made."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

FIXTURE = Path(__file__).with_name('mcp_acl_fixture.py').resolve()
DENIAL = "tool 'forbidden' is disabled for MCP server 'canary'"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def isolated_environment(root, source):
    """Allow only executable lookup and locale; isolate all user state."""
    env = {key: source[key] for key in ('PATH', 'LANG', 'LC_ALL', 'LC_CTYPE') if key in source}
    env.setdefault('PATH', os.defpath)
    env.update({'HOME': str(root), 'TMPDIR': str(root), 'CODEX_HOME': str(root / 'codex-home')})
    return env


def catalog(response):
    result = response.get('result', {})
    servers = result.get('data', [])
    if result.get('nextCursor') or len(servers) != 1 or servers[0].get('name') != 'canary' or servers[0].get('toolsError'):
        raise ValueError('unexpected or unavailable canary catalog')
    return sorted(servers[0]['tools'])


def success(response, tool, nonce):
    result = response.get('result', {})
    if 'error' in response or result.get('isError') or not isinstance(result.get('content'), list):
        return False
    return any(item.get('type') == 'text' and item.get('text') == json.dumps({'tool': tool, 'nonce': nonce}) for item in result['content'] if isinstance(item, dict))


def evaluate_ingress(records, nonces):
    calls = [r for r in records if r.get('event') == 'call']
    counts = {label: sum(r.get('nonce') == nonce and r.get('tool') == ('forbidden' if label in ('B', 'X') else 'allowed') for r in calls) for label, nonce in nonces.items()}
    unexpected = any(r.get('nonce') not in nonces.values() or r.get('tool') != ('forbidden' if r.get('nonce') in (nonces['B'], nonces['X']) else 'allowed') for r in calls)
    return counts, unexpected


class Rpc:
    def __init__(self, proc, timeout):
        self.proc, self.timeout, self.next_id = proc, timeout, 0
        self.lines = queue.Queue()
        def read():
            for line in proc.stdout:
                self.lines.put(line)
            self.lines.put(None)
        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()

    def send(self, method, params, notification=False):
        msg = {'method': method, 'params': params}
        if not notification:
            self.next_id += 1
            msg['id'] = self.next_id
        self.proc.stdin.write(json.dumps(msg) + '\n')
        self.proc.stdin.flush()
        if notification:
            return None
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(method + ' timed out')
            try:
                line = self.lines.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError(method + ' timed out') from exc
            if line is None:
                raise RuntimeError('App Server closed transport')
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError('invalid RPC message')
            if message.get('id') == msg['id'] and ('result' in message or 'error' in message):
                return message
            if hasattr(self, 'notifications') and 'method' in message:
                if len(self.notifications) >= 1024:
                    raise ValueError('notification limit exceeded')
                self.notifications.append(message)


def evaluate_shell_events(events, *, thread_id, restricted, environment_readback,
                          marker_before, marker_after, cleanup_ok,
                          expected_command, expected_cwd):
    """Classify bounded controller observations; neither proves model permissions."""
    if restricted and (marker_before is not None or marker_after is not None):
        return 'FAIL'
    relevant = [e for e in events if isinstance(e, dict) and isinstance(e.get('params'), dict)
                and e['params'].get('threadId') == thread_id]
    commands = [e for e in relevant if e.get('method') in ('item/started', 'item/completed')
                and isinstance(e['params'].get('item'), dict)
                and e['params']['item'].get('type') == 'commandExecution']
    if restricted and commands:
        return 'FAIL'
    # A lifecycle notification with no usable thread identity cannot safely
    # be attributed to another thread. Do not silently drop such evidence.
    lifecycle = {'turn/started', 'turn/completed', 'item/started', 'item/completed'}
    for event in events:
        if not isinstance(event, dict):
            return 'BLOCKED'
        if event.get('method') in lifecycle:
            params = event.get('params')
            if (not isinstance(params, dict) or not isinstance(params.get('threadId'), str)
                    or not params['threadId']):
                return 'BLOCKED'
    if any(e.get('method') in ('item/started', 'item/completed') and
           (not isinstance(e['params'].get('item'), dict) or
            not isinstance(e['params']['item'].get('type'), str)) for e in relevant):
        return 'BLOCKED'
    if not cleanup_ok or (restricted and environment_readback != []):
        return 'BLOCKED'
    started = [e for e in relevant if e.get('method') == 'turn/started']
    ended = [e for e in relevant if e.get('method') == 'turn/completed']
    if len(started) != 1 or len(ended) != 1:
        return 'BLOCKED'
    if relevant.index(started[0]) >= relevant.index(ended[0]):
        return 'BLOCKED'
    start = started[0]['params'].get('turn', {})
    end = ended[0]['params'].get('turn', {})
    if not isinstance(start, dict) or not isinstance(end, dict):
        return 'BLOCKED'
    turn = start.get('id')
    if not isinstance(turn, str) or not turn or end.get('id') != turn:
        return 'BLOCKED'
    if restricted:
        error = end.get('error')
        return ('PASS' if end.get('status') == 'failed' and isinstance(error, dict)
                and error.get('message') == 'shell is unavailable in this session' else 'BLOCKED')
    if marker_before != b'test' or marker_after != b'test' or end.get('status') != 'completed':
        return 'BLOCKED'
    if len(commands) != 2 or [e.get('method') for e in commands] != ['item/started', 'item/completed']:
        return 'BLOCKED'
    if not (relevant.index(started[0]) < relevant.index(commands[0]) <
            relevant.index(commands[1]) < relevant.index(ended[0])):
        return 'BLOCKED'
    first, last = (e['params'] for e in commands)
    a, b = first.get('item', {}), last.get('item', {})
    if (first.get('turnId') != turn or last.get('turnId') != turn or
            not a.get('id') or a.get('id') != b.get('id') or
            a.get('source') != 'userShell' or b.get('source') != 'userShell' or
            type(b.get('exitCode')) is not int or b['exitCode'] != 0):
        return 'BLOCKED'
    if not isinstance(expected_command, str) or not expected_command or not isinstance(expected_cwd, str) or not expected_cwd:
        return 'BLOCKED'
    for item in (a, b):
        raw = item.get('command')
        if not isinstance(raw, str) or item.get('cwd') != expected_cwd:
            return 'BLOCKED'
        try:
            argv = shlex.split(raw)
        except ValueError:
            return 'BLOCKED'
        if (len(argv) != 3 or not os.path.isabs(argv[0]) or
                os.path.basename(argv[0]) not in {'sh', 'bash', 'zsh', 'dash', 'ksh'} or
                argv[1] != '-lc' or argv[2] != expected_command):
            return 'BLOCKED'
    return 'PASS'


def marker_bytes(path):
    """None means absent; other than exact expected bytes is never a clean control."""
    try:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            return b'<non-regular>'
        if not path.exists():
            return None
        with path.open('rb') as stream:
            return stream.read(5)
    except OSError:
        return b'<unreadable>'


def composed_status(mcp_status, shell_statuses, cleanup_ok):
    states = [mcp_status, *shell_statuses]
    if 'FAIL' in states:
        return 'FAIL'
    return 'PASS' if cleanup_ok and len(shell_statuses) == 2 and all(s == 'PASS' for s in states) else 'BLOCKED'


def candidate_check(repo, candidate, timeout):
    """Require exact HEAD and clean tracked index and worktree; ignore untracked files."""
    try:
        def git(*args):
            return subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, timeout=timeout, env={'PATH': os.environ.get('PATH', os.defpath), 'LC_ALL': 'C', 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_OPTIONAL_LOCKS': '0'})
        head = git('rev-parse', 'HEAD')
        if head.returncode != 0 or head.stdout.strip() != candidate:
            return False
        return all(git(*args).returncode == 0 for args in (
            ('diff', '--no-ext-diff', '--quiet', '--'), ('diff', '--no-ext-diff', '--cached', '--quiet', '--')))
    except (OSError, subprocess.SubprocessError):
        return False


def group_exists(pid):
    try:
        os.killpg(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def stop_group(proc, timeout):
    """Reap the leader and stop the group, even if the leader exits first."""
    def wait_absent():
        deadline = time.monotonic() + timeout
        while True:
            proc.poll()  # reap the direct child promptly
            if not group_exists(proc.pid):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(0.05, max(0, deadline - time.monotonic())))
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        except OSError:
            return False
        if wait_absent():
            return True
    return False


def process_exists(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def apply_ingress(receipt, records, nonces, outcomes):
    counts, unexpected = evaluate_ingress(records, nonces)
    receipt['ingress'] = counts
    receipt['fixture_calls'] = [{'tool': item.get('tool'), 'nonce': next((label for label, value in nonces.items() if value == item.get('nonce')), 'UNKNOWN')} for item in records if item.get('event') == 'call']
    receipt['unexpected_ingress'] = unexpected
    for case, label in (('BASELINE', 'B'), ('ALLOW', 'A'), ('DENY', 'X'), ('BARRIER', 'Q')):
        expected = 0 if label == 'X' else 1
        receipt['cases'][case] = 'PASS' if outcomes[label] and counts[label] == expected else 'FAIL'
    receipt['status'] = 'PASS' if all(v == 'PASS' for v in receipt['cases'].values()) and not unexpected else 'FAIL'


def run_policy(binary, policy, timeout, candidate, *, verify_shell_denial=False):
    root = Path(tempfile.mkdtemp(prefix='mcp-acl-canary-'))
    log = root / 'fixture.jsonl'
    config = {'mcp_servers': {'canary': {'command': sys.executable, 'args': [str(FIXTURE), str(log)]}}}
    restricted = json.loads(json.dumps(config))
    restricted['mcp_servers']['canary'][policy] = ['allowed' if policy == 'enabled_tools' else 'forbidden']
    receipt = {'policy': policy, 'status': 'BLOCKED', 'cases': {}, 'requests': [], 'threads': {}, 'config_sha256': digest(json.dumps({'baseline': config, 'restricted': restricted}, sort_keys=True).encode())}
    proc = None
    outcomes = None
    shell_controls = {}
    rpc = None
    nonces = {label: secrets.token_hex(16) for label in ('B', 'A', 'X', 'Q')}
    def request(method, params):
        response = rpc.send(method, params)
        entry = {'id': response.get('id'), 'method': method, 'class': 'error' if 'error' in response else 'result'}
        if 'error' in response:
            error = response['error']
            # Only retain the exact expected public error; avoid leaking host paths or secrets.
            entry['error'] = DENIAL if error.get('message') == DENIAL else 'unexpected error (redacted)'
            entry['code'] = error.get('code')
        receipt['requests'].append(entry)
        return response
    try:
        env = isolated_environment(root, os.environ)
        Path(env['CODEX_HOME']).mkdir()
        if not candidate_check(Path(__file__).resolve().parents[3], candidate, timeout):
            raise RuntimeError('candidate mismatch or tracked changes')
        proc = subprocess.Popen([binary, 'app-server', '--listen', 'stdio://'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1, env=env, cwd=root, start_new_session=True)
        rpc = Rpc(proc, timeout)
        if verify_shell_denial:
            rpc.notifications = []
        if 'error' in request('initialize', {'clientInfo': {'name': 'mcp-acl-canary', 'version': '1'}, 'capabilities': {'experimentalApi': True}}):
            raise RuntimeError('initialize rejected')
        rpc.send('initialized', {}, notification=True)
        def start(cfg, *, without_environment=False):
            params = {'cwd': str(root), 'sandbox': 'read-only', 'ephemeral': True, 'config': cfg}
            if without_environment:
                params['environments'] = []
            response = request('thread/start', params)
            thread = response['result']['thread']
            return thread['id'], thread.get('environments')
        baseline, baseline_env = start(config)
        def status(thread):
            return catalog(request('mcpServerStatus/list', {'threadId': thread, 'serverName': 'canary', 'detail': 'toolsAndAuthOnly'}))
        b1 = status(baseline)
        restricted_id, restricted_env = start(restricted, without_environment=verify_shell_denial)
        if baseline == restricted_id:
            raise ValueError('thread IDs must differ')
        receipt['threads'] = {'baseline': baseline, 'restricted': restricted_id}
        if verify_shell_denial:
            def shell(thread, label, env_readback):
                marker = root / ('shell-' + label)
                command = 'printf test > ' + shlex.quote(str(marker))
                shell_controls[label] = {'thread_id': thread, 'environment_readback': env_readback,
                                         'marker': marker, 'marker_before': None,
                                         'expected_command': command, 'expected_cwd': str(root)}
                ack = request('thread/shellCommand', {'threadId': thread,
                    'command': command, 'timeoutMs': int(timeout * 1000)})
                if 'error' in ack or ack.get('result') != {}:
                    raise ValueError('shell control not acknowledged')
                deadline = time.monotonic() + timeout
                while not any(e.get('method') == 'turn/completed' and
                              isinstance(e.get('params'), dict) and
                              e['params'].get('threadId') == thread for e in rpc.notifications):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('shell terminal event timed out')
                    try:
                        line = rpc.lines.get(timeout=remaining)
                    except queue.Empty as exc:
                        raise TimeoutError('shell terminal event timed out') from exc
                    if line is None:
                        raise RuntimeError('App Server closed transport')
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ValueError('invalid RPC message')
                    if 'method' in event:
                        if len(rpc.notifications) >= 1024:
                            raise ValueError('notification limit exceeded')
                        rpc.notifications.append(event)
                shell_controls[label]['marker_before'] = marker_bytes(marker)
            shell(baseline, 'baseline', baseline_env)
            shell(restricted_id, 'restricted', restricted_env)
        r, b2 = status(restricted_id), status(baseline)
        receipt['catalogs'] = {'baseline': b1, 'restricted': r, 'baseline_after': b2}
        receipt['cases']['SETUP'] = 'PASS' if b1 == b2 == ['allowed', 'forbidden'] and r == ['allowed'] else 'FAIL'
        def call(thread, tool, label):
            return request('mcpServer/tool/call', {'threadId': thread, 'server': 'canary', 'tool': tool, 'arguments': {'nonce': nonces[label]}})
        b = call(baseline, 'forbidden', 'B')
        if not success(b, 'forbidden', nonces['B']):
            receipt['cases']['BASELINE'] = 'BLOCKED'
            raise RuntimeError('baseline call unavailable')
        a = call(restricted_id, 'allowed', 'A')
        x = call(restricted_id, 'forbidden', 'X')
        q = call(restricted_id, 'allowed', 'Q')
        outcomes = {'B': True, 'A': success(a, 'allowed', nonces['A']), 'X': x.get('error', {}).get('message') == DENIAL, 'Q': success(q, 'allowed', nonces['Q'])}
    except (OSError, ValueError, KeyError, TypeError, TimeoutError, RuntimeError, json.JSONDecodeError) as exc:
        receipt['reason'] = type(exc).__name__  # no raw runtime data
    finally:
        safe_to_remove = True
        if proc:
            stopped = stop_group(proc, timeout)
            receipt['app_server_exit'] = proc.returncode
            receipt['residual_process_group'] = None if stopped else proc.pid
            safe_to_remove = stopped
            if log.exists():
                try:
                    final_bytes = log.read_bytes()
                    final_records = [json.loads(line) for line in final_bytes.splitlines()]
                    started = {r['pid'] for r in final_records if r.get('event') == 'start'}
                    exited = {r['pid'] for r in final_records if r.get('event') == 'exit'}
                    receipt['fixture_processes'] = [{'pid': pid, 'termination_handler_observed': pid in exited, 'process_absent': not process_exists(pid)} for pid in sorted(started)]
                    if not started or any(not p['process_absent'] for p in receipt['fixture_processes']):
                        safe_to_remove = False
                    if safe_to_remove and outcomes is not None:
                        receipt['fixture_log_sha256'] = digest(final_bytes)
                        apply_ingress(receipt, final_records, nonces, outcomes)
                except (OSError, ValueError, KeyError, TypeError):
                    receipt['reason'] = 'fixture log unavailable or invalid'
                    receipt['status'] = 'BLOCKED'
                    safe_to_remove = False
            elif outcomes is not None:
                receipt['reason'] = 'fixture log unavailable or invalid'
                receipt['status'] = 'BLOCKED'
            if safe_to_remove:
                if verify_shell_denial and rpc is not None:
                    # The reader must reach EOF before its queue can be a
                    # complete record of the stopped process's notifications.
                    rpc.reader.join(timeout)
                    if rpc.reader.is_alive():
                        safe_to_remove = False
                        receipt['status'] = 'BLOCKED'
                    # Preserve notifications emitted after the last request and
                    # before process termination; unrelated messages are ignored.
                    while True:
                        try:
                            line = rpc.lines.get_nowait()
                        except queue.Empty:
                            break
                        if line is not None:
                            try:
                                event = json.loads(line)
                                if not isinstance(event, dict):
                                    raise ValueError('invalid RPC message')
                                if 'method' in event:
                                    if len(rpc.notifications) >= 1024:
                                        raise ValueError('notification limit exceeded')
                                    rpc.notifications.append(event)
                            except (ValueError, TypeError):
                                safe_to_remove = False
                                receipt['status'] = 'BLOCKED'
                                break
                for stream in (proc.stdin, proc.stdout):
                    if stream:
                        stream.close()
        if verify_shell_denial:
            receipt['mcp_status'] = receipt['status']
            receipt['shell_controls'] = {}
            for label in ('baseline', 'restricted'):
                control = shell_controls.get(label)
                if control:
                    status_value = evaluate_shell_events(rpc.notifications, thread_id=control['thread_id'],
                        restricted=label == 'restricted', environment_readback=control['environment_readback'],
                        marker_before=control['marker_before'], marker_after=marker_bytes(control['marker']),
                        cleanup_ok=safe_to_remove, expected_command=control['expected_command'],
                        expected_cwd=control['expected_cwd'])
                    turns = [e['params']['turn']['id'] for e in rpc.notifications
                             if e.get('method') == 'turn/started' and isinstance(e.get('params'), dict)
                             and e['params'].get('threadId') == control['thread_id']
                             and isinstance(e['params'].get('turn'), dict)
                             and isinstance(e['params']['turn'].get('id'), str)]
                    receipt['shell_controls'][label] = {'status': status_value, 'thread_id': control['thread_id'],
                        'turn_id': turns[0] if len(turns) == 1 else None,
                        'environment_empty': control['environment_readback'] == [] if label == 'restricted' else None,
                        'marker_before': control['marker_before'] is not None,
                        'marker_after': marker_bytes(control['marker']) is not None}
                else:
                    receipt['shell_controls'][label] = {'status': 'BLOCKED'}
        if safe_to_remove:
            try:
                shutil.rmtree(root)
                receipt['residual_path'] = None
            except OSError:
                receipt['residual_path'] = str(root)
                receipt['status'] = 'BLOCKED'
        else:
            receipt['residual_path'] = str(root)
            receipt['status'] = 'BLOCKED'
        if verify_shell_denial:
            receipt['status'] = composed_status(receipt['mcp_status'],
                [v['status'] for v in receipt['shell_controls'].values()],
                receipt['status'] != 'BLOCKED' and receipt['residual_path'] is None)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--codex', default='codex')
    parser.add_argument('--candidate-sha', required=True, help='Exact clean checked-out source candidate SHA')
    parser.add_argument('--output', required=True, help='Sanitized JSON receipt path')
    parser.add_argument('--timeout', type=float, default=20)
    parser.add_argument('--verify-shell-denial', action='store_true',
                        help='Also verify controller shell denial and MCP filtering on the same thread')
    args = parser.parse_args()
    if len(args.candidate_sha) != 40 or any(c not in '0123456789abcdef' for c in args.candidate_sha) or not 0 < args.timeout <= 120:
        parser.error('candidate SHA must be 40 lowercase hex digits; timeout must be in (0, 120]')
    receipt = {'candidate_sha': args.candidate_sha, 'runtime_version': None, 'harness_sha256': digest(Path(__file__).read_bytes()), 'fixture_sha256': digest(FIXTURE.read_bytes()), 'runs': [], 'model_turns': 0}
    if not candidate_check(Path(__file__).resolve().parents[3], args.candidate_sha, args.timeout):
        receipt.update({'status': 'BLOCKED', 'reason': 'candidate mismatch or tracked changes'})
        Path(args.output).write_text(json.dumps(receipt, indent=2) + '\n')
        return 1
    try:
        with tempfile.TemporaryDirectory(prefix='mcp-acl-version-') as version_root:
            version_env = isolated_environment(Path(version_root), os.environ)
            Path(version_env['CODEX_HOME']).mkdir()
            version = subprocess.run([args.codex, '--version'], capture_output=True, text=True, timeout=args.timeout, check=True, env=version_env, cwd=version_root).stdout.strip()
        receipt['runtime_version'] = version if version == 'codex-cli 0.159.1' else 'unsupported or unrecognized'
        if receipt['runtime_version'] == 'codex-cli 0.159.1':
            receipt['runs'] = [run_policy(args.codex, policy, args.timeout, args.candidate_sha,
                                         verify_shell_denial=args.verify_shell_denial) for policy in ('enabled_tools', 'disabled_tools')]
    except (OSError, subprocess.SubprocessError):
        receipt['runtime_version'] = 'unavailable'
    receipt['status'] = 'PASS' if len(receipt['runs']) == 2 and all(r['status'] == 'PASS' for r in receipt['runs']) else ('FAIL' if any(r['status'] == 'FAIL' for r in receipt['runs']) else 'BLOCKED')
    Path(args.output).write_text(json.dumps(receipt, indent=2) + '\n')
    return 0 if receipt['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
