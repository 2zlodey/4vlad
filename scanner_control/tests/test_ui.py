import json
import os
import socket
import time
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication
from scanner_control.ui import Window


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


def wait(app, predicate, seconds=4):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.005)
    assert predicate(), 'GUI condition timed out'


def settled(w):
    return not w.pending and not w.batch_busy


@pytest.fixture
def window(app):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    w = Window(demo=True, port=port)
    w.show()
    wait(app, lambda: settled(w) and w.state().get('bw') == 1750)
    try:
        yield w
    finally:
        w.close()
        app.processEvents()


def test_full_six_tabs_fft_waterfall_recording_and_detector(app, window, tmp_path):
    w = window
    assert w.tabs.count() == 6
    w.start_stream('spectrum')
    wait(app, lambda: w.waterfall is not None)
    assert w.fft_axis is not None
    w.stop_stream()
    wait(app, lambda: settled(w))
    w.iq_path.setText(str(tmp_path / 'capture.iq'))
    w.save_iq()
    assert (tmp_path / 'capture.iq').stat().st_size == 2048 * 4
    metadata = json.loads((tmp_path / 'capture.iq.json').read_text())
    assert metadata['encoding'] == 'SC16_Q11_LE'
    assert metadata['continuity'] == 'independent_block'
    w.start_recording()
    wait(app, lambda: w.record_index >= 2)
    w.stop_stream()
    wait(app, lambda: settled(w))
    assert len(list(tmp_path.glob('capture_*.iq'))) >= 2
    w.start_detector()
    wait(app, lambda: w.det_complete, seconds=5)
    assert len(w.det_candidates) == 137
    assert w.det_table.rowCount() == 137
    assert 'получены все' in w.det_label.text()
    assert not w.det_poll
    w.read_rx()
    wait(app, lambda: settled(w))
    w.save_node_iq()
    wait(app, lambda: settled(w))
    assert w.errors == 0, w.log.toPlainText()


def test_sweep_measure_gain_errors_and_channel_cache(app, window):
    w = window
    w.range_start.setValue(999)
    w.range_stop.setValue(1001)
    w.range_step.setValue(1)
    w.start_sweep()
    wait(app, lambda: not w.sweep_running and settled(w))
    assert len(w.sweep_values) == 3
    w.measure_once()
    wait(app, lambda: settled(w))
    assert w.measure_table.rowCount() == 1
    w.read_gain()
    wait(app, lambda: settled(w))
    assert '30.00' in w.total_gain.text()
    w.set_stage(0x66, 0)
    wait(app, lambda: settled(w))
    assert not w.lna_b.isEnabled()
    w.channels.setCurrentIndex(1)
    assert 'freq' not in w.state()
    w.apply_rx()
    wait(app, lambda: settled(w))
    assert w.state()['freq'] == 1000000
    w.channels.setCurrentIndex(0)
    assert 'freq' in w.state()
    w.check_commutator()
    wait(app, lambda: settled(w))
    assert w.comm_table.rowCount() == 2


def test_no_cache_claim_after_write_timeout(app, window):
    w = window
    w.timeout.setValue(100)
    w.demo_node.drop_op = 0x64
    w.apply_rx()
    wait(app, lambda: settled(w))
    assert 'freq' not in w.state()
    assert 'состояние неизвестно' in w.log.toPlainText()
    # Failed batch must not continue with sample rate or bandwidth.
    sent = [op for _, op, _ in w.demo_node.received]
    assert sent[-1] == 0x64


def test_batch_locks_session_during_intercommand_pause(app, window):
    w = window
    w.pause.setValue(200)
    w.apply_rx()
    wait(app, lambda: w.batch_busy and not w.pending)
    with pytest.raises(ValueError):
        w.release_radio()
    wait(app, lambda: settled(w))
    assert w.state()['bw'] == 1750


def test_one_pair_can_be_saved_without_fft(app, window, tmp_path):
    w = window
    w.iq_pairs.setValue(1)
    w.get_iq()
    wait(app, lambda: settled(w))
    assert w.last_iq is not None and len(w.last_iq) == 4
    assert w.fft_axis is None
    w.iq_path.setText(str(tmp_path / 'single.iq'))
    w.save_iq()
    assert (tmp_path / 'single.iq').stat().st_size == 4
    assert w.errors == 0


def test_failed_detector_page_is_never_exported_as_complete(app, window):
    w = window
    w.job = 7
    w.det_complete = False
    w.detector_reply(dict(status=11, job_id=7, state=3, progress=450, antenna_id=0,
                          total=100, offset=0, candidates=[]))
    assert w.det_complete is False
    assert w.det_terminal is True
    assert not w.det_poll


def test_stopped_poll_keeps_active_detector_job_locked(app, window):
    w = window
    w.start_detector()
    wait(app, lambda: w.job is not None and settled(w))
    w.stop_detector_poll()
    with pytest.raises(ValueError, match='Задание детектора'):
        w.apply_rx()
    w.resume_detector()
    wait(app, lambda: w.det_complete)
