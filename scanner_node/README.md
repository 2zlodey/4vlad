# Orkestr Scanner Node

Portable C99 UDP client for the Orkestr handshake, VER exchange, and SDR commands. BladeRF/HackRF backends are optional; the Stub backend supports tests without hardware.

## Wire Protocol

All multibyte fields are little-endian. Extended radio commands use the common headers below. Standard VER, 0x02 and 0x03 use the emulator layouts.

| Frame | Layout | Size |
| --- | --- | ---: |
| Handshake | Device handshake fields | 626 B |
| Session reply | `[key:32][nonce:12][timestamp:8]` | 52 B |
| VER request | `[request_id:u32 LE][opcode:0x01]` | 5 B |
| VER response | `[request_id:u32 LE][opcode:0x01][version:10 ASCII bytes, zero-padded]` | 15 B |
| Radio request | `[request_id:u32][opcode:u8][arguments]` | varies |
| Radio response | `[request_id:u32][opcode:u8][status:u8][fields]` | varies |

VER echoes RequestId and includes opcode `0x01` in its response. Standard measurement replies omit status. Radio command arguments keep the units shown below; capability descriptors are in Hz.

## Commands

| Opcode | Command | Request after common header | Response fields |
| --- | --- | --- | --- |
| `0x04` | `GET_RADIO_FRONTENDS` | none | `status:u8, count:u8, active_id:u8, descriptors[]` (`8 + count*128` B total) |
| `0x05` | `SET_ACTIVE_RADIO` | `frontend_id:u8` | `status:u8, active_id:u8` |
| `0x64` | `SET_FREQUENCY` | `channel:u8, frequency_khz:u32` | `status:u8, channel:u8, applied_frequency_khz:u32` |
| `0x6A` | `GET_FREQUENCY` | `channel:u8` | `status:u8, channel:u8, frequency_khz:u32` |
| `0x65` | `SET_SAMPLE_RATE` | `channel:u8, sample_rate_khz:u32` | `status:u8, channel:u8, applied_khz:u32` |
| `0x6C` | `GET_SAMPLE_RATE` | `channel:u8` | `status:u8, channel:u8, sample_rate_khz:u32` |
| `0x68` | `SET_BANDWIDTH` | `channel:u8, bandwidth_khz:u32` | `status:u8, channel:u8, applied_khz:u32` |
| `0x66/0x67` | `SET_LNA_GAIN/SET_VGA_GAIN` | `channel:u8, gain_db:u8` | `status:u8, channel:u8, applied_gain_db:u8` |
| `0x6B` | `GET_GAIN` | `channel:u8` | `status:u8, channel:u8, total_gain_cdb:i16` |
| `0x6E` | `GET_GAIN_STAGES` | `channel:u8` | `status:u8, channel:u8, lna_db:i8, vga_db:i8` |
| `0x6D` | `MEASURE_CURRENT` | `channel:u8` | `status:u8, channel:u8, power_cdbfs:i16` |
| `0x02` | `MEASURE_FREQUENCY` | `channel:u8, frequency_khz:u32` | `channel:u8, power_cdb:i16` (8 B total) |
| `0x03` | `MEASURE_FREQUENCY_RANGE` | `channel:u8, start_khz:u32, stop_khz:u32` | `channel:u8, frequency_khz:u32, power_cdb:i16` (12 B total) |
| `0x70` | `GET_RAW_IQ` | `channel:u8, complex_pairs:u16` | `status:u8, channel:u8, format:u8, complex_pairs:u16, IQ bytes[]` |
| `0x71` | `SAVE_IQ_TO_FILE` | `channel:u8, complex_pairs:u16` | `status:u8, channel:u8, format:u8, complex_pairs:u16, payload_bytes:u32` |
| `0x72` | `DETECT_START` | `channel:u8, antenna_id:u8, algorithm_id:u8, start/stop_khz:u32, dwell_ms:u32, algorithm params` | `status:u8, job_id:u32, effective_antenna_id:u8` |
| `0x73` | `DETECT_GET_RESULT` | `job_id:u32, candidate_offset:u32` | 25-byte header + up to 64 `{center_khz:u64, bandwidth_khz:u32, power_cdbfs:i16, snr_cdb:i16}` candidates |
| `0xDE` | `EXIT` | none | `status:u8` |
| `0x69` | `REINITIALIZE_SDR` | none | `status:u8` |
| `0xC8` | `SELECT_ANTENNA` | `board_channel:u8, antenna:u8` | `status:u8, board_channel:u8, applied_antenna:u8` |
| `0xC9` | `SET_PATH` | `board_channel:u8, value:u8` | `status:u8, board_channel:u8, power_cdb:i16` |

`0x64`, `0x65`, `0x68`, `0x6A`, `0x6C`, measurement, and sweep frequencies/rates use kHz. Backend settings and advertised capability ranges remain in Hz. Frequency/sample-rate/bandwidth readbacks are rounded to the nearest kHz.

Gain stages `0x66/0x67` use integer dB per request and response. `0x6B` uses signed centi-dB (`dB × 100`) for the sum of RX gain stages; `0x6E` uses signed integer dB per stage.

For `0x02/0x03`, `power_cdb` is gain-corrected relative power in centi-dB:
`power_cdb = mean_IQ_ADC_power_cdbfs - total_RX_gain_cdb`. It is neither dBFS nor calibrated dBm and has no absolute antenna-input reference.

## Frequency-Range Measurements

After the UDP session is established, the server sends radio-command datagrams to the node's reply endpoint. Each command request is `[request_id:u32 LE][opcode:u8][arguments]`; match replies by request ID and opcode. The RX `channel` is zero-based and is not the frontend ID.

### Prepare the RX frontend

1. Send `GET_RADIO_FRONTENDS (0x04)`. Its response is `[request_id:u32][0x04][status:u8][count:u8][active_id:u8][descriptors...]`. Each descriptor is 128 bytes; relevant fields, with offsets relative to the descriptor, are:

   | Offset | Field | Type |
   | ---: | --- | --- |
   | 0 | `frontend_id` | `u8` |
   | 1 | `rx_channels` | `u8` |
   | 4 | `capabilities` (RX is bit `0x01`) | `u32` |
   | 8, 16 | `frequency_min_hz`, `frequency_max_hz` | `u64`, `u64` |
   | 28, 32 | `sample_rate_min_hz`, `sample_rate_max_hz` | `u32`, `u32` |
   | 40, 44 | `bandwidth_min_hz`, `bandwidth_max_hz` | `u32`, `u32` |

   Capability limits and bandwidth options are in Hz. Select a descriptor that advertises RX and has the requested channel and frequency range.
2. Send `SET_ACTIVE_RADIO (0x05)` with its `frontend_id`; check `status=0` and that the returned `active_id` matches. Choose a valid zero-based RX channel.
3. Optionally set sample rate with `SET_SAMPLE_RATE (0x65)` (`sample_rate_khz`) and filter bandwidth with `SET_BANDWIDTH (0x68)` (`bandwidth_khz`). Use values supported by the selected frontend, including its discrete bandwidth options (backend capabilities remain in Hz). If omitted, standard measurement commands lazily select an RX frontend and configure defaults near 2 MS/s and 1.75 MHz, constrained by the backend. A range sweep retunes internally, so `SET_FREQUENCY (0x64)` is not needed before `0x03`.

### Coarse range sweep: `0x03`

Send `[request_id:u32][0x03][channel:u8][start_khz:u32][stop_khz:u32]` (14 bytes total). The range is inclusive and ascending. The node chooses an internal step of `max(1000, ceil((stop_khz-start_khz)/127))` kHz, includes both endpoints, and captures at most 128 points.

The successful response is exactly 12 bytes: `[request_id:u32][0x03][channel:u8][strongest_frequency_khz:u32][power_cdb:i16]`. It contains **only the strongest sampled point**, not every point or a full spectrum. `power_cdb / 100` is gain-corrected relative power in decibels: `mean_IQ_ADC_power_dBFS - total_RX_gain_dB`. It is neither dBFS nor calibrated dBm and has no absolute antenna-input reference. This standard response has no status byte. On an invalid range or hardware/capture failure, the node logs the error and sends no measurement response, so the server must use a timeout.

Example of a received 12-byte response (illustrative values, not a hardware scan):

```text
03 00 00 00  03  00 40 42 0F 00  76 EF
| request_id |op| ch | frequency  | power |
```

Little-endian decoding gives `request_id=3`, `opcode=0x03`, `channel=0`, `strongest_frequency_khz=1000000` (1 GHz), and signed `power_cdb=-4234` (-42.34 gain-corrected relative dB). In Python, `struct.unpack("<IBBIh", bytes.fromhex("03 00 00 00 03 00 40 42 0F 00 76 EF"))` returns `(3, 3, 0, 1000000, -4234)`.

Example (Python, run after session setup; `node` is the node's IP and reply port):

```python
import socket
import struct

node = ("192.0.2.10", 3333)
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.settimeout(5)

def command(request_id, opcode, args=b""):
    sock.sendto(struct.pack("<IB", request_id, opcode) + args, node)
    while True:
        reply, _ = sock.recvfrom(65535)
        if len(reply) >= 5 and struct.unpack_from("<IB", reply) == (request_id, opcode):
            return reply

# Select an RX frontend that covers the requested range.
start_khz, stop_khz = 80000, 3000000
frontends = command(1, 0x04)
if frontends[5] != 0:
    raise RuntimeError("GET_RADIO_FRONTENDS failed")
frontend_count = frontends[6]
descriptors = [frontends[8 + i * 128:8 + (i + 1) * 128]
              for i in range(frontend_count)]
rx = next((d for d in descriptors
           if d[1] > 0
           and struct.unpack_from("<I", d, 4)[0] & 0x01
           and struct.unpack_from("<Q", d, 8)[0] <= start_khz * 1000
           and struct.unpack_from("<Q", d, 16)[0] >= stop_khz * 1000), None)
if rx is None:
    raise RuntimeError("No RX frontend covers the requested frequency range")

selected = command(2, 0x05, bytes([rx[0]]))
if selected[5] != 0 or selected[6] != rx[0]:
    raise RuntimeError("SET_ACTIVE_RADIO failed")

channel = 0
reply = command(3, 0x03, struct.pack("<BII", channel, start_khz, stop_khz))
if len(reply) != 12:
    raise RuntimeError("Invalid range-measurement response")
print("raw response:", reply.hex(" "))
_, _, returned_channel, best_khz, power_cdb = struct.unpack("<IBBIh", reply)
print(f"channel={returned_channel}, strongest={best_khz / 1000:g} MHz, "
      f"gain-corrected relative power={power_cdb / 100:.2f} dB")
```

If one value per chosen frequency is needed, send `MEASURE_FREQUENCY (0x02)` for each frequency; each successful reply is `[request_id:u32][0x02][channel:u8][power_cdb:i16]` (8 bytes). The field is gain-corrected relative deciBels (`power_cdb / 100`), neither dBFS nor calibrated dBm. For a list of detected signal candidates across a band, use the asynchronous `DETECT_START (0x72)` / `DETECT_GET_RESULT (0x73)` flow instead: it returns paged `{center_khz:u64, bandwidth_khz:u32, power_cdbfs:i16, snr_cdb:i16}` records, not per-bin spectrum data. See [DETECTION.md](DETECTION.md) for request fields, polling, pagination, and a complete detector-server procedure.

## Status Codes

| Code | Meaning |
| ---: | --- |
| `0` | Success |
| `1` | Invalid request |
| `2` | Frontend not found |
| `3` | Not configured |
| `4` | No active frontend |
| `5` | Invalid RX channel |
| `6` | Out of range or unsupported option |
| `7` | Hardware error |
| `8` | Unsupported operation |
| `9` | Capture failed |
| `10` | Detector job already running |
| `11` | Detector candidate capacity reached; returned pages are partial |

`SET_ACTIVE_RADIO` returns `2` when the frontend ID is absent; `frontend_id=0xff` closes the active frontend and succeeds with `active_id=0xff`, which means no frontend selected.

Unknown opcodes receive a 6-byte `[request_id:u32][opcode:u8][status=8]` reply. Known commands with a wrong length or out-of-wire-range arguments (for example `0x02/0x03` channel above `1`, or `0x72` parameters rejected by the validation in [DETECTION.md](DETECTION.md#параметры-запроса-и-ошибки)) are logged and ignored without any reply.

## Radio Behavior

| Area | Behavior |
| --- | --- |
| RX channel | Zero-based; supported channels are `0` and `1`. |
| Reinitialize (`0x69`) | Closes/reopens the active backend and clears cached settings. Returns `4` with no active radio, `7` on reopen failure. |
| Antenna/gain path (`0xC8/0xC9`) | Board channel above `1` returns `5`. `0xC8` returns `2` for an antenna ID missing from the device table; otherwise it acknowledges the logical selection (`applied_antenna` is the fixed antenna for a `fixed` route) and physical switching is deferred. `0xC9` returns `8 (UNSUPPORTED)` because no external commutator gain/attenuator transport is implemented; `power_cdb` is 0. |
| Gain | Total gain is signed centi-dB. Gain-stage values are signed dB; BladeRF reports total RX gain in LNA and `0` in VGA. |
| DSP | Welch PSD, Hann window, 50% overlap; FFT sizes 64-4096. Measurement uses 1024 samples; sweep uses 4096. |
| Detector | `0x72/0x73`, internal overlapped RF windows, algorithm 1 CA-CFAR, all candidates retrieved using offsets. See `DETECTION.md` for the step-by-step server procedure, wire layouts and parameters. |
| BladeRF detector capture | Uses `BLADERF_RX_X1` for the selected channel only. Either RX channel can use its advertised 61.44 Msps maximum independently; analog BW max is 56 MHz. |
| Antenna routing | `rfin[].in` is the antenna ID. Optional `antennaRouting` configures each of two RX channels as `switched` or `fixed`. Physical switch control is deferred; logical selection is acknowledged. Units for `rfin[].from/to` remain unspecified and are not used to reject RF ranges. |
| IQ | Maximum 4096 complex pairs. Format `1`: signed 8-bit I/Q. Format `2`: signed 16-bit little-endian I/Q. |

## Logging

Use `--debug N` (default `1`).

| Mode | Output |
| ---: | --- |
| `0` | Startup and fatal errors |
| `1` | Events to console |
| `2` | TXT log; startup/fatal errors to console |
| `3` | HTML log; startup/fatal errors to console |

Log files are created in the working directory as `scanner_YYYYMMDD_HHMMSS_PID_SEQUENCE.txt` or `.html`. Entries include local timestamp and module; packet logs include endpoint, size, and relevant request/response fields. IQ payload samples are not logged.

## FFTW Builds

The DSP backend uses FFTW3. Windows MinGW builds use the `x64-mingw-static` vcpkg triplet; Linux builds use the system `fftw3` pkg-config module. Cross builds need target-architecture FFTW development libraries and the matching pkg-config wrapper.

| Target | Configure example |
| --- | --- |
| Windows MinGW x64 | `cmake -S . -B build-fftw -G Ninja -DCMAKE_TOOLCHAIN_FILE="$env:VCPKG_ROOT/scripts/buildsystems/vcpkg.cmake" -DVCPKG_TARGET_TRIPLET=x64-mingw-static -DVCPKG_HOST_TRIPLET=x64-mingw-static` |
| Linux native | `cmake -S . -B build-linux -G Ninja` |
| ARMHF | `cmake -S . -B build-armhf -G Ninja -DCMAKE_TOOLCHAIN_FILE=devtools/toolchains/armhf-linux.cmake` |
| AArch64 | `cmake -S . -B build-aarch64 -G Ninja -DCMAKE_TOOLCHAIN_FILE=devtools/toolchains/aarch64-linux.cmake` |

Install FFTW3 development packages first (`fftw3` via vcpkg on Windows, `libfftw3-dev` on Debian/Ubuntu). ARM builds require the matching cross compiler and target `libfftw3-dev` package. FFTW is GPL-2.0-or-later; distributing a linked scanner binary may require GPL compliance. Obtain legal review or a suitable commercial FFTW license before proprietary distribution.

The project keeps the existing native behavior and FFTW's forward-transform convention; FFTW planner operations are serialized across callers. Existing PSD/tone tests cover the frequency-bin ordering and normalization.

## Run and Test

| Task | Command (from `scanner_node`) |
| --- | --- |
| Configure | `cmake -S . -B build -G Ninja` |
| Build | `cmake --build build` |
| C tests | `ctest --test-dir build --output-on-failure` |
| Python protocol tests | `python -m unittest discover -s tests -p test_demo_server_mock.py -v` |
| Logging E2E | `python tools/logging_e2e_test.py --client build/scanner_node.exe --device-json ../device.json` |
| Radio E2E | `python tools/radio_e2e_test.py --client build/scanner_node.exe --device-json ../device.json` |
| Remote real-SDR build | `sh devtools/build_remote_hardware.sh [--build-only]` |
| Run | `build/scanner_node.exe --server 127.0.0.1 --server-port 2653 --local-port 3333 --device-json ../device.json` |

For a local mock, start `python tools/demo_server_mock.py --bind-address 127.0.0.1 --port 2653 --clients 1` in another terminal. Add `--radio-commands` for command E2E tests. The mock is a test fixture; it is not the production C# DemoServer.

## Options

| Option | Purpose |
| --- | --- |
| `--server`, `--server-port` | Server IPv4 address and UDP port |
| `--bind-address`, `--local-port` | Local UDP bind endpoint (defaults `0.0.0.0`, `3333`) |
| `--reply-port` | Port advertised in the handshake (default: `--local-port`) |
| `--device-json`, `--save-device-json` | Load/save device configuration |
| `--iq-file` | Write captured I/Q to an append-only `SCIQREC1` file |
| `--software-version` | Set the 10-byte VER response version |
| `--attempts`, `--handshake-timeout`, `--ver-timeout` | Handshake attempts (default 5) and timeout in ms (default 2000); `--ver-timeout` is legacy and unused |
| `--ignore-session-reply-size` | Accept a session reply shorter than 52 bytes (diagnostics only) |
| `--debug` | Select logging mode `0`-`3` |

## Emulator compatibility (2026-11-07)

- Initial 626-byte handshake is unchanged. Session replies must contain at least 52 bytes; tails are ignored.
- Accept session/commands from the configured server IPv4; its source UDP port may differ from the handshake destination. Each queued reply retains its own request source endpoint. Other IPs are ignored.
- After the session reply, VER and measurements are handled in the same command loop, as in the emulator; there is no mandatory VER-first order or 3-second VER deadline. The legacy `--ver-timeout` option is accepted but unused. Default version is `1.1.0.0`, matching AssemblyVersion generated by the supplied emulator project (`Version=1.1.0`) and its bundled DLL, which calls Version.ToString(). The emulator's VERSIONING.md describes three digits but does not match this DLL. Set `--software-version` to the actual server version if different. Sending VER does not prove server acceptance: this protocol has no final acknowledgement.
- Standard measurement commands lazily open the first available RX frontend if none is active. Defaults: 2 MS/s and 1.75 MHz bandwidth, constrained/quantized by backend descriptors; a discrete bandwidth uses the first advertised option. HackRF/Stub gain defaults are 16 dB LNA + 16 dB VGA. Existing explicit settings are retained; bladeRF retains backend gain defaults.
- Range search uses `max(1000, ceil(span_khz/127))` kHz and always includes both endpoints (one capture for a zero-width interval), at most 128 captures. It returns the strongest sampled window and its tuned center; ties choose the first point. It is a bounded coarse search, not a guarantee of finding a narrow signal. RX remains at the last sampled point.
- Measurement power for `0x02/0x03` is normalized mean IQ ADC power minus the configured RX gain: `power_cdb = cdbFS_adc - total_RX_gain_cdb`. It is neither dBFS nor calibrated dBm and has no absolute antenna-input reference. Standard response layouts cannot carry an error status: hardware/capture errors are logged and no fabricated successful response is sent. The server then times out. Extended command status responses remain available.
- Build without `SCANNER_ENABLE_STUB_SDR` for deployment that must never fall back to simulated data. Hardware was not available for this patch's validation.
- Server port defaults to 2653, as in the emulator. Pass the actual port explicitly if your installation uses another one. UDP NAT/port forwarding still has to allow the server's reply to the advertised local port.

Run the standard-protocol integration check after building:

```sh
python tests/emulator_compat_tests.py --client build/scanner_node
```
