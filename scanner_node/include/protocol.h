#ifndef SCANNER_NODE_PROTOCOL_H
#define SCANNER_NODE_PROTOCOL_H

#include "device_config.h"
#include "radio_frontend.h"

#include <stddef.h>
#include <stdint.h>

#define SCANNER_HANDSHAKE_SIZE 626u
#define SCANNER_SESSION_REPLY_SIZE 52u
#define SCANNER_VER_REQUEST_SIZE 5u
#define SCANNER_VER_RESPONSE_SIZE 15u
#define SCANNER_RADIO_REQUEST_HEADER_SIZE 5u
#define SCANNER_UNSUPPORTED_RESPONSE_SIZE 6u

/* Wire fields below are packed in listed order, without C struct padding.
 * Every request starts with request_id:u32, opcode:u8 (5 bytes).
 * Extended radio responses start with request_id:u32, opcode:u8, status:u8 (6 bytes).
 * Standard 0x02/0x03 responses have NO status; VER echoes request_id, opcode and version.
 * Req/Resp below list fields AFTER those headers. VER has its own response format.
 * All multi-byte integers are little-endian; uN/iN mean unsigned/signed N-bit integers.
 * request_id and opcode are echoed in responses. status uses SCANNER_RADIO_STATUS_*.
 * request_id: 0..4294967295; radio status: 0..11 (see constants below).
 * channel is a zero-based RX channel of the active frontend, not a frontend ID.
 * Valid channel: 0..rx_channels-1; HackRF/Stub: 0, tested bladeRF2: 0..1.
 * All ranges below include both endpoints. Runtime frontend descriptors take precedence
 * over model-specific examples; *_step_hz=0 means no fixed step is advertised.
 * Response values are valid on status OK; malformed requests are ignored.
 * Unknown opcodes get a 6-byte reply with status UNSUPPORTED.
 */

/* Query node version; VER is handled in the command loop, in any order, and is not wrapped in status.
 * Req: request_id:u32, opcode:0x01 (5 bytes). Resp: request_id:u32 + opcode:u8(0x01) + 10 ASCII version bytes (15 bytes
 * total). Short versions are zero-padded; --software-version must be 1..10 ASCII bytes.
 */
#define SCANNER_VER_COMMAND 0x01u

/* Enumerate available radios and their capabilities; does not select/open a radio.
 * Req: none. Resp: count:u8, active_id:u8, descriptors[count] (128 bytes each).
 * active_id=0xff means no active frontend; total response size is 8 + count*128.
 * count: 0..SCANNER_RADIO_MAX_FRONTENDS (currently 8); IDs: 0..count-1 or 0xff.
 */
#define SCANNER_GET_RADIO_FRONTENDS_COMMAND 0x04u

/* Select/open a frontend; switching closes the previous one, without starting RX/TX.
 * Req: frontend_id:u8 (0xff closes all). Resp: active_id:u8 (7 bytes total).
 * Valid frontend_id: an ID returned by GET_RADIO_FRONTENDS, or 255 (close all).
 * Other IDs return NOT_FOUND; 255 is not an RX channel number.
 * Selecting the already active frontend preserves its open handle and settings.
 */
#define SCANNER_SET_ACTIVE_RADIO_COMMAND 0x05u

/* Acknowledge shutdown, then close devices and terminate the session.
 * Req: none (5 bytes total). Resp: no fields after status (6 bytes total).
 */
#define SCANNER_EXIT_COMMAND 0xdeu

/* Tune RX to a frequency in whole kHz.
 * Req: channel:u8, frequency_khz:u32. Resp: channel:u8, applied_frequency_khz:u32.
 * The frequency must be within the active frontend's advertised range.
 * Only frequency_min_hz <= frequency_khz*1000 <= frequency_max_hz is checked (else OUT_OF_RANGE).
 * applied_frequency_khz is rounded to the nearest whole kHz.
 */
#define SCANNER_SET_FREQUENCY_COMMAND 0x64u

/* Configure sample rate; wire value uses kHz, backend APIs use samples/second (Hz).
 * Req: channel:u8, sample_rate_khz:u32. Resp: channel:u8, applied_khz:u32.
 * The applied rate may differ from the requested rate due to hardware constraints.
 * Convert request to Hz for descriptor/backend validation; applied_khz is rounded
 * to nearest whole kHz. Capability descriptor rate limits/steps remain in Hz.
 */
#define SCANNER_SET_SAMPLE_RATE_COMMAND 0x65u

/* Read current RX frequency in whole kHz without tuning or capturing samples.
 * Req: channel:u8. Resp: channel:u8, frequency_khz:u32, rounded to nearest kHz.
 * BladeRF reads hardware; HackRF returns the last successful SET, or NOT_CONFIGURED.
 * Capability descriptor frequency limits remain in Hz.
 */
#define SCANNER_GET_FREQUENCY_COMMAND 0x6au

/* Set low-noise amplifier gain independently, in integer dB (not dB/100).
 * Req: channel:u8, gain_db:u8. Resp: channel:u8, applied_db:u8.
 * Accepted values/steps depend on the backend; missing stage yields UNSUPPORTED.
 * HackRF/Stub gain_db: {0, 8, 16, 24, 32, 40} dB; applied_db has the same limits.
 * BladeRF: request encoding allows 0..255 dB, but the SDK stage limits decide validity.
 * Tested bladeRF2 lacks this stage and returns UNSUPPORTED; total gain is read via GET_GAIN.
 */
#define SCANNER_SET_LNA_GAIN_COMMAND 0x66u

/* Set variable-gain amplifier gain independently, in integer dB (not dB/100).
 * Req: channel:u8, gain_db:u8. Resp: channel:u8, applied_db:u8.
 * Accepted values/steps depend on the backend; missing stage yields UNSUPPORTED.
 * HackRF/Stub gain_db: 0..62 dB, step 2 dB; applied_db has the same limits.
 * BladeRF: request encoding allows 0..255 dB, but the SDK stage limits decide validity.
 * Tested bladeRF2 lacks this stage and returns UNSUPPORTED.
 */
#define SCANNER_SET_VGA_GAIN_COMMAND 0x67u

/* Configure RX filter bandwidth in kHz; advertised discrete options remain in Hz.
 * Req: channel:u8, bandwidth_khz:u32. Resp: channel:u8, applied_khz:u32.
 * bandwidth_khz: convert the frontend Hz range to kHz; exact discrete options are converted to kHz.
 * If bandwidth_option_count > 0, only exact bandwidth_options[] entries are valid.
 * HackRF options (Hz): 1750000, 2500000, 3500000, 5000000, 5500000, 6000000,
 * 7000000, 8000000, 9000000, 10000000, 12000000, 14000000, 15000000,
 * 20000000, 24000000, 28000000. Stub: 1750000..28000000 Hz.
 * Tested bladeRF2: 200000..56000000 Hz; SDK may quantize the applied bandwidth.
 */
#define SCANNER_SET_BANDWIDTH_COMMAND 0x68u

/* Reinitialize the active SDR by closing and reopening its backend handle.
 * Req: no arguments (5 bytes). Resp: status only after header (6 bytes).
 * Clears capture resources and previous settings; configure RX again before capture.
 * No selected/open SDR: NO_ACTIVE_FRONTEND; reopen failure: HARDWARE_ERROR.
 * The same frontend remains selected on success; this is not a USB/firmware reset.
 */
#define SCANNER_REINITIALIZE_SDR_COMMAND 0x69u

/* External board antenna selection. Req: channel:u8, antenna:u8 (7 bytes).
 * Resp: channel:u8, applied_antenna:u8 (8 bytes). Channel: 0..1, antenna wire capacity: 0..255.
 * Channel > 1: INVALID_CHANNEL; antenna ID absent from the device table: NOT_FOUND (applied=0).
 * Otherwise OK: the logical selection is acknowledged; physical switching is deferred.
 * For a "fixed" antennaRouting the applied antenna is the route's fixed antenna ID.
 */
#define SCANNER_SELECT_ANTENNA_COMMAND 0xc8u

/* External board gain/attenuator path. Req: channel:u8, value:u8 (7 bytes).
 * Resp: channel:u8, power_cdb:i16 (9 bytes). Channel: 0..1, value wire capacity: 0..255.
 * Value units/hardware limits and measured power reference are not defined yet.
 * Current implementation is a placeholder and always returns UNSUPPORTED (status=8); power=0.
 */
#define SCANNER_SET_PATH_COMMAND 0xc9u

/* Read total gain, not individual stages; centi-dB means dB multiplied by 100.
 * Req: channel:u8. Resp: channel:u8, total_gain_cdb:i16 (9 bytes total).
 * BladeRF reads total hardware gain; HackRF/Stub sum their configured LNA and VGA.
 * HackRF/Stub total_gain_cdb: 0..10200, step 200 (RF amplifier gain is not included).
 * Tested bladeRF2: -1500..6000, step 100; use gain_min/max/step_cdb for other models.
 * i16 wire capacity: -32768..32767; this is encoding capacity, not hardware gain range.
 */
#define SCANNER_GET_GAIN_COMMAND 0x6bu

/* Read gain fields in signed integer dB; their meaning depends on the backend.
 * Req: channel:u8 (6 bytes total).
 * Resp: channel:u8, lna_db:i8, vga_db:i8 (9 bytes total; LNA at byte 7, VGA at byte 8).
 * HackRF/Stub return cached successful SET values, not hardware readback;
 * until BOTH stages have been set, status is NOT_CONFIGURED.
 * BladeRF returns total hardware RX gain in lna_db and zero in vga_db;
 * lna_db is NOT a separate LNA stage on BladeRF and can be negative.
 * This does not change GET_GAIN, which continues to return total gain in centi-dB.
 * HackRF/Stub LNA: 0..40, step 8; VGA: 0..62, step 2 (dB).
 * Tested bladeRF2 LNA field: -15..60, step 1 dB; VGA field: always 0.
 * Both i8 fields can encode -128..127; out-of-capacity backend values fail, not wrap.
 */
#define SCANNER_GET_GAIN_STAGES_COMMAND 0x6eu

/* Read configured sampling rate in kHz; no capture is performed.
 * Req: channel:u8. Resp: channel:u8, sample_rate_khz:u32, rounded to nearest kHz.
 * Before a successful SET_SAMPLE_RATE, status is NOT_CONFIGURED.
 * Successful sample_rate_hz follows the SET_SAMPLE_RATE descriptor/backend limits above.
 */
#define SCANNER_GET_SAMPLE_RATE_COMMAND 0x6cu

/* Capture/analyze at the current frequency without retuning.
 * Req: channel:u8. Resp: channel:u8, power_cdbfs:i16 (dBFS multiplied by 100).
 * The wire value is normalized mean IQ power, not calibrated dBm or PSD floor.
 * power_cdbfs wire capacity: -32768..32767 (-327.68..327.67 dBFS), signed.
 * Requires configured frequency, sample rate and bandwidth; captures 1024 IQ pairs.
 */
#define SCANNER_MEASURE_CURRENT_COMMAND 0x6du

/* Standard Orkestr 0x02: request id:u32, opcode:u8, channel:u8, frequency_khz:u32 (10 B).
 * Response: id:u32, opcode:u8, channel:u8, power_cdb:i16 (8 B); NO status.
 * Wire limits: channel 0..1, frequency 1000..7000000 kHz; actual hardware limits apply.
 * Lazily selects/configures RX. On hardware error logs and omits the response.
 * Power is mean IQ ADC power in cdbFS minus total configured RX gain in cdb.
 * The result is relative gain-corrected cdb, neither dBFS nor calibrated dBm.
 */
#define SCANNER_MEASURE_FREQUENCY_COMMAND 0x02u

/* Standard Orkestr range 0x03: request id:u32, opcode:u8, channel:u8,
 * start_khz:u32, stop_khz:u32 (14 B). Response id:u32, opcode:u8,
 * channel:u8, strongest_frequency_khz:u32, power_cdb:i16 (12 B); NO status.
 * Inclusive ascending range, same wire limits as 0x02. Internal step is
 * max(1000, ceil((stop-start)/127)) kHz; includes stop, at most 128 captures.
 * Returns strongest sampled window; ties choose the first/lower frequency.
 * Leaves RX tuned to the final point. Hardware errors yield no measurement reply.
 */
#define SCANNER_SWEEP_COMMAND 0x03u

/* Capture raw interleaved I/Q without DSP; complex_pairs counts I+Q sample pairs.
 * Req: channel:u8, complex_pairs:u16 (1..4096).
 * Resp: channel:u8, format:u8, complex_pairs:u16, IQ payload (10-byte header total).
 * format 1 = signed 8-bit I,Q (2 bytes/pair); 2 = signed 16-bit LE I,Q (4 bytes/pair).
 * IQ payload: 2..8192 bytes for format 1, 4..16384 bytes for format 2.
 * Successful format: 1 or 2; returned pair count matches the request.
 * Requires configured frequency, sample rate and bandwidth.
 */
#define SCANNER_GET_RAW_IQ_COMMAND 0x70u

/* Capture raw I/Q into the local --iq-file recording; the network cannot choose a path.
 * Req: channel:u8, complex_pairs:u16 (1..4096).
 * Resp: channel:u8, format:u8, complex_pairs:u16, payload_bytes:u32 (14 bytes total).
 * No IQ payload is sent. NOT_CONFIGURED if no file; successful ACK follows file flush.
 * Successful format: 1 or 2; pair count matches the request; payload_bytes is
 * 2..8192 (format 1) or 4..16384 (format 2), always complex_pairs*bytes_per_pair.
 * Requires configured frequency, sample rate and bandwidth, plus an open --iq-file.
 */
#define SCANNER_SAVE_IQ_TO_FILE_COMMAND 0x71u

/* Start/poll an asynchronous RF-band scan; algorithm 1 is CA-CFAR.
 * 0x72 START request: request_id:u32, opcode:u8, channel:u8, antenna_id:u8,
 * algorithm_id:u8, start_khz:u32, stop_khz:u32, dwell_ms:u32, fft_size:u16,
 * sensitivity_cdb:i16, pfa_ppm:u32, training_bins:u8, guard_bins:u8 = 30 bytes.
 * 0x72 response: request_id:u32, opcode:u8, status:u8, job_id:u32,
 * effective_antenna_id:u8 = 11 bytes.
 * 0x73 GET_RESULT request: request_id:u32, opcode:u8, job_id:u32,
 * candidate_offset:u32 = 13 bytes.
 * 0x73 response header: request_id:u32, opcode:u8, status:u8, job_id:u32,
 * state:u8, progress:u16, antenna_id:u8, algorithm_id:u8, total_candidates:u32,
 * candidate_offset:u32, candidate_count:u16 = 25 bytes.
 * Each candidate after the header: center_khz:u64, bandwidth_khz:u32,
 * power_cdbfs:i16, snr_cdb:i16 = 16 bytes. All fields are little-endian.
 * START parameters outside these limits are ignored without a reply: channel 0..1,
 * start_khz >= 1000, stop_khz <= 7000000, start <= stop, dwell_ms 1..60000, fft_size
 * power of two 64..4096, sensitivity_cdb 0..6000, pfa_ppm 1..100000, training 1..64,
 * guard 0..32, 2*(training+guard)+1 <= fft_size. GET_RESULT with job_id 0 is ignored.
 * START status: BUSY while a job runs, UNSUPPORTED for algorithm != 1, NOT_FOUND for an
 * unknown antenna, OUT_OF_RANGE outside frontend limits or above 8192 windows.
 * GET_RESULT status: NOT_FOUND for an unknown job_id, INVALID if candidate_offset > total,
 * or the failure reason (CAPTURE_ERROR, HARDWARE_ERROR, RESULT_LIMIT) when state is FAILED.
 */

/* 0x72 START fields. The node splits [start_khz, stop_khz] into overlapping RF windows
 * (usable width ~0.9*min(sample rate, bandwidth), hop 80% of it), captures each, averages
 * a Welch PSD and runs CA-CFAR: a bin is "active" when its power exceeds
 *   alpha * mean(training cells), alpha = N*(Pfa^(-1/N) - 1), N = 2*training_bins.
 * The threshold is relative to the LOCAL noise, so no absolute level is configured.
 * Neighbouring active bins (>= 2) form a candidate; candidates below sensitivity_cdb SNR
 * are dropped. Result: candidates in roughly ascending frequency, with integral power in
 * dBFS (not dBm), SNR over local noise, centre and width in kHz.
 *
 * channel, antenna_id: 0-based RX channel and logical antenna (rfin[].in); a "fixed"
 *   antennaRouting overrides antenna_id and the effective one is returned in the reply.
 * algorithm_id: 1 = CA-CFAR (the only one).
 * start_khz, stop_khz: inclusive scan band; a band wider than one window costs more
 *   windows and therefore more time (above 8192 windows: OUT_OF_RANGE).
 * dwell_ms (1..60000): TOTAL integration budget for the whole band, split across windows
 *   (each window gets at least one 16384-pair block, so very short values are rounded up).
 *   Longer dwell = more Welch averaging = smoother PSD, fewer false peaks, weaker signals
 *   found, bursty signals caught; but scan time grows roughly linearly. Start with 50..200 ms
 *   for a wide band and raise it for narrow bands or weak/intermittent signals.
 * fft_size (64..4096, power of two): bin width = sample_rate / fft_size. Larger = finer
 *   frequency resolution and narrowband signals stand out more, but fewer averages per block
 *   and a wider blind edge. Pick it so the expected signal spans >= 4..8 bins
 *   (e.g. 2048 at 61.44 Msps gives 30 kHz bins). Minimum candidate width is 2 bins.
 * sensitivity_cdb (0..6000, centi-dB): minimum candidate SNR AFTER CFAR, 600 = 6 dB.
 *   0 = no extra filter. Raise it to drop marginal detections and shorten the candidate
 *   list; lower it to see weak signals at the cost of noise-like candidates. Too many
 *   candidates (16384) ends the job with RESULT_LIMIT. Typical: 300..1000.
 * pfa_ppm (1..100000, parts per million): CFAR false-alarm probability per bin, 1000 = 1e-3.
 *   Smaller = higher threshold = fewer false alarms but weak signals are lost. With
 *   training_bins=16 the threshold above local noise is about 3.8 dB at 100000 ppm, 8.9 dB
 *   at 1000 ppm and 12.4 dB at 1 ppm. Welch averaging makes the real rate lower than the
 *   nominal one, so treat it as a sensitivity knob, not a calibrated probability.
 *   If you get false candidates, first raise sensitivity_cdb or dwell_ms, then lower pfa_ppm.
 * training_bins (1..64, per side): reference cells used to estimate local noise. More
 *   cells = steadier estimate and lower alpha (better sensitivity), but a flat region wider
 *   than 2*(training+guard) bins is needed; wide signals raise the estimate and mask
 *   themselves. Typical: 8..32.
 * guard_bins (0..32, per side): cells skipped next to the tested bin so the signal's own
 *   skirts do not enter the noise estimate. Use >= half the expected signal width in bins
 *   (at least 2..4 because of the Hann window). Typical: 2..8.
 * The first/last training+guard bins of every window cannot be tested; window overlap covers
 * them, but they grow with these two fields.
 */

#define SCANNER_DETECT_START_COMMAND 0x72u
#define SCANNER_DETECT_GET_RESULT_COMMAND 0x73u
#define SCANNER_DETECT_ALGORITHM_CA_CFAR 1u
#define SCANNER_DETECT_MAX_CANDIDATES 16384u
#define SCANNER_DETECT_RESULT_PAGE_SIZE 64u
#define SCANNER_DETECT_START_REQUEST_SIZE 30u
#define SCANNER_DETECT_START_RESPONSE_SIZE 11u
#define SCANNER_DETECT_RESULT_REQUEST_SIZE 13u
#define SCANNER_DETECT_RESULT_HEADER_SIZE 25u
#define SCANNER_DETECT_CANDIDATE_WIRE_SIZE 16u

typedef enum
{
    SCANNER_DETECT_STATE_IDLE = 0,
    SCANNER_DETECT_STATE_RUNNING = 1,
    SCANNER_DETECT_STATE_COMPLETE = 2,
    SCANNER_DETECT_STATE_FAILED = 3
} ScannerDetectState;

#define SCANNER_MAX_SWEEP_POINTS 128u
#define SCANNER_MAX_RAW_IQ_PAIRS SCANNER_RADIO_MAX_IQ_PAIRS
#define SCANNER_RAW_IQ_RESPONSE_HEADER_SIZE 10u
#define SCANNER_RADIO_COMMAND_RESPONSE_MAX_SIZE (SCANNER_RAW_IQ_RESPONSE_HEADER_SIZE + SCANNER_MAX_RAW_IQ_PAIRS * 4u)

#define SCANNER_RADIO_STATUS_OK 0u
#define SCANNER_RADIO_STATUS_INVALID 1u
#define SCANNER_RADIO_STATUS_NOT_FOUND 2u
#define SCANNER_RADIO_STATUS_NOT_CONFIGURED 3u
#define SCANNER_RADIO_STATUS_NO_ACTIVE_FRONTEND 4u
#define SCANNER_RADIO_STATUS_INVALID_CHANNEL 5u
#define SCANNER_RADIO_STATUS_OUT_OF_RANGE 6u
#define SCANNER_RADIO_STATUS_HARDWARE_ERROR 7u
#define SCANNER_RADIO_STATUS_UNSUPPORTED 8u
#define SCANNER_RADIO_STATUS_CAPTURE_ERROR 9u
#define SCANNER_RADIO_STATUS_BUSY 10u
#define SCANNER_RADIO_STATUS_RESULT_LIMIT 11u

#define SCANNER_RADIO_CAPABILITY_WIRE_SIZE 128u
#define SCANNER_RADIO_FRONTENDS_RESPONSE_MAX_SIZE                                                                      \
    (8u + SCANNER_RADIO_MAX_FRONTENDS * SCANNER_RADIO_CAPABILITY_WIRE_SIZE)

typedef struct
{
    uint32_t counter;
    int64_t seconds;
    int64_t microseconds;
    uint16_t reply_port;
} ScannerHandshakeHeader;

typedef struct
{
    uint32_t request_id;
} ScannerReinitializeRequest;

typedef struct
{
    uint32_t request_id;
} ScannerRadioFrontendsRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t frontend_id;
} ScannerSetActiveRadioRequest;

typedef struct
{
    uint32_t request_id;
} ScannerExitRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t channel;
    uint32_t frequency_khz;
} ScannerSetFrequencyRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t channel;
} ScannerGetFrequencyRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t channel;
    uint32_t value;
} ScannerSetU32Request;

typedef struct
{
    uint32_t request_id;
    uint8_t command;
    uint8_t channel;
    uint8_t value;
} ScannerCommutatorRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t channel;
} ScannerGetValueRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t channel;
    uint8_t gain_db;
} ScannerSetGainRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t channel;
    uint32_t frequency_khz;
} ScannerMeasureFrequencyRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t channel;
    uint32_t start_khz;
    uint32_t stop_khz;
    uint32_t step_khz;
} ScannerSweepRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t channel;
    uint16_t complex_pairs;
} ScannerRawIqRequest;

typedef struct
{
    uint32_t request_id;
    uint8_t channel;
    uint8_t antenna_id;
    uint8_t algorithm_id;
    uint32_t start_khz;
    uint32_t stop_khz;
    uint32_t dwell_ms;
    uint16_t fft_size;
    int16_t sensitivity_cdb;
    uint32_t pfa_ppm;
    uint8_t training_bins_per_side;
    uint8_t guard_bins_per_side;
} ScannerDetectStartRequest;

typedef struct
{
    uint32_t request_id;
    uint32_t job_id;
    uint32_t candidate_offset;
} ScannerDetectResultRequest;

typedef struct
{
    uint64_t center_hz;    /* Internal only; encoded on 0x73 wire as center_khz:u64. */
    uint32_t bandwidth_hz; /* Internal only; encoded on 0x73 wire as bandwidth_khz:u32. */
    int16_t power_cdbfs;
    int16_t snr_cdb;
} ScannerDetectCandidate;

void scanner_encode_handshake(uint8_t output[SCANNER_HANDSHAKE_SIZE], const ScannerHandshakeHeader *header,
                              const ScannerDevice *device);
int scanner_decode_ver_request(const uint8_t *bytes, size_t size, uint32_t *request_id);
int scanner_decode_command_header(const uint8_t *bytes, size_t size, uint32_t *request_id, uint8_t *command);
size_t scanner_encode_ver_response(uint8_t output[SCANNER_VER_RESPONSE_SIZE], uint32_t request_id, const char *version);
size_t scanner_encode_unsupported_response(uint8_t output[SCANNER_UNSUPPORTED_RESPONSE_SIZE], uint32_t request_id,
                                           uint8_t command);
int scanner_decode_radio_frontends_request(const uint8_t *bytes, size_t size, ScannerRadioFrontendsRequest *request);
int scanner_decode_set_active_radio_request(const uint8_t *bytes, size_t size, ScannerSetActiveRadioRequest *request);
int scanner_decode_exit_request(const uint8_t *bytes, size_t size, ScannerExitRequest *request);
int scanner_decode_reinitialize_request(const uint8_t *bytes, size_t size, ScannerReinitializeRequest *request);
size_t scanner_encode_reinitialize_response(uint8_t output[6], uint32_t request_id, uint8_t status);
int scanner_decode_commutator_request(const uint8_t *bytes, size_t size, ScannerCommutatorRequest *request);
size_t scanner_encode_commutator_response(uint8_t output[9], const ScannerCommutatorRequest *request, uint8_t status,
                                          uint8_t applied_antenna, int16_t power_cdb);
int scanner_decode_set_frequency_request(const uint8_t *bytes, size_t size, ScannerSetFrequencyRequest *request);
int scanner_decode_get_frequency_request(const uint8_t *bytes, size_t size, ScannerGetFrequencyRequest *request);
int scanner_decode_set_sample_rate_request(const uint8_t *bytes, size_t size, ScannerSetU32Request *request);
int scanner_decode_get_sample_rate_request(const uint8_t *bytes, size_t size, ScannerGetValueRequest *request);
int scanner_decode_set_bandwidth_request(const uint8_t *bytes, size_t size, ScannerSetU32Request *request);
int scanner_decode_set_gain_request(const uint8_t *bytes, size_t size, uint8_t opcode, ScannerSetGainRequest *request);
int scanner_decode_get_gain_request(const uint8_t *bytes, size_t size, ScannerGetValueRequest *request);
int scanner_decode_get_gain_stages_request(const uint8_t *bytes, size_t size, ScannerGetValueRequest *request);
int scanner_decode_measure_current_request(const uint8_t *bytes, size_t size, ScannerGetValueRequest *request);
int scanner_decode_measure_frequency_request(const uint8_t *bytes, size_t size,
                                             ScannerMeasureFrequencyRequest *request);
int scanner_decode_sweep_request(const uint8_t *bytes, size_t size, ScannerSweepRequest *request);
int scanner_decode_raw_iq_request(const uint8_t *bytes, size_t size, ScannerRawIqRequest *request);
int scanner_decode_save_iq_request(const uint8_t *bytes, size_t size, ScannerRawIqRequest *request);
int scanner_decode_detect_start_request(const uint8_t *bytes, size_t size, ScannerDetectStartRequest *request);
int scanner_decode_detect_result_request(const uint8_t *bytes, size_t size, ScannerDetectResultRequest *request);

size_t scanner_encode_radio_frontends_response(uint8_t *output, size_t output_capacity, uint32_t request_id,
                                               const ScannerRadioInventory *inventory);
size_t scanner_encode_set_active_radio_response(uint8_t output[7], uint32_t request_id, uint8_t status,
                                                uint8_t active_id);
size_t scanner_encode_exit_response(uint8_t output[6], uint32_t request_id, uint8_t status);
size_t scanner_encode_frequency_response(uint8_t output[11], uint32_t request_id, uint8_t command, uint8_t status,
                                         uint8_t channel, uint32_t frequency_khz);
size_t scanner_encode_u32_setting_response(uint8_t output[11], uint32_t request_id, uint8_t command, uint8_t status,
                                           uint8_t channel, uint32_t value);
size_t scanner_encode_gain_stage_response(uint8_t output[8], uint32_t request_id, uint8_t command, uint8_t status,
                                          uint8_t channel, uint8_t gain_db);
size_t scanner_encode_gain_response(uint8_t output[9], uint32_t request_id, uint8_t status, uint8_t channel,
                                    int16_t gain_cdb);
size_t scanner_encode_gain_stages_response(uint8_t output[9], uint32_t request_id, uint8_t status, uint8_t channel,
                                           int8_t lna_db, int8_t vga_db);
size_t scanner_encode_power_response(uint8_t output[9], uint32_t request_id, uint8_t command, uint8_t status,
                                     uint8_t channel, int16_t noise_floor_cdbfs);
size_t scanner_encode_raw_iq_response(uint8_t *output, size_t capacity, uint32_t request_id, uint8_t status,
                                      uint8_t channel, uint8_t format, uint16_t complex_pairs, const uint8_t *iq,
                                      size_t iq_size);
size_t scanner_encode_iq_file_response(uint8_t output[14], uint32_t request_id, uint8_t status, uint8_t channel,
                                       uint8_t format, uint16_t complex_pairs, uint32_t payload_size);
size_t scanner_encode_sweep_response(uint8_t *output, size_t capacity, uint32_t request_id, uint8_t status,
                                     uint8_t channel, uint16_t count, const uint32_t *frequency_khz,
                                     const int16_t *noise_floor_cdbfs);
size_t scanner_encode_detect_start_response(uint8_t output[SCANNER_DETECT_START_RESPONSE_SIZE], uint32_t request_id,
                                            uint8_t status, uint32_t job_id, uint8_t antenna_id);
size_t scanner_encode_detect_result_response(uint8_t *output, size_t output_capacity, uint32_t request_id,
                                             uint8_t status, uint32_t job_id, uint8_t state, uint16_t progress,
                                             uint8_t antenna_id, uint8_t algorithm_id, uint32_t total_candidates,
                                             uint32_t candidate_offset, const ScannerDetectCandidate *candidates,
                                             uint16_t candidate_count);

#endif