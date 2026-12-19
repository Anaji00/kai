"use client";

import React, { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { ChevronDown, Sparkles } from "lucide-react";
import { FAQS } from "@/lib/faqs";

export default function FAQSection() {
  const [openIndex, setOpenIndex] = useState<number | null>(0);

  const toggleItem = (idx: number) => {
    setOpenIndex(openIndex === idx ? null : idx);
  };

  return (
    <section className="rounded-3xl border border-sand-border bg-sand/40 p-8 sm:p-14 space-y-10">
      <div className="max-w-2xl mx-auto text-center space-y-3">
        <span className="inline-flex items-center gap-1.5 text-xs uppercase tracking-[0.25em] text-terracotta font-semibold">
          <Sparkles className="h-3.5 w-3.5 text-terracotta" />
          Clarity & Sanctuary Care
        </span>
        <h2 className="font-serif text-3xl sm:text-5xl text-sage font-light">
          Frequently Asked Questions
        </h2>
        <p className="text-xs sm:text-sm text-sage/80 leading-relaxed font-light">
          Everything you need to know about our retreats, restorative movement, cultural immersions, and travel planning powered by Grand Travel.
        </p>
      </div>

      <div className="max-w-3xl mx-auto space-y-3">
        {FAQS.map((faq, idx) => {
          const isOpen = openIndex === idx;

          return (
            <div
              key={idx}
              className="rounded-2xl border border-sand-border bg-linen overflow-hidden transition-all"
            >
              <button
                onClick={() => toggleItem(idx)}
                className="w-full flex items-center justify-between p-5 sm:p-6 text-left focus:outline-none"
                aria-expanded={isOpen}
              >
                <div className="pr-4 space-y-1">
                  <span className="text-[10px] uppercase tracking-wider text-olive font-semibold block">
                    {faq.category}
                  </span>
                  <h3 className="font-serif text-lg sm:text-xl text-sage font-normal">
                    {faq.question}
                  </h3>
                </div>
                <div
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-sand text-sage transition-transform duration-300 ${
                    isOpen ? "rotate-180 bg-sage text-linen" : ""
                  }`}
                >
                  <ChevronDown className="h-4 w-4" />
                </div>
              </button>

              <AnimatePresence initial={false}>
                {isOpen && (
                  <motion.div
                    initial={{ height: 0, opacity: 0 }}
                    animate={{ height: "auto", opacity: 1 }}
                    exit={{ height: 0, opacity: 0 }}
                    transition={{ duration: 0.3, ease: "easeInOut" }}
                  >
                    <div className="px-5 sm:px-6 pb-6 pt-1 text-xs sm:text-sm text-sage/80 leading-relaxed border-t border-sand-border/60">
                      {faq.answer}
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          );
        })}
      </div>
    </section>
  );
}
