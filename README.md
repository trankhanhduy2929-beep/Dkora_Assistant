# Dkora Assistant cho Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=trankhanhduy2929-beep&repository=Dkora_Assistant&category=integration)

Đưa **Dkora Assistant** (kết nối tới Xiaozhi Cloud trên xiaozhi.me) vào Home Assistant Assist thành một trợ lý thoại: STT → LLM → TTS trong một phiên WebSocket duy nhất. Không cần Whisper, Piper hay một LLM riêng.

> Đây là custom integration (HACS), không phải add-on. Chạy trực tiếp trong Home Assistant, không cần quyền Supervisor.

## Tính năng

- **STT + LLM + TTS của Xiaozhi** dùng làm conversation agent trong Assist.
- **Voice pipeline ba tầng**: nói → Xiaozhi nhận dạng → LLM trả lời → Xiaozhi đọc → loa phát.
- **Chat văn bản** trong Assist cũng dùng Xiaozhi LLM.
- **Điều khiển thiết bị HA qua MCP**: agent gọi được service Home Assistant (bật/tắt/toggle thiết bị, độ sáng đèn, xem trạng thái, liệt kê thiết bị/khu vực) ngay trên kênh thiết bị, không cần MCP endpoint riêng trên xiaozhi.me.
- **Điều khiển theo tên/room**: nói “bật đèn nhà tắm” thay vì đọc entity_id. Integration tự tìm theo tên, alias, khu vực, kể cả không dấu (`den nha tam` khớp `switch.den_nha_tam`), và trả danh sách để hỏi lại nếu mơ hồ.
- **Tả ảnh từ camera**: agent chụp snapshot từ camera HA (`homeassistant_describe_camera`) và mô tả người/vật/sự việc trong ảnh, kể cả hỏi cụ thể như “phòng khách có ai không?”.
- **Thông báo qua loa bằng giọng Xiaozhi**: service `dkora_assistant.announce` nhờ agent đọc nguyên văn nội dung rồi phát audio TTS của Xiaozhi trên media_player. Có card “Thông báo loa” ngay trên panel.
- **Skills bật/tắt được trên dashboard**: Smart Home, Camera, Media (phát nhạc/âm lượng), Climate (nhiệt độ máy lạnh), Weather (thời tiết, dự báo), Lunar Calendar (âm lịch, can chi), Automations & Scenes (chạy script, bật/tắt tự động hoá), Timers, Notify, System và Home Status (tổng quan đèn/khóa/cửa/máy lạnh/người trong nhà). Tắt skill nào thì agent không còn thấy tool của skill đó.
- **Kích hoạt OTA** bằng mã 6 số, giống thiết bị ESP32 thật.
- **Tự kết nối lại**, tự gia hạn token qua OTA khi cloud từ chối token cũ.
- **Cache theo pipeline**: một request Xiaozhi phục vụ cả ba tầng STT/Conversation/TTS, không gọi cloud hai lần.
- **Chuyển Opus ↔ PCM bằng FFmpeg**, không cần thư viện native Opus.
- **Entity điều khiển kèm theo**: switch bật/tắt cầu nối text, button kết nối lại ngay, sensor báo trạng thái/phiên kết nối và engine TTS đang dùng.
- **Dashboard mẫu** (`docs/dkora-dashboard.yaml`): import vào Lovelace để chat bằng text, bấm lệnh nhanh, xem camera và trạng thái kết nối.
- Cấu hình hoàn toàn qua UI, có chẩn đoán (Diagnostics) và log debug.

## Cách hoạt động

```
Bạn nói (Voice PE / ESP32 satellite / app HA)
        │  PCM 16 kHz
        ▼
Dkora Assistant STT  ──WebSocket──▶  Xiaozhi Cloud
        │  trả transcript ngay          │
        ▼                               │ STT + LLM + TTS
Dkora Assistant Conversation        │
        │  chờ kết quả LLM              │
        ▼                               │
Dkora Assistant TTS  ◀──audio Opus 24 kHz─┘
        │  Opus → WAV
        ▼
Loa phát câu trả lời
```

Home Assistant gọi ba tầng pipeline bằng ba entity riêng nhưng không truyền cùng một request ID. Integration ghép ba tầng bằng nội dung văn bản và một cache FIFO có TTL. Vì vậy **phải chọn cả ba entity Dkora Assistant** trong cùng một pipeline.

Tên hiển thị là **Dkora Assistant**. Domain kỹ thuật vẫn giữ `xiaozhi_cloud` để các cài đặt hiện có (config entry, pipeline, entity ID) không bị mất khi nâng cấp. Bản cài mới cũng dùng domain này, chỉ khác tên hiển thị.

## Yêu cầu

- Home Assistant **2025.7** trở lên. Đã kiểm thử trên **2026.11.0** với cloud thật; phần config entry có xử lý khác biệt giữa 2025.7 và 2026.11 nhưng chưa chạy thử trên 2025.7.
- **FFmpeg** trên PATH. HA OS/Supervised và image HA Container chính thức đã có sẵn. Nếu chạy HA Core trên máy khác, cài FFmpeg và kiểm tra `ffmpeg -version`.
- Tài khoản [xiaozhi.me](https://xiaozhi.me) và một **agent** đã tạo trong console.
- Kết nối Internet. Âm thanh và văn bản được gửi lên Xiaozhi Cloud.

## Cài đặt

### HACS (khuyến nghị)

1. HACS → menu ba chấm → **Custom repositories**.
2. Thêm URL `https://github.com/trankhanhduy2929-beep/Dkora_Assistant`, category **Integration**.
3. Tìm **Dkora Assistant** → **Download**.
4. Khởi động lại Home Assistant.

### Thủ công

Copy thư mục `custom_components/xiaozhi_cloud` vào `config/custom_components/` rồi khởi động lại Home Assistant.

## Kích hoạt

1. **Settings → Devices & services → Add integration → Dkora Assistant**.
2. Chọn **Activate with a 6-digit code**.
3. Home Assistant hiện mã 6 số và tự chờ.
4. Trên [xiaozhi.me](https://xiaozhi.me), vào **Console**, chọn agent, bấm **Add device**, nhập mã 6 số.
5. Home Assistant tự phát hiện thiết bị đã được thêm, kiểm tra WebSocket rồi tạo entry.

Mã có hiệu lực khoảng 5 phút. Nếu hết hạn, bấm retry để lấy mã mới.

Khi xoá entry trong Home Assistant, thiết bị ảo vẫn nằm trong console xiaozhi.me. Vào console và xoá thiết bị tương ứng nếu không dùng nữa; nếu không, lần cài lại sẽ tạo một thiết bị mới.

### Kết nối thủ công

Nếu đã có WebSocket URL + token (ví dụ lấy từ app hoặc server khác), chọn **Advanced: use an existing token**. Device ID phải có dạng MAC, ví dụ `02:11:22:33:44:55`.

## Cấu hình Assist pipeline

1. **Settings → Voice assistants → Add assistant** (hoặc sửa pipeline đang dùng).
2. Chọn:
   - **Speech-to-text**: `Dkora Assistant Speech-to-text`
   - **Conversation agent**: `Dkora Assistant`
   - **Text-to-speech**: `Dkora Assistant Text-to-speech`
3. Ngôn ngữ: chọn ngôn ngữ agent Xiaozhi của bạn đang dùng (ví dụ `vi`, `vi-VN`).
4. **Tắt "Prefer local intents"** nếu muốn mọi câu nói đều đi qua Xiaozhi. Nếu bật, HA sẽ xử lý các intent cục bộ (bật đèn, ...) trước. Không có audio Xiaozhi cho phần trả lời đó, nên TTS trả im lặng.
5. Lưu và thử bằng Voice PE, ESP32 satellite hoặc micro của app HA.

### Chat văn bản

Mở Assist, chọn conversation agent **Dkora Assistant**, gõ câu hỏi. Không cần micro.

Cloud chính thức không nhận text dài qua `listen/detect`, nên integration tự đọc câu gõ tay bằng một TTS engine phụ (mặc định tự chọn Google Translate, ví dụ `tts.google_vi_com`, hoặc Piper), gửi audio lên Xiaozhi như một lượt nói thật, rồi trả lời và phát audio TTS. Cách này cho phép cả chat dài lẫn điều khiển thiết bị bằng text.

Chọn engine tại **Settings → Devices & services → Dkora Assistant → Configure → Text-to-voice engine**. Để trống để tự chọn. Nếu chưa có engine phụ, integration báo rõ thay vì treo chờ timeout; lệnh thoại vẫn hoạt động bình thường.

## Giao diện Dkora Assistant

Cài xong integration sẽ đăng ký một **custom panel** “Dkora Assistant” trong sidebar (đường dẫn `/dkora-assistant`). Đây là giao diện riêng, hiện đại và **không vào chế độ chỉnh sửa Lovelace** — người dùng không thể kéo thả/sửa layout như dashboard thường.

Panel gồm:

- **Chat** với agent Xiaozhi, giao diện bong bóng hội thoại, trạng thái đang xử lý và nút xoá hội thoại.
- **Kết nối**: trạng thái cloud, session, TTS engine đang dùng cho chat text, phiên bản, nút kết nối lại.
- **Skills & MCP**: bật/tắt từng nhóm năng lực (Smart Home, Camera, Media, Climate, Weather, Lunar Calendar, Automations, Timers, Notify, System, Home Status). Tắt skill nào thì agent không còn thấy tool của skill đó.
- **Thông báo loa**: chọn media player, nhập nội dung và phát bằng giọng Xiaozhi.
- **Hệ sinh thái DKore**: banner cuối panel giới thiệu add-on, HACS integration, license và VietQR, dẫn tới [dkore.vndns.io.vn](https://dkore.vndns.io.vn/).
- Giao diện responsive, tự theo light/dark theme của HA, có focus bàn phím và hỗ trợ reduced motion. Animation nhẹ gồm aurora nền, card vào theo nhịp, hover nâng card, spotlight theo con trỏ, status pulse và sheen ở banner hệ sinh thái.

Khi nâng cấp từ bản cũ, dashboard Lovelace tự tạo trước đây sẽ được **sao lưu** ra `config/dkora_dashboard_backup.json` rồi thay bằng panel mới ở cùng đường dẫn sidebar. File `docs/dkora-dashboard.yaml` chỉ còn là mẫu tham khảo.

## Thời tiết và âm lịch

Hai skill mới dùng trực tiếp dữ liệu trong Home Assistant:

- **Weather** — hỏi “thời tiết hôm nay thế nào?”, “mai có mưa không?”, “dự báo 5 ngày tới”. Agent đọc weather entity đầu tiên (hoặc entity anh chỉ định) qua `homeassistant_get_weather`, kèm dự báo ngày/giờ nếu integration thời tiết hỗ trợ.
- **Lunar Calendar** — hỏi “hôm nay âm lịch ngày mấy?”, “15/8 âm lịch là ngày dương nào?”, “Tết năm nay ngày nào?”. Agent dùng `homeassistant_lunar_date` và `homeassistant_lunar_to_solar`, trả về ngày âm, can chi năm/tháng/ngày và xử lý tháng nhuận.

Âm lịch tính theo thuật toán Hồ Ngọc Đức, múi giờ UTC+7 (Việt Nam), hỗ trợ 1800–2199. Nếu nhà có nhiều weather entity, nói rõ tên (ví dụ `weather.nha`) để agent chọn đúng.

## Thông báo qua loa

Service `dkora_assistant.announce` cho phép dùng giọng Xiaozhi để thông báo trên các loa HA:

```yaml
action: dkora_assistant.announce
data:
  message: "Cửa đã mở"
  media_player: media_player.loa_phong_khach
  # volume: 0.6  # tuỳ chọn, 0..1
```

Cách hoạt động: cloud không có endpoint TTS độc lập, nên integration nhờ agent đọc lại nguyên văn câu thông báo, lấy audio TTS của Xiaozhi rồi phát trên loa đã chọn. Giữ switch **Chat text** bật để có engine TTS phụ (Google Translate/Piper) đọc prompt.

Lưu ý:

- Agent có thể thêm một câu mở đầu hoặc thay đổi nhẹ từ ngữ; đây không phải TTS native.
- Có thêm độ trễ vài giây (TTS prompt → STT → LLM → TTS). Nếu cần đúng nguyên văn và nhanh, dùng Google Translate/Piper trực tiếp cho automation đó.
- Nếu tên loa không hợp lệ hoặc chưa có TTS engine phụ, service báo lỗi rõ trong log.

## Tuỳ chọn

**Settings → Devices & services → Dkora Assistant → Configure**

| Tuỳ chọn | Mặc định | Ý nghĩa |
|---|---|---|
| Response timeout | 45 s | Chờ tối đa cho chat văn bản. |
| Voice pipeline timeout | 60 s | Chờ LLM + audio sau khi có transcript. |
| FFmpeg path | `ffmpeg` | Đường dẫn FFmpeg nếu không có trên PATH. |
| Language override | trống | Ghi đè ngôn ngữ gửi lên cloud. Trống = dùng ngôn ngữ HA. |
| Text-to-voice engine | trống | Engine đọc câu gõ tay trước khi gửi Xiaozhi. Trống = tự chọn Google Translate/Piper. |

## Giới hạn

- **TTS không tổng hợp văn bản tuỳ ý.** Protocol cloud không có endpoint "đọc câu này"; audio TTS luôn gắn với một request STT+LLM. Vì vậy notification, automation `tts.speak` hay local intent không có audio Xiaozhi sẽ nhận một đoạn **im lặng ngắn** để pipeline không lỗi. Muốn đọc thông báo, dùng một TTS engine khác cho automation đó.
- **Chat văn bản cần một TTS engine phụ** để đọc câu gõ tay. Google Translate miễn phí hoạt động tốt; Piper cũng được. Cách này thêm một chặng TTS + ASR nên chậm hơn nói trực tiếp vài giây.
- **Một request hoạt động tại một thời điểm** trên mỗi entry. Câu nói mới sẽ abort câu trước (barge-in). Nếu có nhiều thiết bị Xiaozhi, thêm nhiều entry. Mỗi entry là một thiết bị ảo riêng.
- **Agent có quyền gọi service HA qua MCP theo từng skill.** Mặc định tất cả skill đều bật sẵn (Smart Home, Camera, Media, Climate, Weather, Lunar Calendar, Automations, Timers, Notify, System, Home Status) — tắt bớt trên panel nếu không muốn cấp quyền đó. Một số service nguy hiểm bị chặn cứng (`homeassistant.restart/stop`, mọi service domain `hassio`), mọi lần gọi tool đều được ghi log. Việc tả ảnh cần model của agent hiểu được ảnh đính kèm trong tool result; nếu model chỉ xử lý văn bản, agent sẽ nói không xem được ảnh.
- **Phụ thuộc cloud**: mất mạng hoặc cloud đổi protocol thì pipeline thoại không chạy. Chat văn bản cũng cần cloud.
- **Quyền riêng tư**: audio micro và nội dung hội thoại được gửi đến Xiaozhi Cloud. Đừng dùng nếu bạn không chấp nhận điều đó.

## Troubleshooting

### Không thấy mã kích hoạt
- Kiểm tra log `custom_components.xiaozhi_cloud`.
- Thử tắt/bật lại integration. Nếu cloud đổi endpoint, cập nhật integration.
- Chắc chắn HA truy cập được `api.tenclass.net`.

### Entry báo "Retrying setup" / Unavailable
- Kiểm tra Internet và trạng thái cloud.
- Xem Diagnostics: **Settings → Devices & services → Dkora Assistant → Download diagnostics**. Token đã được che.
- Nếu token hết hạn, integration tự gọi OTA để lấy token mới. Nếu thiết bị bị xoá khỏi xiaozhi.me, cần xoá entry và kích hoạt lại.

### Có transcript nhưng không có câu trả lời
- Tăng **Voice pipeline timeout**.
- Kiểm tra agent Xiaozhi còn hoạt động và LLM còn quota.
- Bật debug log:

```yaml
logger:
  logs:
    custom_components.xiaozhi_cloud: debug
```

### Không có tiếng
- Kiểm tra `ffmpeg -version` trong môi trường HA.
- Chọn đủ **cả ba** entity Dkora Assistant trong pipeline.
- Tắt **Prefer local intents**.
- Xem log TTS: integration trả im lặng khi không tìm thấy audio khớp.

### Pipeline báo "tts-not-supported"
- Ngôn ngữ pipeline không nằm trong danh sách hỗ trợ. Chọn ngôn ngữ cơ bản (`vi`, `en`, ...) hoặc đặt Language override trong options.

## Phát triển và kiểm thử

```bash
# Kiểm tra cú pháp
python -m compileall custom_components/xiaozhi_cloud

# Unit test
python -m pytest tests -q

# Thử trực tiếp với cloud bằng thiết bị ảo (cần ffmpeg + aiohttp)
python scripts/cloud_probe.py --text "你好"

# Smoke test trong một instance Home Assistant thật (cần token thiết bị)
python scripts/ha_smoke.py --device-id ... --client-id ... --token ...
```

Script `scripts/cloud_probe.py` in ra OTA response, chạy hello, gửi text, lưu WAV và transcript. Script dùng đúng các module của integration, nên vẫn kiểm tra được khi cloud đổi protocol.

## Ghi công

- Protocol WebSocket/OTA tham khảo tài liệu [78/xiaozhi-esp32](https://github.com/78/xiaozhi-esp32).
- Cách đóng gói OGG/Opus và ý tưởng cache pipeline tham khảo [AleksSem/xiaozhi-assistant](https://github.com/AleksSem/xiaozhi-assistant) (Apache-2.0). Mã trong repo này được viết lại cho kiến trúc và hành vi riêng.
- FFmpeg cho chuyển đổi audio.

## Giấy phép

Apache License 2.0. Xem [LICENSE](LICENSE).
