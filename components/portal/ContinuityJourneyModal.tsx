'use client';

import React, { useState } from 'react';
import { AlertCircle, Calendar, CheckCircle2, Loader2, X } from 'lucide-react';
import { failureText } from '@/lib/api-error';
import { formatDay, officeToday } from '@/lib/crm-display';
import { generateContinuityArc, ContinuityArcResponse, StagingIntake } from '@/lib/sidecar-api';

interface ContinuityJourneyModalProps {
  intake: StagingIntake;
  onClose: () => void;
  onSuccess?: () => void;
}

export default function ContinuityJourneyModal({ intake, onClose, onSuccess }: ContinuityJourneyModalProps) {
  const [departureDate, setDepartureDate] = useState(officeToday);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<ContinuityArcResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleGenerate = async () => {
    setLoading(true);
    setError(null);
    try {
      setResult(await generateContinuityArc(intake.id, departureDate));
      onSuccess?.();
    } catch (err) {
      setError(failureText(err, 'The follow-up emails were not written.'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[#1F2C25]/45 backdrop-blur-sm animate-in fade-in duration-200">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="follow-up-title"
        className="w-full max-w-2xl bg-[#FAF7F2] text-[#2D3E35] border border-[#E5DDD0] rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]"
      >
        <div className="flex items-center justify-between px-6 py-4 border-b border-[#E5DDD0] bg-white">
          <div className="flex items-center gap-3">
            <span className="p-2.5 rounded-xl bg-[#2D3E35] text-[#FAF7F2]">
              <Calendar className="w-5 h-5" />
            </span>
            <div>
              <h2 id="follow-up-title" className="text-lg font-serif font-bold">
                Follow-up after the retreat
              </h2>
              <p className="text-xs text-[#5C6B5E]">Four emails for {intake.client_name} over the month after they go home.</p>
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

        <div className="p-6 overflow-y-auto space-y-4 flex-1 text-xs">
          <div className="p-4 bg-white border border-[#E5DDD0] rounded-xl flex flex-wrap items-end justify-between gap-4">
            <div>
              <h3 className="text-sm font-semibold">{intake.client_name}</h3>
              <p className="text-[#5C6B5E] capitalize">
                {[(intake.sanctuary_slug || '').replace(/-/g, ' '), intake.room_tier].filter(Boolean).join(', ')}
              </p>
            </div>
            <div className="flex items-end gap-3">
              <label className="space-y-1">
                <span className="block text-[#5C6B5E]">Day they go home</span>
                <input
                  type="date"
                  value={departureDate}
                  disabled={result !== null}
                  onChange={(e) => setDepartureDate(e.target.value)}
                  className="bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg px-3 py-1.5 focus:outline-none focus:border-[#2D3E35] disabled:opacity-60"
                />
              </label>
              {!result && (
                <button
                  type="button"
                  onClick={handleGenerate}
                  disabled={loading || !departureDate}
                  className="flex items-center gap-2 px-4 py-2 rounded-lg bg-[#2D3E35] hover:bg-[#1F2C25] text-[#FAF7F2] font-semibold transition-colors cursor-pointer disabled:opacity-50"
                >
                  {loading && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  <span>{loading ? 'Writing…' : 'Write the emails'}</span>
                </button>
              )}
            </div>
          </div>

          {error && (
            <div role="alert" className="p-3 bg-rose-50 border border-rose-200 rounded-xl text-rose-900 flex items-center gap-2">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {result ? (
            <>
              <p className="flex items-center gap-2 text-emerald-800 font-semibold">
                <CheckCircle2 className="w-4 h-4" />
                The emails are waiting for approval. Nothing has been sent.
              </p>
              {result.milestones.map((milestone) => (
                <div key={milestone.day} className="p-4 bg-white border border-[#E5DDD0] rounded-xl space-y-1.5">
                  <div className="flex items-start justify-between gap-3">
                    <h4 className="font-semibold">{milestone.title}</h4>
                    <span className="shrink-0 px-2 py-0.5 rounded bg-[#C07D63]/10 text-[#8F523B] font-semibold">
                      {formatDay(milestone.scheduled_date)}
                    </span>
                  </div>
                  <p className="text-[#5C6B5E] leading-relaxed">{milestone.content_preview}</p>
                </div>
              ))}
            </>
          ) : (
            <p className="p-6 border border-dashed border-[#E5DDD0] rounded-xl text-center text-[#5C6B5E]">
              Kai writes an email for day 3, 7, 14 and 28 after they go home. Read each one before you approve it.
            </p>
          )}
        </div>

        <div className="flex items-center justify-between px-6 py-4 border-t border-[#E5DDD0] bg-[#F2ECE4] text-xs font-semibold">
          <button type="button" onClick={onClose} className="text-[#5C6B5E] hover:text-[#2D3E35] px-3 py-2 cursor-pointer">
            Close
          </button>
          {result && (
            <a href="/portal/drafts" className="text-[#8F523B] hover:underline">
              Review the emails
            </a>
          )}
        </div>
      </div>
    </div>
  );
}
