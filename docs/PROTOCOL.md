# Xiaozhi Cloud protocol notes

Ghi chép từ việc chạy thử với cloud `api.tenclass.net` ngày 2026-12-09/10. Dùng để bảo trì integration khi cloud đổi hành vi.

## OTA

```
POST https://api.tenclass.net/xiaozhi/ota/
Headers:
  Device-Id: 02:42:e3:d7:70:0e
  Client-Id: <uuid4>
  Activation-Version: 1
  Content-Type: application/json
Body:
  {"application":{"version":"2.0.4"},
   "board":{"type":"ha-integration","name":"HomeAssistant","mac":"..."}}
```

Thiết bị chưa bind trả `200`:

```json
{
  "server_time": {"timestamp": 1796872782008, "timezone_offset": 420},
  "firmware": {"version": "2.0.4", "url": ""},
  "mqtt": {"endpoint": "api.tenclass.net", "...": "..."},
  "websocket": {"url": "wss://api.tenclass.net/xiaozhi/v1/", "token": "test-token"},
  "activation": {"code": "304830", "message": "xiaozhi.me\n304830", "challenge": "..."}
}
```

Mã 6 số giữ nguyên khi gọi lại OTA trong thời gian chờ. Thiết bị đã bind không còn object `activation` và token là token thật. Token rỗng nghĩa là thiết bị chưa được cấp quyền.

`POST /xiaozhi/ota/activate` trả `202` kèm `{"message":"Device activation timeout"}` khi chưa bind. Integration dùng lại OTA POST để vừa kiểm tra bind vừa lấy token, nên không cần gọi endpoint activate.

## WebSocket

Headers handshake:

```
Authorization: Bearer <token>
Protocol-Version: 3
Device-Id: <mac>
Client-Id: <uuid>
```

Hello thiết bị:

```json
{"type":"hello","version":1,"transport":"websocket",
 "features":{"mcp":false},
 "audio_params":{"format":"opus","sample_rate":16000,"channels":1,
                 "frame_duration":60,"language":"vi-VN"}}
```

Hello server (thực đo):

```json
{"type":"hello","version":3,"transport":"websocket",
 "audio_params":{"format":"opus","sample_rate":24000,"channels":1,
                 "frame_duration":60},
 "session_id":"75ffb8b4"}
```

## Một lượt text

Gửi:

```json
{"type":"listen","state":"detect","text":"你好，请介绍一下你自己"}
```

Cloud trả:

```
{"type":"stt","text":"你好，请介绍一下你自己","session_id":"..."}
{"type":"tts","state":"start","sample_rate":24000,"session_id":"..."}
{"type":"tts","state":"sentence_start","text":"Please log in ... 304830.","session_id":"..."}
{"type":"tts","state":"sentence_end","text":"Please log in ... 304830.","session_id":"..."}
{"type":"tts","state":"stop","session_id":"..."}
```

Xen giữa các message là frame nhị phân Opus. Text không có endpoint TTS riêng: audio luôn gắn với một lượt STT/LLM/TTS.

## Frame nhị phân v3

```
byte 0: type (0 = Opus audio)
byte 1: reserved (0)
byte 2-3: payload length, big-endian uint16
byte 4..: Opus packet
```

Ví dụ frame đầu của một câu trả lời: `00 00 00 74 db 83 02 02 ...`. Length 116, payload bắt đầu bằng TOC `0xdb`, frame count `0x83` (3 frame Opus 20 ms = 60 ms).

## Audio

- Upload: PCM 16 kHz, 16-bit, mono → FFmpeg libopus 32 kbps, packet 60 ms.
- Downlink: Opus 24 kHz, packet 60 ms, thường chứa 3 frame 20 ms.
- OGG/Opus wrapper để decode: granule tăng `frame_duration_ms * 48` mỗi packet (60 ms = 2880 sample tại 48 kHz). Dùng sai 960 sample làm audio bị ngắn còn khoảng 1/3.
- Một câu trả lời 8.45 s cho 141 packet là khớp (141 × 60 ms).

## Hệ quả thiết kế

- STT trả transcript ngay; LLM text và audio được thu ở nền.
- Conversation và TTS ghép với STT bằng text + cache FIFO, vì HA không truyền request ID xuyên ba tầng.
- TTS không có audio cho câu lệnh local intent hoặc notification. Integration trả WAV im lặng thay vì làm pipeline lỗi.
- Chỉ một lượt chạy trên một WebSocket. Lượt mới gửi `abort` rồi chiếm session.

## Lệnh kiểm tra

```bash
python scripts/cloud_probe.py --text "你好" --ffmpeg /path/to/ffmpeg
python scripts/cloud_probe.py --stt-wav /tmp/prompt.wav --ffmpeg /path/to/ffmpeg
python scripts/ha_smoke.py --device-id ... --client-id ... --token ... --test-flow --stt-wav ...
```
