"""Wire format from scanner_node/include/protocol.h. No Qt dependency."""
from __future__ import annotations
import secrets
import struct
import time

NAMES = {1: 'VER', 2: 'MEASURE', 3: 'RANGE_MAX', 4: 'INVENTORY', 5: 'SELECT_SDR',
         0x64: 'SET_FREQUENCY', 0x65: 'SET_RATE', 0x66: 'SET_LNA', 0x67: 'SET_VGA',
         0x68: 'SET_BANDWIDTH', 0x69: 'REINITIALIZE', 0x6a: 'GET_FREQUENCY',
         0x6b: 'GET_GAIN', 0x6c: 'GET_RATE', 0x6d: 'ADC_POWER', 0x6e: 'GAIN_FIELDS',
         0x70: 'IQ', 0x71: 'SAVE_NODE_IQ', 0x72: 'DETECT_START', 0x73: 'DETECT_RESULT',
         0xc8: 'ANTENNA', 0xc9: 'RF_PATH', 0xde: 'EXIT'}
STATUS = dict(enumerate(['OK', 'INVALID', 'NOT_FOUND', 'NOT_CONFIGURED', 'NO_ACTIVE_FRONTEND',
                        'INVALID_CHANNEL', 'OUT_OF_RANGE', 'HARDWARE_ERROR', 'UNSUPPORTED',
                        'CAPTURE_ERROR', 'BUSY', 'RESULT_LIMIT']))
STATES = {0: 'IDLE', 1: 'RUNNING', 2: 'COMPLETE', 3: 'FAILED'}
DESCRIPTOR = struct.Struct('<BBBBIQQIIIIIIIhhhBBBBBB16I')
REQUESTS = {1: '', 2: 'BI', 3: 'BII', 4: '', 5: 'B', 0x64: 'BI', 0x65: 'BI',
            0x66: 'BB', 0x67: 'BB', 0x68: 'BI', 0x69: '', 0x6a: 'B', 0x6b: 'B',
            0x6c: 'B', 0x6d: 'B', 0x6e: 'B', 0x70: 'BH', 0x71: 'BH',
            0x72: 'BBBIIIHhIBB', 0x73: 'II', 0xc8: 'BB', 0xc9: 'BB', 0xde: ''}

class ProtocolError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ProtocolError(message)


def request(request_id, opcode, *args):
    require(opcode in REQUESTS, 'Unknown command')
    return struct.pack('<IB' + REQUESTS[opcode], request_id, opcode, *args)


def parse_handshake(raw):
    require(len(raw) == 626, 'Handshake must be 626 bytes')
    counter, seconds, usec, port, node_id, version, lon, lat = struct.unpack_from('<IqqHiddd', raw)
    require(port > 0 and 0 <= usec < 1_000_000, 'Invalid handshake header')
    antennas = []
    for i in range(16):
        values = struct.unpack_from('<iiidiid', raw, 50 + i * 36)
        antennas.append(dict(zip(('input', 'from', 'to', 'polar', 'type', 'dbi', 'direction'), values)))
    return dict(counter=counter, seconds=seconds, reply_port=port, node_id=node_id,
                version=version, longitude=lon, latitude=lat, antennas=antennas)


def session_reply():
    return secrets.token_bytes(44) + struct.pack('<q', time.time_ns() // 1_000_000)


def parse_response(raw, expected_id, opcode, args=()):
    require(len(raw) >= 5, 'Truncated header')
    rid, op = struct.unpack_from('<IB', raw)
    require((rid, op) == (expected_id, opcode), 'Response ID or opcode mismatch')
    result = dict(request_id=rid, opcode=op, status=0)
    if op == 1:
        require(len(raw) == 15, 'VER must be 15 bytes')
        result['version'] = raw[5:].rstrip(b'\0').decode('ascii', 'strict')
        return result
    if op in (2, 3):
        fmt = '<Bh' if op == 2 else '<BIh'
        require(len(raw) == (8 if op == 2 else 12), 'Invalid standard response length')
        values = struct.unpack_from(fmt, raw, 5)
        require(not args or values[0] == args[0], 'RX channel mismatch')
        result.update(channel=values[0], power=values[-1] / 100)
        if op == 3:
            result['frequency_khz'] = values[1]
        return result
    require(len(raw) >= 6, 'Missing status')
    result['status'] = raw[5]
    require(raw[5] in STATUS, 'Unknown status')
    # Error payloads may have fixed zero-filled fields. Never consume them as data.
    if raw[5] and op != 0x73:
        return result
    body = raw[6:]
    if op == 4:
        require(len(body) >= 2, 'Truncated inventory')
        count, active = body[:2]
        require(count <= 8 and len(body) == 2 + count * 128, 'Invalid inventory size')
        keys = ('id', 'rx_channels', 'tx_channels', 'flags', 'capabilities', 'frequency_min_hz',
                'frequency_max_hz', 'frequency_step_hz', 'sample_rate_min_hz', 'sample_rate_max_hz',
                'sample_rate_step_hz', 'bandwidth_min_hz', 'bandwidth_max_hz', 'bandwidth_step_hz',
                'gain_min_cdb', 'gain_max_cdb', 'gain_step_cdb', 'sample_resolution_bits',
                'iq_sample_format', 'agc_modes', 'bandwidth_option_count', 'antenna_paths', 'reserved')
        radios = []
        for i in range(count):
            values = DESCRIPTOR.unpack_from(body, 2 + i * 128)
            radio = dict(zip(keys, values[:23]))
            require(values[20] <= 16, 'Too many bandwidth options')
            radio['bandwidth_options'] = list(values[23:23 + values[20]])
            for base in ('frequency', 'sample_rate', 'bandwidth'):
                require(radio[base + '_min_hz'] <= radio[base + '_max_hz'], 'Invalid capability range')
            require(radio['iq_sample_format'] in (1, 2), 'Unsupported IQ format')
            radios.append(radio)
        require(len({r['id'] for r in radios}) == count, 'Duplicate frontend ID')
        require(active == 255 or active in {r['id'] for r in radios}, 'Invalid active ID')
        result.update(frontends=radios, active_id=active)
    elif op == 5:
        require(len(body) == 1, 'Invalid selection response')
        result['active_id'] = body[0]
    elif op in (0x69, 0xde):
        require(not body, 'Unexpected ACK data')
    elif op in (0x64, 0x65, 0x68, 0x6a, 0x6c):
        require(len(body) == 5, 'Invalid setting response')
        result['channel'], result['value'] = struct.unpack('<BI', body)
    elif op in (0x66, 0x67, 0xc8):
        require(len(body) == 2, 'Invalid gain/antenna response')
        result['channel'], result['value'] = body
    elif op in (0x6b, 0x6d, 0xc9):
        require(len(body) == 3, 'Invalid power/gain response')
        result['channel'], value = struct.unpack('<Bh', body)
        result['value'] = value / 100
    elif op == 0x6e:
        require(len(body) == 3, 'Invalid gain fields')
        result['channel'], result['lna'], result['vga'] = struct.unpack('<Bbb', body)
    elif op in (0x70, 0x71):
        require(len(body) >= 4, 'Truncated IQ header')
        channel, format_id, pairs = struct.unpack_from('<BBH', body)
        require(format_id in (1, 2) and 1 <= pairs <= 4096, 'Invalid IQ format/count')
        require(len(args) < 2 or pairs == args[1], 'IQ pair count mismatch')
        size = pairs * (2 if format_id == 1 else 4)
        result.update(channel=channel, format=format_id, pairs=pairs)
        if op == 0x70:
            require(len(body) == 4 + size, 'IQ payload length mismatch')
            result['iq'] = body[4:]
        else:
            require(len(body) == 8 and struct.unpack_from('<I', body, 4)[0] == size, 'Invalid saved IQ byte count')
            result['bytes'] = size
    elif op == 0x72:
        require(len(body) == 5, 'Invalid detector start response')
        result['job_id'], result['antenna_id'] = struct.unpack('<IB', body)
        require(result['job_id'] > 0, 'Missing detector job ID')
    elif op == 0x73:
        require(len(body) >= 19, 'Truncated detector page')
        job, state, progress, antenna, algorithm, total, offset, count = struct.unpack_from('<IBHBBIIH', body)
        require(state in STATES and progress <= 1000 and count <= 64 and total <= 16384,
                'Invalid detector state/count')
        require(offset <= total and offset + count <= total and len(body) == 19 + count * 16,
                'Invalid detector page bounds')
        require(not args or (job, offset) == tuple(args), 'Detector job/offset mismatch')
        result.update(job_id=job, state=state, progress=progress, antenna_id=antenna,
                      algorithm_id=algorithm, total=total, offset=offset,
                      candidates=[struct.unpack_from('<QIhh', body, 19 + i * 16) for i in range(count)])
    else:
        raise ProtocolError('Unhandled response')
    if 'channel' in result and args:
        require(result['channel'] == args[0], 'RX channel mismatch')
    return result
