"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../../_lib/api";
import type { VoiceSession } from "../../../_lib/types";

const CALLS_URL = "https://api.openai.com/v1/realtime/calls";
const MAX_SECONDS = 30; // FR-022
const SILENCE_MS = 900; // 이만큼 조용하면 말이 끝난 것으로 본다
const LOUD = 0.015; // 말소리로 볼 소리 크기 (잠정)
const LAST_WAIT_MS = 4000;

type VoiceEvent = { type: string; item_id?: string; delta?: string; transcript?: string };
type State = "idle" | "connecting" | "listening" | "finishing";

/** 한 번의 녹음. 끝나면 stop이 마이크와 연결을 모두 닫는다 */
type Session = { finish: () => void; stop: () => void };

/**
 * 실시간 음성 인식 (FR-022, API-027). 브라우저가 임시 키로 OpenAI에 직접 연결하고,
 * 음성은 저장하지 않는다. 모델이 말의 끝을 찾아 주지 않으므로 조용해지면 화면이 끊어 보낸다.
 */
export function useVoice(petId: string, onDone: (text: string) => void) {
  const [state, setState] = useState<State>("idle");
  const [text, setText] = useState("");
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState("");
  const session = useRef<Session | null>(null);
  const turn = useRef(0);
  const done = useRef(onDone);
  done.current = onDone;

  const cancel = useCallback(() => {
    turn.current++;
    session.current?.stop();
    session.current = null;
    setState("idle");
  }, []);

  useEffect(() => cancel, [cancel]);

  const start = async () => {
    const mine = ++turn.current;
    const isMine = () => mine === turn.current;
    setError("");
    setText("");
    setSeconds(0);
    setState("connecting");

    const fail = (message: string) => {
      if (!isMine()) return;
      cancel();
      setError(message);
    };

    let mic: MediaStream;
    try {
      mic = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      return fail("마이크를 쓸 수 없어요. 글로 입력하거나 브라우저 설정에서 마이크를 허용해 주세요.");
    }
    if (!isMine()) return mic.getTracks().forEach((t) => t.stop());

    try {
      const { client_secret } = await api<VoiceSession>(`/pets/${petId}/voice-sessions`, { method: "POST" });
      if (!isMine()) return mic.getTracks().forEach((t) => t.stop());
      session.current = await connect(mic, client_secret, {
        onText: (next) => isMine() && setText(next),
        onOpen: () => isMine() && setState("listening"),
        onTick: (n) => isMine() && setSeconds(n),
        onFinishing: () => isMine() && setState("finishing"),
        onEnd: (result) => {
          if (!isMine()) return;
          cancel();
          if (result) done.current(result);
          else setError("음성을 알아듣지 못했어요. 다시 말하거나 글로 입력해 주세요.");
        },
        onFail: () => fail("음성 연결이 끊겼어요. 다시 말하거나 글로 입력해 주세요."),
      });
      if (!isMine()) session.current?.stop();
    } catch (e) {
      mic.getTracks().forEach((t) => t.stop());
      fail(
        e instanceof ApiError && e.code === "ai_unavailable"
          ? "지금은 음성 입력을 쓸 수 없어요. 글로 입력해 주세요."
          : e instanceof ApiError
            ? e.message
            : "음성 인식에 연결하지 못했어요. 글로 입력해 주세요.",
      );
    }
  };

  return { state, text, seconds, error, start, cancel, finish: () => session.current?.finish() };
}

type Handlers = {
  onText: (text: string) => void;
  onOpen: () => void;
  onTick: (seconds: number) => void;
  onFinishing: () => void;
  onEnd: (text: string) => void;
  onFail: () => void;
};

async function connect(mic: MediaStream, secret: string, on: Handlers): Promise<Session> {
  const pc = new RTCPeerConnection();
  const channel = pc.createDataChannel("oai-events");
  const audio = new AudioContext();
  const analyser = audio.createAnalyser();
  audio.createMediaStreamSource(mic).connect(analyser);
  mic.getTracks().forEach((track) => pc.addTrack(track, mic));

  const parts = new Map<string, string>(); // 말한 순서대로 item_id마다 글을 모은다
  const samples = new Float32Array(analyser.fftSize);
  let timer: ReturnType<typeof setInterval> | undefined;
  let lastTimer: ReturnType<typeof setTimeout> | undefined;
  let startedAt = 0;
  let heardAt = 0; // 마지막으로 말소리를 들은 시각. 0이면 보낼 말이 없다
  let sent = 0;
  let answered = 0;
  let finishing = false;
  let closed = false;

  const result = () => [...parts.values()].map((t) => t.trim()).filter(Boolean).join(" ");
  const stop = () => {
    closed = true;
    clearInterval(timer);
    clearTimeout(lastTimer);
    mic.getTracks().forEach((t) => t.stop());
    channel.close();
    pc.close();
    void audio.close().catch(() => undefined);
  };
  const end = () => !closed && on.onEnd(result());
  const commit = () => {
    heardAt = 0;
    sent++;
    channel.send(JSON.stringify({ type: "input_audio_buffer.commit" }));
  };
  const finish = () => {
    if (finishing || closed) return;
    finishing = true;
    clearInterval(timer);
    mic.getTracks().forEach((t) => (t.enabled = false));
    if (heardAt && channel.readyState === "open") commit();
    if (answered >= sent) return end();
    on.onFinishing();
    lastTimer = setTimeout(end, LAST_WAIT_MS);
  };

  channel.onopen = () => {
    startedAt = Date.now();
    on.onOpen();
    timer = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      const level = Math.sqrt(samples.reduce((sum, v) => sum + v * v, 0) / samples.length);
      const now = Date.now();
      if (level > LOUD) heardAt = now;
      else if (heardAt && now - heardAt > SILENCE_MS) commit();
      const seconds = Math.floor((now - startedAt) / 1000);
      on.onTick(seconds);
      if (seconds >= MAX_SECONDS) finish();
    }, 100);
  };
  channel.onmessage = (message: MessageEvent<string>) => {
    const event = JSON.parse(message.data) as VoiceEvent;
    const id = event.item_id ?? "";
    if (event.type === "conversation.item.input_audio_transcription.delta") {
      parts.set(id, (parts.get(id) ?? "") + (event.delta ?? ""));
    } else if (event.type === "conversation.item.input_audio_transcription.completed") {
      parts.set(id, event.transcript ?? parts.get(id) ?? "");
      answered++;
    } else if (event.type === "conversation.item.input_audio_transcription.failed") {
      answered++;
    } else return;
    on.onText(result());
    if (finishing && answered >= sent) end();
  };
  pc.onconnectionstatechange = () => {
    if (!closed && pc.connectionState === "failed") on.onFail();
  };

  try {
    await pc.setLocalDescription(await pc.createOffer());
    const res = await fetch(CALLS_URL, {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}`, "Content-Type": "application/sdp" },
      body: pc.localDescription?.sdp,
    });
    if (!res.ok) throw new Error(`voice ${res.status}`);
    await pc.setRemoteDescription({ type: "answer", sdp: await res.text() });
  } catch (error) {
    stop();
    throw error;
  }
  return { finish, stop };
}
