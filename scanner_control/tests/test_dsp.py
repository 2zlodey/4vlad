import numpy as np
import pytest
from scanner_control.dsp import samples, spectrum


def test_sc16_q11_negative_fullscale_and_sc8():
    payload = np.array([[-2048, 2047], [1024, -1024]], dtype='<i2').tobytes()
    iq = samples(payload, 2, 12)
    assert iq[0].real == -1
    assert iq[1] == .5 - .5j
    assert samples(bytes([128, 127]), 1)[0] == -1 + 127 / 128 * 1j


def test_fft_tone_frequency_and_amplitude_have_known_reference():
    n = 2048
    iq = .5 * np.exp(2j * np.pi * 128 * np.arange(n) / n)
    axis, db = spectrum(iq, 2e6, 1e9, n)
    peak = np.argmax(db)
    assert axis[peak] == 1000.125
    assert db[peak] == pytest.approx(-6.0206, abs=.0001)
