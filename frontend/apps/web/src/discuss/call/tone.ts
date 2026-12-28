// SPDX-License-Identifier: Apache-2.0
/** The sounds of a call, made here (no files): ringing, and the softer one the caller hears.
 * Of several pages of Modora in one browser only one rings. */

type Tone = "ring" | "wait";

const NOTES: Record<Tone, { notes: number[]; loud: number; every: number }> = {
  ring: { notes: [659.3, 830.6, 987.8, 830.6], loud: 0.16, every: 2_400 },
  wait: { notes: [440, 440], loud: 0.05, every: 3_200 },
};

let context: AudioContext | null = null;

function chime(tone: Tone): void {
  try {
    context ??= new AudioContext();
    if (context.state === "suspended") void context.resume();
    if (context.state !== "running") return; // the page was not touched yet: browsers stay silent
    const { notes, loud } = NOTES[tone];
    notes.forEach((pitch, i) => {
      const at = (context as AudioContext).currentTime + i * 0.17;
      const [voice, volume] = [(context as AudioContext).createOscillator(), (context as AudioContext).createGain()];
      voice.type = "sine";
      voice.frequency.value = pitch;
      volume.gain.setValueAtTime(0, at);
      volume.gain.linearRampToValueAtTime(loud, at + 0.02);
      volume.gain.exponentialRampToValueAtTime(0.0001, at + 0.34);
      voice.connect(volume).connect((context as AudioContext).destination);
      voice.start(at);
      voice.stop(at + 0.36);
    });
  } catch {
    // no sound here: the card says it too
  }
}

/** Sound `tone` until the function it returns is called. */
export function sound(tone: Tone): () => void {
  let timer: ReturnType<typeof setInterval> | undefined;
  const over = new AbortController();
  const play = () =>
    new Promise<void>((done) => {
      if (over.signal.aborted) return done();
      const vibrate = () => tone === "ring" && navigator.vibrate?.([220, 120, 220]);
      const once = () => {
        chime(tone);
        vibrate();
      };
      once();
      timer = setInterval(once, NOTES[tone].every);
      over.signal.addEventListener("abort", () => done(), { once: true });
    });
  if (navigator.locks) navigator.locks.request(`modora-${tone}`, { signal: over.signal }, play).catch(() => undefined);
  else void play();
  return () => {
    clearInterval(timer);
    over.abort();
  };
}
