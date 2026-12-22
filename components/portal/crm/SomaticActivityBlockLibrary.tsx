"use client";

import React, { useState } from "react";
import { Clock, Plus, Search, X } from "lucide-react";

export interface CuratedActivityBlock {
  title: string;
  time: string;
  activity_type: string;
  description: string;
  badge?: string;
}

/**
 * Starting points for an itinerary. Guests read these words on their proposal, so they describe what happens
 * and promise no health result.
 */
export const CURATED_SOMATIC_BLOCKS: CuratedActivityBlock[] = [
  {
    title: "Sound Bath & Gentle Stretching",
    time: "16:30 - 18:00",
    activity_type: "somatic_wellness",
    badge: "Wellness",
    description: "Slow assisted stretching, then a live sound bath with crystal and Tibetan bowls. Mats and blankets are provided.",
  },
  {
    title: "Sauna & Cold Plunge",
    time: "09:00 - 10:30",
    activity_type: "somatic_wellness",
    badge: "Health check first",
    description: "Guided rounds of sauna and a short cold plunge, with rest in between. Guests who are pregnant or have a heart or blood pressure condition need nurse clearance first.",
  },
  {
    title: "Guided Breathwork",
    time: "10:30 - 12:00",
    activity_type: "somatic_wellness",
    badge: "Health check first",
    description: "A seated breathing class at an easy pace. Guests with asthma, epilepsy or a heart condition should speak to the nurse first.",
  },
  {
    title: "Massage & Saltwater Float",
    time: "14:00 - 16:30",
    activity_type: "somatic_wellness",
    badge: "Private session",
    description: "A one-to-one massage followed by quiet time floating in warm salt water. Ask about injuries, skin conditions and pregnancy when booking.",
  },
  {
    title: "Morning Yoga",
    time: "07:30 - 08:45",
    activity_type: "somatic_wellness",
    badge: "All levels",
    description: "A gentle sunrise class, suitable for beginners. Modifications are offered for injuries.",
  },
  {
    title: "Welcome Dinner",
    time: "19:00 - 21:00",
    activity_type: "blue_zone_dining",
    badge: "Group dinner",
    description: "A shared welcome dinner made with local ingredients. Confirm every guest's diet and allergies with the kitchen beforehand.",
  },
  {
    title: "Group Lunch",
    time: "12:30 - 14:00",
    activity_type: "blue_zone_dining",
    badge: "Group meal",
    description: "A relaxed lunch built around vegetables, fish and olive oil. Confirm every guest's diet and allergies with the kitchen beforehand.",
  },
  {
    title: "Evening Tea Circle",
    time: "20:30 - 21:30",
    activity_type: "blue_zone_dining",
    badge: "Evening",
    description: "Caffeine-free herbal teas and quiet conversation before bed. Check herbal ingredients with guests who take medication or are pregnant.",
  },
  {
    title: "Airport Pickup & Transfer",
    time: "14:00 - 16:00",
    activity_type: "aviation_arrival",
    badge: "Arrival",
    description: "A driver meets the guest at arrivals, helps with luggage and takes them to the retreat by private car. Set the time from the guest's own flight.",
  },
  {
    title: "Scenic Drive",
    time: "11:00 - 13:30",
    activity_type: "ground_chauffeur",
    badge: "Excursion",
    description: "A private drive along the coast and mountains with stops at viewpoints. The route depends on weather and road conditions.",
  },
  {
    title: "Nurse Consultation",
    time: "09:30 - 10:30",
    activity_type: "clinical_screening",
    badge: "Private session",
    description: "A private talk with Kareena Islam, BSN, RN about health history, medication and how to adapt the week's activities.",
  },
  {
    title: "Morning Check-In",
    time: "08:00 - 08:30",
    activity_type: "clinical_screening",
    badge: "Daily",
    description: "A five-minute check-in with the team on sleep, energy and anything the guest wants to change today.",
  },
  {
    title: "Sunset Free Time",
    time: "17:30 - 19:00",
    activity_type: "lodging_sanctuary",
    badge: "Free time",
    description: "Unscheduled time to rest, swim or watch the sunset.",
  },
];

const CATEGORIES = [
  { id: "all", label: "All" },
  { id: "somatic_wellness", label: "Wellness" },
  { id: "blue_zone_dining", label: "Dining" },
  { id: "aviation_arrival", label: "Arrival" },
  { id: "ground_chauffeur", label: "Excursions" },
  { id: "clinical_screening", label: "Nurse" },
  { id: "lodging_sanctuary", label: "Free time" },
];

interface SomaticActivityBlockLibraryProps {
  isOpen: boolean;
  onClose: () => void;
  onSelectBlock: (block: CuratedActivityBlock) => void;
}

export default function SomaticActivityBlockLibrary({
  isOpen,
  onClose,
  onSelectBlock
}: SomaticActivityBlockLibraryProps) {
  const [searchTerm, setSearchTerm] = useState("");
  const [selectedCategory, setSelectedCategory] = useState<string>("all");

  if (!isOpen) return null;

  const filteredBlocks = CURATED_SOMATIC_BLOCKS.filter((block) => {
    const matchesSearch =
      block.title.toLowerCase().includes(searchTerm.toLowerCase()) ||
      block.description.toLowerCase().includes(searchTerm.toLowerCase()) ||
      (block.badge || "").toLowerCase().includes(searchTerm.toLowerCase());

    const matchesCategory =
      selectedCategory === "all" || block.activity_type === selectedCategory;

    return matchesSearch && matchesCategory;
  });

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 bg-black/60 backdrop-blur-sm animate-in fade-in duration-150">
      <div role="dialog" aria-modal="true" aria-label="Activity library" className="bg-[#FAF7F2] text-[#2D3E35] w-full max-w-2xl rounded-2xl border border-[#E5DDD0] shadow-2xl overflow-hidden flex flex-col max-h-[88vh]">
        {/* Header */}
        <div className="p-4 sm:p-5 bg-white border-b border-[#E5DDD0] flex items-center justify-between">
          <div>
            <h3 className="font-serif text-base font-bold text-[#2D3E35] leading-tight">Activity library</h3>
            <p className="text-[11px] text-[#5C6B5E]">Add an activity, then set its real time and place in the itinerary.</p>
          </div>
          <button
            type="button"
            aria-label="Close activity library"
            onClick={onClose}
            className="p-1.5 text-[#5C6B5E] hover:text-[#2D3E35] rounded-md hover:bg-[#F2ECE4] transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Filter Strip & Search */}
        <div className="p-3.5 bg-white/60 border-b border-[#E5DDD0] flex flex-col sm:flex-row items-center gap-2.5">
          <div className="relative flex-1 w-full">
            <Search className="w-3.5 h-3.5 text-[#5C6B5E] absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              aria-label="Search activities"
              placeholder="Search activities"
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="w-full pl-8 pr-3 py-1.5 text-xs bg-[#FAF7F2] border border-[#E5DDD0] rounded-lg text-[#2D3E35] placeholder-[#5C6B5E]/60 focus:outline-none focus:border-emerald-600"
            />
          </div>

          <div className="flex items-center gap-1.5 overflow-x-auto w-full sm:w-auto scrollbar-none">
            {CATEGORIES.map((cat) => (
              <button
                key={cat.id}
                type="button"
                aria-pressed={selectedCategory === cat.id}
                onClick={() => setSelectedCategory(cat.id)}
                className={`px-2.5 py-1 rounded-full text-[10px] font-semibold transition-all whitespace-nowrap cursor-pointer ${
                  selectedCategory === cat.id
                    ? "bg-[#2D3E35] text-[#FAF7F2]"
                    : "bg-[#FAF7F2] border border-[#E5DDD0] text-[#5C6B5E] hover:text-[#2D3E35]"
                }`}
              >
                {cat.label}
              </button>
            ))}
          </div>
        </div>

        {/* Blocks List */}
        <div className="p-4 sm:p-5 overflow-y-auto space-y-3 flex-1">
          {filteredBlocks.length === 0 ? (
            <div className="text-center py-8 text-xs text-[#5C6B5E]">
              No activity matches that search.
            </div>
          ) : (
            filteredBlocks.map((block) => (
              <div
                key={block.title}
                className="p-3.5 rounded-xl bg-white border border-[#E5DDD0] hover:border-emerald-500/50 transition-all shadow-2xs flex flex-col sm:flex-row sm:items-center justify-between gap-3 group"
              >
                <div className="space-y-1.5 flex-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-serif font-bold text-xs text-[#2D3E35]">
                      {block.title}
                    </span>
                    {block.badge && (
                      <span className="text-[9px] uppercase font-bold tracking-wider px-2 py-0.5 rounded bg-emerald-50 text-emerald-800 border border-emerald-200">
                        {block.badge}
                      </span>
                    )}
                    <span className="text-[10px] font-mono text-[#5C6B5E] flex items-center gap-1">
                      <Clock className="w-3 h-3 text-[#5C6B5E]/80" />
                      {block.time}
                    </span>
                  </div>

                  <p className="text-[11px] text-[#5C6B5E] leading-relaxed">
                    {block.description}
                  </p>
                </div>

                <button
                  type="button"
                  onClick={() => {
                    onSelectBlock(block);
                    onClose();
                  }}
                  className="px-3 py-1.5 rounded-lg bg-emerald-50 hover:bg-emerald-700 hover:text-white border border-emerald-300 text-emerald-900 text-xs font-semibold flex items-center gap-1 transition-all shrink-0 cursor-pointer shadow-2xs"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>Add</span>
                </button>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}

