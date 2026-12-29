// Video en vivo por MSE. Reconecta solo y mide los FPS realmente mostrados.
const Fuente = window.ManagedMediaSource || window.MediaSource;
const CODECS = ["avc1.640029", "avc1.64002A", "avc1.640033", "hvc1.1.6.L153.B0", "mp4a.40.2", "mp4a.40.5", "flac", "opus"];
const SIN_DATOS_MS = 12000;

export class Reproductor {
  constructor(video, { id, calidad, alEstado, alMedir, alSalir }) {
    Object.assign(this, { video, id, calidad, alEstado, alMedir, alSalir });
    this.compatible = false;
    this.espera = 1000;
    this.vivo = true;
    this.reloj = setInterval(() => this.#revisar(), 2000);
    this.conectar();
  }

  conectar() {
    if (!this.vivo) return;
    if (!Fuente) return this.alEstado("Este navegador no puede mostrar video en vivo. Usa una versión reciente de Chrome, Firefox o Safari.");
    this.#limpiar();
    this.alEstado(this.compatible ? "Convirtiendo H.265 para este navegador…" : "Conectando…");
    this.cola = [];
    this.cuadros = null;
    this.ultimo = Date.now();
    const ms = (this.ms = new Fuente());
    if (window.ManagedMediaSource) this.video.srcObject = ms;
    else this.video.src = this.url = URL.createObjectURL(ms);
    ms.addEventListener("sourceopen", () => this.#abrir(ms), { once: true });
    this.video.play().catch(() => {});
  }

  #abrir(ms) {
    if (ms !== this.ms) return;
    const p = location.protocol === "https:" ? "wss" : "ws";
    const ws = (this.ws = new WebSocket(`${p}://${location.host}/api/camaras/${this.id}/vivo?calidad=${this.calidad}&compatible=${this.compatible}`));
    ws.binaryType = "arraybuffer";
    ws.onopen = () => ws.send(JSON.stringify({ codecs: CODECS.filter((c) => Fuente.isTypeSupported(`video/mp4; codecs="${c}"`)).join() }));
    ws.onmessage = ({ data }) => {
      if (ws !== this.ws) return;
      if (typeof data !== "string") {
        this.ultimo = Date.now();
        this.cola.push(data);
        return this.#vaciar();
      }
      const m = JSON.parse(data);
      if (m.tipo === "mse") {
        try {
          this.sb = ms.addSourceBuffer(m.valor);
          this.sb.mode = "segments";
          this.sb.addEventListener("updateend", () => this.#vaciar());
        } catch { this.#fallo("codec"); }
      } else this.#fallo(m.valor);
    };
    ws.onclose = (e) => {
      if (ws !== this.ws) return;
      if (e.code === 1008 || !e.wasClean) this.alSalir(); // comprueba si la sesión sigue activa
      this.#reintentar();
    };
  }

  #fallo(motivo) {
    if (motivo === "codec" && !this.compatible) {
      this.compatible = true; // el servidor convierte a H.264 solo para esta vista
      return this.conectar();
    }
    this.#reintentar();
  }

  #reintentar() {
    if (!this.vivo) return;
    this.#limpiar();
    this.alMedir("");
    this.alEstado("Sin señal. Reintentando…");
    clearTimeout(this.temporizador);
    this.temporizador = setTimeout(() => this.conectar(), this.espera);
    this.espera = Math.min(this.espera * 2, 30000);
  }

  #vaciar() {
    const { sb, video, ms } = this;
    if (!sb || sb.updating || ms.readyState !== "open") return;
    try {
      if (sb.buffered.length) {
        const ini = sb.buffered.start(0), fin = sb.buffered.end(sb.buffered.length - 1);
        if (fin - ini > 30 && video.currentTime - ini > 15) return sb.remove(ini, video.currentTime - 10);
        // Se mantiene cerca del directo sin quedarse sin datos
        if (video.currentTime < ini || fin - video.currentTime > 4) video.currentTime = Math.max(ini, fin - 0.8);
      }
      if (this.cola.length) sb.appendBuffer(this.cola.shift());
    } catch { this.#reintentar(); }
  }

  #revisar() {
    if (!this.ws || document.hidden) return;
    if (Date.now() - this.ultimo > SIN_DATOS_MS + (this.compatible ? 8000 : 0) || this.video.error) return this.#reintentar();
    const n = this.video.getVideoPlaybackQuality().totalVideoFrames, t = performance.now();
    if (this.cuadros !== null && n > this.cuadros) {
      this.alEstado("");
      this.espera = 1000;
      const fps = ((n - this.cuadros) * 1000) / (t - this.marca);
      this.alMedir(`${this.video.videoWidth}×${this.video.videoHeight}, ${Math.round(fps)} fps${this.compatible ? ", convertido" : ""}`);
    }
    this.cuadros = n;
    this.marca = t;
    if (this.video.paused) this.video.play().catch(() => {});
  }

  #limpiar() {
    const ws = this.ws;
    this.ws = this.sb = this.ms = null;
    ws?.close();
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = null;
    this.video.srcObject = null;
    this.video.removeAttribute("src");
    this.video.load();
  }

  detener() {
    this.vivo = false;
    clearInterval(this.reloj);
    clearTimeout(this.temporizador);
    this.#limpiar();
  }
}
