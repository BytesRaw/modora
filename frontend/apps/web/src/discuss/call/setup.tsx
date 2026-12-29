// SPDX-License-Identifier: Apache-2.0
/** Choosing the microphone, camera and loudspeaker, with one's own picture and how loud one
 * is; and the dialog that shows it before a call. */
import { t } from "@modora/i18n";
import { useSession } from "@modora/core";
import { Button, cx, Dialog, Field, MicIcon, MicOffIcon, PhoneIcon, Select, useToast, VideoIcon, VideoOffIcon } from "@modora/ui";
import { useEffect, useRef, useState } from "react";
import { errorText } from "../store";
import { type Asked, askFirst } from "./ask";
import { canChooseSpeaker, type Choice, type Devices, listDevices, openCamera, openMic, remember, remembered, whyNot } from "./devices";
import { choose, loudnessOf, start, useCall } from "./engine";
import { Picture } from "./media";

const NONE: Devices = { mics: [], cameras: [], speakers: [] };

/** The devices of this computer, read again when one is plugged in or may be used. */
function useDevices(allowed: unknown): Devices {
  const [devices, setDevices] = useState(NONE);
  useEffect(() => {
    let over = false;
    const read = () => void listDevices().then((found) => !over && setDevices(found), () => undefined);
    read();
    navigator.mediaDevices?.addEventListener?.("devicechange", read);
    return () => {
      over = true;
      navigator.mediaDevices?.removeEventListener?.("devicechange", read);
    };
  }, [allowed]);
  return devices;
}

function DeviceSelect({ label, devices, value, onChange }: { label: string; devices: MediaDeviceInfo[]; value?: string; onChange: (id: string) => void }) {
  if (!devices.length) return null;
  const chosen = devices.some((device) => device.deviceId === value) ? value : devices[0].deviceId;
  return (
    <Field label={label}>
      <Select
        aria-label={label}
        value={chosen ?? null}
        options={devices.map((device, i) => ({ value: device.deviceId, label: device.label || `${label} ${i + 1}` }))}
        onChange={(id) => id && onChange(id)}
      />
    </Field>
  );
}

/** How loud the microphone hears one. */
function Loudness({ track }: { track: MediaStreamTrack }) {
  const bar = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | undefined;
    let stop: (() => void) | undefined;
    try {
      const meter = loudnessOf(track);
      stop = meter.stop;
      timer = setInterval(() => bar.current?.style.setProperty("scale", `${Math.min(1, meter.read() * 6)} 1`), 80);
    } catch {
      // no meter in this browser
    }
    return () => {
      clearInterval(timer);
      stop?.();
    };
  }, [track]);
  return (
    <span className="md-call-loudness" aria-hidden="true">
      <span ref={bar} />
    </span>
  );
}

/** A track opened while the component shows, and why it did not. */
function useTrack(on: boolean, id: string | undefined, open: (id?: string) => Promise<MediaStreamTrack>, what: "microphone" | "camera") {
  const [found, setFound] = useState<{ track: MediaStreamTrack | null; error: string | null }>({ track: null, error: null });
  useEffect(() => {
    if (!on) return setFound({ track: null, error: null });
    let over = false;
    let mine: MediaStreamTrack | null = null;
    open(id).then(
      (track) => {
        if (over) return track.stop();
        mine = track;
        setFound({ track, error: null });
      },
      (error: unknown) => !over && setFound({ track: null, error: whyNot(error, what) }),
    );
    return () => {
      over = true;
      mine?.stop();
    };
  }, [on, id, open, what]);
  return found;
}

/** Before a call: how one looks and sounds, and with which devices. */
export function Ready({ asked }: { asked: Asked }) {
  const session = useSession();
  const toast = useToast();
  const [choice, setChoice] = useState<Choice>(remembered);
  const [video, setVideo] = useState(asked.video);
  const [mic, setMic] = useState(true);
  const camera = useTrack(video, choice.camera, openCamera, "camera");
  const sound = useTrack(mic, choice.mic, openMic, "microphone");
  const devices = useDevices(camera.track ?? sound.track);
  const change = (next: Choice) => setChoice(remember(next));
  const close = () => askFirst(null);
  const go = () => {
    close();
    start(asked.room.id, session.uid, { video, ring: asked.ring, muted: !mic }).catch((error: unknown) => toast.show({ message: errorText(error), tone: "danger" }));
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && close()}
      title={`${asked.verb === "Answer" ? t("Answer") : asked.verb === "Join" ? t("Join the call") : t("Call")}: ${asked.room.name}`}
      actions={
        <>
          <Button onClick={close}>{t("Cancel")}</Button>
          <Button variant="primary" icon={PhoneIcon} onClick={go}>
            {asked.verb === "Answer" ? t("Answer") : asked.verb === "Join" ? t("Join") : t("Call")}
          </Button>
        </>
      }
    >
      <div className="md-call-setup">
        <div className="md-call-preview">
          {camera.track ? <Picture track={camera.track} mirrored label={t("Your picture")} /> : <p>{camera.error ?? (video ? t("Starting the camera…") : t("Your camera is off"))}</p>}
          <div className="md-call-preview-bar">
            <Round icon={mic ? MicIcon : MicOffIcon} label={mic ? t("Turn the microphone off") : t("Turn the microphone on")} off={!mic} onClick={() => setMic(!mic)} />
            <Round icon={video ? VideoIcon : VideoOffIcon} label={video ? t("Turn the camera off") : t("Turn the camera on")} off={!video} onClick={() => setVideo(!video)} />
          </div>
        </div>
        {sound.error ? (
          <p className="md-error" role="alert">
            {sound.error}
          </p>
        ) : null}
        {sound.track ? <Loudness track={sound.track} /> : null}
        <DeviceSelects devices={devices} choice={choice} onChange={change} />
      </div>
    </Dialog>
  );
}

function DeviceSelects({ devices, choice, onChange }: { devices: Devices; choice: Choice; onChange: (choice: Choice) => void }) {
  return (
    <>
      <DeviceSelect label={t("Microphone")} devices={devices.mics} value={choice.mic} onChange={(mic) => onChange({ mic })} />
      <DeviceSelect label={t("Camera")} devices={devices.cameras} value={choice.camera} onChange={(camera) => onChange({ camera })} />
      {canChooseSpeaker() ? <DeviceSelect label={t("Loudspeaker")} devices={devices.speakers} value={choice.speaker} onChange={(speaker) => onChange({ speaker })} /> : null}
    </>
  );
}

/** During a call: other devices. */
export function ChangeDevices({ onClose }: { onClose: () => void }) {
  const call = useCall();
  const [choice, setChoice] = useState<Choice>(remembered);
  const devices = useDevices(call?.picture);
  if (!call) return null;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={t("Microphone and camera")} size="sm" actions={<Button onClick={onClose}>{t("Done")}</Button>}>
      <div className="md-call-setup">
        {call.picture ? (
          <div className="md-call-preview">
            <Picture track={call.picture} mirrored label={t("Your picture")} />
          </div>
        ) : null}
        <DeviceSelects
          devices={devices}
          choice={choice}
          onChange={(next) => {
            setChoice({ ...choice, ...next });
            void choose(next);
          }}
        />
        {call.trouble ? <p className="md-error" role="alert">{call.trouble}</p> : null}
      </div>
    </Dialog>
  );
}

export function Round({ icon: Icon, label, off = false, tone, onClick, disabled }: {
  icon: typeof MicIcon;
  label: string;
  /** Drawn as turned off. */
  off?: boolean;
  tone?: "danger" | "on" | "go";
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <button type="button" className={cx("md-call-round", tone && `md-call-round-${tone}`)} data-off={off || undefined} aria-label={label} title={label} disabled={disabled} onClick={onClick}>
      <Icon size={22} />
    </button>
  );
}
