"""Single-flight UDP server. UI drains events, sockets never run on the UI thread."""
from __future__ import annotations
import queue
import secrets
import socket
import struct
import threading
import time
from dataclasses import dataclass
from . import protocol as p

@dataclass
class Command:
    token: int
    peer: tuple
    opcode: int
    args: tuple
    timeout: float = 2.0
    epoch: int = 0

class Server(threading.Thread):
    def __init__(self, address='0.0.0.0', port=26531):
        super().__init__(daemon=True, name='scanner-udp')
        self.address, self.port = address, port
        self.commands = queue.Queue(maxsize=64)
        self.events = queue.Queue(maxsize=2048)
        self.stop_event = threading.Event()
        self.ids = secrets.randbelow(0xffffff00) + 1
        self._next_token = 0
        self.epochs = {}

    def emit(self, kind, **values):
        # Backpressure is intentional; measurements cannot silently lose completion events.
        while not self.stop_event.is_set():
            try:
                self.events.put(dict(kind=kind, **values), timeout=.05)
                break
            except queue.Full:
                pass

    def submit(self, peer, opcode, args=(), timeout=2):
        self._next_token += 1
        cmd = Command(self._next_token, tuple(peer), opcode, tuple(args), timeout, self.epochs.get(tuple(peer), 0))
        self.commands.put_nowait(cmd)
        return cmd.token

    def stop(self):
        self.stop_event.set()
        self.join(timeout=2)

    def run(self):
        current = None
        known = set()
        handshakes = {}
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                # No SO_REUSEADDR: binding a duplicate control server must fail visibly.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1_048_576)
                sock.bind((self.address, self.port))
                sock.settimeout(.02)
                self.port = sock.getsockname()[1]
                self.emit('listening', port=self.port)
                while not self.stop_event.is_set():
                    if current is None:
                        try:
                            cmd = self.commands.get_nowait()
                            self.ids = (self.ids + 1) & 0xffffffff or 1
                            data = p.request(self.ids, cmd.opcode, *cmd.args)
                            if cmd.peer not in known or cmd.epoch != self.epochs.get(cmd.peer):
                                self.emit('error', token=cmd.token, message='Узел не зарегистрирован или его сессия обновилась')
                            else:
                                sock.sendto(data, cmd.peer)
                                current = (cmd, self.ids, time.monotonic())
                                self.emit('wire', direction='TX', peer=cmd.peer, raw=data, token=cmd.token)
                        except queue.Empty:
                            pass
                    try:
                        raw, peer = sock.recvfrom(65535)
                    except socket.timeout:
                        raw = None
                    except ConnectionResetError:
                        # Windows UDP ICMP is not a reply and does not establish command failure.
                        raw = None
                    if raw is not None:
                        if len(raw) == 626:
                            try:
                                node = p.parse_handshake(raw)
                                endpoint = (peer[0], node['reply_port'])
                                sock.sendto(p.session_reply(), endpoint)
                                known.add(endpoint)
                                if handshakes.get(endpoint) != raw:
                                    handshakes[endpoint] = raw
                                    self.epochs[endpoint] = self.epochs.get(endpoint, 0) + 1
                                    if current and current[0].peer == endpoint:
                                        self.emit('error', token=current[0].token,
                                                  message='Узел повторно зарегистрирован; состояние предыдущей команды неизвестно')
                                        current = None
                                    self.emit('node', peer=endpoint, node=node)
                            except (p.ProtocolError, ValueError) as error:
                                self.emit('notice', message=f'Некорректное рукопожатие: {error}')
                        elif current and peer == current[0].peer and len(raw) >= 5:
                            cmd, rid, started = current
                            if struct.unpack_from('<IB', raw) == (rid, cmd.opcode):
                                self.emit('wire', direction='RX', peer=peer, raw=raw, token=cmd.token)
                                try:
                                    result = p.parse_response(raw, rid, cmd.opcode, cmd.args)
                                    self.emit('reply', token=cmd.token, peer=peer, result=result,
                                              elapsed_ms=(time.monotonic() - started) * 1000)
                                except (p.ProtocolError, UnicodeError, struct.error) as error:
                                    self.emit('error', token=cmd.token, message=f'Некорректный ответ: {error}')
                                current = None
                            else:
                                self.emit('notice', message='Поздний или чужой ответ проигнорирован')
                    if current and time.monotonic() - current[2] >= current[0].timeout:
                        cmd = current[0]
                        self.emit('error', token=cmd.token, message=f'{p.NAMES[cmd.opcode]}: таймаут; состояние неизвестно')
                        current = None
        except (OSError, ValueError, struct.error) as error:
            self.emit('fatal', message=str(error))
        finally:
            self.emit('stopped')
