// Hands-free control: speech commands in, short spoken prompts out.
// Uses the Web Speech API where available (Chrome/Edge; partial elsewhere). Native ports
// map the same command words onto the platform's own speech APIs.

export const VOICE_COMMANDS = [
  [/\b(done|finished|complete|completed|ok done)\b/, "done"],
  [/\b(start|begin|go)\b/, "start"],
  [/\b(confirm|yes confirm|override)\b/, "confirm"],
  [/\b(repeat|again|read( it)?|say again)\b/, "repeat"],
  [/\b(skip|can'?t|cannot|decline|not now)\b/, "decline"],
  [/\b(orders|new orders|what'?s new)\b/, "orders"],
  [/\b(next|up next)\b/, "next"],
  [/\b(back|previous)\b/, "prev"],
];

export function parseCommand(text) {
  const t = (text || "").toLowerCase();
  for (const [re, op] of VOICE_COMMANDS) if (re.test(t)) return op;
  return null;
}

export class Voice {
  constructor({ onCommand, onState }) {
    this.onCommand = onCommand;
    this.onState = onState || (() => {});
    const SR = globalThis.SpeechRecognition || globalThis.webkitSpeechRecognition;
    this.supported = !!SR;
    this.canSpeak = "speechSynthesis" in globalThis;
    this.listening = false;
    if (SR) {
      this.rec = new SR();
      this.rec.continuous = true;
      this.rec.interimResults = false;
      this.rec.lang = "en-SG";
      this.rec.onresult = (e) => {
        const r = e.results[e.results.length - 1];
        const text = r[0].transcript;
        const op = parseCommand(text);
        this.onState({ heard: text, op });
        if (op) this.onCommand(op, text);
      };
      this.rec.onend = () => {
        if (this.listening) {
          try { this.rec.start(); } catch { /* already started */ }
        }
      };
      this.rec.onerror = (e) => this.onState({ error: e.error });
    }
  }

  start() {
    if (!this.supported || this.listening) return false;
    this.listening = true;
    try { this.rec.start(); } catch { /* ignore */ }
    this.onState({ listening: true });
    return true;
  }

  stop() {
    this.listening = false;
    try { this.rec?.stop(); } catch { /* ignore */ }
    this.onState({ listening: false });
  }

  speak(text, { interrupt = false } = {}) {
    if (!this.canSpeak || !text) return;
    if (interrupt) speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.rate = 1.08;
    u.lang = "en-SG";
    speechSynthesis.speak(u);
  }
}
