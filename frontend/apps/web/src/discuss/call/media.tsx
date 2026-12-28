// SPDX-License-Identifier: Apache-2.0
/** A picture and a sound of a call. */
import { useEffect, useRef } from "react";

export function Picture({ track, mirrored = false, label, className }: { track: MediaStreamTrack; mirrored?: boolean; label: string; className?: string }) {
  const video = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const element = video.current;
    if (!element) return;
    element.srcObject = new MediaStream([track]);
    void element.play().catch(() => undefined);
    return () => void (element.srcObject = null);
  }, [track]);
  // the sound has an element of its own, so pictures are always silent and may start by themselves
  return <video ref={video} className={className} data-mirrored={mirrored || undefined} aria-label={label} autoPlay playsInline muted />;
}

export function Sound({ track, speaker, onSilent }: { track: MediaStreamTrack; speaker?: string; onSilent: (silent: boolean) => void }) {
  const audio = useRef<HTMLAudioElement>(null);
  const silent = useRef(onSilent);
  silent.current = onSilent;
  useEffect(() => {
    const element = audio.current;
    if (!element) return;
    element.srcObject = new MediaStream([track]);
    // a browser lets a page sound only once it was touched
    const play = () => element.play().then(() => silent.current(false), (error: unknown) => silent.current(error instanceof Error && error.name === "NotAllowedError"));
    void play();
    const touched = () => element.paused && void play();
    window.addEventListener("pointerdown", touched);
    window.addEventListener("keydown", touched);
    return () => {
      window.removeEventListener("pointerdown", touched);
      window.removeEventListener("keydown", touched);
      element.srcObject = null;
    };
  }, [track]);
  useEffect(() => {
    if (speaker !== undefined) void audio.current?.setSinkId?.(speaker).catch(() => undefined);
  }, [speaker, track]);
  return <audio ref={audio} autoPlay />;
}
