"use client";

import React, { useEffect, useRef, useState } from 'react';
import { ArrowRight, CheckCircle2, Loader2, Mic, MicOff, ShieldAlert, X } from 'lucide-react';
import { failureText } from '@/lib/api-error';
import { submitVoiceConsultationMemo, transcribeVoiceMemo, VoiceMemoResponse } from '@/lib/sidecar-api';
import { dispatchFormFill } from '@/lib/portal-form-bus';

interface VoiceConsultationModalProps {
  onClose: () => void;
  onSuccess?: () => void;
}

type SpeechRecognizer = new () => {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: (event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  start: () => void;
  stop: () => void;
};

/** Turns notes from a call into an inquiry and a welcome email, both waiting for approval. Mounted only while it is open. */
export default function VoiceConsultationModal({ onClose, onSuccess }: VoiceConsultationModalProps) {
  const [transcript, setTranscript] = useState('');
  const [isRecording, setIsRecording] = useState(false);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<VoiceMemoResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [transcribing, setTranscribing] = useState(false);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const speechRecRef = useRef<{ stop: () => void } | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const closedRef = useRef(false);

  // Closing the window also switches the microphone off.
  useEffect(() => {
    closedRef.current = false;
    return () => {
      closedRef.current = true;
      speechRecRef.current?.stop();
      recorderRef.current?.stop();
    };
  }, []);

  const startRecording = async () => {
    setError(null);

    // The browser's own speech recognition, where there is one, shows the words at once
    try {
      const w = window as unknown as { SpeechRecognition?: SpeechRecognizer; webkitSpeechRecognition?: SpeechRecognizer };
      const SpeechRec = w.SpeechRecognition || w.webkitSpeechRecognition;
      if (SpeechRec) {
        const rec = new SpeechRec();
        rec.continuous = true;
        rec.interimResults = false;
        rec.lang = 'en-US';
        rec.onresult = (event) => {
          const pieces: string[] = [];
          for (let i = 0; i < event.results.length; i++) {
            const item = event.results[i];
            if (item && item[0] && item[0].transcript) {
              pieces.push(item[0].transcript);
            }
          }
          if (pieces.length > 0) {
            setTranscript(pieces.join(' ').trim());
          }
        };
        rec.start();
        speechRecRef.current = rec;
      }
    } catch {
      // Browser speech recognition optional
    }

    // The recording itself is turned into text by the server when it stops
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      speechRecRef.current?.stop();
      speechRecRef.current = null;
      setError('The browser is not allowed to use the microphone. Allow it in the browser settings, or type your notes below.');
      return;
    }
    if (closedRef.current) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    const recorder = new MediaRecorder(stream);
    chunksRef.current = [];
    recorder.ondataavailable = (e) => {
      if (e.data.size > 0) chunksRef.current.push(e.data);
    };
    recorder.onstop = async () => {
      stream.getTracks().forEach((track) => track.stop());
      if (closedRef.current) return;
      const audio = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' });
      setTranscribing(true);
      try {
        const text = await transcribeVoiceMemo(audio);
        setTranscript((prev) => (prev.trim() ? prev.trim() : text));
        setResult(null);
      } catch (err: unknown) {
        setError(failureText(err, 'The recording could not be turned into text. You can type your notes instead.'));
      } finally {
        setTranscribing(false);
      }
    };
    recorder.start();
    recorderRef.current = recorder;
    setIsRecording(true);
  };

  const stopRecording = () => {
    try {
      speechRecRef.current?.stop();
      speechRecRef.current = null;
    } catch {
      // ignore
    }
    recorderRef.current?.stop();
    recorderRef.current = null;
    setIsRecording(false);
  };

  const toggleRecording = () => (isRecording ? stopRecording() : startRecording());

  const handleTranscribeAndStage = async () => {
    if (!transcript.trim()) {
      setError('Record or type your notes first.');
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await submitVoiceConsultationMemo(transcript);
      setResult(res);
      setIsRecording(false);
      if (onSuccess) {
        onSuccess();
      }
    } catch (err: unknown) {
      setError(failureText(err, 'The notes were not saved. Your text is still here.'));
    } finally {
      setLoading(false);
    }
  };

  const openInquiry = (saved: VoiceMemoResponse) => {
    const guest = saved.extracted_data;
    dispatchFormFill({
      form_type: 'guest_intake',
      form_title: `Notes from a call: ${guest.client_name}`,
      target_tab: 'founder_studio',
      target_url: '/portal',
      fields: {
        client_name: guest.client_name,
        sanctuary_slug: guest.sanctuary_slug,
        room_tier: guest.room_tier,
        email: guest.email || '',
        clinical_profile: guest.clinical_profile || {},
        wellness_profile: guest.wellness_profile || {},
        flight_request: guest.flight_request || {},
      },
      summary: `Inquiry from ${guest.client_name} for ${guest.sanctuary_slug.replace(/-/g, ' ')}`,
      requires_approval: true,
    });
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[#1F2C25]/45 backdrop-blur-sm animate-in fade-in duration-200">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="voice-notes-title"
        className="w-full max-w-2xl bg-[#FAF7F2] text-[#2D3E35] border border-[#E5DDD0] rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]"
      >
        <div className="flex items-center justify-between px-6 py-4 border-b border-[#E5DDD0] bg-white">
          <div className="flex items-center gap-3">
            <span className="p-2.5 rounded-xl bg-[#2D3E35] text-[#FAF7F2]">
              <Mic className="w-5 h-5" />
            </span>
            <div>
              <h2 id="voice-notes-title" className="text-lg font-serif font-bold">
                Notes from a call
              </h2>
              <p className="text-xs text-[#5C6B5E]">Say or type what you talked about. Kai fills in an inquiry and writes a welcome email for you to check.</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="p-2 text-[#5C6B5E] hover:text-[#2D3E35] rounded-lg hover:bg-[#F2ECE4] transition-colors cursor-pointer"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6 overflow-y-auto space-y-4 flex-1">
          <div className="flex items-center justify-between gap-3">
            <label htmlFor="voice-notes" className="text-xs font-semibold">
              Your notes
            </label>
            <button
              type="button"
              onClick={toggleRecording}
              disabled={transcribing}
              className={`flex items-center gap-2 text-xs font-semibold px-3.5 py-1.5 rounded-full border transition-colors cursor-pointer disabled:opacity-60 ${
                isRecording
                  ? 'bg-[#C07D63] text-white border-[#C07D63]'
                  : 'bg-white text-[#2D3E35] border-[#E5DDD0] hover:border-[#2D3E35]/40'
              }`}
            >
              {transcribing ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : isRecording ? (
                <MicOff className="w-3.5 h-3.5" />
              ) : (
                <Mic className="w-3.5 h-3.5 text-[#C07D63]" />
              )}
              <span>{transcribing ? 'Writing it out…' : isRecording ? 'Listening. Press to stop' : 'Record'}</span>
            </button>
          </div>

          <textarea
            id="voice-notes"
            value={transcript}
            onChange={(e) => setTranscript(e.target.value)}
            placeholder="Who you spoke with, which retreat, the room, diet and allergies, health notes, and where they fly from"
            rows={7}
            className="w-full bg-white border border-[#E5DDD0] rounded-xl p-3.5 text-sm placeholder-[#5C6B5E]/70 focus:outline-none focus:border-[#2D3E35] transition-colors"
          />

          {error && (
            <div role="alert" className="p-3 bg-rose-50 border border-rose-200 rounded-xl text-xs text-rose-900 flex items-center gap-2">
              <ShieldAlert className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {result && (
            <div className="p-4 bg-white border border-emerald-200 rounded-xl space-y-3 text-xs">
              <p className="flex items-center gap-2 text-emerald-800 text-sm font-semibold">
                <CheckCircle2 className="w-4 h-4" />
                The inquiry and a welcome email are waiting for approval
              </p>
              <dl className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                {[
                  ['Guest', result.extracted_data.client_name],
                  ['Retreat', result.extracted_data.sanctuary_slug.replace(/-/g, ' ')],
                  ['Room', result.extracted_data.room_tier],
                ].map(([label, value]) => (
                  <div key={label} className="p-2.5 bg-[#FAF7F2] rounded-lg border border-[#E5DDD0]">
                    <dt className="text-[10px] text-[#5C6B5E]">{label}</dt>
                    <dd className="font-semibold capitalize">{value || 'Not mentioned'}</dd>
                  </div>
                ))}
              </dl>
              {result.extracted_data.clinical_screening_enabled && (
                <p className="flex items-center gap-1.5 font-semibold text-rose-800">
                  <ShieldAlert className="w-3.5 h-3.5" />
                  A nurse needs to look at the health notes first.
                </p>
              )}
              <div>
                <div className="text-[10px] text-[#5C6B5E] mb-1">Welcome email. Approving it sends it to Kareena and Armaan to forward, not to the guest.</div>
                <p className="max-h-40 overflow-y-auto leading-relaxed whitespace-pre-wrap">{result.extracted_data.welcome_email_draft}</p>
              </div>
            </div>
          )}
        </div>

        <div className="flex items-center justify-between px-6 py-4 border-t border-[#E5DDD0] bg-[#F2ECE4]">
          <button type="button" onClick={onClose} className="text-xs font-semibold text-[#5C6B5E] hover:text-[#2D3E35] px-3 py-2 cursor-pointer">
            {result ? 'Close' : 'Cancel'}
          </button>
          <button
            type="button"
            onClick={() => (result ? openInquiry(result) : handleTranscribeAndStage())}
            disabled={!result && (loading || isRecording || transcribing || !transcript.trim())}
            className="flex items-center gap-2 px-4 py-2 rounded-xl bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] font-semibold text-xs transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {loading && <Loader2 className="w-4 h-4 animate-spin" />}
            <span>{result ? 'Open the inquiry' : loading ? 'Saving…' : 'Save as inquiry'}</span>
            {result && <ArrowRight className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>
    </div>
  );
}
