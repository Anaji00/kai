"use client";

import React, { useState, useEffect } from "react";
import {
  Sparkles,
  Star,
  RefreshCw,
  Plus,
  MessageSquare
} from "lucide-react";
import {
  DestinationReview,
  fetchDestinationReviews,
  submitDestinationReview
} from "@/lib/sidecar-api";
import { failureText } from "@/lib/api-error";
import { notify } from "@/lib/portal-dialog";
import { retreatName } from "@/lib/staff-retreats";

interface VerifiedReviewsTabProps {
  sanctuarySlug: string;
}

export default function VerifiedReviewsTab({ sanctuarySlug }: VerifiedReviewsTabProps) {
  const [reviews, setReviews] = useState<DestinationReview[]>([]);
  const [loading, setLoading] = useState(true);

  // Form modal state
  const [showAddModal, setShowAddModal] = useState(false);
  const [guestName, setGuestName] = useState("");
  const [stayDates, setStayDates] = useState("");
  const [rating, setRating] = useState(5.0);
  const [reviewText, setReviewText] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const loadReviews = React.useCallback(async (isUserAction: boolean = false) => {
    if (isUserAction) {
      setLoading(true);
    }
    try {
      const data = await fetchDestinationReviews(sanctuarySlug);
      setReviews(data);
    } catch (e) {
      console.error("Failed to fetch reviews:", e);
    } finally {
      setLoading(false);
    }
  }, [sanctuarySlug]);

  useEffect(() => {
    let active = true;
    fetchDestinationReviews(sanctuarySlug)
      .then(data => {
        if (active) {
          setReviews(data);
          setLoading(false);
        }
      })
      .catch(e => {
        console.error("Failed to fetch reviews:", e);
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [sanctuarySlug]);

  const handleManualSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    try {
      const created = await submitDestinationReview({
        sanctuary_slug: sanctuarySlug,
        guest_name: guestName,
        stay_dates: stayDates,
        overall_rating: rating,
        review_text: reviewText
      });
      if (created.status === "PUBLISHED") setReviews(prev => [created, ...prev]);
      setShowAddModal(false);
      setGuestName("");
      setStayDates("");
      setReviewText("");
      notify(created.status === "PUBLISHED" ? "The review is saved." : "The review is saved and waits for approval.");
    } catch (e) {
      notify(failureText(e, "The review was not saved."), "error");
    } finally {
      setSubmitting(false);
    }
  };

  const average = reviews.length ? reviews.reduce((sum, r) => sum + r.overall_rating, 0) / reviews.length : null;

  return (
    <div className="space-y-6">
      {/* 1. Header & Controls */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 bg-white p-5 rounded-xl border border-[#E5DDD0] shadow-sm">
        <div>
          <div className="flex items-center space-x-2">
            <span className="p-1.5 rounded-md bg-purple-50 text-purple-700">
              <MessageSquare className="w-4 h-4" />
            </span>
            <h2 className="font-serif text-lg font-bold text-[#2D3E35]">Guest reviews</h2>
          </div>
          <p className="text-xs text-[#5C6B5E] mt-1">What guests said about past retreats.</p>
        </div>

        <div className="flex items-center space-x-2">
          <button
            onClick={() => setShowAddModal(true)}
            className="inline-flex items-center space-x-1.5 px-3 py-1.5 text-xs font-semibold text-white bg-[#2D3E35] hover:bg-[#1F2C25] rounded-md transition-colors shadow-2xs"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>Add a review</span>
          </button>
          <button
            onClick={() => loadReviews(true)}
            disabled={loading}
            className="p-1.5 text-[#5C6B5E] hover:text-[#2D3E35] hover:bg-[#F2ECE4] rounded-md transition-colors"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {average !== null && (
        <p className="text-sm text-[#2D3E35]">
          Average <strong>{average.toFixed(1)} out of 5</strong> from {reviews.length} {reviews.length === 1 ? "review" : "reviews"}.
        </p>
      )}

      {/* 3. Verified Reflections Grid */}
      <div className="space-y-4">
        {reviews.length === 0 ? (
          <div className="p-12 text-center bg-white rounded-xl border border-[#E5DDD0] text-xs text-[#5C6B5E]">
            No guest reviews yet for this retreat.
          </div>
        ) : (
          reviews.map(rev => (
            <div
              key={rev.id}
              className="p-5 rounded-xl bg-white border border-[#E5DDD0] shadow-2xs space-y-3"
            >
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-[#E5DDD0]/70 pb-3">
                <div>
                  <div className="font-serif text-base font-bold text-[#2D3E35]">
                    {rev.guest_name}
                  </div>
                  <div className="text-[11px] text-[#5C6B5E] mt-0.5">
                    {rev.stay_dates} &middot; {retreatName(rev.sanctuary_slug)}
                  </div>
                </div>

                <div className="flex items-center space-x-2">
                  <div className="flex items-center text-amber-500">
                    {[1, 2, 3, 4, 5].map((n) => (
                      <Star key={n} className={`w-3.5 h-3.5 ${n <= Math.round(rev.overall_rating) ? "fill-current" : "opacity-30"}`} />
                    ))}
                  </div>
                  <span className="text-[11px] font-semibold text-[#5C6B5E]">{rev.overall_rating} of 5</span>
                </div>
              </div>

              {/* Reflection Body */}
              <p className="text-xs text-[#2D3E35] leading-relaxed italic bg-[#FAF7F2]/60 p-3.5 rounded-lg border border-[#E5DDD0]/60">
                &ldquo;{rev.review_text}&rdquo;
              </p>

            </div>
          ))
        )}
      </div>

      {/* 4. Manual Add Modal */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-[#E5DDD0] shadow-xl w-full max-w-md p-6 space-y-4 animate-in fade-in zoom-in-95 duration-200">
            <div className="flex items-center justify-between border-b border-[#E5DDD0] pb-3">
              <div className="flex items-center space-x-2">
                <Sparkles className="w-4 h-4 text-[#C07D63]" />
                <h3 className="font-serif text-base font-bold text-[#2D3E35]">
                  Add a guest review
                </h3>
              </div>
              <button
                onClick={() => setShowAddModal(false)}
                className="text-gray-400 hover:text-gray-600 text-lg font-bold"
              >
                &times;
              </button>
            </div>

            <form onSubmit={handleManualSubmit} className="space-y-3.5 text-xs">
              <div className="space-y-1">
                <label className="font-semibold text-[#2D3E35]">Guest Name</label>
                <input
                  type="text"
                  required
                  value={guestName}
                  onChange={e => setGuestName(e.target.value)}
                  className="w-full bg-[#FAF7F2] border border-[#E5DDD0] rounded-md px-3 py-1.5 text-[#2D3E35] focus:outline-none"
                  placeholder="Full name"
                />
              </div>

              <div className="space-y-1">
                <label className="font-semibold text-[#2D3E35]">When they stayed</label>
                <input
                  type="text"
                  required
                  value={stayDates}
                  onChange={e => setStayDates(e.target.value)}
                  className="w-full bg-[#FAF7F2] border border-[#E5DDD0] rounded-md px-3 py-1.5 text-[#2D3E35] focus:outline-none"
                  placeholder="e.g. November 2025, Riviera Maya"
                />
              </div>

              <div className="space-y-1">
                <label className="font-semibold text-[#2D3E35]">Overall Rating (1-5)</label>
                <select
                  value={rating}
                  onChange={e => setRating(Number(e.target.value))}
                  className="w-full bg-[#FAF7F2] border border-[#E5DDD0] rounded-md px-3 py-1.5 text-[#2D3E35] focus:outline-none"
                >
                  <option value={5.0}>5 - Outstanding</option>
                  <option value={4.0}>4 - Excellent</option>
                  <option value={3.0}>3 - Good</option>
                  <option value={2.0}>2 - Fair</option>
                  <option value={1.0}>1 - Poor</option>
                </select>
              </div>

              <div className="space-y-1">
                <label className="font-semibold text-[#2D3E35]">What they said</label>
                <textarea
                  rows={4}
                  required
                  value={reviewText}
                  onChange={e => setReviewText(e.target.value)}
                  className="w-full bg-[#FAF7F2] border border-[#E5DDD0] rounded-md p-2.5 text-[#2D3E35] focus:outline-none"
                  placeholder="In the guest's own words"
                />
              </div>

              <div className="flex justify-end space-x-2 pt-2 border-t border-[#E5DDD0]">
                <button
                  type="button"
                  onClick={() => setShowAddModal(false)}
                  className="px-3.5 py-1.5 text-xs text-[#5C6B5E] hover:text-[#2D3E35] rounded-md"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="inline-flex items-center space-x-1.5 px-4 py-1.5 text-xs font-bold text-white bg-[#2D3E35] hover:bg-[#1F2C25] rounded-md shadow-sm"
                >
                  {submitting ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
                  <span>Save</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
