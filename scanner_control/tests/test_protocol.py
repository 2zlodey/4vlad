import ctypes as ct
import os
from pathlib import Path
import shutil
import struct
import subprocess
import pytest
from scanner_control import protocol as p
from scanner_control.demo import DemoNode


def test_fixed_wire_fixtures_and_signed_units():
    assert p.request(0x12345678, 2, 1, 1000000).hex() == '78563412020140420f00'
    assert len(p.request(9, 0x72, 0, 7, 1, 800000, 6000000, 100, 2048, 600, 1000, 16, 4)) == 30
    r = p.parse_response(bytes.fromhex('785634120201a8e7'), 0x12345678, 2, (1, 1000000))
    assert r['power'] == -62.32
    assert p.parse_response(struct.pack('<IBBBh', 12, 0x6b, 0, 1, -1500), 12, 0x6b, (1,))['value'] == -15


def test_descriptor_no_invented_model_name():
    d = DemoNode(('127.0.0.1', 1))
    r = p.parse_response(d.reply(5, 4, b''), 5, 4)
    f = r['frontends'][0]
    assert f['frequency_max_hz'] == 6_000_000_000
    assert f['gain_min_cdb'] == -1500
    assert 'name' not in f
    assert p.DESCRIPTOR.size == 128


def test_errors_do_not_interpret_zero_filled_fields_as_data():
    r = p.parse_response(struct.pack('<IBBBH', 5, 0x66, 8, 0, 0), 5, 0x66, (0, 40))
    assert r == dict(request_id=5, opcode=0x66, status=8)


def test_truncation_channel_count_and_job_protection():
    iq = struct.pack('<IBBBBH', 1, 0x70, 0, 0, 2, 4096) + bytes(16384)
    assert len(p.parse_response(iq, 1, 0x70, (0, 4096))['iq']) == 16384
    for damaged, args in [(iq[:-1], (0, 4096)), (iq, (1, 4096)), (iq, (0, 2048))]:
        with pytest.raises(p.ProtocolError):
            p.parse_response(damaged, 1, 0x70, args)
    with pytest.raises(p.ProtocolError):
        p.parse_response(iq, 2, 0x70, (0, 4096))
    page = struct.pack('<IBBIBHBBIIH', 1, 0x73, 0, 88, 2, 1000, 7, 1, 137, 64, 1)
    page += struct.pack('<QIhh', 6_000_000, 150, -7890, 1680)
    r = p.parse_response(page, 1, 0x73, (88, 64))
    assert r['candidates'] == [(6_000_000, 150, -7890, 1680)]
    with pytest.raises(p.ProtocolError):
        p.parse_response(page, 1, 0x73, (99, 64))
    with pytest.raises(p.ProtocolError):
        p.parse_response(page[:-1], 1, 0x73, (88, 64))


@pytest.fixture(scope='module')
def reference(tmp_path_factory):
    source = Path(os.environ.get('SCANNER_SOURCE', Path(__file__).resolve().parents[2] / 'current_scanner'))
    if not shutil.which('gcc') or not (source / 'src/protocol.c').exists():
        pytest.skip('C reference requires gcc and SCANNER_SOURCE pointing to scanner_node sources')
    out = tmp_path_factory.mktemp('reference') / 'protocol.so'
    subprocess.run(['gcc', '-shared', '-fPIC', '-I', str(source / 'include'), str(source / 'src/protocol.c'), '-o', str(out)], check=True)
    return ct.CDLL(str(out))


def c_encode(reference, name, *args):
    buffer = ct.create_string_buffer(18000)
    fn = getattr(reference, name)
    fn.restype = ct.c_size_t
    size = fn(buffer, *args)
    assert size
    return buffer.raw[:size]


def test_against_original_c_standard_and_extended_encoders(reference):
    # These bytes are produced by the ORIGINAL C implementation, independent of Python demo.
    raw = c_encode(reference, 'scanner_encode_power_response', 42, 2, 0, 1, -6234)
    assert len(raw) == 8
    assert p.parse_response(raw, 42, 2, (1, 1000000))['power'] == -62.34
    raw = c_encode(reference, 'scanner_encode_frequency_response', 9, 0x64, 0, 1, 2450000)
    assert p.parse_response(raw, 9, 0x64, (1, 2450000))['value'] == 2450000
    raw = c_encode(reference, 'scanner_encode_gain_response', 5, 0, 0, -1500)
    assert p.parse_response(raw, 5, 0x6b, (0,))['value'] == -15
    raw = c_encode(reference, 'scanner_encode_gain_stages_response', 7, 0, 0, -15, 0)
    assert p.parse_response(raw, 7, 0x6e, (0,))['lna'] == -15


def test_against_c_iq_and_detector_encoders(reference):
    payload = bytes(range(64))
    raw = c_encode(reference, 'scanner_encode_raw_iq_response', ct.c_size_t(18000),
                   55, 0, 1, 2, 16, payload, ct.c_size_t(64))
    assert p.parse_response(raw, 55, 0x70, (1, 16))['iq'] == payload
    class Candidate(ct.Structure):
        _fields_ = [('center_hz', ct.c_uint64), ('bandwidth_hz', ct.c_uint32),
                    ('power_cdbfs', ct.c_int16), ('snr_cdb', ct.c_int16)]
    c = Candidate(2_450_000_000, 150000, -7540, 1234)
    raw = c_encode(reference, 'scanner_encode_detect_result_response', ct.c_size_t(18000),
                   88, 0, 42, 2, 1000, 7, 1, 1, 0, ct.byref(c), 1)
    r = p.parse_response(raw, 88, 0x73, (42, 0))
    assert r['candidates'] == [(2450000, 150, -7540, 1234)]
