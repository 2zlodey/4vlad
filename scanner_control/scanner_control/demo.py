"""Explicit localhost node emulator; exercises the same UDP path as real hardware."""
from __future__ import annotations
import math
import socket
import struct
import threading
import time
import numpy as np

class DemoNode(threading.Thread):
    def __init__(self, server, node_id=12345, drop_op=None):
        super().__init__(daemon=True, name='demo-scanner-node')
        self.server = tuple(server)
        self.node_id = node_id
        self.drop_op = drop_op
        self.stop_event = threading.Event()
        self.ready = threading.Event()
        self.endpoint = None
        self.received = []
        self.active = 255
        self.settings = {}
        self.lna = self.vga = None
        self.job = 0
        self.job_started = 0
        self.phase = 0

    def stop(self):
        self.stop_event.set()
        self.join(timeout=2)

    def run(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(('127.0.0.1', 0))
            sock.settimeout(.03)
            self.endpoint = sock.getsockname()
            h = struct.pack('<IqqHiddd', 1, int(time.time()), 0, self.endpoint[1], self.node_id, 1.0, 30.5, 50.4)
            h += b''.join(struct.pack('<iiidiid', i, 70, 6000, 0.0, 0, 0, 0.0) for i in range(16))
            last_handshake = 0
            accepted = False
            self.ready.set()
            while not self.stop_event.is_set():
                if not accepted and time.monotonic() - last_handshake > .3:
                    sock.sendto(h, self.server)
                    last_handshake = time.monotonic()
                try:
                    raw, peer = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                if peer != self.server:
                    continue
                if len(raw) == 52:
                    accepted = True
                    continue
                if len(raw) < 5:
                    continue
                rid, op = struct.unpack_from('<IB', raw)
                self.received.append((rid, op, raw))
                if op == self.drop_op:
                    continue
                response = self.reply(rid, op, raw[5:])
                sock.sendto(response, peer)
                if op == 0xde:
                    return

    def reply(self, rid, op, body):
        header = struct.pack('<IB', rid, op)
        if op == 1:
            return header + b'DEMO-0.1\0\0'
        if op == 4:
            # 12-bit SC16/Q11 radio, no name is transmitted in this protocol.
            descriptor = struct.pack('<BBBBIQQIIIIIIIhhhBBBBBB16I',
                0, 2, 2, 1, 63, 70_000_000, 6_000_000_000,
                0, 521000, 61440000, 0, 200000, 56000000, 0,
                -1500, 6000, 100, 12, 2, 1, 0, 2, 0, *([0] * 16))
            return header + bytes([0, 1, self.active]) + descriptor
        if op == 5:
            target = body[0]
            if target not in (0, 255):
                return header + b'\x02\xff'
            if self.active != target:
                self.settings.clear()
            self.active = target
            return header + bytes([0, target])
        if op in (0xc8, 0xc9):
            return header + bytes([8, body[0]]) + (b'\0' if op == 0xc8 else b'\0\0')
        if op == 0xde:
            return header + b'\0'
        if self.active == 255:
            return header + b'\x04'
        if op == 0x69:
            self.settings.clear()
            return header + b'\0'
        ch = body[0] if body else 0
        if ch > 1 and op not in (0x72, 0x73):
            return header + b'\x05'
        if op in (0x64, 0x65, 0x68):
            value = struct.unpack_from('<I', body, 1)[0]
            lo, hi = {0x64: (70000, 6000000), 0x65: (521, 61440), 0x68: (200, 56000)}[op]
            if not lo <= value <= hi:
                return header + b'\x06'
            self.settings[ch, op] = value
            return header + struct.pack('<BBI', 0, ch, value)
        if op in (0x6a, 0x6c):
            value = self.settings.get((ch, 0x64 if op == 0x6a else 0x65))
            return header + (b'\x03' if value is None else struct.pack('<BBI', 0, ch, value))
        if op in (0x66, 0x67):
            return header + struct.pack('<BBB', 8, ch, 0)
        if op in (0x6b, 0x6d):
            return header + struct.pack('<BBh', 0, ch, 3000 if op == 0x6b else -3240)
        if op == 0x6e:
            return header + struct.pack('<BBbb', 0, ch, 30, 0)
        if op in (2, 3):
            frequency = struct.unpack_from('<I', body, 1)[0]
            if op == 3:
                stop = struct.unpack_from('<I', body, 5)[0]
                self.settings[ch, 0x64] = stop
                return header + struct.pack('<BIh', ch, (frequency + stop) // 2, -5520)
            self.settings[ch, 0x64] = frequency
            power = -6800 + int(1400 * math.exp(-((frequency - 1004000) / 2500) ** 2))
            return header + struct.pack('<Bh', ch, power)
        if op in (0x70, 0x71):
            count = struct.unpack_from('<H', body, 1)[0]
            if any((ch, code) not in self.settings for code in (0x64, 0x65, 0x68)):
                return header + b'\x03'
            if op == 0x71:
                return header + struct.pack('<BBBH I', 0, ch, 2, count, count * 4)
            n = np.arange(count) + self.phase
            self.phase += count
            signal = .24 * np.exp(2j * np.pi * .123 * n) + .06 * np.exp(-2j * np.pi * .27 * n)
            rng = np.random.default_rng(self.phase)
            signal += .01 * (rng.normal(size=count) + 1j * rng.normal(size=count))
            iq = np.empty((count, 2), dtype='<i2')
            iq[:, 0] = np.rint(signal.real * 2048)
            iq[:, 1] = np.rint(signal.imag * 2048)
            return header + struct.pack('<BBBH', 0, ch, 2, count) + iq.tobytes()
        if op == 0x72:
            self.job += 1
            self.job_started = time.monotonic()
            self.det_antenna = body[1]
            return header + struct.pack('<BIB', 0, self.job, self.det_antenna)
        if op == 0x73:
            job, offset = struct.unpack('<II', body)
            if job != self.job or not job:
                return header + struct.pack('<BIBHBBIIH', 2, job, 0, 0, 0, 1, 0, 0, 0)
            complete = time.monotonic() - self.job_started > .3
            count = min(64, 137 - offset) if complete else 0
            state = 2 if complete else 1
            result = header + struct.pack('<BIBHBBIIH', 0, job, state, 1000 if complete else 400,
                                          self.det_antenna, 1, 137 if complete else 0, offset, count)
            return result + b''.join(struct.pack('<QIhh', 800000 + i * 35000, 75 + i % 5 * 20,
                                                 -8000 + i % 20 * 100, 1200 + i % 30 * 50)
                                       for i in range(offset, offset + count))
        return header + b'\x08'
