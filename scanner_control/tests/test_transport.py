import queue
import socket
import struct
import time
import pytest
from scanner_control.transport import Server
from scanner_control.demo import DemoNode


def event(server, predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            e = server.events.get(timeout=.05)
        except queue.Empty:
            continue
        if predicate(e):
            return e
    raise AssertionError('Timed out waiting for event')


@pytest.fixture
def linked():
    server = Server('127.0.0.1', 0)
    server.start()
    port = event(server, lambda e: e['kind'] == 'listening')['port']
    node = DemoNode(('127.0.0.1', port))
    node.start()
    peer = event(server, lambda e: e['kind'] == 'node')['peer']
    try:
        yield server, node, peer
    finally:
        node.stop()
        server.stop()


def ask(server, peer, op, args=(), timeout=2):
    token = server.submit(peer, op, args, timeout)
    e = event(server, lambda e: e['kind'] in ('reply', 'error') and e['token'] == token)
    assert e['kind'] == 'reply', e
    return e['result']


def test_udp_all_command_families_and_three_detector_pages(linked):
    server, node, peer = linked
    assert ask(server, peer, 1)['version'] == 'DEMO-0.1'
    assert ask(server, peer, 4)['active_id'] == 255
    assert ask(server, peer, 5, (0,))['active_id'] == 0
    for op, value in [(0x64, 1000000), (0x65, 2000), (0x68, 1750)]:
        assert ask(server, peer, op, (0, value))['value'] == value
    assert ask(server, peer, 0x6a, (0,))['value'] == 1000000
    assert ask(server, peer, 0x6c, (0,))['value'] == 2000
    assert ask(server, peer, 0x6b, (0,))['value'] == 30
    assert ask(server, peer, 0x6e, (0,))['lna'] == 30
    assert ask(server, peer, 0x6d, (0,))['value'] == -32.4
    for op in (0x66, 0x67):
        assert ask(server, peer, op, (0, 0))['status'] == 8
    assert ask(server, peer, 2, (0, 1000000))['power'] < 0
    assert ask(server, peer, 3, (0, 900000, 1100000))['frequency_khz'] == 1000000
    assert len(ask(server, peer, 0x70, (0, 4096))['iq']) == 16384
    assert ask(server, peer, 0x71, (0, 4096))['bytes'] == 16384
    job = ask(server, peer, 0x72, (0, 7, 1, 800000, 6000000, 100, 2048, 600, 1000, 16, 4))['job_id']
    page = ask(server, peer, 0x73, (job, 0))
    while page['state'] == 1:
        page = ask(server, peer, 0x73, (job, 0))
    candidates = page['candidates']
    pages = 1
    while len(candidates) < page['total']:
        page = ask(server, peer, 0x73, (job, len(candidates)))
        candidates.extend(page['candidates'])
        pages += 1
    assert len(candidates) == 137 and pages == 3
    for op in (0xc8, 0xc9):
        assert ask(server, peer, op, (0, 0))['status'] == 8
    assert ask(server, peer, 0x69)['status'] == 0
    assert ask(server, peer, 5, (255,))['active_id'] == 255
    assert ask(server, peer, 0xde)['status'] == 0


def test_no_retransmission_after_timeout(linked):
    server, node, peer = linked
    node.drop_op = 0x69
    token = server.submit(peer, 0x69, (), .12)
    e = event(server, lambda e: e['kind'] == 'error' and e['token'] == token)
    assert 'состояние неизвестно' in e['message']
    assert sum(op == 0x69 for _, op, _ in node.received) == 1
    assert ask(server, peer, 1)['version'] == 'DEMO-0.1'


def test_rejects_spoofed_sender_and_late_request_id(linked):
    server, node, peer = linked
    node.drop_op = 1
    token = server.submit(peer, 1, (), .3)
    tx = event(server, lambda e: e['kind'] == 'wire' and e['direction'] == 'TX')
    rid = struct.unpack_from('<I', tx['raw'])[0]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as attacker:
        attacker.sendto(struct.pack('<IB', rid, 1) + b'FAKE'.ljust(10, b'\0'), ('127.0.0.1', server.port))
    e = event(server, lambda e: e['kind'] in ('reply', 'error') and e['token'] == token)
    assert e['kind'] == 'error'


def test_duplicate_bind_fails_instead_of_stealing_traffic(linked):
    server, _, _ = linked
    second = Server('127.0.0.1', server.port)
    second.start()
    try:
        assert event(second, lambda e: e['kind'] == 'fatal')['message']
    finally:
        second.stop()


def test_node_restart_invalidates_inflight_and_queued_commands():
    server = Server('127.0.0.1', 0)
    server.start()
    port = event(server, lambda e: e['kind'] == 'listening')['port']
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as node:
        node.bind(('127.0.0.1', 0))
        node.settimeout(1)
        peer = node.getsockname()
        def handshake(seconds):
            raw = struct.pack('<IqqHiddd', 1, seconds, 0, peer[1], 123, 1., 0., 0.) + bytes(576)
            node.sendto(raw, ('127.0.0.1', port))
            assert len(node.recvfrom(65535)[0]) == 52
        try:
            handshake(100)
            event(server, lambda e: e['kind'] == 'node')
            first = server.submit(peer, 0x64, (0, 1000000))
            second = server.submit(peer, 0x65, (0, 2000))
            assert node.recvfrom(65535)[0][4] == 0x64
            handshake(101)
            e = event(server, lambda e: e['kind'] == 'error' and e['token'] == first)
            assert 'неизвестно' in e['message']
            e = event(server, lambda e: e['kind'] == 'error' and e['token'] == second)
            assert 'сессия обновилась' in e['message']
        finally:
            server.stop()
