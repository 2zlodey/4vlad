# Validation — 2026-12-16

Result: **20 passed** (`python -m pytest -q`, QT_QPA_PLATFORM=offscreen).

Environment: Linux / Python 3.12 / PySide6 6.12.1 / pyqtgraph 0.14.0 / NumPy 2.3.5.

Coverage:

- Original C response encoders compiled directly from supplied scanner_node sources: standard measurements, extended settings, signed gain fields, IQ payloads, detector candidate units.
- Real localhost UDP handshake, VER, inventory, SDR selection/release, settings, readbacks, power, range maximum, raw/local IQ, CA-CFAR start and all three pages (137 candidates), unsupported commutator commands, reinitialize and EXIT.
- Reject malformed lengths, mismatched IDs/channels/counts/jobs, and replies from another endpoint.
- One transmission only on timeout; no automatic command replay.
- A new node handshake invalidates in-flight and queued commands from the previous node session.
- All six GUI tabs initialize, show IQ/FFT/waterfall, perform a stepped sweep, save IQ + JSON and a block series, receive complete detector results.
- An interrupted detector poll retains the job lock; FAILED / RESULT_LIMIT is never marked complete.
- SC8 and SC16/Q11 normalization; known FFT tone frequency and amplitude.
- One-pair IQ capture can be saved without attempting a Hann FFT.
- A pause between commands does not unlock a still-running settings sequence.

Visual inspection: GUI rendered at 1366x900 and 1280x800; tab and sidebar contents remain available through scrolling.

One unrelated environment warning comes from the preinstalled anyio pytest plugin (deprecated pytest alias); tests pass.

Limitations: no physical SDR/Raspberry Pi is available in this environment; hardware capture, real network routing and Windows execution are not verified. The built-in node emulator does not establish RF correctness. No claim is made that the full original scanner_node executable was built or exercised; its C wire encoders were compiled and used independently of the emulator.
