"use client";

import React, { useState } from "react";
import Link from "next/link";
import { ArrowRight, CheckCircle2 } from "lucide-react";
import { RETREATS } from "@/lib/retreats";
import RetreatGrid from "@/components/RetreatGrid";

export default function RetreatsPage() {
  const [filter, setFilter] = useState<"all" | "upcoming" | "past">("all");

  const filteredRetreats = RETREATS.filter((retreat) => {
    if (filter === "upcoming") return retreat.status !== "completed";
    if (filter === "past") return retreat.status === "completed";
    return true;
  });

  return (
    <div className="py-12 sm:py-20 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto">
      {/* Page Header */}
      <div className="text-center max-w-3xl mx-auto mb-16 space-y-4">
        <h1 className="font-serif text-4xl sm:text-6xl text-sage font-light tracking-tight">
          Retreat Calendar
        </h1>

        {/* Filter Pills */}
        <div className="pt-4 flex flex-wrap items-center justify-center gap-2">
          <button
            onClick={() => setFilter("all")}
            className={`whitespace-nowrap rounded-full px-4 sm:px-5 py-2 text-xs uppercase tracking-wider transition-all font-medium ${filter === "all"
                ? "bg-sage text-linen shadow-sm"
                : "bg-sand text-sage hover:bg-sand-muted border border-sand-border"
              }`}
          >
            All ({RETREATS.length})
          </button>
          <button
            onClick={() => setFilter("upcoming")}
            className={`whitespace-nowrap rounded-full px-4 sm:px-5 py-2 text-xs uppercase tracking-wider transition-all font-medium ${filter === "upcoming"
                ? "bg-sage text-linen shadow-sm"
                : "bg-sand text-sage hover:bg-sand-muted border border-sand-border"
              }`}
          >
            Upcoming 2027 ({RETREATS.filter((r) => r.status !== "completed").length})
          </button>
          <button
            onClick={() => setFilter("past")}
            className={`whitespace-nowrap rounded-full px-4 sm:px-5 py-2 text-xs uppercase tracking-wider transition-all font-medium ${filter === "past"
                ? "bg-sage text-linen shadow-sm"
                : "bg-sand text-sage hover:bg-sand-muted border border-sand-border"
              }`}
          >
            Completed ({RETREATS.filter((r) => r.status === "completed").length})
          </button>
        </div>
      </div>

      {/* Retreats Grid */}
      <RetreatGrid
        retreats={filteredRetreats}
        priorityCount={2}
        className="grid grid-flow-row-dense grid-cols-1 md:grid-cols-2 gap-8 max-w-5xl mx-auto"
      />

      {/* Private Group & Custom Curation Section */}
      <section className="mt-24 rounded-3xl border border-sand-border bg-sand/60 p-8 sm:p-12">
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 items-center">
          <div className="lg:col-span-8 space-y-4">
            <span className="text-xs uppercase tracking-[0.2em] font-semibold text-terracotta">
              Private Group Retreats
            </span>
            <h2 className="font-serif text-3xl sm:text-4xl text-sage font-light">
              Plan a Retreat for Your Own Group
            </h2>
            <p className="text-sm leading-relaxed text-sage/80">
              Bringing your family, friends, studio, or team? Kareena and Armaan can build a private retreat around your group, with Grand Travel & Cruise handling the travel. Sound baths, yoga, and local outings are all on the table.
            </p>
            <div className="flex flex-wrap gap-4 pt-2 text-xs text-sage/75">
              <span className="flex items-center gap-1.5">
                <CheckCircle2 className="h-4 w-4 text-olive" /> Your dates, your destination
              </span>
              <span className="flex items-center gap-1.5">
                <CheckCircle2 className="h-4 w-4 text-olive" /> Yoga and sound baths built in
              </span>
              <span className="flex items-center gap-1.5">
                <CheckCircle2 className="h-4 w-4 text-olive" /> Flights and transfers handled
              </span>
            </div>
          </div>

          <div className="lg:col-span-4 flex flex-col sm:flex-row lg:flex-col items-start lg:items-end justify-center gap-4">
            <Link
              href="/book?retreat=custom"
              className="w-full sm:w-auto inline-flex items-center justify-center gap-2 rounded-full bg-sage px-6 py-3.5 text-xs uppercase tracking-widest text-linen font-medium hover:bg-sage-dark transition-all shadow"
            >
              <span>Inquire for Custom Group</span>
              <ArrowRight className="h-4 w-4" />
            </Link>
            <span className="text-[11px] text-sage/60 text-center lg:text-right">
              Tailored for groups of 6 to 20 guests
            </span>
          </div>
        </div>
      </section>

      {/* FAQs / Small Group Philosophy */}
      <section className="mt-20 border-t border-sand-border/80 pt-16">
        <div className="max-w-3xl mx-auto space-y-8">
          <div className="text-center">
            <span className="text-xs uppercase tracking-[0.2em] font-semibold text-olive">
              Questions
            </span>
            <h3 className="font-serif text-3xl text-sage font-light mt-1">
              Common Questions
            </h3>
          </div>

          <div className="space-y-4">
            <div className="rounded-2xl border border-sand-border bg-linen p-6 space-y-2">
              <h4 className="font-serif text-xl text-sage">
                How are retreat groups put together?
              </h4>
              <p className="text-xs sm:text-sm text-sage/80 leading-relaxed">
                Each retreat has 14 guests available, so Kareena and Armaan read every inquiry themselves. They look for a group that wants the same things: rest, respect, and a good time together.
              </p>
            </div>

            <div className="rounded-2xl border border-sand-border bg-linen p-6 space-y-2">
              <h4 className="font-serif text-xl text-sage">
                Do I need advanced yoga experience?
              </h4>
              <p className="text-xs sm:text-sm text-sage/80 leading-relaxed">
                Not at all. Kareena is a nurse and certified yoga instructor, and every class works for beginners. She offers easier and harder versions of each pose, and props are always there.
              </p>
            </div>

            <div className="rounded-2xl border border-sand-border bg-linen p-6 space-y-2">
              <h4 className="font-serif text-xl text-sage">
                How does travel booking work?
              </h4>
              <p className="text-xs sm:text-sm text-sage/80 leading-relaxed">
                Grand Travel & Cruise, our family’s agency, books your flights, can add travel insurance, and arranges private transfers from the airport to the resort.
              </p>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
