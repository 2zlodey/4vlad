"""IQ normalization and Hann-windowed FFT bin power (not calibrated dBm/Hz)."""
import numpy as np

def samples(payload, format_id, resolution_bits=16):
    dtype = np.int8 if format_id == 1 else np.dtype('<i2')
    bits = 8 if format_id == 1 else resolution_bits
    scale = float(1 << (bits - 1))
    a = np.frombuffer(payload, dtype=dtype).astype(np.float32).reshape(-1, 2) / scale
    return a[:, 0] + 1j * a[:, 1]


def spectrum(iq, rate_hz, center_hz, size=2048):
    n = min(size, len(iq))
    if n < 3:
        raise ValueError('Hann FFT needs at least 3 complex pairs')
    w = np.hanning(n)
    z = np.fft.fftshift(np.fft.fft(iq[:n] * w)) / w.sum()
    db = 20 * np.log10(np.maximum(np.abs(z), 1e-15))
    hz = center_hz + np.fft.fftshift(np.fft.fftfreq(n, 1 / rate_hz))
    return hz / 1e6, db
