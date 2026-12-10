/**
 * Dkora Assistant — custom Home Assistant panel.
 *
 * A self-contained, non-editable dashboard: chat with the Xiaozhi cloud
 * agent, connection controls, and skill toggles. It uses Home Assistant's
 * theme variables and ha-icon elements, with no external assets.
 */

const DEFAULT_CONFIG = {
  title: "Dkora Assistant",
  version: "",
  language: "vi",
  agent_id: "conversation.dkora_assistant",
  stt_id: "stt.dkora_assistant_speech_to_text",
  tts_id: "tts.dkora_assistant_text_to_speech",
  sensor_id: "sensor.dkora_assistant_connection",
  text_bridge_id: "switch.dkora_assistant_text_bridge",
  reconnect_id: "button.dkora_assistant_reconnect",
  entry_id: "",
  media_players: [],
  skills: [],
};

const FALLBACK_SKILLS = [
  { key: "home", name: "Smart Home", icon: "mdi:home-automation", description: "Bật/tắt theo tên, độ sáng, trạng thái thiết bị", entity_id: "switch.dkora_assistant_skill_smart_home" },
  { key: "camera", name: "Camera", icon: "mdi:cctv", description: "Xem và mô tả hình ảnh camera", entity_id: "switch.dkora_assistant_skill_camera" },
  { key: "media", name: "Media", icon: "mdi:speaker", description: "Phát nhạc, âm lượng, chuyển bài", entity_id: "switch.dkora_assistant_skill_media" },
  { key: "climate", name: "Climate", icon: "mdi:thermostat", description: "Nhiệt độ và chế độ máy lạnh", entity_id: "switch.dkora_assistant_skill_climate" },
  { key: "automations", name: "Automations", icon: "mdi:script-text", description: "Scene, script, tự động hoá", entity_id: "switch.dkora_assistant_skill_automations" },
  { key: "timers", name: "Timers", icon: "mdi:timer-outline", description: "Hẹn giờ, tạm dừng, huỷ", entity_id: "switch.dkora_assistant_skill_timers" },
  { key: "notify", name: "Notify", icon: "mdi:bell-outline", description: "Gửi thông báo vào HA", entity_id: "switch.dkora_assistant_skill_notify" },
  { key: "system", name: "System", icon: "mdi:cog-outline", description: "Thông tin hệ thống HA", entity_id: "switch.dkora_assistant_skill_system" },
  { key: "status", name: "Home Status", icon: "mdi:home-account", description: "Tổng quan đèn, khoá, người", entity_id: "switch.dkora_assistant_skill_home_status" },
  { key: "weather", name: "Weather", icon: "mdi:weather-partly-cloudy", description: "Thời tiết hiện tại và dự báo", entity_id: "switch.dkora_assistant_skill_weather" },
  { key: "lunar", name: "Lunar Calendar", icon: "mdi:calendar-moon", description: "Âm lịch, can chi, đổi ngày", entity_id: "switch.dkora_assistant_skill_lunar_calendar" },
];

function findSpeech(value, depth = 0) {
  if (!value || depth > 6 || typeof value !== "object") return null;
  if (value.speech && value.speech.plain && typeof value.speech.plain.speech === "string") {
    return value.speech.plain.speech;
  }
  if (typeof value.response === "string" && value.response.trim()) return value.response;
  for (const child of Object.values(value)) {
    const found = findSpeech(child, depth + 1);
    if (found) return found;
  }
  return null;
}

function formatTime() {
  try {
    return new Intl.DateTimeFormat("vi-VN", { hour: "2-digit", minute: "2-digit" }).format(new Date());
  } catch {
    return "";
  }
}

class DkoraAssistantPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._panel = null;
    this._config = null;
    this._mounted = false;
    this._busy = false;
    this._announcing = false;
    this._messages = [
      {
        role: "assistant",
        text: "Xin chào! Tôi là Dkora Assistant. Bạn có thể hỏi về ngôi nhà, điều khiển thiết bị hoặc nhờ tôi xem camera.",
      },
    ];
    this._els = {};
  }

  set panel(panel) {
    this._panel = panel;
    this._config = { ...DEFAULT_CONFIG, ...((panel && panel.config) || {}) };
    if (!this._config.skills || !this._config.skills.length) {
      this._config.skills = FALLBACK_SKILLS;
    }
    this._ensureMounted();
    this._renderMediaPlayers();
    this._renderSkills();
    this._update();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    this._ensureMounted();
    this._update();
  }

  _ensureMounted() {
    if (this._mounted) return;
    this._mounted = true;
    this.shadowRoot.innerHTML = this._template();
    this._cacheElements();
    this._bindEvents();
    this._renderMessages();
    this._renderMediaPlayers();
    this._renderSkills();
    this._update();
  }

  _template() {
    return `
      <style>
        :host {
          display: block;
          min-height: 100%;
          color: var(--primary-text-color);
          background:
            radial-gradient(900px 420px at 8% -8%, color-mix(in srgb, var(--primary-color) 20%, transparent), transparent 70%),
            radial-gradient(700px 420px at 100% 0%, color-mix(in srgb, var(--accent-color) 12%, transparent), transparent 70%),
            var(--primary-background-color);
        }
        * { box-sizing: border-box; }
        .page {
          max-width: 1440px;
          margin: 0 auto;
          padding: 28px clamp(16px, 3vw, 40px) 48px;
        }
        .hero {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 18px;
          flex-wrap: wrap;
          margin-bottom: 22px;
        }
        .brand { display: flex; align-items: center; gap: 16px; }
        .mark {
          width: 56px; height: 56px; border-radius: 18px;
          background: color-mix(in srgb, var(--card-background-color) 70%, var(--primary-color) 30%);
          border: 1px solid color-mix(in srgb, var(--primary-color) 28%, transparent);
          display: flex; align-items: center; justify-content: center; gap: 3px;
          box-shadow: 0 12px 30px color-mix(in srgb, var(--primary-color) 18%, transparent);
        }
        .mark span { display: block; width: 5px; border-radius: 999px; background: var(--primary-color); }
        .mark span:nth-child(1) { height: 16px; opacity: .55; }
        .mark span:nth-child(2) { height: 26px; opacity: .8; }
        .mark span:nth-child(3) { height: 36px; background: var(--accent-color); }
        .mark span:nth-child(4) { height: 26px; opacity: .8; }
        .mark span:nth-child(5) { height: 16px; opacity: .55; }
        h1 { margin: 0; font-size: clamp(24px, 3vw, 34px); font-weight: 700; letter-spacing: -0.02em; }
        .subtitle { margin: 4px 0 0; color: var(--secondary-text-color); font-size: 14px; }
        .status-pill {
          display: inline-flex; align-items: center; gap: 8px;
          padding: 9px 14px; border-radius: 999px; font-size: 13px; font-weight: 600;
          border: 1px solid color-mix(in srgb, var(--divider-color) 60%, transparent);
          background: color-mix(in srgb, var(--card-background-color) 80%, transparent);
          backdrop-filter: blur(12px);
        }
        .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--warning-color, #f59e0b); }
        .status-pill.on .dot { background: var(--success-color, #22c55e); box-shadow: 0 0 0 4px color-mix(in srgb, var(--success-color, #22c55e) 18%, transparent); }
        .status-pill.off .dot { background: var(--error-color, #ef4444); }
        .grid { display: grid; grid-template-columns: minmax(0, 1.65fr) minmax(320px, 1fr); gap: 20px; align-items: start; }
        .card {
          background: color-mix(in srgb, var(--card-background-color) 86%, transparent);
          border: 1px solid color-mix(in srgb, var(--divider-color) 55%, transparent);
          border-radius: 24px;
          box-shadow: 0 20px 60px color-mix(in srgb, var(--primary-background-color) 55%, transparent);
          backdrop-filter: blur(18px);
          overflow: hidden;
        }
        .chat-card { display: flex; flex-direction: column; min-height: min(72vh, 820px); }
        .card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 18px 22px 14px; }
        .card-title { font-weight: 700; font-size: 15px; letter-spacing: .01em; }
        .card-sub { color: var(--secondary-text-color); font-size: 12px; margin-top: 3px; }
        .ghost {
          border: 1px solid color-mix(in srgb, var(--divider-color) 70%, transparent);
          background: transparent; color: var(--secondary-text-color);
          border-radius: 12px; padding: 8px 12px; font: inherit; font-size: 12px;
          cursor: pointer; transition: background .18s ease, color .18s ease;
        }
        .ghost:hover { background: color-mix(in srgb, var(--primary-color) 10%, transparent); color: var(--primary-text-color); }
        .ghost:focus-visible, .send:focus-visible, .switch input:focus-visible, .reconnect:focus-visible {
          outline: 2px solid var(--primary-color); outline-offset: 2px;
        }
        .messages { flex: 1; overflow-y: auto; padding: 10px 22px 18px; display: flex; flex-direction: column; gap: 14px; scroll-behavior: smooth; }
        .msg { display: flex; gap: 10px; max-width: 88%; animation: rise .22s ease both; }
        .msg.user { align-self: flex-end; flex-direction: row-reverse; }
        .avatar {
          width: 30px; height: 30px; border-radius: 10px; flex: 0 0 30px;
          display: flex; align-items: center; justify-content: center;
          background: color-mix(in srgb, var(--primary-color) 16%, transparent);
          color: var(--primary-color);
        }
        .avatar.user { background: color-mix(in srgb, var(--accent-color) 18%, transparent); color: var(--accent-color); }
        .bubble {
          padding: 12px 15px; border-radius: 18px; font-size: 14px; line-height: 1.55;
          white-space: pre-wrap; overflow-wrap: anywhere;
        }
        .msg.assistant .bubble {
          background: color-mix(in srgb, var(--secondary-background-color) 88%, transparent);
          border: 1px solid color-mix(in srgb, var(--divider-color) 55%, transparent);
          border-bottom-left-radius: 6px;
        }
        .msg.user .bubble {
          background: linear-gradient(135deg, var(--primary-color), color-mix(in srgb, var(--primary-color) 72%, var(--accent-color)));
          color: var(--text-primary-color, #fff);
          border-bottom-right-radius: 6px;
        }
        .msg.error .bubble {
          background: color-mix(in srgb, var(--error-color, #ef4444) 12%, transparent);
          border: 1px solid color-mix(in srgb, var(--error-color, #ef4444) 35%, transparent);
          color: var(--error-color, #ef4444);
        }
        .meta { font-size: 11px; color: var(--secondary-text-color); margin-top: 4px; }
        .msg.user .meta { text-align: right; }
        .typing { display: inline-flex; gap: 4px; align-items: center; }
        .typing span { width: 6px; height: 6px; border-radius: 50%; background: var(--secondary-text-color); animation: blink 1.2s infinite; }
        .typing span:nth-child(2) { animation-delay: .15s; }
        .typing span:nth-child(3) { animation-delay: .3s; }
        .composer { display: flex; gap: 10px; padding: 16px 18px 18px; border-top: 1px solid color-mix(in srgb, var(--divider-color) 45%, transparent); }
        .composer input {
          flex: 1; min-width: 0; border: 1px solid color-mix(in srgb, var(--divider-color) 70%, transparent);
          background: color-mix(in srgb, var(--secondary-background-color) 70%, transparent);
          color: var(--primary-text-color); border-radius: 14px; padding: 13px 15px;
          font: inherit; font-size: 14px;
        }
        .composer input:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 1px; }
        .composer input::placeholder { color: var(--secondary-text-color); }
        .send {
          border: 0; border-radius: 14px; padding: 0 18px; min-height: 46px;
          background: linear-gradient(135deg, var(--primary-color), color-mix(in srgb, var(--primary-color) 68%, var(--accent-color)));
          color: var(--text-primary-color, #fff); font: inherit; font-weight: 700; cursor: pointer;
          display: inline-flex; align-items: center; gap: 8px; transition: transform .18s ease, opacity .18s ease;
        }
        .send:hover { transform: translateY(-1px); }
        .send:disabled { opacity: .45; cursor: not-allowed; transform: none; }
        .side { display: flex; flex-direction: column; gap: 20px; }
        .status-card, .skills-card, .tips-card, .announce-card { padding: 18px 20px; }
        .status-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 9px 0; border-bottom: 1px dashed color-mix(in srgb, var(--divider-color) 45%, transparent); }
        .status-row:last-of-type { border-bottom: 0; }
        .status-label { color: var(--secondary-text-color); font-size: 12px; }
        .status-value { font-size: 12px; font-weight: 600; text-align: right; overflow-wrap: anywhere; }
        .reconnect {
          width: 100%; margin-top: 10px; border: 1px solid color-mix(in srgb, var(--primary-color) 35%, transparent);
          background: color-mix(in srgb, var(--primary-color) 10%, transparent); color: var(--primary-color);
          border-radius: 12px; padding: 10px 12px; font: inherit; font-weight: 600; font-size: 13px; cursor: pointer;
        }
        .reconnect:hover { background: color-mix(in srgb, var(--primary-color) 16%, transparent); }
        .skills { display: flex; flex-direction: column; gap: 2px; margin-top: 8px; }
        .skill { display: flex; align-items: center; gap: 12px; padding: 10px 0; border-bottom: 1px dashed color-mix(in srgb, var(--divider-color) 40%, transparent); }
        .skill:last-child { border-bottom: 0; }
        .skill-icon {
          width: 34px; height: 34px; flex: 0 0 34px; border-radius: 11px;
          display: flex; align-items: center; justify-content: center;
          background: color-mix(in srgb, var(--primary-color) 12%, transparent); color: var(--primary-color);
        }
        .skill-copy { flex: 1; min-width: 0; }
        .skill-name { font-size: 13px; font-weight: 650; }
        .skill-desc { font-size: 11px; color: var(--secondary-text-color); margin-top: 2px; }
        .switch { position: relative; flex: 0 0 auto; }
        .switch input { appearance: none; width: 42px; height: 24px; border-radius: 999px; background: color-mix(in srgb, var(--divider-color) 70%, transparent); position: relative; cursor: pointer; transition: background .2s ease; }
        .switch input::after { content: ""; position: absolute; top: 3px; left: 3px; width: 18px; height: 18px; border-radius: 50%; background: #fff; box-shadow: 0 2px 6px rgba(0,0,0,.2); transition: transform .2s ease; }
        .switch input:checked { background: var(--primary-color); }
        .switch input:checked::after { transform: translateX(18px); }
        .announce-form { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
        .announce-form select, .announce-form input {
          width: 100%; border: 1px solid color-mix(in srgb, var(--divider-color) 70%, transparent);
          background: color-mix(in srgb, var(--secondary-background-color) 70%, transparent);
          color: var(--primary-text-color); border-radius: 12px; padding: 10px 12px;
          font: inherit; font-size: 13px;
        }
        .announce-form select:focus-visible, .announce-form input:focus-visible {
          outline: 2px solid var(--primary-color); outline-offset: 1px;
        }
        .announce-status { font-size: 11px; color: var(--secondary-text-color); min-height: 14px; }
        .tips { color: var(--secondary-text-color); font-size: 12px; line-height: 1.6; }
        .tips strong { color: var(--primary-text-color); }
        .version { font-size: 11px; color: var(--secondary-text-color); margin-top: 6px; }
        .footer { text-align: center; color: var(--secondary-text-color); font-size: 11px; margin-top: 18px; }
        @keyframes rise { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
        @keyframes blink { 0%, 80%, 100% { opacity: .25; } 40% { opacity: 1; } }
        @media (max-width: 980px) {
          .grid { grid-template-columns: 1fr; }
          .chat-card { min-height: 64vh; }
          .page { padding: 18px 12px 34px; }
          .hero { align-items: flex-start; }
        }
        @media (prefers-reduced-motion: reduce) {
          *, *::before, *::after { animation: none !important; transition: none !important; scroll-behavior: auto !important; }
        }
      </style>
      <div class="page">
        <header class="hero">
          <div class="brand">
            <div class="mark" aria-hidden="true"><span></span><span></span><span></span><span></span><span></span></div>
            <div>
              <h1 id="title">Dkora Assistant</h1>
              <p class="subtitle">Trợ lý giọng nói Xiaozhi Cloud cho Home Assistant</p>
            </div>
          </div>
          <div class="status-pill" id="status-pill"><span class="dot"></span><span id="status-text">Đang kiểm tra</span></div>
        </header>
        <main class="grid">
          <section class="card chat-card" aria-label="Chat với Dkora Assistant">
            <div class="card-head">
              <div>
                <div class="card-title">Hội thoại</div>
                <div class="card-sub">Chat text, lệnh điều khiển và hỏi trạng thái ngôi nhà</div>
              </div>
              <button class="ghost" id="clear" type="button">Xoá hội thoại</button>
            </div>
            <div class="messages" id="messages" role="log" aria-live="polite"></div>
            <form class="composer" id="composer">
              <input id="input" type="text" autocomplete="off" placeholder="Nhập câu hỏi hoặc lệnh…" aria-label="Nội dung tin nhắn" />
              <button class="send" id="send" type="submit" aria-label="Gửi tin nhắn">
                <ha-icon icon="mdi:send"></ha-icon><span>Gửi</span>
              </button>
            </form>
          </section>
          <aside class="side">
            <section class="card status-card" aria-label="Trạng thái kết nối">
              <div class="card-title">Kết nối</div>
              <div class="status-row"><span class="status-label">Xiaozhi Cloud</span><span class="status-value" id="conn">—</span></div>
              <div class="status-row"><span class="status-label">Session</span><span class="status-value" id="session">—</span></div>
              <div class="status-row"><span class="status-label">TTS cho chat text</span><span class="status-value" id="engine">—</span></div>
              <div class="status-row"><span class="status-label">Chat text</span><label class="switch"><input id="text-bridge" type="checkbox" aria-label="Bật cầu nối chat text" /></label></div>
              <div class="status-row"><span class="status-label">Phiên bản</span><span class="status-value" id="version">—</span></div>
              <button class="reconnect" id="reconnect" type="button">Kết nối lại</button>
            </section>
            <section class="card announce-card" id="announce-card" aria-label="Thông báo qua loa">
              <div class="card-title">Thông báo loa</div>
              <div class="card-sub">Agent đọc lại nội dung bằng giọng Xiaozhi</div>
              <div class="announce-form">
                <select id="announce-target" aria-label="Chọn loa"></select>
                <input id="announce-text" type="text" placeholder="Nội dung thông báo…" aria-label="Nội dung thông báo" />
                <button class="reconnect" id="announce-send" type="button">Phát thông báo</button>
                <div class="announce-status" id="announce-status"></div>
              </div>
            </section>
            <section class="card skills-card" aria-label="Kỹ năng của trợ lý">
              <div class="card-title">Skills &amp; MCP</div>
              <div class="card-sub">Bật/tắt năng lực agent được phép dùng</div>
              <div class="skills" id="skills"></div>
            </section>
            <section class="card tips-card">
              <div class="tips">
                <strong>Chat text</strong> được đọc bằng Google Translate/Piper TTS rồi gửi như giọng nói.<br />
                <strong>Voice</strong> dùng micro hoặc Voice PE/satellite.<br />
                Tắt skill nào thì agent không còn thấy tool của skill đó.
              </div>
              <div class="version" id="footer-version"></div>
            </section>
          </aside>
        </main>
        <div class="footer">Dkora Assistant · Xiaozhi Cloud · Home Assistant</div>
      </div>
    `;
  }

  _cacheElements() {
    const root = this.shadowRoot;
    this._els = {
      title: root.getElementById("title"),
      statusPill: root.getElementById("status-pill"),
      statusText: root.getElementById("status-text"),
      messages: root.getElementById("messages"),
      input: root.getElementById("input"),
      send: root.getElementById("send"),
      composer: root.getElementById("composer"),
      clear: root.getElementById("clear"),
      conn: root.getElementById("conn"),
      session: root.getElementById("session"),
      engine: root.getElementById("engine"),
      textBridge: root.getElementById("text-bridge"),
      version: root.getElementById("version"),
      reconnect: root.getElementById("reconnect"),
      announceCard: root.getElementById("announce-card"),
      announceTarget: root.getElementById("announce-target"),
      announceText: root.getElementById("announce-text"),
      announceSend: root.getElementById("announce-send"),
      announceStatus: root.getElementById("announce-status"),
      skills: root.getElementById("skills"),
      footerVersion: root.getElementById("footer-version"),
    };
  }

  _bindEvents() {
    this._els.composer.addEventListener("submit", (event) => {
      event.preventDefault();
      this._sendCurrent();
    });
    this._els.clear.addEventListener("click", () => {
      this._messages = [
        {
          role: "assistant",
          text: "Hội thoại đã được xoá. Bạn muốn hỏi gì tiếp?",
        },
      ];
      this._renderMessages();
    });
    this._els.reconnect.addEventListener("click", () => {
      this._pressReconnect();
    });
    this._els.announceSend.addEventListener("click", () => this._sendAnnouncement());
    this._els.announceText.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        this._sendAnnouncement();
      }
    });
    this._els.skills.addEventListener("change", (event) => {
      const target = event.target;
      if (!(target instanceof HTMLInputElement) || target.type !== "checkbox") return;
      const entityId = target.dataset.entity;
      if (!entityId) return;
      this._toggleSkill(entityId, target.checked);
    });
    this._els.input.addEventListener("input", () => this._updateSendState());
    this._els.textBridge.addEventListener("change", () => {
      this._toggleTextBridge(this._els.textBridge.checked);
    });
  }

  _state(entityId) {
    return this._hass && this._hass.states ? this._hass.states[entityId] : undefined;
  }

  _update() {
    if (!this._config || !this._mounted) return;
    const config = this._config;
    if (this._els.title) this._els.title.textContent = config.title || DEFAULT_CONFIG.title;
    if (this._els.version) this._els.version.textContent = config.version || "—";
    if (this._els.footerVersion) this._els.footerVersion.textContent = config.version ? `Phiên bản ${config.version}` : "";

    const sensor = this._state(config.sensor_id);
    const connected = sensor && sensor.state === "connected";
    if (this._els.statusPill) {
      this._els.statusPill.classList.toggle("on", !!connected);
      this._els.statusPill.classList.toggle("off", !!sensor && !connected);
    }
    if (this._els.statusText) {
      this._els.statusText.textContent = connected ? "Đã kết nối" : sensor ? "Mất kết nối" : "Chưa có dữ liệu";
    }
    if (this._els.conn) {
      this._els.conn.textContent = connected ? "Đã kết nối" : sensor ? "Mất kết nối" : "—";
    }
    if (this._els.session) {
      this._els.session.textContent = (sensor && sensor.attributes && sensor.attributes.session_id) || "—";
    }
    const engineId = sensor && sensor.attributes && sensor.attributes.text_tts_engine;
    const engineState = engineId ? this._state(engineId) : null;
    if (this._els.engine) {
      this._els.engine.textContent =
        (engineState && engineState.attributes && engineState.attributes.friendly_name) ||
        engineId ||
        "Tự động";
    }
    if (this._els.textBridge) {
      const bridge = this._state(config.text_bridge_id);
      this._els.textBridge.checked = !!bridge && bridge.state === "on";
      this._els.textBridge.disabled = !this._hass;
    }
    this._syncSkillStates();
    this._updateSendState();
  }

  _updateSendState() {
    if (!this._els.send || !this._els.input) return;
    const hasText = this._els.input.value.trim().length > 0;
    this._els.send.disabled = this._busy || !hasText;
    this._els.input.disabled = this._busy;
    this._els.input.placeholder = this._busy ? "Dkora Assistant đang xử lý…" : "Nhập câu hỏi hoặc lệnh…";
  }

  _renderMediaPlayers() {
    if (!this._els.announceCard || !this._config) return;
    const players = this._config.media_players || [];
    if (!players.length) {
      this._els.announceCard.style.display = "none";
      return;
    }
    this._els.announceCard.style.display = "";
    const previous = this._els.announceTarget.value;
    this._els.announceTarget.innerHTML = "";
    for (const player of players) {
      const option = document.createElement("option");
      option.value = player.entity_id;
      option.textContent = player.name || player.entity_id;
      this._els.announceTarget.appendChild(option);
    }
    if (previous && players.some((player) => player.entity_id === previous)) {
      this._els.announceTarget.value = previous;
    }
  }

  async _sendAnnouncement() {
    if (!this._hass || this._announcing) return;
    const message = this._els.announceText.value.trim();
    const target = this._els.announceTarget.value;
    if (!message || !target) return;

    this._announcing = true;
    this._els.announceSend.disabled = true;
    this._els.announceSend.textContent = "Đang phát…";
    this._els.announceStatus.textContent = "Agent đang tạo giọng đọc…";
    try {
      await this._hass.connection.sendMessagePromise({
        type: "call_service",
        domain: "dkora_assistant",
        service: "announce",
        service_data: {
          message,
          media_player: target,
          entry_id: this._config.entry_id,
        },
      });
      this._els.announceText.value = "";
      const selected = this._els.announceTarget.options[this._els.announceTarget.selectedIndex];
      this._els.announceStatus.textContent = `Đã phát trên ${selected ? selected.textContent : target}`;
    } catch (error) {
      this._els.announceStatus.textContent = `Lỗi: ${error && error.message ? error.message : error}`;
    } finally {
      this._announcing = false;
      this._els.announceSend.disabled = false;
      this._els.announceSend.textContent = "Phát thông báo";
    }
  }

  _renderSkills() {
    if (!this._els.skills || !this._config) return;
    const skills = this._config.skills || FALLBACK_SKILLS;
    this._els.skills.innerHTML = "";
    for (const skill of skills) {
      const row = document.createElement("div");
      row.className = "skill";
      const icon = document.createElement("div");
      icon.className = "skill-icon";
      icon.innerHTML = `<ha-icon icon="${skill.icon || "mdi:robot"}"></ha-icon>`;
      const copy = document.createElement("div");
      copy.className = "skill-copy";
      const name = document.createElement("div");
      name.className = "skill-name";
      name.textContent = skill.name || skill.key;
      const desc = document.createElement("div");
      desc.className = "skill-desc";
      desc.textContent = skill.description || "";
      copy.append(name, desc);
      const toggle = document.createElement("label");
      toggle.className = "switch";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.dataset.entity = skill.entity_id;
      checkbox.setAttribute("aria-label", `Bật ${skill.name || skill.key}`);
      const state = this._state(skill.entity_id);
      checkbox.checked = !!state && state.state === "on";
      checkbox.disabled = !this._hass;
      toggle.appendChild(checkbox);
      row.append(icon, copy, toggle);
      this._els.skills.appendChild(row);
    }
    this._syncSkillStates();
  }

  _syncSkillStates() {
    if (!this._els.skills) return;
    for (const checkbox of this._els.skills.querySelectorAll("input[data-entity]")) {
      const state = this._state(checkbox.dataset.entity);
      if (state) {
        checkbox.checked = state.state === "on";
        checkbox.disabled = false;
      }
    }
  }

  _renderMessages() {
    if (!this._els.messages) return;
    this._els.messages.innerHTML = "";
    for (const message of this._messages) {
      const wrapper = document.createElement("div");
      wrapper.className = `msg ${message.role === "user" ? "user" : message.role === "error" ? "error" : "assistant"}`;
      const avatar = document.createElement("div");
      avatar.className = `avatar ${message.role === "user" ? "user" : ""}`;
      avatar.innerHTML = `<ha-icon icon="${message.role === "user" ? "mdi:account" : message.role === "error" ? "mdi:alert-circle-outline" : "mdi:robot-happy-outline"}"></ha-icon>`;
      const body = document.createElement("div");
      const bubble = document.createElement("div");
      bubble.className = "bubble";
      bubble.textContent = message.text;
      body.appendChild(bubble);
      if (message.role !== "error") {
        const meta = document.createElement("div");
        meta.className = "meta";
        meta.textContent = message.time || "";
        body.appendChild(meta);
      }
      wrapper.append(avatar, body);
      this._els.messages.appendChild(wrapper);
    }
    if (this._busy) {
      const typing = document.createElement("div");
      typing.className = "msg assistant";
      typing.innerHTML = `<div class="avatar"><ha-icon icon="mdi:robot-happy-outline"></ha-icon></div><div class="bubble"><span class="typing"><span></span><span></span><span></span></span></div>`;
      this._els.messages.appendChild(typing);
    }
    this._els.messages.scrollTop = this._els.messages.scrollHeight;
  }

  _sendCurrent() {
    if (!this._els.input) return;
    const text = this._els.input.value.trim();
    if (!text || this._busy) return;
    this._els.input.value = "";
    this._send(text);
  }

  async _send(text) {
    if (!this._hass || this._busy) return;
    this._busy = true;
    this._messages.push({ role: "user", text, time: formatTime() });
    this._renderMessages();
    this._updateSendState();
    try {
      const response = await this._hass.connection.sendMessagePromise({
        type: "call_service",
        domain: "conversation",
        service: "process",
        service_data: {
          text,
          agent_id: this._config.agent_id,
          language: this._config.language || "vi",
        },
        return_response: true,
      });
      const speech = findSpeech(response) || "Xiaozhi không trả lời. Bạn thử lại giúp mình nhé.";
      this._messages.push({ role: "assistant", text: speech, time: formatTime() });
    } catch (error) {
      this._messages.push({
        role: "error",
        text: `Không gửi được yêu cầu: ${error && error.message ? error.message : error}`,
      });
    } finally {
      this._busy = false;
      this._renderMessages();
      this._updateSendState();
    }
  }

  async _toggleSkill(entityId, enabled) {
    if (!this._hass) return;
    try {
      await this._hass.connection.sendMessagePromise({
        type: "call_service",
        domain: "switch",
        service: enabled ? "turn_on" : "turn_off",
        service_data: { entity_id: entityId },
      });
    } catch (error) {
      console.error("Dkora Assistant: skill toggle failed", error);
    }
  }

  async _toggleTextBridge(enabled) {
    if (!this._hass) return;
    try {
      await this._hass.connection.sendMessagePromise({
        type: "call_service",
        domain: "switch",
        service: enabled ? "turn_on" : "turn_off",
        service_data: { entity_id: this._config.text_bridge_id },
      });
    } catch (error) {
      console.error("Dkora Assistant: text bridge toggle failed", error);
    }
  }

  async _pressReconnect() {
    if (!this._hass) return;
    try {
      await this._hass.connection.sendMessagePromise({
        type: "call_service",
        domain: "button",
        service: "press",
        service_data: { entity_id: this._config.reconnect_id },
      });
    } catch (error) {
      console.error("Dkora Assistant: reconnect failed", error);
    }
  }
}

if (!customElements.get("dkora-assistant-panel")) {
  customElements.define("dkora-assistant-panel", DkoraAssistantPanel);
}
